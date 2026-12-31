# RustDive: owned Win32 CUA adapter benchmark

This benchmark used Windows 11, CUA Driver `0.84.0`, and Kev-0.8B on local CUDA (RTX 3070). The Kev checkpoint was `jaredpalmer/kev-0.8b` at `bf75a6a8848ea6960ff2ed108d9ed44c2941174f`, served offline over loopback as `kev-latest`. The Parakeet-enabled Rust test executable's SHA-256 was `2a66ea66ab886d568648a34a1ce1f06ca8cbdd63b6037e7bd869760b019c748a`. Model readiness took 10,526.52 ms and is excluded from per-action timing.

The two acceptance cases ran before the timed reruns. Each run created two separate background Win32 fixture windows, used the genuine CUA adapter and local model, and verified one matching `WM_COMMAND` for each exact button. There were no additional fixture events within the 350 ms duplicate check. The app's owner and native-miss route are not part of this test. No live user app or cursor input was used. These are two fixture controls, not 20 distinct desktop tasks.

`Choice` includes the initial CUA observation and model response. `Receipt` measures from before the initial observation until reading the independent fixture receipt. It includes live choice, fresh pre-dispatch observation and background invoke; post-dispatch observation must also succeed, but is not the timing endpoint. All values are in milliseconds. Acceptance is excluded from the warm summary.

| Run | Zoom in choice | Zoom in receipt | Zoom out choice | Zoom out receipt |
| --- | ---: | ---: | ---: | ---: |
| Acceptance | 496.42 | 538.39 | 196.59 | 236.95 |
| 1 | 148.25 | 188.43 | 146.04 | 188.05 |
| 2 | 147.89 | 186.89 | 151.30 | 191.41 |
| 3 | 146.23 | 189.03 | 152.29 | 192.63 |
| 4 | 152.20 | 192.53 | 142.83 | 182.57 |
| 5 | 151.80 | 190.92 | 143.86 | 184.37 |
| 6 | 148.90 | 189.06 | 147.17 | 187.71 |
| 7 | 157.06 | 200.11 | 142.72 | 180.91 |
| 8 | 153.55 | 194.14 | 144.17 | 185.39 |
| 9 | 149.70 | 188.83 | 145.90 | 186.17 |
| 10 | 149.53 | 189.77 | 144.57 | 184.64 |

**Result:** 2/2 acceptance effects and 20/20 timed effects. Timed receipt p50 188.43 ms, p95 194.14 ms, max 200.11 ms. Quantiles use nearest rank on unrounded measurements.

See the [verification tools](../tools/README.md) for the exact opt-in test and the [release acceptance contract](rustdive-acceptance.md) for the separate owner and real Windows application gates.
