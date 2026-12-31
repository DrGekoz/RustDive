//! Fork-specific adapters. The inherited DeskDive owner remains the only
//! authority for dispatch, presentation, and postcondition verification.
#[cfg(windows)]
pub mod cua;
pub mod compose;
