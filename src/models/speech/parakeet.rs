//! Streaming core for the local Parakeet lane.
//!
//! This core must run on a blocking worker, not on a Tokio executor thread.
//! The caller owns capture gating, utterance segmentation and cancellation.
//! In particular, never invoke `finish` for a revoked or truncated utterance.
use std::path::Path;
use transcribe_cpp::{
    Backend, CancelToken, Model, ModelOptions, ParakeetBufferedStreamOptions, RunOptions, Session,
    StreamExtension, StreamOptions,
};

mod live;
pub(in crate::models) use live::Local;

const MAX_SAMPLES: usize = 16_000 * 30;
const MAX_FEED_SAMPLES: usize = 16_000;

pub(super) struct LocalModel(Model);

impl LocalModel {
    pub(super) fn load(path: &Path) -> Result<Self, String> {
        if !path.is_file() {
            return Err("Parakeet model path is not a file".into());
        }
        let options = ModelOptions {
            backend: Backend::Cpu,
            ..Default::default()
        };
        let model = Model::load_with(path, &options).map_err(|e| e.to_string())?;
        if !model
            .capabilities()
            .map_err(|e| e.to_string())?
            .supports_streaming
        {
            return Err("Selected model does not support streaming".into());
        }
        Ok(Self(model))
    }

    pub(super) fn session(&self, cancel: &CancelToken) -> Result<Session, String> {
        let mut session = self.0.session().map_err(|e| e.to_string())?;
        session.set_cancel_token(cancel);
        Ok(session)
    }
}

/// Feed a bounded utterance through the upstream streaming API. `next` blocks
/// until a frame arrives, EOF finalizes; it must return Err on cancellation,
/// gate revocation, overflow or any other incomplete input. `partial` receives
/// the current full hypothesis, not incremental deltas. The cancel token must
/// also be cancelled by the owner when a blocking native feed is in flight.
pub(super) fn stream_utterance(
    session: &mut Session,
    cancel: &CancelToken,
    mut next: impl FnMut() -> Result<Option<Vec<i16>>, String>,
    mut partial: impl FnMut(String) -> Result<(), String>,
) -> Result<String, String> {
    let options = StreamOptions {
        family: Some(StreamExtension::ParakeetBuffered(
            ParakeetBufferedStreamOptions {
                left_ms: Some(5600),
                chunk_ms: Some(80),
                right_ms: Some(80),
            },
        )),
        ..Default::default()
    };
    let mut stream = session
        .stream(&RunOptions::default(), &options)
        .map_err(|e| e.to_string())?;
    let mut total = 0usize;
    loop {
        if cancel.is_cancelled() {
            return Err("Cancelled".into());
        }
        let Some(frame) = next()? else { break };
        total = total
            .checked_add(frame.len())
            .ok_or("Audio length overflow")?;
        if total > MAX_SAMPLES || frame.len() > MAX_FEED_SAMPLES {
            return Err("Utterance exceeded audio limit".into());
        }
        let audio: Vec<f32> = frame
            .iter()
            .map(|&sample| f32::from(sample) / 32768.0)
            .collect();
        let update = stream.feed(&audio).map_err(|e| e.to_string())?;
        if cancel.is_cancelled() {
            return Err("Cancelled".into());
        }
        if update.result_changed {
            partial(stream.text().full)?;
        }
    }
    if cancel.is_cancelled() {
        return Err("Cancelled".into());
    }
    let update = stream.finalize().map_err(|e| e.to_string())?;
    if cancel.is_cancelled() || !update.is_final {
        return Err("Stream did not safely finish".into());
    }
    Ok(stream.text().full)
}

#[cfg(test)]
mod tests {
    use crate::models::speech::has_two_words;
    #[test]
    fn meaningful_words_not_punctuation() {
        assert!(!has_two_words("one ..."));
        assert!(!has_two_words("..."));
        assert!(has_two_words("open, browser"));
        assert!(has_two_words("open 2"));
        assert!(has_two_words("你好 世界"));
    }
}

// Developer-only WAV entrypoint. No HTTP clients or remote fallbacks are used.
// Set RUSTDIVE_PARAKEET_MODEL and RUSTDIVE_PARAKEET_WAV, then run:
// cargo test --features parakeet parakeet_wav_stream -- --ignored --nocapture
#[cfg(test)]
mod wav_entrypoint {
    use super::*;
    use serde::Serialize;

    #[derive(Serialize)]
    #[serde(tag = "type", rename_all = "snake_case")]
    enum Transcript {
        Interim { text: String },
        Final { text: String },
    }

