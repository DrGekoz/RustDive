# Windows verification tools

Run these in a disposable, interactive Windows session. No account, key, model download, live microphone or external desktop data is needed for the draft smoke. The private test fixture never targets the user's current application.

```powershell
cargo build --locked --bins
py -3 tools/rustdive_windows_smoke.py --exe "$PWD/target/debug/deskdive.exe" --scratch "$env:LOCALAPPDATA/Temp" --draft-only --draft-samples 20
```

To try the owner/fallback wiring, omit `--draft-only` and pass `--cua` with an absolute path to a vetted CUA Driver. The script refuses a resident owner through `mcp --standalone` and fails before requesting any desktop action unless the native observer and Windows agree on the target fixture's exact window. If Windows denies foreground, this test is not a pass. The protocol fixture never takes an API key.

The narrow driver witness works without foreground ownership. It creates its own Win32 window and requires an independent `WM_COMMAND` for the exact control after the real driver invokes it. The deterministic chooser is not a model-quality test.

```powershell
$env:RUSTDIVE_CUA_DRIVER = 'C:/tools/cua-driver.exe'
$env:RUSTDIVE_SMOKE_PYTHON = 'C:/tools/python.exe'
cargo test --locked --lib cua_owned_win32_button -- --ignored --nocapture
```

The local Parakeet fixture accepts a real 16 kHz mono PCM16 WAV. Specify its expected transcript to require validation of both the final and a two-word interim. Model loading and decoding are measured separately.

```powershell
$env:RUSTDIVE_PARAKEET_MODEL = 'C:/models/parakeet-unified-en-0.6b-Q8_0.gguf'
$env:RUSTDIVE_PARAKEET_WAV = 'C:/tests/fixed-phrase.wav'
$env:RUSTDIVE_PARAKEET_EXPECTED = 'Please highlight the Zoom button'
cargo test --locked --features parakeet --lib parakeet_wav_stream -- --ignored --nocapture
```

See [release acceptance](../docs/rustdive-acceptance.md). None of these diagnostics counts toward the 100 distinct real application tasks. The inherited read-only capture benchmark is separate, as are Rust unit and protocol tests.
