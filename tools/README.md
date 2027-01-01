# Windows verification tools

Run these in a disposable, interactive Windows session. No account, key, model download, live microphone or external desktop data is needed for the draft smoke. The private test fixture never targets the user's current application.

```powershell
cargo build --locked --bins
py -3 tools/rustdive_windows_smoke.py --exe "$PWD/target/debug/deskdive.exe" --scratch "$env:LOCALAPPDATA/Temp" --draft-only --draft-samples 20
```

To try the owner/fallback wiring, omit `--draft-only` and pass `--cua` with an absolute path to a vetted CUA Driver. The script refuses a resident owner through `mcp --standalone` and fails before requesting any desktop action unless the native observer and Windows agree on the target fixture's exact window. If Windows denies foreground, this test is not a pass. The protocol fixture never takes an API key.

Run the explicit-input smoke against the built Windows CLI. It checks the file and pipe paths using real command stderr, the size and UTF-8 boundaries, and zero requests on refused input. Its loopback responder is deterministic, not a model.

```powershell
py -3 tools/rustdive_draft_stdin_smoke.py --exe "$PWD/target/debug/deskdive.exe" --scratch "$env:LOCALAPPDATA/Temp"
```

The narrow driver witness works without foreground ownership. It creates its own Win32 window and requires an independent `WM_COMMAND` for the exact control after the real driver invokes it. The deterministic chooser is not a model-quality test.

```powershell
$env:RUSTDIVE_CUA_DRIVER = 'C:/tools/cua-driver.exe'
$env:RUSTDIVE_SMOKE_PYTHON = 'C:/tools/python.exe'
cargo test --locked --lib rustdive::cua::windows_smoke::cua_owned_win32_button -- --ignored --exact --nocapture
```

To test both fixture controls with an actual local selector instead, start a trusted loopback SystemOne server and use the exact test filter below. The fixture still runs in the background. The adapter's confidence and freshness checks are unchanged; refusal or uncertainty fails the positive test. `receipt_ms` ends at the independent Win32 event read, not the driver acknowledgement.

```powershell
$env:RUSTDIVE_SMOKE_JEV_ENDPOINT = 'http://127.0.0.1:8080'
$env:RUSTDIVE_SMOKE_JEV_MODEL = 'kev-latest'
cargo test --locked --lib rustdive::cua::windows_smoke::cua_owned_win32_button_live_choice -- --ignored --exact --nocapture
```

The draft benchmark uses 12 distinct diagnostics from isolated Python commands. Start a local OpenAI-compatible text model listening on `127.0.0.1` first. It must expose `/v1/chat/completions`; substitute the actual loopback port and model alias. Use an existing absolute scratch directory and a new report path within it:

```powershell
py -3 tools/rustdive_draft_bench.py --exe "$PWD/target/debug/deskdive.exe" --endpoint http://127.0.0.1:8080/v1 --model local-text --scratch C:/scratch --output C:/scratch/draft-results.json --timeout 20
```

Append `--context-source stdin` and use a new report path to exercise the explicit pipe instead of the context file. Both modes supply the same UTF-8 diagnostic bytes without Windows newline translation by the benchmark.

Each draft is asked to preserve a diagnostic and an explicitly requested action verbatim. Accepted cases are re-run once for timing; the report keeps failed cases and raw timings, including the slowest passing rerun. Timing is from immediately before starting the CLI process until it returns; model startup and diagnostic generation are separate. `submitted: false` is CLI evidence, not an independent observation of a terminal. This benchmark does not read the live terminal or type into it.

The local Parakeet fixture accepts a real 16 kHz mono PCM16 WAV. Specify its expected transcript to require validation of both the final and a two-word interim. Model loading and decoding are measured separately.

```powershell
$env:RUSTDIVE_PARAKEET_MODEL = 'C:/models/parakeet-unified-en-0.6b-Q8_0.gguf'
$env:RUSTDIVE_PARAKEET_WAV = 'C:/tests/fixed-phrase.wav'
$env:RUSTDIVE_PARAKEET_EXPECTED = 'Please highlight the Zoom button'
cargo test --locked --features parakeet --lib parakeet_wav_stream -- --ignored --nocapture
```

On an interactive Windows x64 desktop with DWM and hardware Windows Graphics Capture, run the exact-window witness alone. It checks two independently painted colours in one in-memory session, without taking focus, sending input or falling back to monitor capture. No frames are saved, and this test does not enable the feature for product callers.

```powershell
cargo test --locked --features parakeet --lib desktop::win32::wgc::owned_window_capture_test::owned_window_wgc_captures_two_painted_pulses_in_one_session -- --exact --ignored --test-threads=1 --nocapture
```

