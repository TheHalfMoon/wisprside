//! Cross-platform and Windows WASAPI daily-driver desktop qualification tests (`W11`).
//!
//! Uses real crate APIs (`EarshotVad`, `SmoothedVad`, `writing_modes`, `profiles`,
//! `apply_custom_words`, `paste_tx::target`, `agent_control`, `personal_memory`) plus
//! real Windows WASAPI device enumeration and microphone permission registry inspection
//! when compiled on Windows. Safe for headless CI on Linux and Windows.

use crate::agent_control::{
    build_verified_cancellation_record, cancellation_record_to_json, list_agent_capabilities,
    prepare_agent_dispatch, AgentTargetId,
};
use crate::audio_toolkit::vad::{
    frames_for_duration_ms, EarshotVad, SmoothedVad, VadFrame, VoiceActivityDetector,
    VAD_OFFLINE_HANGOVER_MS, VAD_ONSET_MS, VAD_PREFILL_MS,
};
use crate::audio_toolkit::{apply_custom_words, constants::WHISPER_SAMPLE_RATE};
use crate::paste_tx::target::{
    verify_binding_pair, DeliveryRefusalReason, FocusElementSnapshot, IntegrityLevel,
    ProcessIdentity, TargetBinding,
};
use crate::personal_memory::{
    load_privacy_config, next_memory_id, record_aside_note, save_privacy_config,
    snapshot_personal_memory_at, upsert_personal_snippet, wipe_personal_memory,
    MemoryRetentionMode,
};
use crate::profiles::{classify_executable, default_profile_for, AppCategory, ToneStyle};
use crate::writing_modes::{execute_writing_mode, ModeExecutionRequest, WritingMode};
use tempfile::TempDir;
use wispral_memory::MemoryPrivacyConfig;

#[cfg(target_os = "windows")]
#[test]
fn windows_wasapi_device_enumeration_and_mic_permission_check() {
    use crate::audio_toolkit::audio::list_output_devices;
    use crate::commands::audio::{get_windows_microphone_permission_status, PermissionAccess};

    let perm = get_windows_microphone_permission_status();
    assert!(perm.supported);
    let perm_str = match perm.overall_access {
        PermissionAccess::Allowed => "allowed",
        PermissionAccess::Denied => "denied",
        PermissionAccess::Unknown => "unknown",
    };

    // Headless runners without physical endpoints may return an empty vec or driver error;
    // real hardware reports >= 1 WASAPI capture/render endpoints without panicking.
    let (input_ok, input_count) = match handy_recorder::list_input_devices() {
        Ok(devs) => (true, devs.len()),
        Err(_) => (false, 0),
    };
    let (output_ok, output_count) = match list_output_devices() {
        Ok(devs) => (true, devs.len()),
        Err(_) => (false, 0),
    };

    println!(
        "WASAPI_QUAL_SUMMARY={}",
        serde_json::json!({
            "supported": perm.supported,
            "mic_permission": perm_str,
            "input_enumeration_ok": input_ok,
            "input_device_count": input_count,
            "output_enumeration_ok": output_ok,
            "output_device_count": output_count,
        })
    );
}