    fn read_wav(path: &Path) -> Result<Vec<i16>, String> {
        let bytes = std::fs::read(path).map_err(|e| e.to_string())?;
        if bytes.len() < 12 || &bytes[..4] != b"RIFF" || &bytes[8..12] != b"WAVE" {
            return Err("Expected RIFF/WAVE".into());
        }
        let declared = u32::from_le_bytes(bytes[4..8].try_into().unwrap()) as usize;
        let end = declared.checked_add(8).ok_or("Invalid RIFF length")?;
        if end != bytes.len() {
            return Err("Truncated or trailing RIFF data".into());
        }
        let mut offset = 12usize;
        let mut format_ok = false;
        let mut data: Option<&[u8]> = None;
        while offset < end {
            if end - offset < 8 {
                return Err("Truncated WAV chunk".into());
            }
            let id = &bytes[offset..offset + 4];
            let len =
                u32::from_le_bytes(bytes[offset + 4..offset + 8].try_into().unwrap()) as usize;
            let start = offset + 8;
            let stop = start.checked_add(len).ok_or("Invalid WAV chunk")?;
            if stop > end {
                return Err("Truncated WAV chunk".into());
            }
            if id == b"fmt " {
                if format_ok || len < 16 {
                    return Err("Invalid or repeated WAV format".into());
                }
                let f = &bytes[start..stop];
                let u16at = |n| u16::from_le_bytes([f[n], f[n + 1]]);
                let u32at = |n| u32::from_le_bytes([f[n], f[n + 1], f[n + 2], f[n + 3]]);
                if u16at(0) != 1
                    || u16at(2) != 1
                    || u32at(4) != 16_000
                    || u16at(12) != 2
                    || u16at(14) != 16
                {
                    return Err("WAV must be 16 kHz mono PCM16".into());
                }
                format_ok = true;
            } else if id == b"data" && data.replace(&bytes[start..stop]).is_some() {
                return Err("Repeated WAV data".into());
            }
            offset = stop.checked_add(len % 2).ok_or("Invalid WAV padding")?;
            if offset > end {
                return Err("Truncated WAV padding".into());
            }
        }
        let data = data.ok_or("Missing WAV data")?;
        if !format_ok || data.is_empty() || data.len() % 2 != 0 || data.len() / 2 > MAX_SAMPLES {
            return Err("Invalid WAV format or duration (maximum 30 seconds)".into());
        }
        Ok(data
            .as_chunks::<2>()
            .0
            .iter()
            .copied()
            .map(i16::from_le_bytes)
            .collect())
    }

    #[test]
    #[ignore = "requires a local Parakeet GGUF and a 16 kHz mono PCM16 WAV"]
    fn parakeet_wav_stream() -> Result<(), String> {
        let started = std::time::Instant::now();
        let model_path = std::env::var_os("RUSTDIVE_PARAKEET_MODEL")
            .ok_or("RUSTDIVE_PARAKEET_MODEL is required")?;
        let wav_path =
            std::env::var_os("RUSTDIVE_PARAKEET_WAV").ok_or("RUSTDIVE_PARAKEET_WAV is required")?;
        let pcm = read_wav(Path::new(&wav_path))?;
        let model = LocalModel::load(Path::new(&model_path))?;
        let model_load_ms = started.elapsed().as_secs_f64() * 1_000.;
        let cancel = CancelToken::new();
        let mut session = model.session(&cancel)?;
        let mut chunks = pcm.chunks(1280);
        let fed = std::cell::Cell::new(0usize);
        let mut two_at = None;
        let stream_started = std::time::Instant::now();
        let text = stream_utterance(
            &mut session,
            &cancel,
            || {
                Ok(chunks.next().map(|c| {
                    fed.set(fed.get() + c.len());
                    c.to_vec()
                }))
            },
            |text| {
                if two_at.is_none() && crate::models::speech::has_two_words(&text) {
                    two_at = Some((
                        fed.get() as f64 / 16.,
                        stream_started.elapsed().as_secs_f64() * 1_000.,
                    ));
                }
                println!(
                    "{}",
                    serde_json::to_string(&Transcript::Interim { text })
                        .map_err(|e| e.to_string())?
                );
                Ok(())
            },
        )?;
        let decode_ms = stream_started.elapsed().as_secs_f64() * 1_000.;
        if let Ok(expected) = std::env::var("RUSTDIVE_PARAKEET_EXPECTED") {
            let normalize = |s: &str| {
                s.split_whitespace()
                    .map(|word| {
                        word.trim_matches(|c: char| !c.is_alphanumeric())
                            .to_ascii_lowercase()
                    })
                    .collect::<Vec<_>>()
                    .join(" ")
            };
            assert_eq!(normalize(&text), normalize(&expected));
            assert!(two_at.is_some(), "no interim with two recognized words");
        }
        println!(
            "{}",
            serde_json::to_string(&Transcript::Final { text }).map_err(|e| e.to_string())?
        );
        println!(
            "{}",
            serde_json::json!({"case":"parakeet-wav-stream", "model_load_ms":model_load_ms,
            "decode_ms":decode_ms, "audio_ms":pcm.len() as f64 / 16., "first_two_words":two_at})
        );
        Ok(())
    }
}