See [release acceptance](../docs/rustdive-acceptance.md). None of these diagnostics counts toward the 100 distinct real application tasks. The inherited read-only capture benchmark is separate, as are Rust unit and protocol tests.

## Owned-window focus proof

On a disposable, unlocked, interactive Windows desktop, the harness opens two owned Win32 windows. The foreground source grants the exact RustDive test child permission to request foreground through Windows' supported cooperative mechanism. The harness calls RustDive's real native MCP `focus_window` for the other owned window, checks the exact Windows foreground handle, and independently checks that the target receives a harmless test key. An MCP acknowledgement alone is not evidence of focus. The harness needs no browser, driver, account, credentials or network.

The inert F6 marker need not change the target's appearance. The v2 report requires both an independent window receipt (one F6 keydown on the target and none on the source) and a non-error MCP dispatch receipt. It accepts `applied_unverified` only for the Owner's exact `No confirmed target change` result with `retryable: false` and an execution timing. Refused, missing, uncertain and retryable receipts do not pass, and the harness never sends another key to resolve an ambiguous reply.

Run from the repository root in PowerShell with a built `deskdive.exe`. Use an existing absolute scratch directory and a report path that does not exist yet:

```powershell
$exe = (Resolve-Path -LiteralPath './target/debug/deskdive.exe').Path
$scratch = (Resolve-Path -LiteralPath ([IO.Path]::GetTempPath())).Path
$report = Join-Path $scratch "rustdive-window-focus-proof-$([guid]::NewGuid()).json"
python -I -B tools/rustdive_window_focus_proof.py --exe $exe --scratch $scratch --report $report
$proofExit = $LASTEXITCODE
if (Test-Path -LiteralPath $report -PathType Leaf) { Get-Content -LiteralPath $report -Raw }
"Proof exit code: $proofExit"
```

Try without manual interaction first. Only if automation cannot acquire the source foreground, repeat with a new report path and add `--wait-for-source 20`; while it waits, activate only the disposable source window once, never the target. If the source is still unavailable, treat the proof as blocked, not passed.

For the exact Windows 11 package check, run locally on Windows 11 with `$exe` set to the packaged `RustDive.exe`'s absolute path, not the checkout build. Append `--expected-sha256 $expectedSha256` with the trusted digest for that executable.

To dispatch the hosted proof, set `$ref` to a published branch containing the workflow and harness. `browser` is ignored for `focus-owner`. Use a fresh dispatch for each receipt:

```powershell
$ref = 'branch-containing-the-focus-proof'
gh workflow run rustdive-desktop-preflight.yml --repo DrGekoz/RustDive --ref $ref -f scenario=focus-owner
gh run list --repo DrGekoz/RustDive --workflow rustdive-desktop-preflight.yml --branch $ref --event workflow_dispatch
```

Set `$runId` to the ID of that specific dispatch (from its URL or the list), then watch it and download the redacted JSON if produced, even on a failed run:

```powershell
gh run watch $runId --repo DrGekoz/RustDive --exit-status
gh run download $runId --repo DrGekoz/RustDive --name focus-owner-proof --dir "./focus-owner-$runId"
Get-Content -LiteralPath "./focus-owner-$runId/rustdive-window-focus-proof.json" -Raw
```

The hosted scenario builds a locked checkout binary on GitHub's disposable `windows-2022` runner (Windows Server 2022), with no browser setup or manual activation. It retains only the redacted focus JSON for 14 days. That report is separate from exact Windows 11 package evidence, TypeSafe live-model results, and the 100-task release corpus; it does not substitute for any of them.

## Numbered agent panes

`rustdive_agent_panes.py` is a read-only probe for the installed Windows Lemonade 2.8.x and trusted CUA Driver 0.84.0. Run `python -I -B tools/rustdive_agent_panes.py "agent 3" --grid 2x2 --driver <absolute-driver-exe>` from the checkout with Lemonade visible. Numbering counts all slots, including non-terminal cells; the probe refuses missing or ambiguous grids. A resolved terminal input proxy is not the actual agent composer. The probe sends neither mouse input nor text, and there is no Lemonade staging or submission route.

Run `python -I -B -m unittest discover -s tools -p test_rustdive_agent_panes.py` for the offline gates. For the separate native input proof, dispatch `rustdive-desktop-preflight.yml` with `scenario=pane-owner` on a branch containing this tool. It builds the checkout and uses only a disposable Windows Server 2022 desktop, four inert Win32 editors in one owned window, and a synthetic loopback draft. The report requires the exact draft only in the intended editor for each slot, zero Enter events, and refusal when another editor acquires focus in the same window. Download `pane-owner-proof` even on failure. This fixture is not a Lemonade acceptance test or a release gate.

