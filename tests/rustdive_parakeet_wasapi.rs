//! Device-to-decoder smoke. Run only through tools/rustdive_parakeet_wasapi_smoke.py.
#![cfg(all(target_os = "windows", feature = "parakeet"))]

use std::fs;
use std::io;
use std::path::PathBuf;
use std::sync::{Arc, Mutex};
use std::time::Duration;

use deskdive::audio::{list_microphones, platform_audio_with_microphone};
use deskdive::control::ControlConfig;
use deskdive::models::{Ctx, SpeechEvent, speech};
use futures::StreamExt;
use serde::Deserialize;
use serde_json::json;
use tokio::time::{Instant, timeout};

const CAPTURE: &str = "CABLE Output (VB-Audio Virtual Cable)";
const QUIET_FRAMES: usize = 20;
const SIGNAL_TIMEOUT_FRAMES: usize = 300; // Six seconds of real 20 ms capture packets.
const TEST: &str = "owned_vb_cable_reaches_live_parakeet";

#[derive(Deserialize)]
struct Admission {
    token: String,
    capture_id: String,
}

#[derive(Default)]
struct Observed {
    quiet_frames: usize,
    quiet_peak: u16,
    released_frames: usize,
    signal: Option<Instant>,
    failure: Option<&'static str>,
    released: bool,
}

fn required_path(var: &str) -> io::Result<PathBuf> {
    let path = PathBuf::from(
        std::env::var_os(var)
            .ok_or_else(|| io::Error::other("controller admission is required"))?,
    );
    if !path.is_absolute() {
        return Err(io::Error::other("controller paths must be absolute"));
    }
    Ok(path)
}

fn words(text: &str) -> Vec<String> {
    text.split(|c: char| !c.is_ascii_alphanumeric())
        .filter(|part| !part.is_empty())
        .map(str::to_ascii_lowercase)
        .collect()
}

