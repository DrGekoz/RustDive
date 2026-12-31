//! Fork-specific adapters. The inherited DeskDive owner remains the only
//! authority for dispatch, presentation, and postcondition verification.
pub mod compose;
#[cfg(windows)]
pub mod cua;
