//! The small amount of signal processing a recording needs before it is written: fold a device's
//! channels into one, bring its rate down to the 16 kHz every speech model here reads, and say how
//! loud it is for the level meter.
//!
//! Deliberately plain. The resampler is linear interpolation with a one-pole low-pass in front of
//! it: good enough for speech-to-text (the band that matters is under 8 kHz) and cheap enough to
//! run on the capture thread for two tracks at once. Nothing here allocates per sample.

pub const TARGET_RATE: u32 = 16_000;

/// Interleaved frames (`channels` per frame) -> one channel, by averaging.
pub fn downmix(interleaved: &[f32], channels: usize, out: &mut Vec<f32>) {
    let ch = channels.max(1);
    out.clear();
    out.reserve(interleaved.len() / ch + 1);
    for frame in interleaved.chunks(ch) {
        let s: f32 = frame.iter().sum();
        out.push(s / frame.len() as f32);
    }
}

/// A streaming rate converter: feed blocks of any length, get 16 kHz mono back. State carries
/// across blocks, so a stream cut into callbacks resamples exactly as it would in one piece.
pub struct Resampler {
    from: u32,
    /// position of the next output sample, in input samples, relative to `prev`
    pos: f64,
    step: f64,
    prev: f32,
    have_prev: bool,
    lp: f32,
    alpha: f32,
}

impl Resampler {
    pub fn new(from_rate: u32) -> Self {
        let from = from_rate.max(1);
        let step = from as f64 / TARGET_RATE as f64;
        // One-pole low-pass at ~7 kHz when coming down from a higher rate (anti-aliasing for the
        // band speech lives in); a pass-through at or below 16 kHz.
        let alpha = if from > TARGET_RATE {
            let dt = 1.0 / from as f32;
            let rc = 1.0 / (2.0 * std::f32::consts::PI * 7_000.0);
            dt / (rc + dt)
        } else {
            1.0
        };
        Resampler { from, pos: 0.0, step, prev: 0.0, have_prev: false, lp: 0.0, alpha }
    }

    pub fn from_rate(&self) -> u32 {
        self.from
    }

    /// Append the 16 kHz samples for `input` to `out`.
    pub fn process(&mut self, input: &[f32], out: &mut Vec<f32>) {
        if self.from == TARGET_RATE {
            out.extend_from_slice(input);
            return;
        }
        for &raw in input {
            self.lp += self.alpha * (raw - self.lp);
            let cur = self.lp;
            if !self.have_prev {
                self.prev = cur;
                self.have_prev = true;
                out.push(cur);
                self.pos = self.step;
                continue;
            }
            // output samples that fall between `prev` (at 0) and `cur` (at 1)
            while self.pos <= 1.0 {
                let t = self.pos as f32;
                out.push(self.prev + (cur - self.prev) * t);
                self.pos += self.step;
            }
            self.pos -= 1.0;
            self.prev = cur;
        }
    }
}

/// Peak level of a block as 0..1 on a dB scale (-60 dBFS = 0, 0 dBFS = 1): what a meter shows.
pub fn level(block: &[f32]) -> f32 {
    let peak = block.iter().fold(0.0f32, |m, s| m.max(s.abs()));
    if peak <= 0.000_001 {
        return 0.0;
    }
    let db = 20.0 * peak.log10();
    ((db + 60.0) / 60.0).clamp(0.0, 1.0)
}

/// f32 in [-1, 1] -> 16-bit PCM (clipped, never wrapped).
pub fn to_i16(s: f32) -> i16 {
    let v = (s.clamp(-1.0, 1.0) * 32767.0).round();
    v as i16
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn downmix_averages_channels() {
        let mut out = Vec::new();
        downmix(&[1.0, 0.0, 0.5, 0.5, -1.0, 1.0], 2, &mut out);
        assert_eq!(out, vec![0.5, 0.5, 0.0]);
        downmix(&[0.25, 0.75], 1, &mut out);
        assert_eq!(out, vec![0.25, 0.75]);
    }

    #[test]
    fn resampling_48k_to_16k_keeps_duration() {
        let mut r = Resampler::new(48_000);
        let mut out = Vec::new();
        // one second, delivered in uneven callback-sized blocks
        let tone: Vec<f32> = (0..48_000).map(|i| (i as f32 * 0.01).sin() * 0.5).collect();
        for block in tone.chunks(479) {
            r.process(block, &mut out);
        }
        assert!((out.len() as i64 - 16_000).abs() <= 2, "got {} samples", out.len());
    }

    #[test]
    fn resampling_44k1_is_streaming_consistent() {
        let src: Vec<f32> = (0..44_100).map(|i| ((i % 100) as f32 / 100.0) - 0.5).collect();
        let mut a = Resampler::new(44_100);
        let mut whole = Vec::new();
        a.process(&src, &mut whole);
        let mut b = Resampler::new(44_100);
        let mut parts = Vec::new();
        for block in src.chunks(512) {
            b.process(block, &mut parts);
        }
        assert_eq!(whole.len(), parts.len());
        assert!((whole.len() as i64 - 16_000).abs() <= 2);
        for (x, y) in whole.iter().zip(parts.iter()) {
            assert!((x - y).abs() < 1e-5);
        }
    }

    #[test]
    fn sixteen_k_passes_through() {
        let mut r = Resampler::new(16_000);
        let mut out = Vec::new();
        r.process(&[0.1, 0.2, 0.3], &mut out);
        assert_eq!(out, vec![0.1, 0.2, 0.3]);
    }

    #[test]
    fn level_is_a_db_scale() {
        assert_eq!(level(&[]), 0.0);
        assert_eq!(level(&[0.0; 64]), 0.0);
        assert!((level(&[1.0]) - 1.0).abs() < 1e-6);
        let half = level(&[0.5]); // -6 dBFS
        assert!(half > 0.85 && half < 0.95, "{half}");
        assert_eq!(level(&[0.0001]), 0.0); // -80 dBFS: below the meter
    }

    #[test]
    fn pcm_conversion_clips() {
        assert_eq!(to_i16(2.0), 32767);
        assert_eq!(to_i16(-2.0), -32767);
        assert_eq!(to_i16(0.0), 0);
    }
}
