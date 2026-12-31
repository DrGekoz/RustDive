//! In-process local microphone adapter. The owner still decides whether a
//! complete utterance is actionable. No HTTP transport or PCM forwarding.
use std::path::{Path, PathBuf};
use std::sync::{Arc, OnceLock};
use std::time::Duration;

use futures::StreamExt;
use tokio::sync::{mpsc, watch};

use super::{CancelToken, LocalModel, MAX_FEED_SAMPLES, MAX_SAMPLES, stream_utterance};
use crate::models::brain::transport::output;
use crate::models::speech::{
    capture,
    keyword::{Gate, open_epoch},
};
use crate::models::{Ctx, Input, ModelError, Output, Pcm, Speech, SpeechEvent};

const FRAME: usize = 320;
const PREROLL: usize = 16_000 / 5;

pub(in crate::models) struct Local {
    model: Arc<Source>,
}

struct Source {
    path: PathBuf,
    model: OnceLock<Result<LocalModel, String>>,
}

impl Local {
    pub(in crate::models) fn new(path: &Path) -> Result<Self, ModelError> {
        if !path.is_absolute() || !path.is_file() {
            return Err(ModelError::Config(
                "Parakeet requires an absolute GGUF file path".into(),
            ));
        }
        Ok(Self {
            model: Arc::new(Source {
                path: path.to_owned(),
                model: OnceLock::new(),
            }),
        })
    }
}

type Out = (Option<u64>, SpeechEvent);

impl Speech for Local {
    fn open(&self, ctx: Ctx, pcm: Input<Pcm>) -> Output<SpeechEvent> {
        let model = self.model.clone();
        capture(ctx, pcm, true, move |ctx, pcm, policy| {
            let gate = policy.as_ref().and_then(|p| p.gate.clone());
            let visibility = gate.clone();
            let min_speech = policy
                .as_ref()
                .map_or(1_600, |p| p.minimum)
                .clamp(640, 4_800);
            let min_silence = policy
                .as_ref()
                .map_or(8_000, |p| p.silence)
                .clamp(4_800, 24_000);
            // Recheck queued partials and finals immediately before yielding to
            // the owner, not just once before slow native inference starts.
            output(ctx, move |events| {
                run(model, pcm, gate, min_speech, min_silence, events)
            })
            .filter_map(move |event| {
                std::future::ready(match event {
                    Ok((Some(epoch), text)) if open_epoch(visibility.as_ref()) == Some(epoch) => {
                        Some(Ok(text))
                    }
                    Ok((None, SpeechEvent::SpeechEnded)) => Some(Ok(SpeechEvent::SpeechEnded)),
                    Ok(_) => None,
                    Err(e) => Some(Err(e)),
                })
            })
            .boxed()
        })
    }
}

enum Frame {
    Pcm(Pcm),
    Finish,
}

enum Decoded {
    Partial(String),
    Done(Result<String, String>),
}

struct Job {
    input: mpsc::Sender<Frame>,
    cancel: CancelToken,
    samples: usize,
    voiced: usize,
    silence: usize,
    finishing: bool,
}

impl Drop for Job {
    fn drop(&mut self) {
        self.cancel.cancel();
    }
}

impl Job {
    fn spawn(model: Arc<Source>, events: mpsc::Sender<(u64, Decoded)>, id: u64) -> Self {
        let (input, mut frames) = mpsc::channel(100); // Two seconds max unconsumed PCM.
        let cancel = CancelToken::new();
        let worker_cancel = cancel.clone();
        tokio::task::spawn_blocking(move || {
            let result = (|| {
                let model = model
                    .model
                    .get_or_init(|| LocalModel::load(&model.path))
                    .as_ref()
                    .map_err(Clone::clone)?;
                let mut session = model.session(&worker_cancel)?;
                stream_utterance(
                    &mut session,
                    &worker_cancel,
                    || match frames.blocking_recv() {
                        Some(Frame::Pcm(frame)) => Ok(Some(frame)),
                        Some(Frame::Finish) => Ok(None),
                        None => Err("Capture closed before utterance ended".into()),
                    },
                    |text| {
                        events
                            .try_send((id, Decoded::Partial(text)))
                            .map_err(|_| "Partial queue closed or full".to_owned())
                    },
                )
            })();
            if !worker_cancel.is_cancelled() {
                let _ = events.blocking_send((id, Decoded::Done(result)));
            }
        });
        Self {
            input,
            cancel,
            samples: 0,
            voiced: 0,
            silence: 0,
            finishing: false,
        }
    }

    fn feed(&mut self, frame: Pcm, voiced: bool) -> Result<(), ModelError> {
        self.samples += frame.len();
        if self.samples > MAX_SAMPLES {
            return Err(ModelError::Unavailable(
                "Parakeet utterance exceeded 30 seconds; dropped".into(),
            ));
        }
        if voiced {
            self.voiced += frame.len();
            self.silence = 0;
        } else {
            self.silence += frame.len();
        }
        self.input.try_send(Frame::Pcm(frame)).map_err(|_| {
            ModelError::Unavailable("Local Parakeet input overran; utterance dropped".into())
        })
    }
}

