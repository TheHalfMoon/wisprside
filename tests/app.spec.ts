import { test, expect } from "@playwright/test";

function buildTauriMockInitScript(opts?: {
  micAccess?: "allowed" | "denied";
  failWritingMode?: boolean;
}) {
  const micAccess = opts?.micAccess ?? "allowed";
  const failWritingMode = opts?.failWritingMode ?? false;

  return ({
    micAccessArg,
    failWritingModeArg,
  }: {
    micAccessArg: string;
    failWritingModeArg: boolean;
  }) => {
    let activeMode = "dictation";
    let targetLanguage = "en";
    let retentionMode = "bounded7_days";
    let keepAudio = false;
    let selectedMic = "Default";
    let selectedOutput = "Default";
    let appLanguage = "en";
    const snippets: Array<{
      id: string;
      trigger: string;
      expansion: string;
      created_at_ms: number;
    }> = [];
    const asideNotes: Array<{
      id: string;
      text: string;
      app_name: string | null;
      created_at_ms: number;
    }> = [];

    const profiles = [
      {
        category: "terminal",
        tone: "technical_code_aware",
        preserve_code_identifiers: true,
        smart_list_formatting: false,
        allow_auto_submit: false,
        preferred_mode: "dictation",
      },
      {
        category: "ide",
        tone: "technical_code_aware",
        preserve_code_identifiers: true,
        smart_list_formatting: true,
        allow_auto_submit: true,
        preferred_mode: "dictation",
      },
      {
        category: "email",
        tone: "professional",
        preserve_code_identifiers: true,
        smart_list_formatting: true,
        allow_auto_submit: true,
        preferred_mode: "compose",
      },
    ];

    const agents = [
      {
        id: "antigravity",
        display_name: "Antigravity",
        transport: "acp_stdio",
        default_binary: "agy",
        supports_session_resume: true,
        supports_permission_gate: true,
        supports_verified_process_cancel: true,
        qualification_note:
          "ACP JSON-RPC 2.0 stdio + Wispral Connect MCP native integration",
      },
      {
        id: "claude_code",
        display_name: "Claude Code",
        transport: "managed_cli_subprocess",
        default_binary: "claude",
        supports_session_resume: true,
        supports_permission_gate: true,
        supports_verified_process_cancel: true,
        qualification_note:
          "Managed `claude -p --output-format stream-json --` subprocess adapter",
      },
    ];

    const sampleModels = [
      {
        id: "whisper-tiny",
        name: "Whisper Tiny",
        description: "Fast local multilingual GGUF model.",
        filename: "whisper-tiny-Q8_0.gguf",
        url: null,
        size_mb: 75,
        is_downloaded: true,
        is_downloading: false,
        partial_size: 0,
        is_directory: false,
        engine_type: "Whisper",
        accuracy_score: 0.65,
        speed_score: 0.95,
        supports_translation: true,
        is_recommended: true,
        supported_languages: ["en", "ar"],
        supports_language_selection: true,
        supports_streaming: false,
        is_custom: false,
      },
    ];

    const buildSettings = () => ({
      onboarding_completed: true,
      selected_model: "whisper-tiny",
      app_language: appLanguage,
      theme: "system",
      whats_new_last_seen_version: "0.10.0",
      show_whats_new_on_update: false,
      update_checks_enabled: false,
      autostart_enabled: false,
      audio_feedback: true,
      audio_feedback_volume: 0.5,
      sound_theme: "marimba",
      always_on_microphone: false,
      selected_microphone: selectedMic === "Default" ? null : selectedMic,
      selected_output_device:
        selectedOutput === "Default" ? null : selectedOutput,
      selected_language: "auto",
      spoken_languages: ["en", "ar"],
      active_writing_mode: activeMode,
      translation_target_language: targetLanguage,
      shortcut_activation: "push_to_talk",
      hold_threshold_ms: 400,
      paste_method: "ctrl_v",
      clipboard_handling: "dont_modify",
      auto_submit: false,
      debug_mode: false,
      experimental_enabled: false,
      history_limit: 5,
      recording_retention_period: "preserve_limit",
      custom_words: ["WisprSide", "أومالا"],
      bindings: {
        transcribe: {
          id: "transcribe",
          name: "Transcribe",
          description: "Hold or toggle dictation",
          default_binding: "ctrl+space",
          current_binding: "ctrl+space",
        },
        cancel: {
          id: "cancel",
          name: "Cancel",
          description: "Cancel recording",
          default_binding: "escape",
          current_binding: "escape",
        },
      },
    });

    (
      window as unknown as Record<string, unknown>
    ).__TAURI_OS_PLUGIN_INTERNALS__ = {
      arch: "x86_64",
      eol: "\n",
      exe_extension: "exe",
      family: "windows",
      os_type: "windows",
      platform: "windows",
      version: "11",
    };

    (
      window as unknown as Record<string, unknown>
    ).__TAURI_EVENT_PLUGIN_INTERNALS__ = {
      unregisterListener: () => {},
    };

    const recordedCalls: Array<{ cmd: string; args: Record<string, unknown> }> =
      [];
    (window as unknown as Record<string, unknown>).__WISPRSIDE_IPC_CALLS__ =
      recordedCalls;

    (window as unknown as Record<string, unknown>).__TAURI_INTERNALS__ = {
      metadata: {
        currentWindow: { label: "main" },
        currentWebview: { label: "main" },
      },
      transformCallback: () => 1,
      unregisterCallback: () => {},
      invoke: async (cmd: string, args: Record<string, unknown> = {}) => {
        recordedCalls.push({ cmd, args });
        switch (cmd) {
          case "plugin:os|locale":
            return "en-US";
          case "plugin:app|version":
            return "0.10.0";
          case "plugin:autostart|is_enabled":
            return false;
          case "plugin:event|listen":
          case "plugin:event|unlisten":
            return 1;
          case "get_app_settings":
          case "get_default_settings":
            return buildSettings();
          case "change_app_language_setting":
            appLanguage = String(args.language ?? "en");
            return null;
          case "set_selected_microphone":
            selectedMic = String(args.deviceName ?? "default");
            return null;
          case "set_selected_output_device":
            selectedOutput = String(args.deviceName ?? "default");
            return null;
          case "get_available_microphones":
            return [
              { index: "default", name: "Default", is_default: true },
              {
                index: "mic-1",
                name: "Studio USB Microphone",
                is_default: false,
              },
            ];
          case "get_available_output_devices":
            return [
              { index: "default", name: "Default", is_default: true },
              {
                index: "out-1",
                name: "Studio Monitor Headphones",
                is_default: false,
              },
            ];
          case "get_microphone_channels":
            return 1;
          case "check_custom_sounds":
            return { start: false, stop: false };
          case "get_available_models":
            return sampleModels;
          case "get_current_model":
            return "whisper-tiny";
          case "is_language_detector_downloaded":
            return true;
          case "is_update_checks_locked":
            return true;
          case "get_history_entries":
            return { entries: [], has_more: false };
          case "get_app_dir_path":
            return "wisprside-data";
          case "get_log_dir_path":
            return "wisprside-data/logs";
          case "get_retired_models":
          case "get_active_notices":
            return [];
          case "get_windows_microphone_permission_status":
            return {
              supported: true,
              overall_access: micAccessArg,
              device_access: "allowed",
              app_access: micAccessArg,
              desktop_app_access: micAccessArg,
            };
          case "get_secure_input_status":
            return { active: false, process_name: null };
          case "initialize_enigo":
          case "initialize_shortcuts":
          case "show_main_window_command":
            return null;
          case "list_app_profiles_cmd":
            return profiles;
          case "list_agent_capabilities_cmd":
            return agents;
          case "set_active_writing_mode_cmd":
            activeMode = String(args.mode ?? activeMode);
            if (args.targetLanguage) {
              targetLanguage = String(args.targetLanguage);
            }
            return null;
          case "execute_writing_mode_cmd": {
            if (failWritingModeArg) {
              throw new Error("Simulated IPC transport disconnect");
            }
            const req = args.request as Record<string, unknown>;
            const m = String(req.mode);
            const spoken = String(req.spoken_transcript ?? "");
            if (m === "aside") {
              asideNotes.push({
                id: `aside-${asideNotes.length + 1}`,
                text: spoken,
                app_name: "Code.exe",
                created_at_ms: 1700000000000,
              });
              return {
                mode: "aside",
                output_text: spoken,
                bidi_display_text: spoken,
                delivers_to_target: false,
                requires_preview_confirmation: false,
                structured_command: null,
                safety_notes: ["captured_to_aside_scratchpad_only"],
              };
            }
            if (m === "command") {
              return {
                mode: "command",
                output_text: "",
                bidi_display_text: "",
                delivers_to_target: false,
                requires_preview_confirmation: false,
                structured_command: { action: "scratch_last_sentence" },
                safety_notes: ["no_shell_exec"],
              };
            }
            if (m === "translate") {
              return {
                mode: "translate",
                output_text:
                  "Open project WisprSide and run tests (" +
                  String(req.target_language ?? "en") +
                  ")",
                bidi_display_text:
                  "Open project WisprSide and run tests (" +
                  String(req.target_language ?? "en") +
                  ")",
                delivers_to_target: true,
                requires_preview_confirmation: false,
                structured_command: null,
                safety_notes: ["protected_entities_preserved"],
              };
            }
            return {
              mode: m,
              output_text:
                m === "edit" ? String(req.selected_text ?? "") : spoken,
              bidi_display_text:
                m === "edit" ? String(req.selected_text ?? "") : spoken,
              delivers_to_target: true,
              requires_preview_confirmation: m === "edit",
              structured_command: null,
              safety_notes:
                m === "edit"
                  ? [
                      "verified_non_destructive_selection",
                      "verified_entity_and_negation_preservation",
                    ]
                  : [],
            };
          }
          case "prepare_agent_dispatch_cmd": {
            const prompt = String(args.spokenPrompt ?? "");
            const confirmed = Boolean(args.userConfirmedHighRisk);
            const destructive = /delete|--force|احذف/i.test(prompt);
            return {
              target: args.target,
              sanitized_prompt: prompt.replace(
                /ghp_[A-Za-z0-9]+/g,
                "[REDACTED_SECRET]",
              ),
              matched_workspace_files: ["paste_tx"],
              matched_workspace_symbols: ["TargetBinding"],
              inferred_action_class: destructive ? "irreversiblewrite" : "read",
              policy_decision: destructive && !confirmed ? "ASK" : "ALLOW",
              acp_jsonrpc_frame:
                args.target === "antigravity"
                  ? '{"jsonrpc":"2.0","id":"req-wisprside-1","method":"session/prompt"}'
                  : null,
              cli_argv: ["agy", "acp"],
            };
          }
          case "get_memory_bundle_cmd":
            return {
              keep_audio: keepAudio,
              retention_mode: retentionMode,
              snippets,
              aside_notes: asideNotes,
            };
          case "set_memory_privacy_cmd":
            retentionMode = String(args.retentionMode);
            keepAudio =
              retentionMode === "keep_nothing"
                ? false
                : Boolean(args.keepAudio);
            return {
              keep_audio: keepAudio,
              retention_mode: retentionMode,
              snippets,
              aside_notes: retentionMode === "keep_nothing" ? [] : asideNotes,
            };
          case "upsert_memory_snippet_cmd":
            snippets.splice(0, snippets.length, {
              id: "sn-1",
              trigger: String(args.trigger),
              expansion: String(args.expansion),
              created_at_ms: 1700000000000,
            });
            return {
              keep_audio: keepAudio,
              retention_mode: retentionMode,
              snippets,
              aside_notes: asideNotes,
            };
          case "wipe_personal_memory_cmd":
            snippets.length = 0;
            asideNotes.length = 0;
            return {
              keep_audio: keepAudio,
              retention_mode: retentionMode,
              snippets: [],
              aside_notes: [],
            };
          default:
            return null;
        }
      },
    };
  };
}

