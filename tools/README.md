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

The explicit-input smoke uses a deterministic loopback responder, not a model. Append `--staging` to check `draft --for-staging --json`: only nonempty, printable ASCII on one line (up to 4096 bytes) is eligible. The JSON `draft` string is returned intact with `staging_eligible: true` and `submitted: false`; the flag never types or confirms anything. A multiline draft is rejected in staging mode, while the ordinary preview preserves it. Never pipe the JSON envelope or its output newline as an input action.

On the disposable Windows Server 2022 runner, `edge_draft=true` runs a separate untimed pilot with a fresh Edge profile. The CLI receives only stderr from an owned CPython command. The harness checks the exact known draft before sending two native actions (select field text, type literal), then verifies the result and zero Enter/submit events through the page's independent receipt. This is not real-time terminal extraction, a live composer run, or a 100-task corpus case.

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

### Actual Pi CLI output to RustDive draft

Use Python 3.11+ with `psutil`, an existing Pi CLI and Node runtime, a trusted Windows llama.cpp server and local GGUF, and a RustDive executable with `draft --for-staging`. The Windows runner creates a temporary Pi profile, launches its own offline loopback model server, and stops only the process it started. It does not use the default Pi profile, an existing model port or desktop input. Paths below are examples; set them to the exact executables and weights you intend to test.

```powershell
py -3.11 -I -B tools/rustdive_pi_draft_bench.py --exe C:/rustdive/RustDive.exe --node C:/node/node.exe --pi-cli C:/pi/dist/cli.js --llama-server C:/llama/llama-server.exe --gguf C:/models/gemma-4-E4B-it-Q4_K_M.gguf --scratch C:/scratch --report C:/scratch/pi-draft-results.json --device CUDA0 --instruction-style copy-slots
```

The same 12 synthetic Python diagnostics drive real Pi CLI subprocesses. The witness checks that Pi actually requested model inference and that the exact stdout bytes (as UTF-8 text) and instruction reached RustDive's composer. No reference identifier is inserted into the drafting instruction, and no model output is rewritten. The report retains each refusal and diagnostic/action check; a matched set of timed reruns begins only after all 12 pass acceptance. The `baseline`, `copy-slots`, and `literal-diagnostic` styles use the same grader. Leave `--device` unset for CPU. Pi and the owned server use an 8,192-token context; a verified cap avoids isolated Pi 1.11.0's 4,096-token reservation collapsing the output to one token.

The agent time includes starting Pi and the witnessed completion, which buffers the SSE response locally. The draft time includes starting RustDive and waiting for the witnessed model response. The chain interval covers both subprocesses and the handoff. None includes starting the model server, harvesting live terminal text, writing into a terminal or sending Enter. Reports contain public fixture identifiers, timing, and hashes but no raw model, terminal or request text. The witness regression tests are separate:

```powershell
py -3.11 -I -B -m unittest discover -s tools -p test_rustdive_pi_draft_bench.py
```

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

## Real desktop acceptance

Use an isolated interactive Windows desktop with the actual apps, disposable documents and a private clipboard. The read-only host check tests the process's input desktop; the optional owned-foreground check opens and closes one fixture, but never captures or sends input. A refusal means do not run foreground-bound cases there.

The hosted Terminal preflight compares the owned child's console buffer, the exact Terminal window's client paint and the pane's UI Automation ranges. The renderer diagnostics use `PrintWindow` and one Windows Graphics Capture frame from the owned foreground HWND on a disposable runner. They report a test color and a control color without retaining pixels. A color hit cannot pass the text or focus gate; a color miss alone cannot prove the Terminal pane was blank. No input is sent.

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

The same workflow accepts `owner_smoke=true` to build the exact checkout and run the one owned-window routing check with SHA-256-pinned CUA Driver 0.84.0. The chooser is the deterministic loopback peer, not Kev. The expected effect is exactly one independently witnessed `WM_COMMAND` after a native target miss. It never targets a live user desktop and does not contribute to the real-app count.

With `owner_bench=true`, both owned fixture buttons must pass an untimed acceptance first. The workflow then starts fresh RustDive and CUA processes for each of 20 timed fixture trials (10 per button, with the pair order alternated). `independent_effect_ms` measures from the native owner's action request to the fixture's `WM_COMMAND` timestamp; `ms` ends at the MCP reply. Neither includes initial observation, fixture launch, or the 350 ms duplicate-watch interval. The artifact preserves each sample and stops on the first failed trial without retrying input. This measures the owner route with a protocol fixture, not live Kev or real-app task latency.

The optional `edge_pilot=true` path first verifies that the isolated browser can report the initial local page without input. For RD-083 it then requires two RustDive native actions in the exact owned Edge window and an independent fresh browser receipt for the displayed heading and top-level URL at each stage. The local pages and receipts use only loopback; there is no WebDriver input. This pilot is untimed and is not the full release benchmark.
