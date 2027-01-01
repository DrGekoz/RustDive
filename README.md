<div align="center">
<img src="assets/rustdive-icon.png" width="104" alt="RustDive blood-drop keycap">
<h1>RustDive</h1>
<p>Windows-first, local-by-default desktop assistance built on DeskDive's native Rust stack.</p>
<p>
<a href="https://github.com/DrGekoz/RustDive"><img alt="Source preview" src="https://img.shields.io/badge/status-source%20preview-B92341?style=flat-square"></a>
<a href="docs/windows.md"><img alt="Windows first" src="https://img.shields.io/badge/platform-Windows%20first-262128?style=flat-square"></a>
<a href="LICENSE-MIT"><img alt="MIT or Apache-2.0" src="https://img.shields.io/badge/license-MIT%20or%20Apache--2.0-262128?style=flat-square"></a>
</p>
<p><a href="#build">Build</a> · <a href="#control-path">Control path</a> · <a href="#text-only-drafting">Drafting</a> · <a href="#windows-verification">Verification</a></p>
</div>

RustDive is a direct fork of [DeskDive](https://github.com/lymvista/DeskDive) at `68349a83f7df0d822dd96dd9ac20d9a7d2ed553c`. It keeps DeskDive's native owner, desktop backends, CLI, MCP, overlays, policy checks, and stop controls. RustDive adds a blood-drop orb, a guarded CUA jev-use fallback, a selectable local Parakeet route, and a separate text-only draft preview. This branch is a source preview, not a signed desktop release.

## Build

[Download the verified unsigned Windows x64 preview](docs/rustdive-desktop-results.md#windows-package-preview) or build from source. This is an Actions artifact, not a signed installer or a desktop release.

On Windows x64, use stable Rust with the MSVC C++ and Windows SDK toolchain. Source builds keep `deskdive.exe` for upstream MCP compatibility; the Windows ZIP contains `RustDive.exe`. Both report `rustdive` in `--version`, and this source branch shows the invoked executable in `--help` examples. From a PowerShell working directory, use `./RustDive.exe` for the extracted ZIP.

```powershell
cargo build --locked --bins
.\target\debug\deskdive.exe --version
.\target\debug\deskdive.exe self-check
.\target\debug\deskdive.exe run --text-only
```

For local microphone transcription, build with CMake available and supply the [Parakeet Unified English 0.6B](https://github.com/handy-computer/transcribe.cpp/blob/main/docs/models/parakeet-unified-en-0.6b.md) GGUF yourself. Models, CUA Driver, and credentials are not bundled.

```powershell
cargo build --locked --features parakeet --bins
.\target\debug\deskdive.exe run --parakeet-model C:/models/parakeet-unified-en-0.6b-Q8_0.gguf
```

The Parakeet route uses local CPU inference. On Windows, two recognized words can start one read-only preview capture while listening. Cancellation follows that request into the Win32 capture worker; it skips queued work, discards cancelled frames, and leaves other captures alone. The partial transcript cannot authorize input. A complete utterance still goes through DeskDive's normal owner and policy. See [Windows setup](docs/windows.md) for inherited OS requirements.

## Control path

```text
DeskDive owner → native target and motor → dispatch → independent verification
                       │
                       └─ current target miss, no input yet
                          → CUA Driver scoped UIA snapshot
                          → selected System One provider scores a bounded choice
                          → fresh CUA and native identity/policy checks
                          → one background invoke, then independent verification
```

The optional Windows fallback requires an absolute path to a vetted `RUSTDIVE_CUA_DRIVER`. With `RUSTDIVE_JEV_PROVIDER` unset or set to `loopback`, it uses `RUSTDIVE_JEV_ENDPOINT` (a loopback peer serving `/v1/systemone`) and `RUSTDIVE_JEV_MODEL` (default `kev`), without authentication. Without a configured local endpoint or driver, normal DeskDive routing remains in place.

To opt in to hosted TypeSafe Jev on Windows, launch RustDive from a PowerShell session that already has `TYPESAFE_API_KEY` in its process environment:

```powershell
$env:RUSTDIVE_CUA_DRIVER = 'C:/tools/cua-driver.exe'
$env:RUSTDIVE_JEV_PROVIDER = 'typesafe'
.\target\debug\deskdive.exe run --text-only
```

Hosted mode uses the same TypeSafe System One API as JevDive: `https://api.typesafe.ai/v1/systemone`, model `jev-latest`, and the process key for authentication. Set the variables before starting the RustDive owner; a running owner does not pick up a new shell's environment. Hosted mode ignores the loopback endpoint and model settings. On a qualifying native target miss with exactly one eligible match, the Choice sends only the fixed allowlisted requested label, the matched native control role, and constant question criteria. Screenshots, audio, raw user input, editable values, other control labels, window titles and identifiers, and terminal data are not sent. Hosted charges may apply. A refusal or provider error does not switch providers or dispatch input.

The [CUA jev-use contract](https://github.com/trycua/cua/blob/cua-driver-rs-v0.90.0/skills/jev-use/SKILL.md) separates choose, act, and verify. Native routing stays first. The fallback is limited to a single left click on an allowlisted native control. A denied, stale, ambiguous, or already dispatched action cannot switch executors. The adapter uses current UIA snapshots, not a continuous CUA video feed.

The Windows orb keeps the editor and Stop within reach. Ordinary speech and reply previews use the click-through annotation canvas; editor, policy and confirmation surfaces remain inherited controls. Windows hardware takeover, double-Escape and sensitive-boundary behavior come from DeskDive; see [upstream architecture](docs/architecture.md).

On this source branch, the optional [foreground-window Frame Tap](docs/configuration.md#privacy-boundaries-surface-frame-tap-events-companion-and-voice-output) streams fresh Windows Graphics Capture frames from one allowlisted foreground app to an authenticated local subscriber. It is off by default and never substitutes monitor pixels or follows another app after losing the window pin. It does not feed pixels to the Jev selector. The earlier downloadable preview does not include this change.

## Opera GX alongside Edge

On Windows, use `Opera GX` when naming the browser to RustDive. The native launcher and focus route distinguish GX from ordinary Opera even though both use `opera.exe`. The same instant commands as Edge are available: next/previous tab, select all, reload, back, forward, and find. On a verified foreground GX window, next and previous use its direct adjacent-tab shortcuts; explicitly requested key chords and other browsers are unchanged. This does not make GX the default browser or change the native-first/CUA fallback rules.

The [Opera GX parity checklist](tools/README.md#opera-gx-browser-parity) mirrors the Edge scenarios without counting them toward the 100-task release gate. The independent hosted Edge results do not certify Opera GX.

## Text-only drafting

```powershell
.\target\debug\deskdive.exe draft --provider ollama --model your-local-model --context-file terminal-output.txt --instruction "Ask for a focused regression test" --json
```

Provide exactly one source: `--context-file <FILE>` or an explicit pipe/redirect with `--context-stdin`. The context must be UTF-8, at most 48 KiB. The command sends only the supplied text and instruction to the selected provider and prints a reviewable draft. It never types, presses Enter, or submits. It does not read arbitrary terminal windows or insert anything into them.

With the [optional Pi extension](integrations/pi/README.md), `/rustdive-draft <instruction>` reads the latest completed reply from that Pi session and shows a local draft. Choosing **Stage in Pi editor** places the literal line in the same editor; it does not submit. The Windows 11 ConPTY test verified cancellation while typing, multiline refusal and exact editor staging with no second Pi model request. It did not test external Windows Terminal pane discovery.

For an [opt-in Hermes Ink preview](integrations/hermes/README.md), the plugin prepares a draft from the focused session's latest verified reply. Only the patched local Ink composer can stage it, and a separate mouse confirmation is required to send. The plugin has no send interface. Physical Windows input and Lemonade are not release-verified.

The [experimental Lemonade pane probe](tools/README.md#numbered-agent-panes) resolves numbered slots left to right, top to bottom. In a 2×2 grid `agent 3` is bottom-left, even if another slot is not a terminal. The probe is read-only: a terminal input proxy does not verify the downstream agent editor, so it cannot authorize staging or Send.

For a source build at this revision, append `--for-staging` to the JSON example to require one nonempty printable ASCII line (up to 4,096 bytes). On success the exact string is in `draft`, with `staging_eligible: true` and `submitted: false`. Newlines, terminal control characters, and oversized results are rejected, not rewritten. Use only the parsed `draft` string, not the enclosing JSON or its output newline; this flag does not authorize input or bind an editor.

The [staging tests](docs/rustdive-desktop-results.md#literal-draft-staging-preview) used a deterministic responder for a separate offline Edge insertion pilot and [real Pi CLI output](docs/rustdive-desktop-results.md#actual-pi-cli-output-to-draft) for a separate preview benchmark. Neither exercised terminal typing. The previously packaged Windows preview does not have `--for-staging`.

To use a registered HTTPS provider, explicitly pass `--allow-remote` for that invocation. Remote drafting receives the supplied context and instruction; inspect both first. Arbitrary custom endpoints are loopback-only. The inherited DeskDive advanced routes remain configurable and may send media when explicitly configured; that is separate from RustDive's bounded fallback and draft command.

The draft catalog includes OpenAI, Anthropic, Gemini, xAI, Groq, Mistral, Together, OpenRouter, Magnitude, Ollama, LM Studio, Fireworks, DeepInfra, GitHub Models, NVIDIA, and custom loopback. Subscription/CLI bridges are not verified. Credentials are not copied into the repo.

## Windows verification

The diagnostic capture benchmark uses a local config with no model, no input, and no `--gui`. These are capture samples, **not 100 desktop tasks** or end-to-end action timings.

| Build | Successful captures | p50 | p95 |
| --- | ---: | ---: | ---: |
| Unmodified DeskDive baseline | 20/20 | 231.47 ms | 250.76 ms |
| RustDive initial Windows development build | 20/20 | 230.45 ms | 256.95 ms |
| RustDive Windows HUD follow-up, Parakeet-enabled development build | 20/20 | 221.80 ms | 231.96 ms |

All runs used the same Windows host and inherited capture benchmark. The HUD follow-up's slowest capture was 536.98 ms. These small samples do not establish a performance improvement.

| Additional verified smoke | Observed result |
| --- | --- |
| Windows Rust suites, Parakeet enabled | Serially launched reruns: 978 library and 12 binary tests passed, 0 failed; 14 opt-ins were skipped by the library suite. One earlier run hit an intermittent BrokenPipe in an inherited subprocess test. |
| Windows CLI suite, Parakeet enabled | 43/43 passed on the [Windows package candidate](docs/rustdive-desktop-results.md#windows-package-preview). |
| [Cross-platform source-preview CI](https://github.com/DrGekoz/RustDive/actions/runs/52923348199) | Windows, macOS, Linux and formatting passed at the PR #1 safety-test revision. The macOS job reran after cancellation. Not a desktop acceptance run. |
| Windows strict Clippy, all targets with Parakeet enabled | Passed with warnings treated as errors |
| Orb/caption render regression | Separate caption pixels reached the annotation canvas, stayed out of the recording raster, expired back to the status badge, and did not move Stop |
| Draft CLI, 20 repeated requests, deterministic localhost responder | 20/20 returned the expected preview and `submitted: false`; 44.60 ms p50, 47.18 ms p95 (nearest rank), 1,769.23 ms max |
| Draft CLI, explicit stdin and file | Seven loopback contract checks passed. Actual Python stderr reached the responder intact through both sources. All four invalid requests were rejected before HTTP. |
| [Opt-in draft staging, CLI fixture](docs/rustdive-desktop-results.md#literal-draft-staging-preview) | 2 untimed checks, then 20/20 timed previews on Windows 11: 41.45 ms p50, 45.05 ms p95, 46.675 ms max. Deterministic loopback, no UI timing. |
| Draft CLI, live Qwen2.5-Coder-7B-Instruct Q4_K_M via local llama.cpp | 2/3 exact-diagnostic checks passed (998.37 and 1,563.89 ms). The cold JSON case took 7,183.63 ms and paraphrased the error instead of naming `JSONDecodeError`. All three returned previews without submitting. |
| Draft CLI, same local model, 12 distinct Python diagnostics | 11/12 accepted; all 11 passing cases passed a second timed run (299.97 ms median, 414.90 ms p95 and max, nearest rank). All 23 previews reported `submitted: false`. The JSON case omitted `JSONDecodeError`; no request timed out. |
| Draft CLI, same local model and 12 diagnostics, explicit stdin | 10/12 accepted; 9/10 timed reruns passed (332.84 ms median, 469.31 ms p95 and max, nearest rank). All 22 previews reported `submitted: false`. Acceptance missed `JSONDecodeError` and `KeyError`; one timed rerun missed `AttributeError`. No request timed out in the completed run. |
| [Actual Pi CLI output to RustDive draft](docs/rustdive-desktop-results.md#actual-pi-cli-output-to-draft) | Local Gemma 4 E4B passed 12/12 acceptance and 12/12 timed drafts on each of two runs. An independently rebuilt preview repeated the pass at 2.29 s p50 / 2.54 s p95. No terminal typing or submission was tested. |
| [Windows Terminal, read-only hosted probe](docs/rustdive-desktop-results.md#windows-terminal-pane-read-only-preflight) | The signed app and console source ran on Server 2022. The native verifier read bounded visible ranges, but did not match the diagnostic to the focused pane; no input was sent. Not Windows 11 acceptance. |
| CUA Driver v0.84, one background Win32 fixture button | 323.01 ms from observation through post-dispatch re-observation; test chooser, independently witnessed exactly one `WM_COMMAND` |
| [Hosted native miss to CUA Driver v0.84](https://github.com/DrGekoz/RustDive/actions/runs/52912405063) | One owned Win32 fixture click on Server 2022: 206.13 ms from request to the independent `WM_COMMAND`; 387.86 ms to the MCP reply. Used a deterministic chooser, not live Kev. |
| [Repeated native-owner fallback benchmark](docs/rustdive-desktop-results.md#native-owner-fallback-repeated-fixture-benchmark) | Two Server 2022 runs each passed 2 untimed acceptance checks and 20 timed clicks. Independent click: 144.03 / 147.98 ms p50 / p95, then 148.70 / 154.52 ms on the repeat. Deterministic chooser, not live Kev. |
| [Packaged Windows preview fallback benchmark](docs/rustdive-desktop-results.md#packaged-windows-preview-fallback-benchmark) | The same two Server 2022 fixtures passed acceptance, then 20/20 timed clicks: 135.50 ms p50 and 138.01 ms p95 from the request to the independent click. Used the downloaded optimized binary and a deterministic chooser, not live Kev. |
| [Fallback refusal checks](docs/rustdive-desktop-results.md#native-owner-fallback-refusals) | On Server 2022, the allowed click landed exactly once. Chooser abstention, a changed control, and a foreground switch during selection all refused before dispatch. Neither window received a click in the switch test. |
| [CUA Driver v0.84 + live local Kev-0.8B](docs/rustdive-cua-benchmark.md), two background Win32 fixture controls | 2/2 acceptance effects and 20/20 timed reruns. Independent click receipt: 188.43 ms p50, 194.14 ms p95, 200.11 ms max (nearest rank). |
| Parakeet Unified EN 0.6B Q8 CPU, one 2,475 ms WAV | Correct transcript; first two recognized words after 1,040 ms of fed audio and 1,054.34 ms of decode time; full decode 4,219.62 ms, excluding 492.44 ms model load |
| [Windows native virtual-audio capture into Parakeet](docs/rustdive-desktop-results.md#native-wasapi-capture-to-local-parakeet) | One synthetic phrase passed acceptance and all 3 timed replays; silence did not transcribe. Median 880 ms to the first two words and 2,923 ms to the exact final, from the first qualifying capture packet. |
| Windows Graphics Capture, four opt-in monitor checks | 4/4 passed on the serial rerun (2.76 s total). The sequential check timed out in an earlier run; the rerun does not establish a continuous active-window feed. |
| Windows Graphics Capture, persistent window fixture | The new WinRT stream received 20/20 distinct paints from one owned Win32 window in one session and rejected samples after pin refusal or cancellation. The fixture did not take focus or exercise an arbitrary app, the real foreground pin, or its HUD. |

An alternate prompt told the model exactly where to find the identifier in the diagnostic. It preserved the JSON identifier, but accepted only 10/12 and passed 9/10 timed reruns: it omitted the requested action for `TypeError`, `SyntaxError`, and one rerun of the required `--count` flag. The baseline harness and criteria are unchanged. These are draft-only diagnostics, not terminal collection or insertion tests.

The live Kev benchmark proves selection and delivery on two owned fixture controls. The separate hosted smoke verified native owner routing with a deterministic chooser; live Kev has not been verified in that full path. The Parakeet checks use a WAV or a non-default virtual cable, not a physical microphone. The local Windows 11 desktop smoke stopped before input when its disposable fixture did not receive foreground.

The ignored TypeSafe smoke is separate from ordinary Cargo/CI runs. In a disposable interactive Windows session, set the two hosted environment variables above and have `TYPESAFE_API_KEY` already in the environment. You do not need to launch the app. The smoke uses Python 3 and attempts one hosted Choice for synthetic `zoom in`. To pass, it must witness exactly one independent `WM_COMMAND` from the freshly owned background button, no duplicate receipt, and unchanged foreground and focus. This is adapter-only, not native-owner routing, a real-desktop benchmark, or release acceptance. Hosted charges may apply.

```powershell
$env:RUSTDIVE_SMOKE_PYTHON = 'C:/tools/python.exe'
$env:RUSTDIVE_TYPESAFE_SMOKE = '1'
Remove-Item Env:RUSTDIVE_JEV_ENDPOINT -ErrorAction SilentlyContinue
cargo test --locked --lib rustdive::cua::windows_smoke::cua_owned_win32_button_typesafe_choice -- --ignored --exact --nocapture
```

```powershell
cargo test --locked --features parakeet --lib
Set-Content -Path local-bench.toml -Value 'version = 2'
.\target\debug\deskdive.exe bench --config local-bench.toml --output runs/local --json
```

The [100-task corpus](tools/rustdive_desktop_cases.json) and [evidence gate](tools/README.md#real-desktop-acceptance) are available. [Three untimed Edge pilots passed](docs/rustdive-desktop-results.md) on Windows Server 2022: local link navigation (RD-083), two-tab retention (RD-086), and offline form reset (RD-089). On [Windows 11 ARM64](docs/rustdive-desktop-results.md#windows-11-host-availability), neither the Win32 fixture nor the normally launched Edge form established owned foreground. Both checks stopped before input. Neither environment has submitted a release corpus result: **100 cases unrun at the release gate, no full-corpus timings.**

The [release acceptance contract](docs/rustdive-acceptance.md) also tracks continuous active-window streaming, live mic and physical takeover, and terminal insertion. These are not release-verified. See the [Windows smoke runner notes](tools/README.md) to reproduce the narrower checks.

## Documentation and credits

- [Change log](CHANGELOG.md) · [Architecture](docs/architecture.md) · [Configuration](docs/configuration.md) · [MCP and host protocol](docs/host-protocol.md) · [CLI and TUI](docs/cli-and-tui.md) · [Inherited benchmark methods](docs/benchmarks.md)
- [DeskDive upstream documentation and releases](https://github.com/lymvista/DeskDive), [CUA Driver](https://github.com/trycua/cua), and [transcribe.cpp](https://github.com/handy-computer/transcribe.cpp).
- Licensed under [MIT](LICENSE-MIT) or [Apache-2.0](LICENSE-APACHE). See [NOTICE](NOTICE) and [SECURITY.md](SECURITY.md). Upstream releases and documentation describe DeskDive, not this fork's test results.
