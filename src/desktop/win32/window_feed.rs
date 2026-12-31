//! A separate, opt-in FrameTap source. The worker owns exactly one WGC
//! session, never captures a monitor, and never sends input or changes focus.
use std::{
    sync::mpsc::{self, RecvTimeoutError},
    time::Duration,
};

use crate::control::policy::WindowSurface;
use tokio::sync::oneshot;
use windows_sys::Win32::UI::WindowsAndMessaging::{GetForegroundWindow, IsIconic, WDA_NONE};

use super::*;

const POLL: Duration = Duration::from_millis(30);
const MAX_NATIVE_EDGE: u32 = 8192;

#[derive(PartialEq, Eq)]
struct Pin {
    identity: WindowIdentity,
    bounds: Rect,
    revision: u64,
}

impl Pin {
    fn read(desktop: &Win32Desktop) -> Option<Self> {
        Self::inspect(desktop).ok()
    }

    fn inspect(desktop: &Win32Desktop) -> Result<Self, &'static str> {
        let _dpi = PhysicalPixels::enter().map_err(|_| "pin_dpi_unavailable")?;
        let revision = desktop.visibility_revision();
        let (hwnd, identity) = focus::foreground_identity().ok_or("pin_foreground_unavailable")?;
        let app = identity.app.as_deref().ok_or("pin_app_unavailable")?;
        let pid = identity.process_id.ok_or("pin_pid_unavailable")?;
        identity
            .lifetime
            .as_ref()
            .ok_or("pin_lifetime_unavailable")?;
        let class = window_class(hwnd).ok_or("pin_class_unavailable")?;
        let policy = desktop.core.privacy();
        let surface = WindowSurface::from_window_class(Some(app), Some(&class));
        if pid == std::process::id()
            || !policy.has_allowlist()
            || surface != WindowSurface::Application
            || is_password_manager(app)
            || ObservationAllowlist(&policy).check(Some(app), Some(&class), surface)
                != VisibilityOutcome::Allowed
        {
            return Err("pin_not_allowlisted");
        }
        let mut affinity = u32::MAX;
        if unsafe {
            IsIconic(hwnd) != 0
                || GetWindowDisplayAffinity(hwnd, &mut affinity) == 0
                || affinity != WDA_NONE
        } {
            return Err("pin_affinity_or_iconic");
        }
        let bounds =
            focus::visible_frame_bounds(&identity.id).ok_or("pin_dwm_bounds_unavailable")?;
        if bounds.width > MAX_NATIVE_EDGE
            || bounds.height > MAX_NATIVE_EDGE
            || bounds.width.saturating_mul(bounds.height) > 8192 * 4320
            || revision != desktop.visibility_revision()
            || unsafe { GetForegroundWindow() } != hwnd
        {
            return Err("pin_geometry_or_focus_changed");
        }
        Ok(Self {
            identity,
            bounds,
            revision,
        })
    }
}

type Sample = Result<Option<RgbaImage>, DesktopError>;

struct Feed {
    desktop: Win32Desktop,
    pin: Arc<Pin>,
    cancel: CancellationToken,
    tx: mpsc::SyncSender<oneshot::Sender<Sample>>,
}

impl Drop for Feed {
    fn drop(&mut self) {
        self.cancel.cancel();
    }
}

impl ForegroundWindowFeed for Feed {
    fn bounds(&self) -> Rect {
        self.pin.bounds
    }

    fn current(&self) -> bool {
        let current =
            !self.cancel.is_cancelled() && Pin::read(&self.desktop).as_ref() == Some(&*self.pin);
        if !current {
            self.cancel.cancel();
        }
        current
    }

