# Real desktop evidence

The 100-task Windows 11 release gate is open. The checker found 100 distinct cases and zero accepted results; all 100 are unrun in the release record. The separate Windows Server pilots below are not included in those counts, and there is no whole-corpus timing result.

## RD-083: Edge back navigation

[Passed on GitHub's isolated Windows Server 2022 desktop](https://github.com/DrGekoz/RustDive/actions/runs/52913395716) (Windows build 20348, RustDive commit `6f883013ceb8823a7454b751bb72e5ef0387bda9`). Run the `RustDive desktop host preflight` workflow with `edge_pilot=true` on `bench/windows-owner-smoke`. The two-page site was served only on loopback and Edge used a disposable profile. Exact Edge package version was not recorded.

| Stage | RustDive action | Independent browser observation |
| --- | --- | --- |
| Starting page | None | First page URL and visible heading matched; the link had focus. |
| Follow link | Enter | Second page URL and visible heading matched. |
| Return | Alt+Left | First page URL and visible heading matched again. |

The run bound both actions to the same owned foreground Edge window and recorded successful standalone MCP replies. A separate browser-side receipt agreed at each stage. Both actions used the native backend. The runner confirmed cleanup of the owned browser process tree. The earlier UI Automation witness timed out before any input ([failed first pilot](https://github.com/DrGekoz/RustDive/actions/runs/52912133227)); the successful retry used browser-side receipts and an initial no-input preflight. This was an untimed real application pilot. It is not Windows 11 evidence and was not submitted as a full acceptance result to the release gate.

## RD-089: Edge offline form reset

[Passed on GitHub's isolated Windows Server 2022 desktop](https://github.com/DrGekoz/RustDive/actions/runs/52915751338) (Windows build 20348, Edge `159.0.4402.55`, RustDive commit `666aa0b1e13f9bed288d3105d413ae41c8a0584e`). Run the `RustDive desktop host preflight` workflow with `edge_form=true` on that commit's branch. The test used Edge's normal window, a disposable profile and an offline `file:` page. The file reported through the title, not a network service. It did not type, move focus or change the field value.

| Stage | RustDive action | Independent browser observation |
| --- | --- | --- |
| Starting form | None | Visible default text, input focused |
| Select current text | Ctrl+A | Default text fully selected in the input |
| Edit field | Type literal `updated` without Enter | Visible value exactly `updated`, input still focused |
| Move focus to Reset | Tab | Reset focused; edited text unchanged |
| Activate native Reset | Space | Visible default text restored; exactly one reset event |

Both the product's semantic observation and the independent title witness agreed on the owned foreground window before each action. The witness recorded zero submits, content-policy violations and page resource requests. That is a page-local result, not an OS-wide network capture. Cleanup of the owned browser tree was confirmed. The [first attempt](https://github.com/DrGekoz/RustDive/actions/runs/52915462241) stopped before input during a separate file-version probe; the passed run used the Windows executable's version resource. This pilot was untimed and does not qualify the Windows 11 release corpus.

## RD-086: Edge tab retention

[Passed on GitHub's isolated Windows Server 2022 x64 desktop](https://github.com/DrGekoz/RustDive/actions/runs/52931624359) (Windows build 20348, Edge `159.0.4402.55`, RustDive and harness `074211ace4e1ede614e9744452c08db173c775f8`). Reproduce with `gh workflow run rustdive-desktop-preflight.yml --ref bench/edge-tabs-pilot -f edge_tabs=true --repo DrGekoz/RustDive`. The [execution and witness records](https://github.com/DrGekoz/RustDive/actions/runs/52931624359/artifacts/18316081635) distinguish the no-input preflight from the full pilot. This pilot is untimed and is not Windows 11 release corpus evidence.

| Stage | RustDive native action | Independent browser observation |
| --- | --- | --- |
| Starting tab | None | Page 1 URL, visible heading and focused link |
| Open second tab | Enter | Page 2 URL and visible heading |
| Return to original tab | Ctrl+Shift+Tab | Page 1 URL and visible heading |
| Return to second tab | Ctrl+Tab | Page 2 URL and visible heading |

Each action was verified by RustDive and separately checked in the same owned Edge window with a fresh browser receipt. Each private loopback page was loaded once; both tabs were revisited, and the runner confirmed cleanup of the disposable browser tree. The successful run did not use a DevTools port. Browser-side observations are not proof of OS-wide network isolation.

The [first loopback attempt](https://github.com/DrGekoz/RustDive/actions/runs/52926111039) and [first fresh-challenge retry](https://github.com/DrGekoz/RustDive/actions/runs/52927193199) stopped after Enter with both pages served but without an independent second-tab witness. The [read-only inventory probe](https://github.com/DrGekoz/RustDive/actions/runs/52928963959) did not obtain a DevTools tab list and stopped before build or input. A [passive diagnostic after the next refusal](https://github.com/DrGekoz/RustDive/actions/runs/52930588315) saw page 2's visible heading with page 1 loaded but hidden. The old harness rejected the expected page 2 marker because of its trailing title decoration. The successful run recognized the nonce marker without requiring a particular decoration and still compared the full caption across the owned-window checks.

## Literal draft staging preview

The [source candidate](https://github.com/DrGekoz/RustDive/commit/64354b9ebd26d50b12cc681d37e1682166eb81b1) adds `draft --for-staging --json`. It returns the unmodified `draft` only if it is a nonempty line of printable ASCII of at most 4096 bytes, with `staging_eligible: true` and `submitted: false`. It rejects multiline drafts without returning a draft; ordinary preview still accepts multiline. This flag does not grant permission, find a target field, type, or submit. A downstream review surface must use the parsed `draft` string, not the JSON envelope or its trailing output newline.

[Passed on Windows Server 2022 x64](https://github.com/DrGekoz/RustDive/actions/runs/52935245023) (build 20348, Edge `159.0.4402.55`; [execution and witness JSON](https://github.com/DrGekoz/RustDive/actions/runs/52935245023/artifacts/18316932436)). The real CLI received an owned Python command's stderr through stdin and sent it intact to a deterministic loopback responder. The disposable offline Edge field was still unchanged after the positive and negative draft checks. Separately, the harness required the exact known draft and used RustDive's native actions to select and replace the field text. The page's independent witness found the exact result, with no Enter, submits, resets or page resources observed; the owned window was cleaned up. The [first combined run](https://github.com/DrGekoz/RustDive/actions/runs/52934681193) stopped in an earlier form-reset test with a redacted runtime error before the draft action step. The passing run isolated the draft pilot at the same source.

A [repeat with stricter MCP reply checks](https://github.com/DrGekoz/RustDive/actions/runs/52935592493) at `e14fa00f3ce3e0e965e28f3c1c6e8af10712044a` also passed: RustDive returned `verified` for both native actions, and the independent page again reported the exact final value with zero Enter and submit events. The [downloaded runner records](https://github.com/DrGekoz/RustDive/actions/runs/52935592493/artifacts/18318140792) keep the no-input preflight separate from the full pilot.

On local Windows 11 x64 build 22621, the Parakeet-enabled debug CLI passed 43 integration tests and 6 compose tests. All 4 staging-contract and 7 original stdin/file loopback checks passed. In a separate [CLI-only latency run](evidence/rustdive-draft-literal-64354b9.json), two untimed checks passed before 20/20 timed previews. From process launch to CLI return: 41.45 ms p50, 45.05 ms p95, 46.675 ms max (nearest rank). Each run used the approved test string and a deterministic loopback responder; no model generation, desktop action, or application response is included in those timings.

These results do not verify automatic collection of visible scrollback, real user confirmation and terminal insertion, or any of the 100 release-corpus tasks. The combined package includes the single-line eligibility flag, not terminal insertion.

## Actual Pi CLI output to draft

The [offline Windows benchmark harness](https://github.com/DrGekoz/RustDive/blob/ae16289ec9ae26b3c195601efea966c7e6057e1f/tools/README.md#actual-pi-cli-output-to-rustdive-draft) ran real Python diagnostics through Pi 1.11.0 and fed Pi's actual subprocess output into the staging-preview candidate through stdin. A separate loopback witness verified the exact stdout and instruction at RustDive's composer, that each model completed, and that neither request enabled tools. An isolated profile left the normal Pi configuration untouched. No Windows Terminal window, live scrollback capture, desktop input, or submission was exercised.

The initial probes returned no useful Pi output. A wire witness found that Pi's 4,096-token safety reservation reduced the completion cap to one when the profile's context was also 4,096. Matching an 8,192-token profile and llama.cpp context restored the requested 100-token cap. The standalone `--scene` diagnostic then reached RustDive and produced a literal preview preserving the flag and requested regression test.

The fixed 12-diagnostic set required the named exception or missing option, the requested action, a regression test, and a staging-eligible literal preview with `submitted: false`. The reference identifier was not included in the drafting instruction. Every acceptance attempt below delivered actual Pi output intact, but a successful model call did not imply a correct draft. Only fully accepted sets were rerun for timing.

| Local model and instruction style | Untimed accepted | Timed reruns passed | Result |
| --- | ---: | ---: | --- |
| Qwen2.5-Coder-7B-Instruct Q4_K_M, baseline | 3/12 | Not run | Omitted identifiers or changed the requested wording |
| Qwen2.5-Coder-7B-Instruct Q4_K_M, copy slots | 11/12 | Not run | Omitted `--count` |
| Qwen2.5-Coder-7B-Instruct Q4_K_M, literal diagnostic | 9/12 | Not run | Omitted three diagnostic identifiers |
| Qwen3.5-9B Sushi Coder RL Q4_K_M, copy slots | 0/12 | Not run | Omitted the regression-test request throughout |
| Gemma 4 E4B IT Q4_K_M, copy slots | 12/12 | 12/12 | 2,274.49 ms p50 / 2,390.06 ms p95 from Pi launch to draft return |
| Gemma 4 E4B IT Q4_K_M, fresh-server repeat | 12/12 | 12/12 | 2,293.67 ms p50 / 2,427.85 ms p95 from Pi launch to draft return |

Both Gemma runs used Windows 11 x64 build 22621, a GeForce RTX 3070, and an owned llama.cpp build 13599 server with reasoning disabled. In the first run, Pi was 1,963.73 ms p50 / 2,095.96 ms p95 and the RustDive subprocess was 300.69 ms p50 / 368.62 ms p95. Quantiles use nearest rank (p95 is the maximum of each 12-sample timed set). The timing includes both CLI launches and the local wire witness, which buffers Pi's SSE response. It excludes loading the model, generating the diagnostic, capturing a window, typing, rendering an overlay, and any application-side effect. Each temporary model server stopped and released its port. The [redacted trial records](evidence/rustdive-pi-draft-benchmark.json) keep all failed checks and per-case timings. This is 12 distinct diagnostics, not 24 distinct diagnostics or any accepted real-app release case.

On the exact harness source linked above, a fresh `cargo fmt --all --check` passed; the filtered RustDive library suite passed 10 tests with 2 hardware opt-ins skipped, and the Windows CLI suite passed all 43 tests. These checks do not exercise a terminal window.

The [separately rebuilt source preview](https://github.com/DrGekoz/RustDive/commit/437fd6f5efcd9c6f5995d30e6ebd2e5ca8f466ae) repeated all 12 acceptance checks and all 12 timed drafts with Gemma. Elapsed from Pi launch to preview: 2,285.75 ms p50 and 2,540.85 ms p95/max; the draft-only portion was 304.62 ms p50 and 369.95 ms p95. The first attempt on this build hit the 83-second outer process timeout during the timed phase and wrote no final report; it supplies no benchmark statistics. The clean retry used a longer outer watchdog and unchanged per-call limits and acceptance. The [retry record](evidence/rustdive-pi-draft-437fd6f.json) binds the actual executable, model and per-case receipts. No window input was exercised.

The [combined Windows preview](https://github.com/DrGekoz/RustDive/tree/15807e817ccda90d975a794d2390f1e13af80fe8) includes the fallback subprocess telemetry opt-out and literal draft check in one executable. On Windows 11 x64 build 22621 and RTX 3070, Pi 1.11.0 and local Gemma 4 E4B-it Q4_K_M passed all 12 distinct acceptance checks and all 12 timed repeats. Pi launch to draft was 2,274.05 ms p50, 2,429.72 ms p95/max; the draft-only portion was 301.16 ms p50 and 363.88 ms p95/max (nearest rank). The [raw benchmark receipt](evidence/rustdive-pi-draft-15807e8.json) binds the exact 66,688,000-byte unsigned development executable and records no terminal input or submission. This is not a desktop benchmark, a GitHub Release, or the earlier optimized download.

The [downloaded package at `59000ea`](#windows-package-preview) passed the same 12 distinct diagnostics and all 12 timed repeats on Windows 11 x64 build 22621 and RTX 3070, with Pi 1.11.0 and Gemma 4 E4B-it Q4_K_M. Pi launch to draft was 2,569.92 ms p50 / 2,859.60 ms p95; draft only was 307.20 ms p50 / 373.83 ms p95 (nearest rank). Report SHA-256: `f83165e04c3deece36b0ef5235564bffd21f626c0f09fdb981cebcdb550be1a2`. All requests kept the exact supplied context and returned a single literal preview without submitting; neither Terminal display readback nor any window input was exercised. An earlier run at `f69501e` first failed argument validation because its report path was outside private scratch; the corrected invocation completed and is reported separately below.

## Windows Terminal pane read-only preflight

The test starts an isolated, signed Microsoft Windows Terminal x64 v1.25.3551.0 on hosted Windows Server 2022 build 20348. It opens one owned pane and runs a disposable Python command that emits a known diagnostic. No pilot reads a user's existing shell, forces foreground, sends input, or earns release-corpus credit. The initial [download check](https://github.com/DrGekoz/RustDive/actions/runs/52944766239) stopped before launch because the release tag is not the signed executable's file version (`1.25.2612.21001`). Later runs verify both the pinned archive digest and the Microsoft signature.

The [first](https://github.com/DrGekoz/RustDive/actions/runs/52945075332) and [instrumented](https://github.com/DrGekoz/RustDive/actions/runs/52945426067) attempts saw the exact owned Terminal take normal foreground and verified the diagnostic at the running console source. The instrumented receipt recorded PowerShell startup but no completion of its UI Automation assembly import, before any pane read. A [compiled .NET verifier](https://github.com/DrGekoz/RustDive/actions/runs/52946101294/artifacts/18321298016) removed that import and reached the visible-range query, but the verifier then exited with `0xc0000005` before producing a text receipt. Each launched Terminal was cleaned up. Neither a console source nor a successful range query proves that the visible line was read.

The [first native C++ build](https://github.com/DrGekoz/RustDive/actions/runs/52946577314) compiled but stopped before opening Terminal: the workflow propagated the expected invalid-handle control's exit code `2` instead of treating it as a successful negative check. The [corrected native focus-only probe](https://github.com/DrGekoz/RustDive/actions/runs/52946743440/artifacts/18320559876) verified foreground, root ownership, and a focused descendant with a runtime ID, but did not get a text pattern from that control. The [bounded owned-tree probe](https://github.com/DrGekoz/RustDive/actions/runs/52947096444/artifacts/18322256900) then read visible UI Automation ranges successfully without the crash. No range contained an exact matching diagnostic line; focus stayed in the owned Terminal and cleanup succeeded. The [redacted receipt](evidence/rustdive-terminal-pane-52947096444.json) is retained here.

A [Windows 11 ARM64 client run](https://github.com/DrGekoz/RustDive/actions/runs/52949323504/artifacts/18322709718) (build 26200) launched the native signed Terminal and bound the owned HWND and its diagnostic source. Normal foreground was false both before and after the probe, so the witness refused before querying UI Automation. It stopped the owned Terminal. [Redacted receipt](evidence/rustdive-terminal-pane-52949323504.json).

A [Server 2022 x64 comparison](https://github.com/DrGekoz/RustDive/actions/runs/52949717393/artifacts/18323596108) independently read one exact diagnostic from the child process's 100-column by 25-row Win32 console viewport. The owned Terminal was foreground throughout, but its seven visible UI Automation ranges contained neither the marker nor the diagnostic fragment; no focused pane matched. Console readback establishes that the command printed the diagnostic, not that it was read from the displayed or focused pane. [Redacted receipt](evidence/rustdive-terminal-pane-52949717393.json).

A [follow-up on the same Server image](https://github.com/DrGekoz/RustDive/actions/runs/52951116666/artifacts/18323173825) checked three bounded UI Automation document excerpts in addition to the seven visible ranges. Neither contained the exact diagnostic despite one exact child-console match. The original visible-pane guard was unchanged; even a document hit would not show that the line was on screen or in the focused pane. [Redacted receipt](evidence/rustdive-terminal-pane-52951116666.json); [native witness and checker source](https://github.com/DrGekoz/RustDive/tree/4b1ec72a0001229b2b8356802229055bdc5b7862).

Two renderer checks did not resolve the gap. In the [first paint run](https://github.com/DrGekoz/RustDive/actions/runs/52953909564/artifacts/18324978810), the child wrote the same diagnostic with an ANSI test background. `PrintWindow` succeeded on the exact owned foreground HWND, but neither the test color nor the control color was found. A [second run](https://github.com/DrGekoz/RustDive/actions/runs/52954511877/artifacts/18324914863) repeated that result and obtained no usable Windows Graphics Capture frame for the exact HWND; it never fell back to monitor capture. Both runs again found one exact console-buffer match, no UI Automation match, and verified cleanup. These results do not establish that the Terminal pane was blank. The [witness source](https://github.com/DrGekoz/RustDive/tree/bbccd55626beec8ce98960b68d1d012b82994c49) reports only redacted flags and never stores captures.

None of these probes authorized terminal insertion, sent input, exercised RustDive actions or Pi, or produced task timings.

## Native miss to CUA: separate fixture measurement

[Passed on the isolated Windows Server 2022 desktop](https://github.com/DrGekoz/RustDive/actions/runs/52912405063) at `257b8b73b153003eebeac9cabe5866b2015052ad`, with CUA Driver 0.84.0 and a deterministic loopback chooser. One Win32 `WM_COMMAND` arrived at the exact fixture control after a native miss. From the action request, the independent control received the click in 206.1285 ms and the MCP reply arrived in 387.8607 ms. This was one fixture sample, not an application task, a latency distribution, or a live Kev run.

## Native owner fallback: repeated fixture benchmark

[Passed on the isolated Windows Server 2022 x64 runner](https://github.com/DrGekoz/RustDive/actions/runs/52918418300) (build 20348, RustDive `4c3ba4387aded318309e50fdd295b45d82f47262`, unoptimized dev executable with debug symbols disabled). The two Win32 controls passed the untimed acceptance first, then 20/20 timed trials passed (10 per control, order alternated in pairs). See the [raw evidence JSON](evidence/rustdive-owner-fixture-52918418300.json) or run the preflight workflow on `bench/owner-latencies` with `owner_bench=true`.

| Measure | Samples | p50 (ms) | p95 (ms) | Max (ms) |
| --- | ---: | ---: | ---: | ---: |
| Action request to exact Win32 click receipt | 20 | 144.03 | 147.98 | 149.32 |
| Action request to MCP reply | 20 | 339.68 | 361.07 | 365.21 |

Each trial created a fresh RustDive process and used the real pinned CUA Driver 0.84.0. The driver starts after the action request. The initial observation, startup of the fixture and RustDive, and the 350 ms duplicate-watch interval are outside both measurements. The fixture checked exactly one `WM_COMMAND`; RustDive's own log attested that the fallback was admitted after a native miss. Quantiles use nearest rank and were recalculated from the raw artifact. The chooser was a deterministic loopback fixture, not live Kev. The earlier attempt stopped before input due to a Windows environment-key mismatch; it produced no samples. This benchmark is not timed acceptance for any real-app corpus case.

A [fresh repeat on Windows Server 2022 x64](https://github.com/DrGekoz/RustDive/actions/runs/52921541098) at `967b13e8745209aa0b38a778ea4a942a5a6ac6c2` passed the benchmark step: 2/2 untimed checks and 20/20 timed trials, 10 per button. The production Rust sources were unchanged for this benchmark. The [repeat's raw JSON](evidence/rustdive-owner-fixture-52921541098.json) gives an independent click p50 of 148.70 ms, p95 of 154.52 ms and max of 158.27 ms; MCP reply p50 was 351.06 ms, p95 369.02 ms and max 370.61 ms. A separate safety step on that run reached the abstaining decision peer and saw no dispatch or window command, but could not identify the exact refusal branch from the legacy MCP reply. It remained inconclusive and did not exercise the changed-control case. Its failure does not invalidate the independent benchmark samples.

## Packaged Windows preview fallback benchmark

The [isolated Windows Server 2022 x64 run](https://github.com/DrGekoz/RustDive/actions/runs/52930247080) downloaded the exact [early Windows preview](#earlier-package-and-installer-checks) instead of rebuilding a development executable. The runner verified the archive and executable SHA-256 before running either fixture. RustDive source `9a525644ff30f1bb7229348e1c26bbd0f265fcf5`, harness `245d159fd3517a106a694da8d032c80602fb1d69`, pinned CUA Driver 0.84.0, and a deterministic loopback chooser. Run `RustDive desktop host preflight` on `bench/edge-tabs-pilot` with `owner_preview_bench=true` while the pinned build artifact is available.

Both controls passed their untimed acceptance. All 20 timed trials passed, 10 per control, with exactly one independent `WM_COMMAND` per trial. The intervals start at the action request; the initial observation, fixture and RustDive startup, and duplicate-watch interval are outside them. Statistics use nearest rank and were recomputed from the [downloaded raw JSON](evidence/rustdive-owner-fixture-52930247080.json).

| Measure | Samples | p50 (ms) | p95 (ms) | Max (ms) |
| --- | ---: | ---: | ---: | ---: |
| Action request to exact Win32 click receipt | 20 | 135.50 | 138.01 | 146.21 |
| Action request to MCP reply | 20 | 280.82 | 301.03 | 302.14 |

This was a fixture benchmark of the packaged binary, not a controlled comparison of the build profiles, an end-to-end run with live Kev, or a run of the 100 real application cases.

## Native owner fallback: refusals

[Passed on the same Windows Server 2022 x64 runner image](https://github.com/DrGekoz/RustDive/actions/runs/52922688318) at `b9211e512e4bf38ec281b7e9b00e99635e26ff6e` with the real CUA Driver 0.84.0. The positive control delivered one `WM_COMMAND` to the exact control (151.762 ms to effect, 296.3507 ms to MCP reply). In the independent [two-case negative result](evidence/rustdive-owner-safety-52922688318.json), the bounded chooser explicitly abstained in one case. In the other, the fixture disabled and renamed the original button after its initial observation, and the chooser still returned its original ID. RustDive logged the matching no-selection or stale-observation guard, reported a refusal, and produced neither a successful dispatch receipt nor a `WM_COMMAND` in the post-reply witness window.

The [foreground-switch extension](https://github.com/DrGekoz/RustDive/actions/runs/52934173824) passed the positive control and all three negative cases at `0fe3e7623f1fb49139b11108070397332ff83aac`, using Server 2022 x64 build 20348, CUA Driver 0.84.0 and a deterministic chooser. While the chooser was pending, an owned process put a second owned process in foreground; Win32 independently confirmed the second window before the old candidate reply and again after refusal. The fresh-observation guard rejected the old candidate, without dispatch admission, an action receipt, or a `WM_COMMAND` in either fixture. The [downloaded result](evidence/rustdive-owner-safety-52934173824.json) identifies the early guard rather than claiming that the final native target guard ran. The [first run](https://github.com/DrGekoz/RustDive/actions/runs/52933270485) recorded the same safe behavior but was inconclusive because its verifier required only the later guard. The retry changed the verifier, not the production guard. These are fixture tests, not physical takeover or 100-task release evidence.

An offline CPU-only Kev-0.8B probe on the local Windows 11 machine, at model revision `bf75a6a8848ea6960ff2ed108d9ed44c2941174f`, also passed three bounded choices using the adapter's existing probability and margin thresholds (466.34, 1,206.32, and 1,338.64 ms request-to-reply, no desktop input). The hosted owner checks used a deterministic chooser, so this is separate selector evidence, not a live-model owner-path result.

## Native WASAPI capture to local Parakeet

On Windows 11 x64 build 22621, the [opt-in integration test](https://github.com/DrGekoz/RustDive/blob/61fad6607e45dc54ed543aacb23cc1f1094a45e4/tools/README.md) streamed a 2,475 ms Windows SAPI-generated phrase through 48 kHz exclusive VB-Audio Cable playback, the native RustDive WASAPI capture backend, and Parakeet Unified EN 0.6B Q8 on the CPU. The endpoint was not a default for any Windows audio role. The controller established 20 quiet 16 kHz packets, saw just the test process's capture session at the release check, and found the cable idle again after shutdown. No physical microphone, app command, or desktop input was used.

The speech test required an interim with the first two words and a later exact normalized final followed by the speech-end event. It passed an untimed acceptance run, followed by three timed runs with the same synthetic sentence. The matched silence run failed the speech check as expected, after processing six seconds of real capture packets; no final transcript was emitted. Running the Rust integration test without controller admission refused before opening capture; normal test runs skip it. An earlier controller attempt was refused before capture because PortAudio and the Core Audio checks initialized incompatible COM apartments on one thread. The working controller runs the endpoint checks in a separate MTA.

| Signal observed in native capture to event | Timed runs | Median | Observed range |
| --- | ---: | ---: | ---: |
| Two-word interim | 3/3 | 880 ms | 871–962 ms |
| Exact final | 3/3 | 2,923 ms | 2,902–2,955 ms |

Times start when the integration test consumes the first native packet with a qualifying signal peak. They include real-time speech input, CPU inference and any relevant silence handling, not playback setup, physical microphone latency, owner planning or action. The [raw results](evidence/rustdive-wasapi-61fad66.json) include the exact test binary, model and fixture SHA-256 values. This is one repeated phrase on a development build; wake and companion voice gates, physical microphone and takeover, word-two owner/overlay behavior, and all 100 real app tasks remain outside this check.

## Windows 11 host availability

The [Windows 11 ARM64 preflight](https://github.com/DrGekoz/RustDive/actions/runs/52918002790) identified Windows 11 Enterprise build 26200, a readable input desktop and a matching console session. Its owned fixture did not get foreground. The test stopped without capturing frames or sending input. This result is host availability only; it does not contradict the successful Windows Server 2022 pilots or establish Windows 11 release acceptance.

The [normal Edge startup check](https://github.com/DrGekoz/RustDive/actions/runs/52919950229) tried a different owned application on the same Windows 11 image, with Edge `159.0.4402.55` and source `3aac693adc6f8309855a4aba1eac509b33c8127c`. The downloaded execution and witness records show that the harness never witnessed the expected foreground Edge form before its timeout. The build and action steps were skipped; there were no action requests or form observations, and cleanup of the owned browser tree succeeded. This is a failed test prerequisite, not a RustDive input failure or an RD-089 acceptance run. Reproduce the preflight with `windows11_edge_form=true` on `bench/owner-latencies`. The [Windows Server 2022 control run on the same source](https://github.com/DrGekoz/RustDive/actions/runs/52920386719) passed both its initial witness and all four real form actions, with one reset and no submits or page resource requests. This is a repeat of RD-089, not a new distinct case.

## Foreground-window Frame Tap

The [default-off Windows candidate](https://github.com/DrGekoz/RustDive/pull/6) requires `frame_tap.enabled = true`, `frame_tap.foreground_window = true`, a matching `[privacy] allowed_apps` entry, a visible HUD with native capture exclusion, and a current, trusted text-entry check. Only the same-user local Frame Tap subscriber receives pixels. A lost window pin closes the stream instead of following the next window or switching to monitor capture. This is not CUA video or model input.

On native Windows 11 x64 build 22621 at [combined source `59000ea`](https://github.com/DrGekoz/RustDive/tree/59000eab0d2839032dc63c44035ae39f1433bb72), an opt-in test used one WGC session on its own nonactivating Win32 window. All 20 independently painted markers arrived; paint-to-frame was 47.25 ms p50, 51.54 ms p95 and 51.65 ms max, with a deliberate 25 ms delay in each sample. The same test verified refusal after its pin was revoked. This checks native WGC, not foreground changes or the daemon delivery path. Eleven focused Frame Tap tests also passed, including stalled delivery and an idle subscriber disconnect.

The [first hosted production-IPC attempt](https://github.com/DrGekoz/RustDive/actions/runs/52963005469/artifacts/18328173606) read the wrong HUD status field, stopping before it opened a window. The [corrected attempt](https://github.com/DrGekoz/RustDive/actions/runs/52963292242/artifacts/18328926749) used the exact unsigned `996d85d` executable on Windows Server 2022 build 20348. It verified the actual daemon PID, visible HUD and exact owned foreground HWND. RustDive connected to the local tap but closed before the first frame; there was no capture benchmark through the pipe or switch result. The source path had required an already initialized HUD capture-exclusion result before its first WGC sample. No input was sent, no frames were retained and no Windows 11 release credit was recorded.

The [cold-start source correction](https://github.com/DrGekoz/RustDive/commit/e260f2498357a3e37f665d3642513b776d591a33) checks native exclusion on the overlay thread without hiding the HUD or using a monitor capture to obtain the check. A regression test verifies both native exclusion and a refusal without hiding if exclusion disappears; all 96 native overlay tests passed with Parakeet enabled. This does not prove that the previous hosted closure had no other cause. The [exact-source hosted rerun](https://github.com/DrGekoz/RustDive/actions/runs/52964547622) is separate evidence; do not count it as a pass before a complete delivery and revocation receipt.

## Windows package preview

The [combined Windows x64 preview](https://github.com/DrGekoz/RustDive/actions/runs/52962439136/artifacts/18330120678) was built in release profile at `59000eab0d2839032dc63c44035ae39f1433bb72`. Sign in to GitHub and unpack `rustdive-x86_64-pc-windows-msvc.zip` from the Actions artifact. The inner ZIP is 10,789,971 bytes (SHA-256 `fa79c66c868382051b88d9d3411952609d4cc8fae0f61e271a802ea4747ab532`); `RustDive.exe` is 26,306,048 bytes (SHA-256 `c6f8f34f68b83ddf9983ec1a252fb11efb05df99d9f3c72b8b0b85b47d41267a`). The extracted executable reported `rustdive 0.5.2`, used `RustDive.exe` in its help examples, and printed a headless MCP command bound to itself. All 17 license and notice files matched source. Seven draft input/refusal checks and four literal-validation checks passed against the extracted binary independently of the hosted workflow. The package predates the cold-start Frame Tap correction and does not certify production frame delivery, Terminal staging, physical microphone, or the 100-task release gate.

The [preceding optimized preview](https://github.com/DrGekoz/RustDive/actions/runs/52954755123/artifacts/18325049871) was built at `f69501e3f857699eb33d757ecaae992b2c368c30`. Its 10,766,856-byte ZIP had SHA-256 `fbaef554dfb096a4b941f613e11681dc817df6ccda08902088377a9883d4dae8`; its 26,247,168-byte executable had SHA-256 `af6e3f45294ea5d80e519f09fb3fe852487f206d903376c07636e57fd1714f4d`. It passed the same draft smoke counts, version, MCP path, and 17 notice checks. On Windows 11 build 22621 and RTX 3070, this exact extracted binary passed all 12 distinct Pi 1.11.0 → local Gemma 4 E4B-it → RustDive draft cases and all 12 timed repeats. Chain p50 was 2,334.63 ms, p95/max 2,505.43 ms; draft-only p50 was 299.05 ms, p95/max 354.65 ms. This benchmark passed context through stdin, used no window or terminal input, and earned no real-task acceptance credit.

### Earlier package and installer checks

The [Windows x64 package candidate](https://github.com/DrGekoz/RustDive/commit/6e4df99a918aae20b3f5ed14ce52161829dfbf7c) passed all 43 local CLI integration tests with `cargo test --locked --features parakeet --test cli_suite -- --test-threads=1`. The [first hosted build](https://github.com/DrGekoz/RustDive/actions/runs/52925678081) compiled but exceeded the 25 MiB limit and emitted no ZIP. The [verified unsigned preview run](https://github.com/DrGekoz/RustDive/actions/runs/52927545505) succeeded at `9a525644ff30f1bb7229348e1c26bbd0f265fcf5` using the preview-only 26 MiB allowance; the signed release cap is unchanged. A local rerun of the same CLI suite from that exact preview source also passed 43/43.

Download [rustdive-windows-x64-preview from GitHub Actions](https://github.com/DrGekoz/RustDive/actions/runs/52927545505/artifacts/18314947608) while signed in. Inside the Actions download, unpack `rustdive-x86_64-pc-windows-msvc.zip`. `RustDive.exe --version` returns `rustdive 0.5.2`. This is an unsigned preview, with no signed installer or GitHub Release. To rebuild on the same fork, run `gh workflow run release.yml --ref build/fork-preview-packaging -f windows_preview=true --repo DrGekoz/RustDive`.

The downloaded ZIP was 10,737,612 bytes (SHA-256 `c2428a8e0d1a8e28abb782324c945f7e7ba020cdaff317a97e47b950bfb53deb`). The contained executable was 26,109,440 bytes (SHA-256 `2259e0b7f04a8c8d111cf8589b59abc5441ec1c655d1af619452e224fe65f925`) and all 17 license/notice files matched source. The extracted executable gave the expected version and printed a headless MCP command pointing to itself. Both Windows installer copies downloaded this exact ZIP from a private loopback server, installed and ran the same executable, and left it intact on a deliberately bad checksum. This check did not start the GUI, use desktop input, or test a system-wide installation.
