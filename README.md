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

On Windows x64, use stable Rust with the MSVC C++ and Windows SDK toolchain. The Cargo binary target keeps its upstream name for MCP compatibility; its CLI identifies as RustDive.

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

The Parakeet route uses local CPU inference. Two recognized words can start one cancellable, read-only preview capture while listening. The partial transcript cannot authorize input. A complete utterance still goes through DeskDive's normal owner and policy. See [Windows setup](docs/windows.md) for inherited OS requirements.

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

If you unpacked a RustDive Windows preview, use `.\RustDive.exe run --text-only` instead of the debug build path.

Hosted mode uses the same TypeSafe System One API as JevDive: `https://api.typesafe.ai/v1/systemone`, model `jev-latest`, and the process key for authentication. Set the variables before starting the RustDive owner; a running owner does not pick up a new shell's environment. Hosted mode ignores the loopback endpoint and model settings. On a qualifying native target miss with exactly one eligible match, the Choice sends only the fixed allowlisted requested label, the matched native control role, and constant question criteria. Screenshots, audio, raw user input, editable values, other control labels, window titles and identifiers, and terminal data are not sent. Hosted charges may apply. A refusal or provider error does not switch providers or dispatch input.

The [CUA jev-use contract](https://github.com/trycua/cua/blob/cua-driver-rs-v0.90.0/skills/jev-use/SKILL.md) separates choose, act, and verify. Native routing stays first. The fallback is limited to a single left click on an allowlisted native control. A denied, stale, ambiguous, or already dispatched action cannot switch executors. The adapter uses current UIA snapshots, not a continuous CUA video feed.

The Windows orb keeps the editor and Stop within reach. Ordinary speech and reply previews use the click-through annotation canvas; editor, policy and confirmation surfaces remain inherited controls. Windows hardware takeover, double-Escape and sensitive-boundary behavior come from DeskDive; see [upstream architecture](docs/architecture.md).

## Text-only drafting

```powershell
.\target\debug\deskdive.exe draft --provider ollama --model your-local-model --context-file terminal-output.txt --instruction "Ask for a focused regression test" --json
```

Provide exactly one source: `--context-file <FILE>` or an explicit pipe/redirect with `--context-stdin`. The context must be UTF-8, at most 48 KiB. The command sends only the supplied text and instruction to the selected provider and prints a reviewable draft. It never types, presses Enter, or submits. Automatic extraction from a live terminal and insertion into a verified field are not part of this preview.

The [literal-staging candidate](docs/rustdive-desktop-results.md#literal-draft-staging-preview) adds opt-in single-line validation and accepts [real Pi CLI output](docs/rustdive-desktop-results.md#actual-pi-cli-output-to-draft) through stdin. On Server 2022, a separate test harness staged an exact draft from a deterministic responder into an owned offline Edge field with zero Enter or submit events. This candidate is not in the downloadable preview; the Pi test never typed into a terminal.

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
| [Actual Pi CLI output to RustDive draft](docs/rustdive-desktop-results.md#actual-pi-cli-output-to-draft) | Local Gemma 4 E4B passed 12/12 acceptance and 12/12 timed drafts on each of two runs: 2.27 s p50 / 2.39 s p95 and 2.29 s / 2.43 s on the repeat. Other model/prompt combinations failed acceptance; no terminal typing or submission was tested. |
| CUA Driver v0.84, one background Win32 fixture button | 323.01 ms from observation through post-dispatch re-observation; test chooser, independently witnessed exactly one `WM_COMMAND` |
| [Hosted native miss to CUA Driver v0.84](https://github.com/DrGekoz/RustDive/actions/runs/52912405063) | One owned Win32 fixture click on Server 2022: 206.13 ms from request to the independent `WM_COMMAND`; 387.86 ms to the MCP reply. Used a deterministic chooser, not live Kev. |
| [Repeated native-owner fallback benchmark](docs/rustdive-desktop-results.md#native-owner-fallback-repeated-fixture-benchmark) | Two Server 2022 runs each passed 2 untimed acceptance checks and 20 timed clicks. Independent click: 144.03 / 147.98 ms p50 / p95, then 148.70 / 154.52 ms on the repeat. Deterministic chooser, not live Kev. |
| [Packaged Windows preview fallback benchmark](docs/rustdive-desktop-results.md#packaged-windows-preview-fallback-benchmark) | The same two Server 2022 fixtures passed acceptance, then 20/20 timed clicks: 135.50 ms p50 and 138.01 ms p95 from the request to the independent click. Used the downloaded optimized binary and a deterministic chooser, not live Kev. |
| [Fallback refusal checks](docs/rustdive-desktop-results.md#native-owner-fallback-refusals) | On Server 2022, the allowed click landed exactly once. Chooser abstention, a changed control, and a foreground switch during selection all refused before dispatch. Neither window received a click in the switch test. |
| [CUA Driver v0.84 + live local Kev-0.8B](docs/rustdive-cua-benchmark.md), two background Win32 fixture controls | 2/2 acceptance effects and 20/20 timed reruns. Independent click receipt: 188.43 ms p50, 194.14 ms p95, 200.11 ms max (nearest rank). |
| Parakeet Unified EN 0.6B Q8 CPU, one 2,475 ms WAV | Correct transcript; first two recognized words after 1,040 ms of fed audio and 1,054.34 ms of decode time; full decode 4,219.62 ms, excluding 492.44 ms model load |
| [Windows native virtual-audio capture into Parakeet](docs/rustdive-desktop-results.md#native-wasapi-capture-to-local-parakeet) | One synthetic phrase passed acceptance and all 3 timed replays; silence did not transcribe. Median 880 ms to the first two words and 2,923 ms to the exact final, from the first qualifying capture packet. |
| Windows Graphics Capture, four opt-in monitor checks | 4/4 passed on the serial rerun (2.76 s total). The sequential check timed out in an earlier run; the rerun does not establish a continuous active-window feed. |
| Windows Graphics Capture, exact-window hardware proof | One in-memory WinRT capture session received two different, independently painted frames from its own Win32 window (0.47 s total test time). The fixture did not take focus; the production capture path is unchanged. |

An alternate prompt told the model exactly where to find the identifier in the diagnostic. It preserved the JSON identifier, but accepted only 10/12 and passed 9/10 timed reruns: it omitted the requested action for `TypeError`, `SyntaxError`, and one rerun of the required `--count` flag. The baseline harness and criteria are unchanged. These are draft-only diagnostics, not terminal collection or insertion tests.

The live Kev benchmark proves selection and delivery on two owned fixture controls. The separate hosted smoke verified native owner routing with a deterministic chooser; live Kev has not been verified in that full path. The Parakeet checks use a WAV or a non-default virtual cable, not a physical microphone. The local Windows 11 desktop smoke stopped before input when its disposable fixture did not receive foreground.

The ignored TypeSafe smoke is separate from ordinary Cargo/CI runs. In a disposable interactive Windows session, set the two hosted environment variables above and have `TYPESAFE_API_KEY` already in the environment. You do not need to launch the app. The smoke uses Python 3 and attempts one hosted Choice for synthetic `zoom in`. To pass, it must witness exactly one independent `WM_COMMAND` from the freshly owned background button, no duplicate receipt, and unchanged foreground and focus. This is adapter-only, not native-owner routing, a real-desktop benchmark, or release acceptance. Hosted charges may apply.

The combined Windows preview (`c9e9e9a`) passed that live TypeSafe smoke with CUA Driver v0.84.0 and no loopback endpoint configured: the `zoom in` fixture recorded one `WM_COMMAND`, no duplicate, and unchanged foreground/focus. The same preview passed 12 offline CUA tests and 2 native-admission guard tests. Strict combined Clippy reported an unchanged Frame Tap lint; this is not a full-suite or release pass.

```powershell
$env:RUSTDIVE_SMOKE_PYTHON = 'C:/tools/python.exe'
$env:RUSTDIVE_TYPESAFE_SMOKE = '1'
Remove-Item Env:RUSTDIVE_JEV_ENDPOINT -ErrorAction SilentlyContinue
cargo test --locked --features parakeet --lib rustdive::cua::windows_smoke::cua_owned_win32_button_typesafe_choice -- --ignored --exact --nocapture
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
