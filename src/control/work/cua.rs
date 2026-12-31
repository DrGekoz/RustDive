//! RustDive's automatic fallback is one ordinary, window-bound click.
//! This file owns admission/dispatch; the CUA adapter has no authority to
//! promote a native failure or change the application owner's grant.
use super::*;
use crate::rustdive::cua::{CuaError, PreparedClick, prepare_click};

// Only the controller's own specific "no target" outcome admits fallback.
// In particular an unavailable backend, denied policy, stale frame, deadline,
// or ambiguous post-dispatch receipt must never enable a second executor.
fn native_missed_click(error: &ControlError, observation: u64) -> bool {
    let ControlError::Model(ModelError::Protocol(message)) = error else {
        return false;
    };
    ["empty", "miss"].iter().any(|reason| {
        *message == format!("Target not found (click/query, {reason}, obs={observation}).")
    })
}

fn single_native_query(goal: &MotorGoal) -> Option<&str> {
    match goal {
        MotorGoal::Click {
            query: Target::Query(query),
            button: MouseButton::Left,
            count: 1,
        } => Some(query),
        _ => None,
    }
}

fn contains(parent: Rect, inner: Rect) -> bool {
    let right = |r: Rect| i64::from(r.x) + i64::from(r.width);
    let bottom = |r: Rect| i64::from(r.y) + i64::from(r.height);
    inner.width != 0
        && inner.height != 0
        && inner.x >= parent.x
        && inner.y >= parent.y
        && right(inner) <= right(parent)
        && bottom(inner) <= bottom(parent)
}

impl Work {
    pub(in crate::control) async fn stage_cua_after_native_miss(
        &self,
        frame: &Observation,
        update: &Update,
        error: &ControlError,
    ) -> Result<Option<ResolvedAction>, ControlError> {
        let query = match update {
            Update::Ready(Action::Click {
                target: Target::Query(query),
                button: MouseButton::Left,
                count: 1,
            }) => query,
            Update::SemanticAction { intent, target, .. }
                if intent.eq_ignore_ascii_case("click") =>
            {
                target
            }
            _ => return Ok(None),
        };
        self.prepare_cua_for_miss(frame, query, error).await
    }

    async fn prepare_cua_for_miss(
        &self,
        frame: &Observation,
        query: &str,
        error: &ControlError,
    ) -> Result<Option<ResolvedAction>, ControlError> {
        use DispatchDisposition::NotDispatched;
        if self.ctx.task_kind != TaskKind::Run
            || self.binding.kind != SurfaceKind::Native
            || !self.policy.win32()
            || self.desktop.binding() != self.binding
            || self.semantic.is_some()
            || self.entry.is_some()
            || self.ctx.cancellation_token.is_cancelled()
            || !native_missed_click(error, frame.observation_id)
        {
            return Ok(None);
        }
        let Some(attempt) = &self.attempt else {
            return Ok(None);
        };
        if attempt.effect != Effect::DesktopInput
            || attempt.hold.is_some()
            || attempt.bound.get().is_some()
            || !{
                let progress = attempt.progress.lock().unwrap();
                progress.dispatch == NotDispatched && progress.refusal.is_none()
            }
        {
            return Ok(None);
        }
        let Some(identity) = self.desktop.window_identity(frame) else {
            return Ok(None);
        };
        let Some(pid) = identity.process_id else {
            return Ok(None);
        };
        let Some(window) = identity
            .id
            .strip_prefix("0x")
            .and_then(|s| u64::from_str_radix(s, 16).ok())
        else {
            return Ok(None);
        };
        let Some(window_rect) = frame
            .active_window
            .as_ref()
            .filter(|w| w.id == identity.id)
            .and_then(|w| w.bounds)
        else {
            return Ok(None);
        };
        if pid == 0 || window == 0 || identity.lifetime.is_none() {
            return Ok(None);
        }
        let selected = self
            .wait(async {
                prepare_click(pid, window, query).await.map_err(|_| {
                    ModelError::Unavailable(
                        "CUA fallback did not resolve an eligible control".into(),
                    )
                })
            })
            .await?;
        let Some(selected) = selected else {
            tracing::info!("CUA fallback selected no eligible control after native miss");
            return Ok(None);
        };
        let (x, y, width, height) = selected.bounds();
        let bounds = Rect {
            x,
            y,
            width,
            height,
        };
        let point = selected.point();
        if !contains(window_rect, bounds)
            || !contains(frame.bounds, bounds)
            || !bounds.contains(point.0, point.1)
        {
            return Err(attempt.refuse(RefusalCode::StaleTarget));
        }
        let pin = ResolvedAction {
            observation_id: frame.observation_id,
            bounds: frame.bounds,
            step: ResolvedStep::Click {
                target: HudTarget {
                    point,
                    bounds: Some(bounds),
                },
                button: MouseButton::Left,
                count: 1,
            },
        };
        let mut slot = attempt.cua_click.lock().unwrap();
        if slot.is_some() {
            return Err(attempt.refuse(RefusalCode::StaleContext));
        }
        *slot = Some(selected);
        drop(slot);
        Ok(Some(pin))
    }

