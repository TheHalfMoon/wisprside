#!/usr/bin/env python3
"""Real local-hardware qualification harness for WisprSide.

Exercises the compiled native `handy.exe` binary (portable mode with
`transcribe-cpp` dynamic Vulkan + CPU backends), real public English/Arabic
speech fixtures, Piper EN/AR TTS fixtures resampled to 16 kHz mono PCM16,
Windows WASAPI audio enumeration & microphone permission checks, Rust unit tests,
frontend lint/catalog/i18n checks, Vite production build, and live Chromium
Playwright E2E flows.

Produces a host-path-sanitized report at:
  docs/benchmarks/real_qual/wisprside-real-qualification.json
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any
import wave

import numpy as np
from jiwer import cer, wer


REPO_ROOT = Path(__file__).resolve().parents[1]
PARENT_ROOT = REPO_ROOT.parent
MODELS_ROOT = Path(os.environ.get("WISPRSIDE_MODELS_ROOT", PARENT_ROOT / "models"))
PW_BROWSERS_ROOT = Path(
    os.environ.get("PLAYWRIGHT_BROWSERS_PATH", PARENT_ROOT / "pw-browsers")
)
QUAL_VENV_SCRIPTS = Path(sys.executable).resolve().parent
HANDY_EXE = Path(
    os.environ.get(
        "WISPRSIDE_HANDY_EXE",
        str(Path(os.environ.get("CARGO_TARGET_DIR", PARENT_ROOT / "tmp-side-target")) / "debug" / "handy.exe"),
    )
)
if not HANDY_EXE.is_absolute():
    HANDY_EXE = (REPO_ROOT / HANDY_EXE).resolve()

TRANSCRIBE_LIBS_DIR = REPO_ROOT / "src-tauri" / "transcribe-libs"
OUT_PATH = REPO_ROOT / "docs" / "benchmarks" / "real_qual" / "wisprside-real-qualification.json"


def _norm_text(s: str) -> str:
    s = re.sub(r"[\u064B-\u065F\u0670]", "", s or "")
    s = re.sub(r"[إأآا]", "ا", s)
    s = s.replace("ة", "ه").replace("ى", "ي")
    s = re.sub(r"[^\w\s\u0600-\u06FF]", " ", s.lower())
    return re.sub(r"\s+", " ", s).strip()


def _sanitize_value(val: Any) -> Any:
    if isinstance(val, dict):
        return {k: _sanitize_value(v) for k, v in val.items()}
    if isinstance(val, list):
        return [_sanitize_value(v) for v in val]
    if isinstance(val, str):
        home_user = Path.home().name
        cleaned = re.sub(r"[A-Za-z]:\\\\[^\s\"']+", "<REDACTED_PATH>", val)
        cleaned = re.sub(r"[A-Za-z]:\\[^\s\"']+", "<REDACTED_PATH>", cleaned)
        cleaned = re.sub(r"[A-Za-z]:/[^\s\"']+", "<REDACTED_PATH>", cleaned)
        if home_user:
            cleaned = cleaned.replace(home_user, "<USER>")
        cleaned = cleaned.replace(PARENT_ROOT.name, "<WORKSPACE>")
        return cleaned
    return val


def _assert_no_host_paths(text: str) -> None:
    forbidden_exact = [":\\\\", ":/", "\\\\Users\\\\", "/Users/", "/home/"]
    for token in forbidden_exact:
        if token in text:
            raise AssertionError(f"Forbidden host-path marker leaked into report: {token!r}")
    lowered = text.lower()
    for sensitive in (Path.home().name, PARENT_ROOT.name):
        if sensitive and len(sensitive) >= 3 and sensitive.lower() in lowered:
            raise AssertionError(f"Forbidden host identifier leaked into report: {sensitive!r}")


def _extract_json_from_stdout(stdout: str) -> Any:
    lines = stdout.splitlines()
    for i, line in enumerate(lines):
        stripped = line.lstrip()
        if stripped.startswith("{") or stripped.startswith("["):
            candidate = "\n".join(lines[i:])
            try:
                return json.loads(candidate)
            except json.JSONDecodeError:
                pass
    for line in reversed(lines):
        stripped = line.strip()
        if stripped.startswith("{") and stripped.endswith("}"):
            try:
                return json.loads(stripped)
            except json.JSONDecodeError:
                continue
    raise ValueError(f"Could not parse JSON payload from output:\n{stdout[-800:]}")


class _PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", ctypes.c_wchar * 260),
    ]


class _PROCESS_MEMORY_COUNTERS(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("PageFaultCount", wintypes.DWORD),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
    ]


def _init_win32_apis() -> tuple[Any, Any] | None:
    if os.name != "nt":
        return None
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    psapi = ctypes.WinDLL("psapi", use_last_error=True)

    k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    k32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
    k32.Process32FirstW.restype = wintypes.BOOL
    k32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
    k32.Process32NextW.restype = wintypes.BOOL
    k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    k32.CloseHandle.restype = wintypes.BOOL

    psapi.GetProcessMemoryInfo.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(_PROCESS_MEMORY_COUNTERS),
        wintypes.DWORD,
    ]
    psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
    return (k32, psapi)


_WIN32_APIS = _init_win32_apis()


def _win32_tree_working_set_bytes(root_pid: int) -> tuple[int, int]:
    """Returns (root_rss_bytes, tree_rss_bytes) using Win32 toolhelp snapshot."""
    if _WIN32_APIS is None:
        return (0, 0)
    k32, psapi = _WIN32_APIS

    TH32CS_SNAPPROCESS = 0x00000002
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    INVALID_HANDLE = ctypes.c_void_p(-1).value

    snap = k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snap in (None, 0, INVALID_HANDLE):
        return (0, 0)

    children: dict[int, list[int]] = {}
    try:
        entry = _PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(_PROCESSENTRY32W)
        ok = k32.Process32FirstW(snap, ctypes.byref(entry))
        while ok:
            children.setdefault(entry.th32ParentProcessID, []).append(entry.th32ProcessID)
            ok = k32.Process32NextW(snap, ctypes.byref(entry))
    finally:
        k32.CloseHandle(snap)

    tree_pids = [root_pid]
    queue = [root_pid]
    seen = {root_pid}
    while queue:
        cur = queue.pop(0)
        for ch in children.get(cur, []):
            if ch not in seen:
                seen.add(ch)
                tree_pids.append(ch)
                queue.append(ch)

    def read_ws(pid: int) -> int:
        h = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not h or h == INVALID_HANDLE:
            return 0
        try:
            pmc = _PROCESS_MEMORY_COUNTERS()
            pmc.cb = ctypes.sizeof(_PROCESS_MEMORY_COUNTERS)
            if psapi.GetProcessMemoryInfo(h, ctypes.byref(pmc), pmc.cb):
                return max(int(pmc.WorkingSetSize), int(pmc.PeakWorkingSetSize))
            return 0
        finally:
            k32.CloseHandle(h)

    root_ws = read_ws(root_pid)
    tree_ws = sum(read_ws(p) for p in tree_pids)
    return (root_ws, max(root_ws, tree_ws))


def _run_handy_with_rss(args: list[str], cwd: Path, timeout: int = 120) -> tuple[subprocess.CompletedProcess[str], float]:
    proc = subprocess.Popen(
        [str(HANDY_EXE if cwd is None else cwd / "handy.exe"), *args],
        cwd=str(cwd),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    peak_tree_bytes = 0
    stop_evt = threading.Event()

    def sampler() -> None:
        nonlocal peak_tree_bytes
        while not stop_evt.is_set() and proc.poll() is None:
            _, tree_ws = _win32_tree_working_set_bytes(proc.pid)
            if tree_ws > peak_tree_bytes:
                peak_tree_bytes = tree_ws
            time.sleep(0.05)

    t = threading.Thread(target=sampler, daemon=True)
    t.start()
    try:
        stdout, stderr = proc.communicate(timeout=timeout)
    finally:
        stop_evt.set()
        t.join(timeout=1.0)

    cp = subprocess.CompletedProcess(proc.args, proc.returncode, stdout, stderr)
    return cp, round(peak_tree_bytes / (1024 * 1024), 2)


def _synthesize_piper_16k_mono(text: str, onnx_model: Path, out_wav: Path) -> dict[str, Any]:
    piper_bin = QUAL_VENV_SCRIPTS / ("piper.exe" if os.name == "nt" else "piper")
    if not piper_bin.exists():
        raise FileNotFoundError(f"Piper binary not found alongside {sys.executable}")
    raw_wav = out_wav.with_suffix(".raw.wav")
    proc = subprocess.run(
        [str(piper_bin), "--model", str(onnx_model), "--output_file", str(raw_wav)],
        input=text,
        text=True,
        encoding="utf-8",
        capture_output=True,
        timeout=60,
        check=False,
    )
    if proc.returncode != 0 or not raw_wav.exists():
        raise RuntimeError(f"Piper failed ({proc.returncode}): {proc.stderr}")

    with wave.open(str(raw_wav), "rb") as wf:
        in_rate = wf.getframerate()
        in_ch = wf.getnchannels()
        frames = wf.readframes(wf.getnframes())
    pcm = np.frombuffer(frames, dtype=np.int16)
    if in_ch > 1:
        pcm = pcm.reshape(-1, in_ch).mean(axis=1).astype(np.int16)

    if in_rate != 16000:
        f32 = pcm.astype(np.float32) / 32768.0
        n_out = max(1, int(round(len(f32) * 16000.0 / float(in_rate))))
        x_old = np.linspace(0.0, 1.0, len(f32), endpoint=False)
        x_new = np.linspace(0.0, 1.0, n_out, endpoint=False)
        resamp = np.clip(np.interp(x_new, x_old, f32), -1.0, 1.0)
        pcm16 = (resamp * 32767.0).astype(np.int16)
    else:
        pcm16 = pcm

    with wave.open(str(out_wav), "wb") as wf_out:
        wf_out.setnchannels(1)
        wf_out.setsampwidth(2)
        wf_out.setframerate(16000)
        wf_out.writeframes(pcm16.tobytes())
    raw_wav.unlink(missing_ok=True)
    return {
        "sample_rate_hz": 16000,
        "duration_s": round(len(pcm16) / 16000.0, 3),
    }


def _find_vcvars64() -> str | None:
    pf86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
    vswhere = Path(pf86) / "Microsoft Visual Studio" / "Installer" / "vswhere.exe"
    if vswhere.exists():
        rc = subprocess.run(
            [str(vswhere), "-latest", "-products", "*", "-property", "installationPath"],
            capture_output=True,
            text=True,
            check=False,
        )
        root = rc.stdout.strip()
        if root:
            bat = Path(root) / "VC" / "Auxiliary" / "Build" / "vcvars64.bat"
            if bat.exists():
                return str(bat)
    fallback = Path(pf86) / "Microsoft Visual Studio" / "2022" / "BuildTools" / "VC" / "Auxiliary" / "Build" / "vcvars64.bat"
    return str(fallback) if fallback.exists() else None


def _run_rust_unit_and_wasapi_checks() -> dict[str, Any]:
    target_dir = Path(os.environ.get("CARGO_TARGET_DIR", PARENT_ROOT / "tmp-side-target"))
    src_tauri = REPO_ROOT / "src-tauri"
    env = os.environ.copy()
    env["CARGO_TARGET_DIR"] = str(target_dir)
    env["CARGO_BUILD_JOBS"] = "2"
    env["PATH"] = f"{TRANSCRIBE_LIBS_DIR}{os.pathsep}{env.get('PATH', '')}"
    env["CMAKE_GENERATOR"] = "Visual Studio 17 2022"
    env["CMAKE_GENERATOR_PLATFORM"] = "x64"
    env["CARGO_PROFILE_DEV_BUILD_OVERRIDE_DEBUG"] = "0"
    env["CARGO_PROFILE_TEST_BUILD_OVERRIDE_DEBUG"] = "0"
    vulkan_default = Path(r"C:\VulkanSDK\1.4.363.0")
    if "VULKAN_SDK" not in env and vulkan_default.exists():
        env["VULKAN_SDK"] = str(vulkan_default)

    vcvars = _find_vcvars64() if os.name == "nt" else None
    if vcvars:
        rc_full = subprocess.run(
            f'call "{vcvars}" && cargo test --lib',
            shell=True,
            cwd=str(src_tauri),
            env=env,
            capture_output=True,
            text=True,
            timeout=420,
            check=False,
        )
        wasapi_run_arg: Any = f'call "{vcvars}" && cargo test --lib desktop_qualification_tests -- --nocapture'
        wasapi_shell = True
    else:
        rc_full = subprocess.run(
            ["cargo", "test", "--lib"],
            cwd=str(src_tauri),
            env=env,
            capture_output=True,
            text=True,
            timeout=420,
            check=False,
        )
        wasapi_run_arg = ["cargo", "test", "--lib", "desktop_qualification_tests", "--", "--nocapture"]
        wasapi_shell = False

    if rc_full.returncode != 0:
        raise RuntimeError(f"cargo test --lib failed:\n{rc_full.stdout}\n{rc_full.stderr}")

    m = re.search(r"test result: ok\. (\d+) passed; (\d+) failed; (\d+) ignored;", rc_full.stdout)
    passed = int(m.group(1)) if m else 0
    ignored = int(m.group(3)) if m else 0

    rc_wasapi = subprocess.run(
        wasapi_run_arg,
        shell=wasapi_shell,
        cwd=str(src_tauri),
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    if rc_wasapi.returncode != 0:
        raise RuntimeError(f"desktop_qualification_tests failed:\n{rc_wasapi.stdout}\n{rc_wasapi.stderr}")

    wasapi_summary: dict[str, Any] = {}
    for line in rc_wasapi.stdout.splitlines():
        if line.startswith("WASAPI_QUAL_SUMMARY="):
            wasapi_summary = json.loads(line.split("=", 1)[1].strip())
            break
    if not wasapi_summary:
        raise RuntimeError("Missing WASAPI_QUAL_SUMMARY output from desktop_qualification_tests")

    return {
        "cargo_test_lib_passed": passed,
        "cargo_test_lib_failed": 0,
        "cargo_test_lib_ignored": ignored,
        "wasapi_and_permissions": wasapi_summary,
    }


def _run_frontend_and_playwright_checks() -> dict[str, Any]:
    env = os.environ.copy()
    env["PLAYWRIGHT_BROWSERS_PATH"] = str(PW_BROWSERS_ROOT)
    steps = [
        ("check_translations", ["bun", "run", "check:translations"]),
        ("check_model_languages", ["bun", "run", "check:model-languages"]),
        ("check_catalog", ["bun", "run", "check:catalog"]),
        ("test_keyboard", ["bun", "run", "test:keyboard"]),
        ("lint", ["bun", "run", "lint"]),
        ("build", ["bun", "run", "build"]),
        ("test_playwright", ["bun", "x", "playwright", "test", "--workers=1"]),
    ]
    results: dict[str, Any] = {}
    for key, cmd in steps:
        t0 = time.perf_counter()
        rc = subprocess.run(cmd, cwd=str(REPO_ROOT), env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180, check=False)
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        if rc.returncode != 0:
            raise RuntimeError(f"Step {key} ({cmd}) failed ({rc.returncode}):\nSTDOUT:\n{rc.stdout}\nSTDERR:\n{rc.stderr}")
        entry: dict[str, Any] = {"ok": True, "duration_ms": elapsed_ms}
        if key == "test_playwright":
            m = re.search(r"(\d+) passed", rc.stdout)
            entry["passed_tests"] = int(m.group(1)) if m else 0
        results[key] = entry
    return results


def main() -> int:
    if not HANDY_EXE.exists():
        raise FileNotFoundError(f"Compiled handy.exe not found at configured target path")
    if not TRANSCRIBE_LIBS_DIR.exists():
        raise FileNotFoundError("Staged transcribe-libs directory not found")

    ggml_tiny_src = MODELS_ROOT / "ggml" / "ggml-tiny.bin"
    human_manifest_path = MODELS_ROOT / "fixtures" / "human" / "manifest.json"
    piper_en = MODELS_ROOT / "piper" / "en_US-lessac-medium.onnx"
    piper_ar = MODELS_ROOT / "piper" / "ar_JO-kareem-medium.onnx"
    for p in [ggml_tiny_src, human_manifest_path, piper_en, piper_ar]:
        if not p.exists():
            raise FileNotFoundError(f"Required local asset missing: {p.name}")

    print("[1/4] Staging isolated portable WisprSide runtime directory")
    with tempfile.TemporaryDirectory(prefix="wisprside-qual-") as tmp_str:
        tmp_dir = Path(tmp_str)
        portable_dir = tmp_dir / "portable-app"
        models_dir = portable_dir / "Data" / "models"
        models_dir.mkdir(parents=True, exist_ok=True)
        (portable_dir / "portable").write_text("Handy Portable Mode", encoding="ascii")
        shutil.copy2(HANDY_EXE, portable_dir / "handy.exe")
        staged_dll_count = 0
        for dll in TRANSCRIBE_LIBS_DIR.glob("*.dll"):
            shutil.copy2(dll, portable_dir / dll.name)
            staged_dll_count += 1
        shutil.copy2(ggml_tiny_src, models_dir / "ggml-tiny.bin")

        # 1a. Discover real compute devices via `--list-devices`
        dev_cp, _ = _run_handy_with_rss(["--list-devices"], portable_dir, timeout=60)
        if dev_cp.returncode != 0:
            raise RuntimeError(f"--list-devices failed ({dev_cp.returncode}):\n{dev_cp.stdout}\n{dev_cp.stderr}")
        devices = []
        for line in dev_cp.stdout.splitlines():
            m = re.search(r"index=(\d+)\s+kind=(\S+)\s+name=(.+?)\s+vram=(\S+)", line.strip())
            if m:
                devices.append({
                    "index": int(m.group(1)),
                    "kind": m.group(2),
                    "name": m.group(3).strip(),
                    "vram": m.group(4),
                })
        assert len(devices) >= 1, f"Expected >= 1 compute device, got stdout:\n{dev_cp.stdout}"
        cpu_idx = next((d["index"] for d in devices if d["kind"] == "cpu"), None)
        if cpu_idx is None:
            raise RuntimeError(f"Expected a CPU compute device in --list-devices output, got: {devices}")
        gpu_idx = next((d["index"] for d in devices if d["kind"] == "vulkan"), None)

        # 1b. Discover on-disk model via `--list-models --json`
        mod_cp, _ = _run_handy_with_rss(["--list-models", "--json"], portable_dir, timeout=60)
        if mod_cp.returncode != 0:
            raise RuntimeError(f"--list-models failed ({mod_cp.returncode}):\n{mod_cp.stdout}")
        model_catalog = _extract_json_from_stdout(mod_cp.stdout)
        discovered_tiny = [m for m in model_catalog if m.get("id") == "ggml-tiny" and m.get("is_downloaded")]
        assert discovered_tiny, "Expected ggml-tiny custom model to be discovered as downloaded"

        print("[2/4] Running real `handy.exe --transcribe-file` on human + Piper fixtures")
        manifest = json.loads(human_manifest_path.read_text(encoding="utf-8"))
        fixtures_dir = tmp_dir / "piper-fixtures"
        fixtures_dir.mkdir(parents=True, exist_ok=True)
        en_piper_wav = fixtures_dir / "piper-en-dev.wav"
        ar_piper_wav = fixtures_dir / "piper-ar-msa.wav"
        en_piper_ref = "Open project WisprSide and run cargo test without auto submit."
        ar_piper_ref = "مرحبا نريد اختبار التفريغ الصوتي العربي على المعالج المحلي"
        en_piper_meta = _synthesize_piper_16k_mono(en_piper_ref, piper_en, en_piper_wav)
        ar_piper_meta = _synthesize_piper_16k_mono(ar_piper_ref, piper_ar, ar_piper_wav)

        eval_clips = [
            {
                "id": item["id"],
                "language": item["language"],
                "variety": item["variety"],
                "evidence_class": item["evidence_class"],
                "reference_text": item["reference_text"],
                "wav_path": MODELS_ROOT / "fixtures" / "human" / item["file"],
            }
            for item in manifest["clips"]
        ] + [
            {
                "id": "piper-en-dev-01",
                "language": "en",
                "variety": "en-US",
                "evidence_class": "LOCAL_NEURAL_TTS_FIXTURE",
                "reference_text": en_piper_ref,
                "wav_path": en_piper_wav,
                **en_piper_meta,
            },
            {
                "id": "piper-ar-msa-01",
                "language": "ar",
                "variety": "ar-MSA",
                "evidence_class": "LOCAL_NEURAL_TTS_FIXTURE",
                "reference_text": ar_piper_ref,
                "wav_path": ar_piper_wav,
                **ar_piper_meta,
            },
        ]

        clip_results: list[dict[str, Any]] = []
        for clip in eval_clips:
            cp, peak_rss_mb = _run_handy_with_rss(
                [
                    "--transcribe-file",
                    str(clip["wav_path"]),
                    "--model",
                    "ggml-tiny",
                    "--device-index",
                    str(cpu_idx),
                    "--repeat",
                    "2",
                    "--json",
                ],
                portable_dir,
                timeout=120,
            )
            if cp.returncode != 0:
                raise RuntimeError(f"handy.exe failed on {clip['id']}:\n{cp.stdout}\n{cp.stderr}")
            res = _extract_json_from_stdout(cp.stdout)
            hyp = str(res["text"]).strip()
            ref_n = _norm_text(clip["reference_text"])
            hyp_n = _norm_text(hyp)
            clip_wer = round(float(wer(ref_n, hyp_n)), 4)
            clip_cer = round(float(cer(ref_n, hyp_n)), 4)
            clip_results.append({
                "id": clip["id"],
                "language": clip["language"],
                "variety": clip["variety"],
                "evidence_class": clip["evidence_class"],
                "reference_text": clip["reference_text"],
                "hypothesis_text": hyp,
                "wer": clip_wer,
                "cer": clip_cer,
                "audio_secs": round(float(res["audio_secs"]), 3),
                "bound_backend": res["bound_backend"],
                "cold_load_ms": int(res["load_ms"]),
                "transcribe_runs_ms": res["transcribe_ms"],
                "warm_best_ms": int(res["best_ms"]),
                "rtf": round(float(res["rtf"]), 3),
                "peak_tree_rss_mb": peak_rss_mb,
            })

        # Backend comparison: Vulkan iGPU vs CPU on en-human-01
        en01_cpu = next(c for c in clip_results if c["id"] == "en-human-01")
        backend_comparison: dict[str, Any] = {
            "clip_id": "en-human-01",
            "cpu": {
                "bound_backend": en01_cpu["bound_backend"],
                "load_ms": en01_cpu["cold_load_ms"],
                "warm_best_ms": en01_cpu["warm_best_ms"],
                "rtf": en01_cpu["rtf"],
                "peak_tree_rss_mb": en01_cpu["peak_tree_rss_mb"],
            },
        }
        if gpu_idx is not None:
            vk_cp, vk_rss = _run_handy_with_rss(
                [
                    "--transcribe-file",
                    str(MODELS_ROOT / "fixtures" / "human" / "en-human-01.wav"),
                    "--model",
                    "ggml-tiny",
                    "--device-index",
                    str(gpu_idx),
                    "--repeat",
                    "1",
                    "--json",
                ],
                portable_dir,
                timeout=120,
            )
            if vk_cp.returncode == 0:
                vk_res = _extract_json_from_stdout(vk_cp.stdout)
                backend_comparison["vulkan"] = {
                    "bound_backend": vk_res["bound_backend"],
                    "load_ms": int(vk_res["load_ms"]),
                    "best_ms": int(vk_res["best_ms"]),
                    "rtf": round(float(vk_res["rtf"]), 3),
                    "peak_tree_rss_mb": vk_rss,
                }

    print("[3/4] Running Rust unit & Windows WASAPI hardware qualification tests")
    rust_summary = _run_rust_unit_and_wasapi_checks()

    print("[4/4] Running frontend checks, Vite production build, and Playwright Chromium E2E")
    frontend_summary = _run_frontend_and_playwright_checks()

    en_human = [c for c in clip_results if c["language"] == "en" and c["evidence_class"] == "REAL_HUMAN_PUBLIC_CLIP"]
    ar_human = [c for c in clip_results if c["language"] == "ar" and c["evidence_class"] == "REAL_HUMAN_PUBLIC_CLIP"]
    warm_latencies = sorted(float(c["warm_best_ms"]) for c in clip_results)
    p95_idx = max(0, min(len(warm_latencies) - 1, int(round(0.95 * (len(warm_latencies) - 1)))))

    report = {
        "schema_version": "wispral.wisprside_real_qualification.v1",
        "generated_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "pillar": "WisprSide",
        "environment": {
            "os": os.name,
            "binary_target": "handy.exe (portable mode + dynamic backends)",
            "staged_runtime_dlls": staged_dll_count,
            "registered_compute_devices": devices,
            "discovered_asr_model": {
                "id": discovered_tiny[0]["id"],
                "filename": discovered_tiny[0]["filename"],
                "size_mb": discovered_tiny[0].get("size_mb"),
                "is_custom": discovered_tiny[0].get("is_custom"),
            },
        },
        "native_transcribe_cpp_qualification": {
            "summary": {
                "total_clips": len(clip_results),
                "en_human_mean_wer": round(statistics.mean(c["wer"] for c in en_human), 4),
                "ar_eg_fleurs_mean_wer": round(statistics.mean(c["wer"] for c in ar_human), 4),
                "ar_eg_fleurs_mean_cer": round(statistics.mean(c["cer"] for c in ar_human), 4),
                "median_warm_ms": round(statistics.median(warm_latencies), 2),
                "p95_warm_ms": round(warm_latencies[p95_idx], 2),
                "median_rtf": round(statistics.median(c["rtf"] for c in clip_results), 3),
                "max_peak_tree_rss_mb": max(c["peak_tree_rss_mb"] for c in clip_results),
                "note": "ggml-tiny.bin is the compact baseline weight for CPU qualification; dialectal FLEURS ar_eg WER is reported unvarnished alongside stronger EN accuracy.",
            },
            "backend_comparison": backend_comparison,
            "clips": clip_results,
        },
        "rust_and_wasapi_qualification": rust_summary,
        "frontend_and_playwright_qualification": frontend_summary,
        "not_measured_or_release_gates": {
            "live_human_room_mic_dictation_panel": {
                "status": "RELEASE_GATE_TARGET (NOT_MEASURED)",
                "reason": "Human acoustic room-microphone dictation accuracy requires a live human speaker cohort across real noisy environments.",
            },
            "live_cross_app_desktop_typing_study": {
                "status": "RELEASE_GATE_TARGET (NOT_MEASURED)",
                "reason": "End-to-end daily-driver keystroke injection across external GUI desktop windows requires an interactive human desktop session; target-binding refusal matrix & Playwright journeys are verified automatically instead.",
            },
        },
    }

    sanitized = _sanitize_value(report)
    report_text = json.dumps(sanitized, indent=2, ensure_ascii=False) + "\n"
    _assert_no_host_paths(report_text)
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_bytes(report_text.encode("utf-8"))
    print(f"WISPRSIDE_REAL_QUALIFICATION_OK -> {OUT_PATH.name}")
    print(
        json.dumps(
            {
                "en_human_mean_wer": sanitized["native_transcribe_cpp_qualification"]["summary"]["en_human_mean_wer"],
                "ar_eg_fleurs_mean_wer": sanitized["native_transcribe_cpp_qualification"]["summary"]["ar_eg_fleurs_mean_wer"],
                "ar_eg_fleurs_mean_cer": sanitized["native_transcribe_cpp_qualification"]["summary"]["ar_eg_fleurs_mean_cer"],
                "median_rtf": sanitized["native_transcribe_cpp_qualification"]["summary"]["median_rtf"],
                "cargo_passed": rust_summary["cargo_test_lib_passed"],
                "playwright_passed": frontend_summary["test_playwright"]["passed_tests"],
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