test.describe("WisprSide App", () => {
  test("dev server responds", async ({ page }) => {
    const response = await page.goto("/");
    expect(response?.status()).toBe(200);
  });

  test("page has html structure", async ({ page }) => {
    await page.goto("/");
    const html = await page.content();
    expect(html).toContain("<html");
    expect(html).toContain("<body");
  });

  test("sidebar views, device switching, Arabic RTL, and zero console/page errors", async ({
    page,
  }) => {
    const consoleErrors: string[] = [];
    const pageErrors: string[] = [];
    page.on("console", (msg) => {
      if (msg.type() === "error") consoleErrors.push(msg.text());
    });
    page.on("pageerror", (err) => {
      pageErrors.push(err.message);
    });

    await page.addInitScript(buildTauriMockInitScript(), {
      micAccessArg: "allowed",
      failWritingModeArg: false,
    });
    await page.goto("/");

    // General view loads with audio device selectors; switch microphone and output device
    await expect(
      page.getByRole("heading", { name: "Microphone" }),
    ).toBeVisible();
    await page
      .getByRole("button", { name: "Default", exact: true })
      .first()
      .click();
    await page.getByRole("button", { name: "Studio USB Microphone" }).click();

    await page
      .getByRole("button", { name: "Default", exact: true })
      .first()
      .click();
    await page
      .getByRole("button", { name: "Studio Monitor Headphones" })
      .click();

    // Traverse every primary sidebar section
    for (const label of [
      "Intelligence",
      "History",
      "Models",
      "Advanced",
      "About",
    ]) {
      await page.getByText(label, { exact: true }).click();
    }

    // About view exposes App Language dropdown; switch to Arabic and verify RTL direction
    await expect(page.getByText("Version")).toBeVisible();
    await page.getByRole("button", { name: /English/ }).click();
    await page.getByRole("button", { name: /العربية/ }).click();
    await expect(page.locator("html")).toHaveAttribute("dir", "rtl");

    const ipcCalls = await page.evaluate(
      () =>
        (
          window as unknown as {
            __WISPRSIDE_IPC_CALLS__: Array<{
              cmd: string;
              args: Record<string, unknown>;
            }>;
          }
        ).__WISPRSIDE_IPC_CALLS__,
    );
    expect(
      ipcCalls.some(
        (c) =>
          c.cmd === "set_selected_microphone" &&
          c.args.deviceName === "Studio USB Microphone",
      ),
    ).toBe(true);
    expect(
      ipcCalls.some(
        (c) =>
          c.cmd === "set_selected_output_device" &&
          c.args.deviceName === "Studio Monitor Headphones",
      ),
    ).toBe(true);
    expect(
      ipcCalls.some(
        (c) =>
          c.cmd === "change_app_language_setting" && c.args.language === "ar",
      ),
    ).toBe(true);
    expect(consoleErrors).toEqual([]);
    expect(pageErrors).toEqual([]);
  });

  test("windows denied microphone permission shows guided permission step", async ({
    page,
  }) => {
    const pageErrors: string[] = [];
    page.on("pageerror", (err) => pageErrors.push(err.message));

    await page.addInitScript(
      buildTauriMockInitScript({ micAccess: "denied" }),
      {
        micAccessArg: "denied",
        failWritingModeArg: false,
      },
    );
    await page.goto("/");

    await expect(
      page.getByText("One permission, then you're set"),
    ).toBeVisible();
    await expect(page.getByText("Microphone", { exact: true })).toBeVisible();
    expect(pageErrors).toEqual([]);
  });

  test("intelligence panel exercises all 6 modes, profiles, agent gating, personal memory, and IPC error resilience", async ({
    page,
  }) => {
    const pageErrors: string[] = [];
    page.on("pageerror", (err) => pageErrors.push(err.message));

    await page.addInitScript(buildTauriMockInitScript(), {
      micAccessArg: "allowed",
      failWritingModeArg: false,
    });

    await page.goto("/");
    await page.getByText("Intelligence", { exact: true }).click();

    const panel = page.getByTestId("wisprside-intelligence-panel");
    await expect(panel).toBeVisible();

    // Terminal blocks auto-submit while IDE allows explicit opt-in
    await expect(page.getByTestId("profile-card-terminal")).toContainText(
      "Auto-submit blocked",
    );
    await expect(page.getByTestId("profile-card-ide")).toContainText(
      "Auto-submit opt-in",
    );

    // Exercise Dictation, Compose, Edit (preview confirmation required), Translate, Command, Aside
    await page.getByTestId("mode-btn-dictation").click();
    await page.getByTestId("run-mode-preview-btn").click();
    await expect(page.getByTestId("mode-preview-output")).toContainText(
      "Delivers to active app",
    );

    await page.getByTestId("mode-btn-compose").click();
    await page.getByTestId("run-mode-preview-btn").click();
    await expect(page.getByTestId("mode-preview-output")).toContainText(
      "Delivers to active app",
    );

    await page.getByTestId("mode-btn-edit").click();
    await page.getByTestId("run-mode-preview-btn").click();
    await expect(page.getByTestId("mode-preview-output")).toContainText(
      "Preview confirmation required",
    );

    await page.getByTestId("mode-btn-translate").click();
    await page.getByTestId("run-mode-preview-btn").click();
    await expect(page.getByTestId("mode-preview-output")).toContainText(
      "WisprSide",
    );

    // Command mode renders structured_command even when bidi_display_text is empty
    await page.getByTestId("mode-btn-command").click();
    await page.getByTestId("run-mode-preview-btn").click();
    await expect(page.getByTestId("mode-structured-command")).toContainText(
      "scratch_last_sentence",
    );

    // Aside mode captures to scratchpad list and never delivers to active target
    await page.getByTestId("mode-btn-aside").click();
    await page.getByTestId("run-mode-preview-btn").click();
    await expect(page.getByTestId("mode-preview-output")).toContainText(
      "Local only",
    );
    await expect(page.getByTestId("memory-aside-list")).toContainText(
      "pull request",
    );

    // Agent capability metadata + ASK -> ALLOW confirmation gate
    await expect(page.getByTestId("agent-capability-meta")).toContainText(
      "acp_stdio",
    );
    await page
      .getByLabel("Spoken agent instruction")
      .fill("delete branch with ghp_secret999");
    await page.getByTestId("inspect-agent-envelope-btn").click();
    await expect(page.getByTestId("agent-envelope-output")).toContainText(
      "ASK",
    );
    await expect(page.getByTestId("agent-envelope-output")).toContainText(
      "[REDACTED_SECRET]",
    );
    await page.getByTestId("agent-confirm-high-risk").check();
    await page.getByTestId("inspect-agent-envelope-btn").click();
    await expect(page.getByTestId("agent-envelope-output")).toContainText(
      "ALLOW",
    );

    // Personal memory: keep_audio defaults to false, retention selector, snippet upsert, and wipe
    await expect(
      page.getByTestId("memory-keep-audio-checkbox"),
    ).not.toBeChecked();
    await page
      .getByTestId("memory-retention-select")
      .selectOption("session_only");
    await expect(page.getByTestId("memory-retention-select")).toHaveValue(
      "session_only",
    );
    await page.getByTestId("snippet-trigger-input").fill("توقيع");
    await page
      .getByTestId("snippet-expansion-input")
      .fill("مع خالص التحية — WisprSide");
    await page.getByTestId("save-snippet-btn").click();
    await expect(page.getByTestId("memory-snippets-list")).toContainText(
      "مع خالص التحية — WisprSide",
    );
    await page.getByTestId("wipe-memory-btn").click();
    await expect(page.getByTestId("memory-snippets-list")).toContainText(
      "No voice snippets saved yet.",
    );

    // Simulated IPC failure surfaces cleanly without unhandled pageerror
    await page.addInitScript(
      buildTauriMockInitScript({ failWritingMode: true }),
      { micAccessArg: "allowed", failWritingModeArg: true },
    );
    await page.reload();
    await page.getByText("Intelligence", { exact: true }).click();
    await page.getByTestId("run-mode-preview-btn").click();
    await expect(
      page.getByText("Simulated IPC transport disconnect"),
    ).toBeVisible();
    expect(pageErrors).toEqual([]);
  });
});
