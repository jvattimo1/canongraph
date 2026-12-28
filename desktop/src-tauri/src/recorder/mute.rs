//! "Mute my side" (cg212): CanonGraph's own mute of the microphone track. While muted the track
//! writes digital silence of the SAME length (so its timeline and chunk boundaries stay intact and
//! line up with the Mac's sound), the meter is flat, and the muted spans are written to
//! session.json (`mic_muted`) so the transcript step can leave "Me" lines out of them. It touches
//! neither the system's input volume nor the call app.

use serde::{Deserialize, Serialize};

use super::dsp::level;

/// One stretch of call time (pauses excluded, the call clock) with the microphone muted.
#[derive(Clone, Debug, Serialize, Deserialize, PartialEq)]
pub struct MuteSpan {
    pub from_s: f64,
    /// None: still muted when last saved (closed at stop)
    pub to_s: Option<f64>,
}

#[derive(Clone, Debug, Default)]
pub struct MuteLog {
    spans: Vec<MuteSpan>,
}

fn tenth(x: f64) -> f64 {
    (x.max(0.0) * 10.0).round() / 10.0
}

impl MuteLog {
    pub fn is_muted(&self) -> bool {
        self.spans.last().is_some_and(|s| s.to_s.is_none())
    }
    /// Mute or unmute at call time `at_s`. True when something changed (asking for the state it
    /// already is in does nothing and adds no span).
    pub fn set(&mut self, muted: bool, at_s: f64) -> bool {
        if muted == self.is_muted() {
            return false;
        }
        let at = tenth(at_s);
        if muted {
            self.spans.push(MuteSpan { from_s: at, to_s: None });
        } else if let Some(s) = self.spans.last_mut() {
            s.to_s = Some(at.max(s.from_s));
        }
        true
    }
    /// The recording ends: an open span ends with it.
    pub fn close(&mut self, at_s: f64) {
        self.set(false, at_s);
    }
    pub fn spans(&self) -> Vec<MuteSpan> {
        self.spans.clone()
    }
}

/// The block as the track writes it, and its meter level. Muted: zeros, same length, level 0.
pub fn shape_block(block: &mut [f32], muted: bool) -> f32 {
    if muted {
        block.iter_mut().for_each(|s| *s = 0.0);
        0.0
    } else {
        level(block)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_state_machine_records_spans_and_ignores_repeats() {
        let mut m = MuteLog::default();
        assert!(!m.is_muted());
        assert!(!m.set(false, 3.0), "unmuting when not muted changes nothing");
        assert!(m.set(true, 10.04));
        assert!(m.is_muted());
        assert!(!m.set(true, 11.0), "muting twice adds no span");
        assert!(m.set(false, 20.0));
        assert!(m.set(true, 30.0));
        m.close(42.26);
        assert!(!m.is_muted());
        assert_eq!(m.spans(), vec![
            MuteSpan { from_s: 10.0, to_s: Some(20.0) },
            MuteSpan { from_s: 30.0, to_s: Some(42.3) },
        ]);
    }

    #[test]
    fn a_span_never_ends_before_it_starts() {
        let mut m = MuteLog::default();
        m.set(true, 5.0);
        m.set(false, 4.0);
        assert_eq!(m.spans()[0].to_s, Some(5.0));
    }

    #[test]
    fn muted_audio_is_silence_of_the_same_length_and_the_meter_is_flat() {
        let mut b = vec![0.3f32; 1600];
        assert_eq!(shape_block(&mut b, true), 0.0);
        assert_eq!(b.len(), 1600);
        assert!(b.iter().all(|s| *s == 0.0));
        let mut c = vec![0.3f32; 1600];
        assert!(shape_block(&mut c, false) > 0.5);
        assert!(c.iter().all(|s| *s == 0.3), "unmuted audio is untouched");
    }
}