To reproduce with the exact packaged executable on a disposable interactive Windows desktop, use `rustdive_agent_panes_smoke.py --exe <absolute-exe> --expected-sha256 <trusted-sha256> --scratch <existing-absolute-dir> --report <new-absolute-json>` with Python and pywin32. Exit 2 means setup was blocked, not that a pane was clicked. If source foreground is blocked, use the preceding source-only procedure; never activate the target yourself to make the test pass.

## Real desktop acceptance

Use an isolated interactive Windows desktop with the actual apps, disposable documents and a private clipboard. The read-only host check tests the process's input desktop; the optional owned-foreground check opens and closes one fixture, but never captures or sends input. A refusal means do not run foreground-bound cases there.

```powershell
py -3 -I -B tools/rustdive_desktop_preflight.py --probe-owned-foreground
py -3 -I -B -m unittest discover -s tools -p test_rustdive_desktop_gate.py
py -3 -I -B tools/rustdive_desktop_gate.py
```

The [versioned corpus](rustdive_desktop_cases.json) defines the route, starting state, independent check and cleanup for each task. Run the real tasks first and retain separate RustDive execution and application-side evidence. Do not substitute a fixture, another app or another route for a blocked case. The gate reads existing records; it does not automate apps or make evidence on its own. Hashes bind records, but do not prove the contents of a screenshot or assertion.

```powershell
py -3 -I -B tools/rustdive_desktop_gate.py --results acceptance.json --evidence-root C:/scratch/evidence
py -3 -I -B tools/rustdive_desktop_gate.py --results acceptance.json --timings timed-rerun.json --evidence-root C:/scratch/evidence
```

The first command can report `acceptance_complete: true`, which permits beginning the timed reruns. The second requires exactly the accepted IDs with separate, later evidence and timings; exit 0 requires `timings_verified: true`. With no records the gate reports all 100 cases as unrun and exits 1. Invalid records exit 2. The manual GitHub Actions desktop-host preflight is an environment diagnostic only; a standard Windows Server runner is not Windows 11 acceptance evidence.

## Opera GX browser parity

Use a disposable Windows desktop, Opera GX installed from the vendor, a fresh browser profile, and offline documents or a loopback test site. Clipboard cases need an isolated clipboard; never run them in a normal user session. Verify foreground ownership before native input. An unowned or ambiguous foreground window blocks the test.

```powershell
py -3 -I -B tools/rustdive_opera_gx_parity.py --plan
py -3 -I -B tools/rustdive_opera_gx_parity.py --results gx-results.json --evidence-root C:/scratch/gx-evidence
```

The plan derives each starting state, action and independent witness from the canonical Edge cases. Record `GX-081` through `GX-090` separately: find, zoom, back, save local HTML, print to local PDF, second tab, copy link, view source, reset a form, select and copy text. Use the native route and save independent application evidence, not just a successful action reply.

Results have `schema: rustdive-opera-gx-results-v1`, `parity_sha256` from the gate's report, a nonempty `environment`, and an `acceptance` array. Each accepted row uses `app: Opera GX Internet Browser`, its four-part executable version, `real_desktop: true`, the normal route/outcome/independent check/time fields, and two or more separate hashed evidence files. Refusal rows keep their reason. A plain run reports all missing cases as unrun and exits 1. This checklist never changes the release denominator, grants input, or turns hosted Edge receipts into GX evidence.

The manual `rustdive-desktop-preflight.yml` workflow accepts `browser=opera-gx` and `scenario=back`, `tabs`, `form`, or `zoom` (one run per scenario). It checks owned foreground and a fresh profile before any input, and uploads separate redacted execution and witness records. The zoom pilot checks measured page scale and viewport width before and after the native shortcut, then proves restoration. It reports a browser zoom indicator only if the owned accessibility tree exposes one; a scale receipt alone does not satisfy both parts of the corpus check. The pilot IDs are diagnostic receipts, not acceptance rows. Select `browser=edge` for the corresponding Edge run.

The separate `draft` scenario needs a checkout containing the literal draft staging CLI (`draft --for-staging --json`, pull request #4). It runs the CLI against a deterministic loopback peer, then stages exactly the approved test line in a disposable browser field through native MCP. The page checks that no Enter, submit, or reset occurred. On a build without the staging CLI, the action phase refuses before launching the browser. This is a browser-field check, not a terminal integration or release-corpus row. Find does not have a runnable acceptance harness yet; entering a word without an independent match and highlight receipt would not pass.
