//! Following the sound route. The Mac's sound is recorded through a global Core Audio tap inside a
//! private aggregate device (tap.rs). In practice that capture can go on delivering exact digital
//! silence after the sound moves (a USB headset leaves and rejoins, the output device changes), and
//! only a NEW tap and aggregate device bring it back. This file holds the pure decisions about when
//! to build them again; capture.rs does the building.

/// Every aggregate device this app makes carries this in its UID (tap.rs). It must not count as a
/// change of route, or each rebuild would trigger the next one for ever.
pub const OWN_DEVICE_MARK: &str = "com.canongraph.desktop.calltap.";

/// Where the Mac's sound goes right now: the default output device and which audio devices exist.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Route {
    pub output: Option<String>,
    pub devices: Vec<String>,
}

/// The route from the default output's id and the ids of every audio device (pure: tested). Our own
/// aggregate devices are left out, and the order of the list does not matter.
pub fn route_of(output: Option<String>, devices: impl IntoIterator<Item = String>) -> Route {
    let mut devices: Vec<String> = devices.into_iter().filter(|d| !d.contains(OWN_DEVICE_MARK)).collect();
    devices.sort();
    devices.dedup();
    let output = output.filter(|o| !o.contains(OWN_DEVICE_MARK));
    Route { output, devices }
}

/// Did the route change between two readings? A reading that failed (None) is never a change.
pub fn route_changed(before: Option<&Route>, now: Option<&Route>) -> bool {
    matches!((before, now), (Some(a), Some(b)) if a != b)
}

/// Exact zeros this long, with another app playing sound: build the capture again.
pub const ZERO_REBUILD_MS: u64 = 5_000;
/// Rebuilds are at least this far apart, and at most `MAX_REBUILDS` in one silent stretch.
pub const REBUILD_GAP_MS: u64 = 10_000;
pub const MAX_REBUILDS: u32 = 2;
/// Exact zeros this long, with another app playing sound: tell the person (rebuilds included).
pub const ZERO_WARN_MS: u64 = 20_000;
/// No non-zero sound for this long counts as "exact zeros" (blocks arrive every few milliseconds).
pub const ZERO_AFTER_MS: u64 = 1_500;

/// What one poll of the silence watch decides.
#[derive(Debug, PartialEq, Eq, Default)]
pub struct SilenceStep {
    /// build the tap and aggregate device anew, now
    pub rebuild: bool,
    /// seconds of silence to warn about; None = no warning
    pub warn_s: Option<u64>,
}

/// The Mac's-sound track delivering only exact zeros while some other app plays sound. Pure: every
/// poll says whether to rebuild and whether to warn.
///
/// Zeros while nobody plays are a quiet call, never a fault. Zeros while an app plays: rebuild at 5 s,
/// again 10 s later (15 s), then no more; at 20 s the person is told. Any non-zero sound ends the
/// stretch. A Mac that cannot list the apps (`playing` = None) never rebuilds and never warns.
#[derive(Default)]
pub struct SilenceWatch {
    bad_since: Option<u64>,
    rebuilds: u32,
    last_rebuild: Option<u64>,
}