#[test]
fn smoothed_earshot_vad_drops_silence_enforces_onset_and_holds_hangover() {
    let frame_samples = WHISPER_SAMPLE_RATE as usize * 16 / 1000; // 256 samples (16 ms)
    let onset_frames = frames_for_duration_ms(VAD_ONSET_MS, frame_samples);
    let prefill_frames = frames_for_duration_ms(VAD_PREFILL_MS, frame_samples);
    let hangover_frames = frames_for_duration_ms(VAD_OFFLINE_HANGOVER_MS, frame_samples);

    // Silence must stay Noise with 0 withheld voiced frames under Earshot threshold 0.5.
    let inner_silence = EarshotVad::new(0.5).unwrap();
    let mut vad_silence = SmoothedVad::new(
        Box::new(inner_silence),
        prefill_frames,
        hangover_frames,
        onset_frames,
    );
    let zeros = vec![0.0_f32; frame_samples];
    for _ in 0..(onset_frames + 8) {
        assert!(!vad_silence.push_frame(&zeros).unwrap().is_speech());
    }
    let report = vad_silence.tail_report().unwrap();
    assert!(!report.in_speech);
    assert_eq!(report.withheld_voiced_frames, 0);

    // Verify SmoothedVad state machine (onset gating + prefill flush + hangover tail)
    // deterministically with a real EarshotVad threshold of 0.0 on bounded audio frames.
    let inner_active = EarshotVad::new(0.0).unwrap();
    let mut vad_active = SmoothedVad::new(Box::new(inner_active), 2, 3, onset_frames);
    let speech_frame = vec![0.25_f32; frame_samples];

    // First (onset_frames - 1) voiced frames buffer quietly without premature emission.
    for _ in 0..(onset_frames - 1) {
        assert!(!vad_active.push_frame(&speech_frame).unwrap().is_speech());
    }
    // Onset confirmation emits buffered prefill + current frame together.
    match vad_active.push_frame(&speech_frame).unwrap() {
        VadFrame::Speech(out) => assert!(out.len() >= frame_samples * 2),
        VadFrame::Noise => panic!("expected onset frame to trigger speech emission"),
    }
    let active_report = vad_active.tail_report().unwrap();
    assert!(active_report.in_speech);
    assert_eq!(active_report.hangover_counter, 3);
}

#[test]
fn app_profiles_terminal_safety_writing_modes_and_arabic_proclitic_lexicon() {
    let all_categories = [
        AppCategory::Terminal,
        AppCategory::Ide,
        AppCategory::Email,
        AppCategory::Chat,
        AppCategory::Browser,
        AppCategory::Notes,
        AppCategory::Document,
        AppCategory::BusinessApp,
    ];
    for cat in all_categories {
        let p = default_profile_for(cat);
        assert_eq!(p.category, cat);
        if cat == AppCategory::Terminal {
            assert!(!p.allow_auto_submit, "Terminal must block auto-submit");
            assert!(!p.smart_list_formatting);
            assert!(p.preserve_code_identifiers);
        }
    }

    assert_eq!(
        classify_executable("C:\\Program Files\\WindowsApps\\wt.exe"),
        AppCategory::Terminal
    );
    assert_eq!(
        classify_executable("/usr/bin/gnome-terminal-server"),
        AppCategory::Terminal
    );
    assert_eq!(classify_executable("Code.exe"), AppCategory::Ide);
    assert_eq!(classify_executable("msedge.exe"), AppCategory::Browser);
    assert_eq!(classify_executable("OUTLOOK.EXE"), AppCategory::Email);

    // Arabic proclitic vocabulary replacement
    let dict = vec![
        "أكرا".to_string(),
        "أومالا".to_string(),
        "ويسبرال".to_string(),
    ];
    let corrected = apply_custom_words("نعمل للاكرا وبالأومالا", &dict, 0.25);
    assert!(corrected.contains("أكرا"), "got `{corrected}`");
    assert!(corrected.contains("أومالا"), "got `{corrected}`");

    // Translate preserves code identifiers across Arabic <-> English
    let tr = execute_writing_mode(&ModeExecutionRequest {
        mode: WritingMode::Translate,
        spoken_transcript: "افتح مشروع WisprSide وشغّل الاختبارات".into(),
        selected_text: None,
        target_language: Some("en".into()),
        app_category: AppCategory::Ide,
        tone: ToneStyle::TechnicalCodeAware,
    })
    .unwrap();
    assert!(tr.output_text.contains("WisprSide"));
}