    pub(super) async fn drive_native_with_cua_fallback(
        &mut self,
        before: &Observation,
        goal: MotorGoal,
    ) -> Result<(Receipt, Option<Rect>), ControlError> {
        let query = single_native_query(&goal).map(str::to_owned);
        let result = self.drive(before, goal).await;
        if let (Err(error), Some(query)) = (&result, query)
            && let Some(pin) = self.prepare_cua_for_miss(before, &query, error).await?
        {
            return self
                .execute_prepared_cua(before, &pin)
                .await?
                .ok_or_else(|| DesktopError::Preflight(RefusalCode::StaleContext).into());
        }
        result
    }

    pub(super) async fn execute_prepared_cua(
        &self,
        frame: &Observation,
        pin: &ResolvedAction,
    ) -> Result<Option<(Receipt, Option<Rect>)>, ControlError> {
        use DispatchDisposition::{Dispatched, NotDispatched, Uncertain};
        let Some(attempt) = &self.attempt else {
            return Ok(None);
        };
        let selected: Option<PreparedClick> = attempt.cua_click.lock().unwrap().take();
        let Some(selected) = selected else {
            return Ok(None);
        };
        let ResolvedStep::Click {
            target,
            button: MouseButton::Left,
            count: 1,
        } = pin.step
        else {
            return Err(attempt.refuse(RefusalCode::StaleTarget));
        };
        if target.point != selected.point()
            || self.ctx.task_kind != TaskKind::Run
            || frame.bounds != pin.bounds
            || self.desktop.binding() != self.binding
            || self.ctx.cancellation_token.is_cancelled()
            || Instant::now() >= self.deadline()
            || !{
                let progress = attempt.progress.lock().unwrap();
                progress.dispatch == NotDispatched && progress.refusal.is_none()
            }
        {
            return Err(attempt.refuse(RefusalCode::StaleTarget));
        }
        if self.evaluate(frame, pin).await? != BoundaryDecision::Allow {
            return Err(attempt.refuse(RefusalCode::ConfirmationUnavailable));
        }
        // Rebind the driver's token first; native policy and OS identity are
        // the last checks before only the input RPC can run.
        let selected = self
            .wait(async {
                selected.refresh().await.map_err(|error| {
                    if matches!(error, CuaError::Stale) {
                        tracing::info!(
                            "CUA fallback rejected a changed observation before dispatch"
                        );
                    }
                    DesktopError::Preflight(RefusalCode::StaleTarget)
                })
            })
            .await?;
        let (source, destination) = self
            .preflight_edge(frame, Some(target.point))
            .await
            .inspect_err(|error| {
                if matches!(
                    error,
                    ControlError::Desktop(DesktopError::Preflight(RefusalCode::StaleTarget))
                ) {
                    tracing::info!("CUA fallback refused a stale native target before dispatch");
                }
            })?;
        if source.evidence.foreground.is_none()
            || source.evidence.hit != source.evidence.foreground
            || destination.is_some()
            || self.ctx.cancellation_token.is_cancelled()
            || Instant::now() >= self.deadline()
        {
            return Err(attempt.refuse(RefusalCode::StaleTarget));
        }
        tracing::info!("one background fallback click admitted after native miss");
        let started_at = Instant::now();
        // A cancelled or failed external RPC may have reached Windows. Set
        // Uncertain before polling it; nothing can replay this attempt.
        attempt.mark(frame.observation_id, Uncertain);
        self.wait(async {
            selected.execute().await.map_err(|_| {
                DesktopError::Backend(
                    "CUA fallback effect could not be confirmed; not retried".into(),
                )
            })
        })
        .await?;
        let receipt = Receipt {
            observation_id: frame.observation_id,
            started_at,
            completed_at: Instant::now(),
        };
        attempt.mark(frame.observation_id, Dispatched);
        // Continue through the production owner's native post-action capture
        // and independent verifier; a driver acknowledgement is not a verdict.
        Ok(Some((
            receipt,
            motion::target_roi(frame.bounds, target, None),
        )))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn only_current_native_click_miss_can_enter_second_executor() {
        let native = |message: &str| ControlError::Model(ModelError::Protocol(message.to_owned()));
        assert!(native_missed_click(
            &native("Target not found (click/query, miss, obs=21)."),
            21
        ));
        assert!(native_missed_click(
            &native("Target not found (click/query, empty, obs=21)."),
            21
        ));
        for error in [
            native("Target not found (click/query, miss, obs=12)."),
            native("Target not found (click/node, miss, obs=21)."),
            native("Target not found (move/query, miss, obs=21)."),
            DesktopError::Cancelled.into(),
            DesktopError::Preflight(RefusalCode::PolicyDenied).into(),
            DesktopError::Backend("input effect unknown".into()).into(),
        ] {
            assert!(!native_missed_click(&error, 21));
        }
    }
    #[test]
    fn only_single_left_named_click_is_eligible_at_motion_seam() {
        let target = Target::Query("Zoom in".into());
        assert_eq!(
            single_native_query(&MotorGoal::Click {
                query: target.clone(),
                button: MouseButton::Left,
                count: 1
            }),
            Some("Zoom in")
        );
        assert!(
            single_native_query(&MotorGoal::Click {
                query: target.clone(),
                button: MouseButton::Left,
                count: 2
            })
            .is_none()
        );
        assert!(single_native_query(&MotorGoal::Move { query: target }).is_none());
    }
}
