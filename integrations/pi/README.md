# Review an unsent RustDive draft in Pi

`rustdive-draft.ts` is an opt-in extension for interactive Pi 1.11.0. It uses the most recent completed assistant reply in the current Pi branch, not terminal scrollback, a screenshot, the conversation transcript, or any other window. It sends only that rendered text and the instruction you supply to your explicitly selected local OpenAI-compatible composer through `RustDive.exe draft`.

Start your own loopback composer, then set these variables only for the Pi session that will load the extension. Use the actual model ID the local composer serves. No changes are needed to Pi's global settings.

```powershell
$env:RUSTDIVE_PI_EXE = 'C:\path\to\RustDive.exe'
$env:RUSTDIVE_PI_ENDPOINT = 'http://127.0.0.1:8081/v1'
$env:RUSTDIVE_PI_MODEL = 'your-local-model-id'
pi --extension C:\path\to\RustDive\integrations\pi\rustdive-draft.ts
```

After Pi has replied, enter `/rustdive-draft Ask for a focused regression test`. Check the resulting preview and choose **Stage in Pi editor** to place the proposed line in the same editor, or leave it empty. Nothing submits it for you. The normal Pi editor remains editable. Typing during generation, switching branches or sessions, or an unavailable/changed/custom editor discards the pending result. Only one printable ASCII line of up to 4,096 characters can be staged. Neither the extension nor its companion draft process uses tools, the clipboard, synthesized keystrokes, or remote drafting. The exact instruction is passed as a local process argument; do not put credentials in it.

## Windows smoke

`tools/rustdive_pi_editor_smoke.py` takes absolute paths to the packaged RustDive executable, Node, the Pi CLI JavaScript entry point and this extension, plus an existing private scratch directory and a new report path directly inside it. It needs Python 3.11 and `pywinpty`. It creates an isolated ConPTY session with a deterministic loopback responder; it does not open Windows Terminal or use an existing session. The [redacted Windows 11 receipt](../../docs/evidence/rustdive-pi-editor-22621.json) verifies the exact completed Pi output, multiline refusal, preservation of user input during a pending draft, no write from the default review choice, exact staged editor text with a separate edit witness, and no second Pi model request. This pilot is not a model benchmark or part of the 100-task release corpus.