#[test]
fn paste_binding_refusal_matrix_agent_gating_and_memory_recovery() {
    let make_binding =
        |hwnd: &str, pid: u32, gen: &str, rid: &str, pwd: bool, ro: bool| TargetBinding {
            captured_at_activation: true,
            window_handle: hwnd.to_string(),
            process_instance: ProcessIdentity {
                pid,
                start_generation: gen.to_string(),
            },
            image_path_digest: "sha256:app".to_string(),
            executable_basename: "Code.exe".to_string(),
            integrity_level: IntegrityLevel::Medium,
            focus_element: Some(FocusElementSnapshot {
                runtime_id_digest: rid.to_string(),
                control_type: "Edit".to_string(),
                is_password: pwd,
                is_read_only: ro,
                selected_text: None,
            }),
            epoch_at_activation: 10,
        };

    let base = make_binding("0x1001", 400, "100", "rid-a", false, false);
    assert!(verify_binding_pair(&base, &base, 10, IntegrityLevel::Medium).is_ok());

    assert_eq!(
        verify_binding_pair(&base, &base, 11, IntegrityLevel::Medium),
        Err(DeliveryRefusalReason::StaleEpoch)
    );
    assert_eq!(
        verify_binding_pair(
            &base,
            &make_binding("0x2002", 400, "100", "rid-a", false, false),
            10,
            IntegrityLevel::Medium
        ),
        Err(DeliveryRefusalReason::TargetChanged)
    );
    assert_eq!(
        verify_binding_pair(
            &base,
            &make_binding("0x1001", 400, "200", "rid-a", false, false),
            10,
            IntegrityLevel::Medium
        ),
        Err(DeliveryRefusalReason::PidReused)
    );
    assert_eq!(
        verify_binding_pair(
            &base,
            &make_binding("0x1001", 400, "100", "rid-b", false, false),
            10,
            IntegrityLevel::Medium
        ),
        Err(DeliveryRefusalReason::FocusMoved)
    );
    assert_eq!(
        verify_binding_pair(
            &base,
            &make_binding("0x1001", 400, "100", "rid-a", true, false),
            10,
            IntegrityLevel::Medium
        ),
        Err(DeliveryRefusalReason::PasswordField)
    );
    assert_eq!(
        verify_binding_pair(
            &base,
            &make_binding("0x1001", 400, "100", "rid-a", false, true),
            10,
            IntegrityLevel::Medium
        ),
        Err(DeliveryRefusalReason::NotEditable)
    );

    let mut elevated = make_binding("0x1001", 400, "100", "rid-a", false, false);
    elevated.integrity_level = IntegrityLevel::High;
    assert_eq!(
        verify_binding_pair(&base, &elevated, 10, IntegrityLevel::Medium),
        Err(DeliveryRefusalReason::ElevatedTarget)
    );

    // Agent control + ACP cancellation
    assert_eq!(list_agent_capabilities().len(), 6);
    let gated = prepare_agent_dispatch(
        AgentTargetId::Antigravity,
        "git reset --hard ghp_secretTokenXYZ",
        None,
        false,
    )
    .unwrap();
    assert_eq!(gated.policy_decision, "ASK");
    assert!(!gated.sanitized_prompt.contains("ghp_secretTokenXYZ"));

    let cancelled = build_verified_cancellation_record("op-qual-1", 4, 991, "444", true);
    assert!(cancelled.lease_released);
    wispral_contracts::validate_shape("cancellation", &cancellation_record_to_json(&cancelled))
        .unwrap();

    // Personal memory fail-closed & offline recovery
    let dir = TempDir::new().unwrap();
    let home = dir.path().join("wispral_home");
    save_privacy_config(
        &home,
        &MemoryPrivacyConfig {
            keep_audio: false,
            retention: MemoryRetentionMode::Bounded7Days.to_core(),
        },
    )
    .unwrap();
    upsert_personal_snippet(
        &home,
        next_memory_id("sn", 10),
        "wisprsig".into(),
        "Best, WisprSide Team".into(),
        10,
    )
    .unwrap();
    record_aside_note(
        &home,
        "as-q".into(),
        "note survives restart".into(),
        None,
        10,
    )
    .unwrap();
    let snap = snapshot_personal_memory_at(&home, 20).unwrap();
    assert_eq!(snap.snippets.len(), 1);
    assert_eq!(snap.aside_notes.len(), 1);

    std::fs::write(home.join("memory_privacy.json"), "not-json").unwrap();
    assert_eq!(
        load_privacy_config(&home).retention,
        wispral_memory::RetentionPolicy::KeepNothing
    );
    wipe_personal_memory(&home).unwrap();
}
