# RustDive acceptance contract

RustDive is a direct fork of DeskDive. Keep upstream's platform, control, capture, presentation, policy, test and CLI architecture. Do not reuse code from JevDive. Windows ships first; no Windows result implies a macOS or Linux pass.

## Authority

- The native DeskDive motor runs first. CUA jev-use may select and execute a single background click only after a specific, pre-dispatch native target miss. Two executors never share an input attempt. The owner must bind the same application, window, hit target and grant before external dispatch; a stale, denied, cancelled or uncertain action is final and cannot fall through to another executor.
- CUA supplies the exact observation and acts; the caller owns complete candidate actions. Local Jev-compatible selection returns one immutable ID and cannot provide a tool, arguments or coordinates. Verify through a new application observation rather than the selector or the driver acknowledgment. Published live screen support requires a true tested active-window feed; screenshots are not continuous video.
- Only recognized word two may begin speculative read-only observation/planning. Starting input requires final intent, a fresh target, and the normal guards. Stop, hardware takeover and review must release independently of model inference.
- Parakeet Unified EN 0.6B streaming is local and is the RustDive speech target. Keep upstream-compatible configurations without using them as silent fallback. No recording or sending raw audio, screenshots, or video by default. No implicit hosted model use. Persistent instructions are local; session text is not retained by default.
- Compose-only providers are isolated from tools and surfaces. Cloud drafting needs explicit per-request consent for the exact text. The active agent output and user instruction produce literal draft text, never a tool message. Bind it to the same editable field before insertion. Sending, Enter, publishing and deletion are outside the draft operation; they require explicit physical review. In a terminal, a newline may itself execute a command.
- Click-through annotations carry guidance and replies. Keep the small blood-drop state orb, transient typed input and trusted review/stop controls. The selected app stays focused unless the user requests a switch or opens the editor. The new icon is an original keycap with a drop.

## Release acceptance

1. Build and run the untouched upstream revision, then build the fork and re-run the same baseline checks.
2. Use a controlled, independently verified real Windows target for native and CUA paths; include a failed native-grounding case, stale target, uncertainty, physical takeover, app switch and no double dispatch. Tests must never send input to an unrelated app.
3. Check both word-two readiness and final speech against the exact model; verify overlay click-through, focus and clearing. Compare retained settings and data egress against their defaults.
4. Pass 100 distinct real application tasks on Windows before timing those same tasks. Include prompt enhancement from actual agent output, staged/no-submit typing, annotation-only guidance and varied real desktop work. Safety regressions and simulated cases do not count toward the 100. Publish only observed milliseconds, surfaced with test environment and method, and include all missing/failed cases if the release gate isn't met.
5. Public source can be pushed to the authorized fork after source/secret checks. Do not mark a desktop release complete without the acceptance run. Upstream license and attribution are preserved.
