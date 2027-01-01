# RustDive drafts in Hermes Ink

The Python plugin prepares text only. It receives the most recent completed visible assistant reply projected by the local Hermes TUI and the instruction the operator supplies. It does not read private reasoning, tools, files, shell output, other sessions or entire transcripts. The gateway binds the RPC to the authorized conversation in the serving Hermes profile. There is no tool, hook, scheduled job, clipboard, OS-level input or send RPC.

## Configure an isolated Hermes profile first

1. Use Hermes Agent source at `9d3cb1c5457a64e1937f6db1ff4f3cdf6dd0c092` for the optional Ink adapter. Do not patch a running installation. See the pinned adapter instructions below.
2. Copy the `rustdive-draft` directory into that Hermes profile's `plugins` directory. The plugin is opt-in. Enable `rustdive-draft` for that profile and add its settings to the existing profile config (merge, do not replace other plugin entries).
3. Point `binary` to a trusted RustDive build that supports `draft --context-stdin --for-staging --json`. Choose an OpenAI-compatible **local** text model. Use an explicit port and the literal `127.0.0.1` or `[::1]` address; hostnames, non-loopback addresses, query strings and remote fallbacks are refused.

```yaml
plugins:
  enabled:
    - rustdive-draft
  entries:
    rustdive-draft:
      settings:
        enabled: true
        binary: 'C:/tools/RustDive.exe'
        endpoint: 'http://127.0.0.1:8081/v1'
        draft_model: 'your-local-model-id'
```

Do not put secrets in a drafting instruction. The selected reply and instruction go to your configured loopback process; RustDive gives that process no tools, cookies, provider credentials or remote consent. Review any draft before sending it as a normal message to the model your Hermes session already uses. A confirmed normal send uses that session's existing routing and permissions, which are independent of the loopback composer.

## Build the pinned Ink adapter

Use a separate checkout of [Hermes Agent](https://github.com/NousResearch/hermes-agent) and its official setup for Python and Node. The Windows test used Node 26.15.1 and pnpm 12.15.0. The [compatibility patch](hermes-ink-9d3cb1c.patch) is narrow and opt-in; see [upstream attribution](NOTICE.md). In a clean, detached Hermes checkout:

```powershell
git switch --detach 9d3cb1c5457a64e1937f6db1ff4f3cdf6dd0c092
git apply --check C:/src/RustDive/integrations/hermes/hermes-ink-9d3cb1c.patch
git apply C:/src/RustDive/integrations/hermes/hermes-ink-9d3cb1c.patch
pnpm install --frozen-lockfile --ignore-scripts
node scripts/build/tui.mjs --source . --out C:/private-scratch/hermes-ink
```

Launch the build in a real local terminal. For example, in a **new** PowerShell pane for the isolated profile (replace the example paths with your own):

```powershell
$env:HERMES_HOME = 'C:/private-scratch/hermes-test-home'
$env:HERMES_RUNTIME_DIR = 'C:/private-scratch/hermes-test-runtime'
$env:HERMES_PYTHON = 'C:/src/hermes-agent/.venv/Scripts/python.exe'
$env:HERMES_PYTHON_SRC_ROOT = 'C:/src/hermes-agent'
$env:HERMES_TUI_MOUSE_TRACKING = '1'
$env:HERMES_TUI_RUSTDIVE_DRAFT = '1'
& 'C:/tools/node.exe' 'C:/private-scratch/hermes-ink/dist/entry.js'
```

Use the checkout's normal local gateway bootstrap. Do not point this pane at a custom gateway or sidecar URL. Keep `display.mouse_tracking` at `buttons` or `all` in the isolated profile. The stock Ink build and the plugin by itself do not add input handling.

1. In the focused Ink pane, finish a normal local turn with a visible, completed text reply. Partial, tool-mixed, ambiguous and pre-existing transcript rows do not qualify.
2. With an empty composer, type `/rustdive-draft <instruction>`. This arms the UI locally without sending a prompt or reading the reply.
3. Click **Draft in this pane**. Only then does the selected reply reach the local plugin. The result is staged as one protected, read-only literal in that pane's composer.
4. Read it, then click **Send this draft** separately. Enter, paste, a bare mouse release, blur, Cancel, resize, a session change or a changed composer cannot submit the draft. The adapter attempts one native prompt submission after confirmation and never retries it.

A terminal must forward real focus-in/out and mouse events to full-screen Ink. This preview does not attach to arbitrary window titles or send OS keyboard/mouse input. Terminal reports are not proof of hardware origin. Physical Windows input and Lemonade compatibility need their own witness; do not enable the adapter in a terminal that cannot report these events.

## Prepare and verify locally

The gateway seam is `plugin.rustdive-draft.prepare`. It returns one validated unsent line. Generic terminals, Classic Hermes CLI, hosted web and remote UI are not input targets for this integration. A Lemonade pane is only eligible if it really runs the supported Hermes Ink and forwards the terminal's focus and mouse events; process name or title alone proves nothing. See the repository's test evidence before assuming a particular terminal host is supported.

```powershell
hermes plugins validate .\integrations\hermes\rustdive-draft
py -3 -I -B tools/test_rustdive_hermes_plugin.py --exe C:/tools/RustDive.exe
py -3 -I -B tools/rustdive_hermes_gateway_smoke.py --hermes-repo C:/src/hermes-agent --exe C:/tools/RustDive.exe --scratch C:/private-scratch
```

The standalone test witnesses the real RustDive executable at a deterministic loopback peer. The gateway smoke uses a separate throwaway Hermes home and explicitly starts its own loopback gateway, not the user's running instance. It verifies one draft request and an unavailable send RPC. Pass `--isolation both --draft-samples 20` to time verified repeats after the untimed check. On Windows 11 build 22621, both modes passed all 20 timed requests: in-process 48.48 ms p50 / 71.68 ms p95 / 90.09 ms max; plugin host 65.05 ms p50 / 114.20 ms p95 / 160.94 ms max. Times measure RPC request to validated reply with a deterministic loopback peer, not model inference or editor latency.

The pinned TypeScript build and three focused Vitest files passed 45 tests, including exact preview text, separate Ink mouse press/release gestures, armed state cancellation, and gateway routing/queue regressions. On Windows 11, the real gateway + Ink ConPTY witness staged the exact line, sent nothing on Enter, focus loss, or Cancel, and delivered the draft exactly once after the separate Send click. The earlier run stopped at the gateway because `attachments: []` was not accepted; the text-only confirmed submission now explicitly uses `attachments: null` so it cannot reuse staged media. Reproduce with Windows ConPTY and Python with `pywinpty` and `websockets` in an isolated environment:

```powershell
py -3 -I -B tools/rustdive_hermes_tui_smoke.py --hermes-repo C:/src/hermes-agent --node C:/tools/node.exe --entry C:/private-scratch/hermes-ink/dist/entry.js --exe C:/tools/RustDive.exe --scratch C:/private-scratch
```

The ConPTY witness sends protocol events only into its own spawned test terminal, not to desktop windows. These checks are not physical mouse, Lemonade, model-quality, or 100-case real-desktop acceptance evidence.
