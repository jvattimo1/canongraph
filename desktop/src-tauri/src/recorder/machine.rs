//! The recorder's state machine and its clock, kept free of audio and of Tauri so every transition
//! is a unit test.
//!
//!     idle ──start──▶ recording ◀──resume── paused
//!                        │  └────pause────▶  │
//!                        └──stop──▶ stopping ◀┘──stop
//!     stopping ──finished──▶ idle
//!
//! Time is "call time": seconds of RECORDED audio, pauses excluded, because that is the timeline the
//! transcript is written on (a paused stretch writes nothing to either track). Callers pass the
//! monotonic `now` in seconds so the tests need no sleeping.

use serde::Serialize;

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum Phase {
    Idle,
    Recording,
    Paused,
    Stopping,
}

#[derive(Debug, PartialEq, Eq)]
pub enum Refused {
    AlreadyRecording,
    NotRecording,
    NotPaused,
    Busy,
}

impl Refused {
    pub fn message(&self) -> &'static str {
        match self {
            Refused::AlreadyRecording => "a recording is already running",
            Refused::NotRecording => "nothing is being recorded",
            Refused::NotPaused => "the recording is not paused",
            Refused::Busy => "the last recording is still being saved",
        }
    }
}

#[derive(Clone, Debug, Serialize, PartialEq)]
pub struct Pause {
    /// call time at which the pause began
    pub at_s: f64,
    /// how long it lasted (wall seconds); None while it is still running
    pub for_s: Option<f64>,
}

#[derive(Debug)]
pub struct Machine {
    phase: Phase,
    started: f64,
    paused_since: Option<f64>,
    paused_total: f64,
    pauses: Vec<Pause>,
}

impl Default for Machine {
    fn default() -> Self {
        Machine { phase: Phase::Idle, started: 0.0, paused_since: None, paused_total: 0.0, pauses: Vec::new() }
    }
}

impl Machine {
    pub fn phase(&self) -> Phase {
        self.phase
    }

    pub fn is_live(&self) -> bool {
        matches!(self.phase, Phase::Recording | Phase::Paused)
    }

    pub fn pauses(&self) -> &[Pause] {
        &self.pauses
    }

    /// Call time at `now`: wall time since start minus the time spent paused.
    pub fn elapsed(&self, now: f64) -> f64 {
        if self.phase == Phase::Idle {
            return 0.0;
        }
        let paused_now = self.paused_since.map(|p| (now - p).max(0.0)).unwrap_or(0.0);
        (now - self.started - self.paused_total - paused_now).max(0.0)
    }

    pub fn start(&mut self, now: f64) -> Result<(), Refused> {
        match self.phase {
            Phase::Idle => {
                *self = Machine { phase: Phase::Recording, started: now, ..Machine::default() };
                Ok(())
            }
            Phase::Stopping => Err(Refused::Busy),
            _ => Err(Refused::AlreadyRecording),
        }
    }

    pub fn pause(&mut self, now: f64) -> Result<(), Refused> {
        match self.phase {
            Phase::Recording => {
                let at = self.elapsed(now);
                self.phase = Phase::Paused;
                self.paused_since = Some(now);
                self.pauses.push(Pause { at_s: round1(at), for_s: None });
                Ok(())
            }
            Phase::Paused => Ok(()), // idempotent: a second click is not an error
            _ => Err(Refused::NotRecording),
        }
    }

    pub fn resume(&mut self, now: f64) -> Result<(), Refused> {
        match self.phase {
            Phase::Paused => {
                let since = self.paused_since.take().unwrap_or(now);
                let d = (now - since).max(0.0);
                self.paused_total += d;
                if let Some(p) = self.pauses.last_mut() {
                    p.for_s = Some(round1(d));
                }
                self.phase = Phase::Recording;
                Ok(())
            }
            Phase::Recording => Ok(()),
            _ => Err(Refused::NotPaused),
        }
    }

    /// Stop capturing; the session is being closed. Returns the final call time.
    pub fn stop(&mut self, now: f64) -> Result<f64, Refused> {
        if !self.is_live() {
            return Err(Refused::NotRecording);
        }
        if self.phase == Phase::Paused {
            self.resume(now)?;
        }
        let t = self.elapsed(now);
        self.phase = Phase::Stopping;
        // freeze the clock at the stop
        self.paused_since = Some(now);
        Ok(t)
    }

    /// The session's files are closed: ready for the next recording.
    pub fn finished(&mut self) {
        *self = Machine::default();
    }
}

fn round1(x: f64) -> f64 {
    (x * 10.0).round() / 10.0
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_full_cycle_with_a_pause() {
        let mut m = Machine::default();
        assert_eq!(m.phase(), Phase::Idle);
        m.start(100.0).unwrap();
        assert_eq!(m.elapsed(110.0), 10.0);
        m.pause(110.0).unwrap();
        assert_eq!(m.phase(), Phase::Paused);
        assert_eq!(m.elapsed(150.0), 10.0, "the clock stands still while paused");
        m.resume(150.0).unwrap();
        assert_eq!(m.elapsed(155.0), 15.0);
        assert_eq!(m.pauses(), &[Pause { at_s: 10.0, for_s: Some(40.0) }]);
        let end = m.stop(160.0).unwrap();
        assert_eq!(end, 20.0);
        assert_eq!(m.phase(), Phase::Stopping);
        assert_eq!(m.elapsed(500.0), 20.0, "frozen after stop");
        m.finished();
        assert_eq!(m.phase(), Phase::Idle);
    }

    #[test]
    fn refusals() {
        let mut m = Machine::default();
        assert_eq!(m.pause(0.0), Err(Refused::NotRecording));
        assert_eq!(m.resume(0.0), Err(Refused::NotPaused));
        assert_eq!(m.stop(0.0), Err(Refused::NotRecording));
        m.start(0.0).unwrap();
        assert_eq!(m.start(1.0), Err(Refused::AlreadyRecording));
        m.stop(2.0).unwrap();
        assert_eq!(m.start(3.0), Err(Refused::Busy), "a new recording waits for the last to be saved");
        assert_eq!(m.pause(3.0), Err(Refused::NotRecording));
    }

    #[test]
    fn stopping_while_paused_closes_the_pause() {
        let mut m = Machine::default();
        m.start(0.0).unwrap();
        m.pause(5.0).unwrap();
        m.pause(6.0).unwrap(); // idempotent
        assert_eq!(m.pauses().len(), 1);
        assert_eq!(m.stop(20.0).unwrap(), 5.0);
        assert_eq!(m.pauses()[0].for_s, Some(15.0));
    }
}