    fn clear_entry(&self) -> BoxFuture<'_, Result<(), DesktopError>> {
        Box::pin(async move {
            if !self.current() {
                return Err(DesktopError::Cancelled);
            }
            let evidence =
                TextEntryEvidence::probe(&self.desktop, self.desktop.core.probe_origin()).await;
            let clear = evidence
                .as_ref()
                .filter(|sample| {
                    sample.sample.state == EntryState::Clear
                        && sample.window.as_ref() == Some(&self.pin.identity)
                })
                .ok_or(DesktopError::Preflight(RefusalCode::ProtectedEntry))?;
            self.desktop.core.admit_capture(
                self.desktop.binding().reference,
                Some(&self.pin.identity),
                Some(clear),
            )?;
            if self.current() {
                Ok(())
            } else {
                Err(DesktopError::Cancelled)
            }
        })
    }

    fn next_frame(&mut self) -> BoxFuture<'_, Sample> {
        Box::pin(async move {
            if !self.current() {
                return Err(DesktopError::Cancelled);
            }
            let (tx, rx) = oneshot::channel();
            self.tx.try_send(tx).map_err(|_| DesktopError::Cancelled)?;
            let result = rx.await.map_err(|_| DesktopError::Cancelled)??;
            if !self.current() {
                return Err(DesktopError::Cancelled);
            }
            Ok(result)
        })
    }
}

pub(super) fn open(desktop: &Win32Desktop) -> Result<Box<dyn ForegroundWindowFeed>, DesktopError> {
    let desktop = desktop.clone();
    let pin = Arc::new(Pin::inspect(&desktop).map_err(|stage| {
        tracing::debug!(target: "deskdive::frame::rustdive_tap", "rd_tap_gate:{stage}");
        DesktopError::Cancelled
    })?);
    let (tx, rx) = mpsc::sync_channel::<oneshot::Sender<Sample>>(1);
    let cancel = CancellationToken::new();
    let (worker, expected, lease) = (desktop.clone(), pin.clone(), cancel.clone());
    std::thread::Builder::new()
        .name("rustdive-window-feed".into())
        .spawn(move || {
            let _cancel_on_exit = lease.clone().drop_guard();
            let read = worker.captures.begin_with_cancel(Some(lease));
            let _dpi = match PhysicalPixels::enter() {
                Ok(dpi) => dpi,
                Err(_) => return,
            };
            let current = || !read.retired() && Pin::read(&worker).as_ref() == Some(&*expected);
            let mut stream = None;
            while current() {
                let reply = match rx.recv_timeout(POLL) {
                    Ok(reply) => reply,
                    Err(RecvTimeoutError::Timeout) => continue,
                    Err(RecvTimeoutError::Disconnected) => break,
                };
                if reply.is_closed() || !current() {
                    break;
                }
                let sample = (|| -> Sample {
                    if stream.is_none() {
                        // Convert back to HWND only on the owning capture thread.
                        let hwnd = focus::parse_hwnd_id(&expected.identity.id)
                            .ok_or(DesktopError::Cancelled)?
                            as HWND;
                        if !current() {
                            return Err(DesktopError::Cancelled);
                        }
                        stream = Some(
                            wgc::WindowStream::open(hwnd, expected.bounds)
                                .map_err(capture_error)?,
                        );
                    }
                    stream
                        .as_mut()
                        .unwrap()
                        .sample(&read, &current)
                        .map_err(capture_error)
                })();
                if !current() {
                    break;
                }
                let failed = sample.is_err();
                if reply.send(sample).is_err() || failed {
                    break;
                }
            }
            // Session/pool close before releasing the tracked native read.
            drop(stream);
        })
        .map_err(|_| DesktopError::Unavailable("Window capture worker unavailable".into()))?;
    Ok(Box::new(Feed {
        desktop,
        pin,
        cancel,
        tx,
    }))
}

fn capture_error(error: wgc::Error) -> DesktopError {
    match error {
        wgc::Error::Retired => DesktopError::Cancelled,
        wgc::Error::Protected => DesktopError::Preflight(RefusalCode::ProtectedEntry),
        other => DesktopError::Unavailable(other.to_string()),
    }
}