fn voiced(frame: &[i16]) -> bool {
    // Local conservative energy VAD; short spurts never finalize a command.
    frame.iter().filter(|x| x.unsigned_abs() >= 560).count() >= frame.len() / 16
}

async fn run(
    source: Arc<Source>,
    mut pcm: Input<Pcm>,
    gate: Option<watch::Receiver<Gate>>,
    min_speech: usize,
    min_silence: usize,
    events: crate::models::brain::transport::Events<Out>,
) -> Result<(), ModelError> {
    let (decoded, mut replies) = mpsc::channel(24);
    let mut job: Option<Job> = None;
    let mut id = 0_u64;
    let mut epoch = open_epoch(gate.as_ref());
    let mut recent = Vec::<Pcm>::with_capacity(PREROLL / FRAME);
    let mut pending = Vec::<i16>::with_capacity(FRAME);
    let mut tick = tokio::time::interval(Duration::from_millis(20));
    tick.set_missed_tick_behavior(tokio::time::MissedTickBehavior::Skip);
    // Model warm-up is independent of audio and does not acquire desktop authority.
    let warm = source.clone();
    tokio::task::spawn_blocking(move || {
        let _ = warm.model.get_or_init(|| LocalModel::load(&warm.path));
    });
    loop {
        let next_epoch = open_epoch(gate.as_ref());
        if next_epoch != epoch {
            if job.take().is_some() {
                events.emit((None, SpeechEvent::SpeechEnded)).await?;
            }
            recent.clear();
            pending.clear();
            epoch = next_epoch;
        }
        tokio::select! {
            biased;
            // Wake even when the gated microphone forwards no additional PCM.
            _ = tick.tick() => {},
            Some((seq, reply)) = replies.recv() => {
                if seq != id || job.is_none() || epoch.is_none() || open_epoch(gate.as_ref()) != epoch {
                    continue;
                }
                match reply {
                    Decoded::Partial(text) if !text.is_empty() => events.emit((epoch, SpeechEvent::Partial(text))).await?,
                    Decoded::Partial(_) => {},
                    Decoded::Done(result) => {
                        let Some(current) = job.take() else { continue };
                        let text = result.map_err(|_| ModelError::Unavailable("Local Parakeet decode failed".into()))?;
                        if current.finishing && current.voiced >= min_speech && !text.trim().is_empty() {
                            events.emit((epoch, SpeechEvent::Final(text))).await?;
                        }
                        events.emit((None, SpeechEvent::SpeechEnded)).await?;
                    }
                }
            }
            item = pcm.next() => {
                let Some(packet) = item else { return Ok(()) }; // EOF never commits an utterance.
                if epoch.is_none() || open_epoch(gate.as_ref()) != epoch {
                    continue;
                }
                if packet.len() > MAX_FEED_SAMPLES {
                    return Err(ModelError::Unavailable("Parakeet capture packet too large; dropped".into()));
                }
                pending.extend(packet);
                let split = pending.len() - pending.len() % FRAME;
                let rest = pending.split_off(split);
                let chunk = std::mem::replace(&mut pending, rest);
                for frame in chunk.as_chunks::<FRAME>().0 {
                    if open_epoch(gate.as_ref()) != epoch { break; }
                    let has_voice = voiced(frame);
                    if job.is_none() && !has_voice {
                        if recent.len() == PREROLL / FRAME { recent.remove(0); }
                        recent.push(frame.to_vec());
                        continue;
                    }
                    if job.is_none() {
                        id = id.checked_add(1).ok_or(ModelError::Cancelled)?;
                        let mut active = Job::spawn(source.clone(), decoded.clone(), id);
                        for buffered in recent.drain(..) {
                            active.feed(buffered, false)?;
                        }
                        job = Some(active);
                        events.emit((epoch, SpeechEvent::SpeechStarted)).await?;
                    }
                    let active = job.as_mut().unwrap();
                    if active.finishing {
                        // The previous segment still owns the single recognizer.
                        // Do not attach later speech to its now-frozen audio.
                        if has_voice {
                            job = None;
                            events.emit((None, SpeechEvent::SpeechEnded)).await?;
                            recent.push(frame.to_vec());
                        }
                        continue;
                    }
                    active.feed(frame.to_vec(), has_voice)?;
                    if active.silence >= min_silence {
                        if active.voiced < min_speech {
                            job = None;
                            events.emit((None, SpeechEvent::SpeechEnded)).await?;
                            continue;
                        }
                        active.finishing = true;
                        active.input.try_send(Frame::Finish).map_err(|_| {
                            ModelError::Unavailable("Local Parakeet finalization overran; dropped".into())
                        })?;
                    }
                }
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn silence_and_isolated_spikes_do_not_begin_an_utterance() {
        assert!(!voiced(&[0; FRAME]));
        let mut spike = [0; FRAME];
        spike[0] = i16::MIN;
        assert!(!voiced(&spike));
        assert!(voiced(&[1_000; FRAME]));
    }
}