#[tokio::test]
#[ignore = "requires controller admission, local model and an idle non-default virtual cable"]
async fn owned_vb_cable_reaches_live_parakeet() -> Result<(), Box<dyn std::error::Error>> {
    let root = required_path("RUSTDIVE_VBCABLE_RUN_DIR")?;
    let model = required_path("RUSTDIVE_PARAKEET_MODEL")?;
    let token = std::env::var("RUSTDIVE_VBCABLE_TOKEN")?;
    let admission: Admission = serde_json::from_slice(&fs::read(root.join("admission.json"))?)?;
    assert!(
        token.len() == 32
            && token
                .bytes()
                .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
    );
    assert!(token == admission.token && admission.capture_id.starts_with("wasapi:"));
    let devices = list_microphones().await?;
    assert_eq!(devices.iter().filter(|d| d.name == CAPTURE).count(), 1);
    assert!(
        devices
            .iter()
            .any(|d| d.name == CAPTURE && d.id == admission.capture_id)
    );

    let recognizer = speech::local_parakeet(&model)?;
    let audio = platform_audio_with_microphone(Some(&admission.capture_id), None).await?;
    assert!(audio.active_devices().0.as_deref() == Some(admission.capture_id.as_str()));
    let stats = Arc::new(Mutex::new(Observed::default()));
    let data = stats.clone();
    let marker_token = token.clone();
    let pcm = audio.capture_timed_16k().map(move |packet| {
        let mut state = data.lock().expect("capture counters poisoned");
        let checked = || {
            let packet = packet.map_err(|_| "native capture returned an error")?;
            if packet.interval.sample_rate_hz != 16_000 || packet.samples.len() != 320 {
                return Err("unexpected native capture packet format");
            }
            let peak = packet.samples.iter().map(|x| x.unsigned_abs()).max().unwrap_or(0);
            if !state.released && state.quiet_frames >= QUIET_FRAMES {
                state.released = root.join("release").is_file();
            }
            if !state.released {
                if peak > 128 {
                    return Err("unexpected signal before controller release");
                }
                if state.quiet_frames < QUIET_FRAMES {
                    state.quiet_peak = state.quiet_peak.max(peak);
                    state.quiet_frames += 1;
                    if state.quiet_frames == QUIET_FRAMES {
                        let ready = json!({"token": marker_token, "pid": std::process::id(), "quiet_frames": state.quiet_frames, "quiet_peak": state.quiet_peak, "input_rate_hz": 16000});
                        fs::write(root.join("ready.partial"), ready.to_string()).map_err(|_| "write readiness marker")?;
                        fs::rename(root.join("ready.partial"), root.join("ready.json")).map_err(|_| "publish readiness marker")?;
                    }
                }
            } else if state.signal.is_none() {
                state.released_frames += 1;
                if peak >= 560 {
                    state.signal = Some(Instant::now());
                } else if state.released_frames >= SIGNAL_TIMEOUT_FRAMES {
                    return Err("no qualifying signal in six seconds of released capture");
                }
            }
            Ok(packet.samples)
        };
        match checked() {
            Ok(samples) => Some(samples),
            Err(reason) => {
                state.failure = Some(reason);
                None
            }
        }
    })
    .take_while(|samples| futures::future::ready(samples.is_some()))
    .map(Option::unwrap)
    .boxed();

    let mut config = ControlConfig {
        wake_enabled: false,
        ..ControlConfig::default()
    };
    config.companion.voice_gate = false;
    let ctx = Ctx {
        budget: None,
        memory: Default::default(),
        task_kind: config.task_kind,
        command_origin: None,
        session_id: TEST.into(),
        generation_id: 1,
        deadline: Instant::now() + Duration::from_secs(30),
        cancellation_token: Default::default(),
    };
    let cancel = ctx.cancellation_token.clone();
    let mut voice = speech::open_controlled(recognizer.as_ref(), ctx, pcm, &config);
    let expected = ["please", "highlight", "the", "zoom", "button"];
    let outcome = timeout(Duration::from_secs(22), async {
        let mut started = false;
        let mut partial_at = None;
        let mut final_at = None;
        let mut partial_count = 0;
        while let Some(event) = voice.next().await {
            match event.map_err(|_| "speech adapter returned an error")? {
                SpeechEvent::SpeechStarted if !started => started = true,
                SpeechEvent::Partial(text) if started && final_at.is_none() => {
                    partial_count += 1;
                    let prefix = words(&text);
                    if prefix.starts_with(&["please".into(), "highlight".into()]) {
                        partial_at.get_or_insert_with(Instant::now);
                    }
                }
                SpeechEvent::Final(text) if started && final_at.is_none() => {
                    if words(&text) != expected {
                        return Err("final text did not match fixture");
                    }
                    final_at = Some(Instant::now());
                }
                SpeechEvent::SpeechEnded => {
                    return final_at
                        .map(|end| (partial_at, end, partial_count))
                        .ok_or("speech ended before an exact final");
                }
                _ => return Err("unexpected speech event ordering"),
            }
        }
        Err("speech event stream ended before a verified final")
    })
    .await;
    cancel.cancel();
    drop(voice);
    let state = stats.lock().expect("capture counters poisoned");
    if let Some(reason) = state.failure {
        return Err(io::Error::other(reason).into());
    }
    let (partial_at, final_at, partial_count) = outcome
        .map_err(|_| io::Error::other("speech test timed out"))?
        .map_err(io::Error::other)?;
    let signal = state
        .signal
        .ok_or_else(|| io::Error::other("no qualifying signal after release"))?;
    let partial_at = partial_at
        .ok_or_else(|| io::Error::other("two-word partial missing before exact final"))?;
    assert!(signal <= partial_at && partial_at <= final_at);
    println!(
        "RUSTDIVE_VBCABLE {}",
        json!({"token": token, "first_two_words_ms": (partial_at - signal).as_millis() as u64, "exact_final_ms": (final_at - signal).as_millis() as u64, "partial_count": partial_count, "exact_final": true, "speech_ended": true})
    );
    Ok(())
}
