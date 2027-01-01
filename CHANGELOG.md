# Changelog

## Unreleased

- Forked DeskDive directly at `68349a83f7df0d822dd96dd9ac20d9a7d2ed553c`; retained its native CLI, HUD, desktop backends, action ownership, and license.
- Added RustDive Windows branding, a blood-drop keycap executable icon, and a compact indicator with transient annotation captions.
- Added a Windows background-click fallback using the CUA Driver and bounded loopback SystemOne choice. Only a current native target miss can enter this route; it does not retry uncertain input.
- Added a Windows-only opt-in to JevDive's hosted TypeSafe System One API (`jev-latest`) for that same bounded fallback. Loopback remains the default; the hosted choice receives only the requested allowlisted label and matched native role, with no change to input authorization.
- Added a text-only draft-preview command with explicit remote approval, without typing or submitting anything.
- Added opt-in local Parakeet streaming and a read-only two-word preparation hook.
- Propagated cancellation from Parakeet's two-word preparation to the Windows capture worker without retiring other capture requests.
- Added an opt-in Windows Frame Tap source that pins one explicitly allowlisted foreground window to a persistent Windows Graphics Capture session. It ends on a failed pin or protection check and never falls back to a monitor.
- CLI examples use the invoked executable name, so examples match both source builds and the Windows ZIP. Version output and existing MCP registration names are unchanged.
- Added Windows smoke witnesses and an acceptance contract. See the README for verified results and outstanding release gates.
- Added a 12-case local-model draft benchmark with independent acceptance and timed reruns. The report retains unsuccessful cases and distinguishes model output from transport failures.
- Added a live Kev/Win32 adapter witness and published separate acceptance and repeated delivery timings. Native owner routing remains a separate acceptance gate.
- Added explicit UTF-8 stdin for draft context, with the same 48 KiB size limit as files. The draft still cannot type or submit, and invalid input cannot reach the provider.
- Added `draft --for-staging --json`: opt-in validation preserves one literal printable ASCII line and refuses line breaks or control characters. It does not bind a terminal pane or authorize input.
- Added an opt-in Pi 1.11.0 extension that reads only the latest completed reply from its own session and uses a local RustDive draft provider. Review can stage one literal line in the same editor without sending it. Editing during composition cancels the pending draft.
- Added an opt-in Hermes gateway draft plugin and pinned Ink compatibility patch. Only a mouse-selected local Ink composer can stage a validated literal from the latest completed reply; a separate mouse confirmation is required for submission. The plugin has no send RPC or history enumeration.
- Added an opt-in Win32 hardware check that verifies two independently painted frames through one capture session bound to an owned window. It does not enable continuous capture in the product.
- Added an explicit-pipe mode to the draft benchmark and published the independently checked pass counts and missing diagnostic identifiers.
- Defined the 100 real-application acceptance cases and added an evidence gate that refuses timed results until every case is accepted. Added a Windows input-desktop capability check; it is not a task run.
- Added Windows Opera GX launch and focus identity checks and Edge-equivalent native browser shortcuts. The separate GX parity plan tracks the same scenarios without changing the 100-task release gate.

For releases before the fork, see [DeskDive upstream](https://github.com/lymvista/DeskDive/releases).
