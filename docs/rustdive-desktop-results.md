# Real desktop evidence

The 100-task release gate is open. There is no whole-corpus pass rate or timing result.

## RD-083: Edge back navigation

[Passed on GitHub's isolated Windows Server 2022 desktop](https://github.com/DrGekoz/RustDive/actions/runs/52913395716) (Windows build 20348, RustDive commit `6f883013ceb8823a7454b751bb72e5ef0387bda9`). Run the `RustDive desktop host preflight` workflow with `edge_pilot=true` on `bench/windows-owner-smoke`. The two-page site was served only on loopback and Edge used a disposable profile. Exact Edge package version was not recorded.

| Stage | RustDive action | Independent browser observation |
| --- | --- | --- |
| Starting page | None | First page URL and visible heading matched; the link had focus. |
| Follow link | Enter | Second page URL and visible heading matched. |
| Return | Alt+Left | First page URL and visible heading matched again. |

The run bound both actions to the same owned foreground Edge window and recorded successful standalone MCP replies. A separate browser-side receipt agreed at each stage. Both actions used the native backend. The runner confirmed cleanup of the owned browser process tree. The earlier UI Automation witness timed out before any input ([failed first pilot](https://github.com/DrGekoz/RustDive/actions/runs/52912133227)); the successful retry used browser-side receipts and an initial no-input preflight. This was an untimed real application pilot. It is not Windows 11 evidence and was not submitted as a full acceptance result to the release gate.

## Native miss to CUA: separate fixture measurement

[Passed on the isolated Windows Server 2022 desktop](https://github.com/DrGekoz/RustDive/actions/runs/52912405063) at `257b8b73b153003eebeac9cabe5866b2015052ad`, with CUA Driver 0.84.0 and a deterministic loopback chooser. One Win32 `WM_COMMAND` arrived at the exact fixture control after a native miss. From the action request, the independent control received the click in 206.1285 ms and the MCP reply arrived in 387.8607 ms. This was one fixture sample, not an application task, a latency distribution, or a live Kev run.