impl SilenceWatch {
    /// `zero`: only exact zeros have arrived for `ZERO_AFTER_MS` or more. `playing`: does some other
    /// app play sound (None: macOS would not say). `now_ms`: any steady clock.
    pub fn step(&mut self, zero: bool, playing: Option<bool>, now_ms: u64) -> SilenceStep {
        if !zero {
            *self = SilenceWatch::default();
            return SilenceStep::default();
        }
        if playing != Some(true) {
            // nothing to hear, or not knowing: the stretch of fault-suspect silence restarts
            self.bad_since = None;
            return SilenceStep::default();
        }
        let since = *self.bad_since.get_or_insert(now_ms);
        let bad = now_ms.saturating_sub(since);
        let spaced = self.last_rebuild.map_or(true, |t| now_ms.saturating_sub(t) >= REBUILD_GAP_MS);
        let rebuild = bad >= ZERO_REBUILD_MS && self.rebuilds < MAX_REBUILDS && spaced;
        if rebuild {
            self.rebuilds += 1;
            self.last_rebuild = Some(now_ms);
        }
        SilenceStep { rebuild, warn_s: (bad >= ZERO_WARN_MS).then_some(bad / 1000) }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn s(x: &str) -> String {
        x.to_string()
    }

    #[test]
    fn our_own_aggregate_device_is_not_a_change() {
        let before = route_of(Some(s("coreaudio:speakers")), vec![s("coreaudio:speakers"), s("coreaudio:headset")]);
        let with_tap = route_of(
            Some(s("coreaudio:speakers")),
            vec![s("coreaudio:headset"), s("coreaudio:com.canongraph.desktop.calltap.42.1"), s("coreaudio:speakers")],
        );
        assert_eq!(before, with_tap);
        assert!(!route_changed(Some(&before), Some(&with_tap)));
    }

    #[test]
    fn a_headset_leaving_or_the_output_moving_is_a_change() {
        let a = route_of(Some(s("coreaudio:speakers")), vec![s("coreaudio:speakers"), s("coreaudio:headset")]);
        let gone = route_of(Some(s("coreaudio:speakers")), vec![s("coreaudio:speakers")]);
        let moved = route_of(Some(s("coreaudio:headset")), vec![s("coreaudio:speakers"), s("coreaudio:headset")]);
        assert!(route_changed(Some(&a), Some(&gone)));
        assert!(route_changed(Some(&a), Some(&moved)));
    }

    #[test]
    fn an_unreadable_route_is_never_a_change() {
        let a = route_of(None, vec![s("x")]);
        assert!(!route_changed(Some(&a), None));
        assert!(!route_changed(None, Some(&a)));
        assert!(!route_changed(None, None));
    }

    /// Drive the watch once a second for `secs` seconds from `from`; the rebuild and warning times.
    fn run(w: &mut SilenceWatch, zero: bool, playing: Option<bool>, from: u64, secs: u64) -> (Vec<u64>, Option<u64>) {
        let (mut rebuilds, mut warn) = (vec![], None);
        for s in from..=from + secs {
            let r = w.step(zero, playing, s * 1000);
            if r.rebuild {
                rebuilds.push(s);
            }
            warn = r.warn_s.or(warn);
        }
        (rebuilds, warn)
    }

    #[test]
    fn a_quiet_call_with_nobody_playing_never_rebuilds() {
        let mut w = SilenceWatch::default();
        assert_eq!(run(&mut w, true, Some(false), 0, 600), (vec![], None));
    }

    #[test]
    fn zeros_while_an_app_plays_rebuild_at_5_s_and_15_s_then_never() {
        let mut w = SilenceWatch::default();
        let (rebuilds, warn) = run(&mut w, true, Some(true), 100, 300);
        assert_eq!(rebuilds, vec![105, 115]);
        assert_eq!(warn, Some(300), "the warning keeps counting");
    }

    #[test]
    fn the_warning_starts_at_20_s_and_not_before() {
        let mut w = SilenceWatch::default();
        assert_eq!(run(&mut w, true, Some(true), 0, 19).1, None);
        let r = w.step(true, Some(true), 20_000);
        assert_eq!(r.warn_s, Some(20));
    }

    #[test]
    fn sound_returning_resets_everything() {
        let mut w = SilenceWatch::default();
        assert_eq!(run(&mut w, true, Some(true), 0, 30).0, vec![5, 15]);
        assert_eq!(w.step(false, Some(true), 31_000), SilenceStep::default());
        // a new stretch gets its own two rebuilds
        assert_eq!(run(&mut w, true, Some(true), 100, 30).0, vec![105, 115]);
    }

    #[test]
    fn a_mac_that_cannot_list_the_apps_never_rebuilds_or_warns() {
        let mut w = SilenceWatch::default();
        assert_eq!(run(&mut w, true, None, 0, 600), (vec![], None));
    }

    #[test]
    fn nobody_playing_for_a_while_does_not_count_as_a_fault_afterwards() {
        let mut w = SilenceWatch::default();
        assert_eq!(run(&mut w, true, Some(false), 0, 600).0, Vec::<u64>::new());
        // an app starts playing: the clock starts then, not 10 minutes ago
        let (rebuilds, _) = run(&mut w, true, Some(true), 601, 6);
        assert_eq!(rebuilds, vec![606]);
    }
}
