//! "Looks like you're on a call — record it?" when another app takes the microphone. A meeting app
//! opens the microphone when a call starts, so this catches calls with no calendar event, in any
//! app or browser. Only whether the microphone is in use is read, never its sound, so it needs no
//! permission. Nothing is recorded until the person clicks Record.
//!
//! The default input device only: a call on another input is missed. A headset that is one device
//! for sound both ways may also read as in use while music plays; the offer is once per stretch of
//! use, so that costs one dismissed pop-up.

/// In use this long before offering: dictation and a quick voice message are shorter.
pub const HOLD_S: u64 = 15;
/// Quiet this long before the next offer: a call that drops and reconnects is one call.
pub const QUIET_S: u64 = 60;
pub const POLL_S: u64 = 5;
/// Every app from the call off the microphone and silent this long: the call is over. Long enough
/// for a device switch (plugging in a headset reopens the microphone) and a dropped connection
/// that rejoins at once.
pub const END_S: u64 = 20;

/// One other app's use of sound right now (never this app's own recording).
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Proc {
    pub pid: i32,
    pub input: bool,
    pub output: bool,
}

/// "The call ended — stop recording." While we record, our own capture holds the microphone, so
/// "is the microphone in use" is always yes; what ends is the OTHER app's use of it. An app that
/// held the microphone for `HOLD_S` is the call. The call is over when no other app is on the
/// microphone and no call app is still playing sound, for `END_S`.
///
/// It only ever errs toward recording on: a recording with no call app (people in a room) never
/// stops by itself; a call app that goes on playing sound keeps it running; and a Mac that cannot
/// say which apps use the microphone (before macOS 14.2) never stops by itself.
#[derive(Default)]
pub struct EndWatch {
    first_seen: std::collections::HashMap<i32, u64>,
    call: std::collections::HashSet<i32>,
    gone_since: Option<u64>,
}

impl EndWatch {
    /// One poll: true when the recording should stop now. `procs`: the other apps using sound, or
    /// None when macOS would not say.
    pub fn step(&mut self, procs: Option<&[Proc]>, now: u64) -> bool {
        let Some(procs) = procs else {
            self.gone_since = None;
            return false;
        };
        for p in procs.iter().filter(|p| p.input) {
            let first = *self.first_seen.entry(p.pid).or_insert(now);
            if now.saturating_sub(first) >= HOLD_S {
                self.call.insert(p.pid);
            }
        }
        // a short use that ended (dictation, a voice message) was not the call
        let call = &self.call;
        self.first_seen.retain(|pid, _| call.contains(pid) || procs.iter().any(|p| p.pid == *pid && p.input));
        if self.call.is_empty() {
            return false;
        }
        let on_call = procs.iter().any(|p| p.input || (p.output && self.call.contains(&p.pid)));
        if on_call {
            self.gone_since = None;
            return false;
        }
        let gone = *self.gone_since.get_or_insert(now);
        now.saturating_sub(gone) >= END_S
    }

    /// The apps taken to be the call (held a microphone for `HOLD_S`), whether or not they still do.
    pub fn call_pids(&self) -> Vec<i32> {
        self.call.iter().copied().collect()
    }

    /// Has a call app been seen (for the trace only).
    pub fn saw_call(&self) -> bool {
        !self.call.is_empty()
    }
}

#[derive(Default)]
pub struct Watch {
    since: Option<u64>,
    quiet_since: Option<u64>,
    offered: bool,
}

impl Watch {
    /// One poll: true when this moment should offer. `idle`: no recording of ours is running or
    /// paused. Our own recording counts as already offered, so stopping one in the middle of a
    /// call does not offer that call again.
    pub fn step(&mut self, in_use: bool, idle: bool, now: u64) -> bool {
        if !idle {
            self.offered = true;
        }
        if !in_use {
            self.since = None;
            let quiet = *self.quiet_since.get_or_insert(now);
            if now.saturating_sub(quiet) >= QUIET_S {
                self.offered = false;
            }
            return false;
        }
        self.quiet_since = None;
        let since = *self.since.get_or_insert(now);
        if idle && !self.offered && now.saturating_sub(since) >= HOLD_S {
            self.offered = true;
            return true;
        }
        false
    }
}

#[cfg(target_os = "macos")]
pub fn mic_in_use() -> bool {
    use objc2_core_audio::{
        kAudioDevicePropertyDeviceIsRunningSomewhere, kAudioHardwarePropertyDefaultInputDevice,
        kAudioObjectPropertyElementMain, kAudioObjectPropertyScopeGlobal, kAudioObjectSystemObject,
        AudioObjectGetPropertyData, AudioObjectID, AudioObjectPropertyAddress,
    };
    use std::ffi::c_void;
    use std::ptr::{null, NonNull};

    fn read_u32(object: AudioObjectID, selector: u32) -> Option<u32> {
        let mut addr = AudioObjectPropertyAddress {
            mSelector: selector,
            mScope: kAudioObjectPropertyScopeGlobal,
            mElement: kAudioObjectPropertyElementMain,
        };
        let mut value: u32 = 0;
        let mut size = std::mem::size_of::<u32>() as u32;
        // SAFETY: the address, size and value are live locals of the size Core Audio is told.
        let status = unsafe {
            AudioObjectGetPropertyData(
                object,
                NonNull::from(&mut addr),
                0,
                null(),
                NonNull::from(&mut size),
                NonNull::from(&mut value).cast::<c_void>(),
            )
        };
        (status == 0).then_some(value)
    }

    let device = read_u32(kAudioObjectSystemObject as AudioObjectID, kAudioHardwarePropertyDefaultInputDevice);
    match device {
        Some(d) if d != 0 => read_u32(d, kAudioDevicePropertyDeviceIsRunningSomewhere).unwrap_or(0) != 0,
        _ => false,
    }
}

#[cfg(not(target_os = "macos"))]
pub fn mic_in_use() -> bool {
    false
}

/// The other apps using sound right now: which hold a microphone, which are playing. Core Audio's
/// process objects (macOS 14.2+); None when this Mac has none. Reads no sound and needs no
/// permission. This app's own process is left out.
#[cfg(target_os = "macos")]
pub fn sound_procs() -> Option<Vec<Proc>> {
    use objc2_core_audio::{
        kAudioHardwarePropertyProcessObjectList, kAudioObjectPropertyElementMain, kAudioObjectPropertyScopeGlobal,
        kAudioObjectSystemObject, kAudioProcessPropertyIsRunningInput, kAudioProcessPropertyIsRunningOutput,
        kAudioProcessPropertyPID, AudioObjectGetPropertyData, AudioObjectGetPropertyDataSize, AudioObjectID,
        AudioObjectPropertyAddress,
    };
    use std::ffi::c_void;
    use std::ptr::{null, NonNull};

    fn addr(selector: u32) -> AudioObjectPropertyAddress {
        AudioObjectPropertyAddress {
            mSelector: selector,
            mScope: kAudioObjectPropertyScopeGlobal,
            mElement: kAudioObjectPropertyElementMain,
        }
    }
    fn read_u32(object: AudioObjectID, selector: u32) -> Option<u32> {
        let mut a = addr(selector);
        let mut value: u32 = 0;
        let mut size = std::mem::size_of::<u32>() as u32;
        // SAFETY: the address, size and value are live locals of the size Core Audio is told.
        let status = unsafe {
            AudioObjectGetPropertyData(
                object,
                NonNull::from(&mut a),
                0,
                null(),
                NonNull::from(&mut size),
                NonNull::from(&mut value).cast::<c_void>(),
            )
        };
        (status == 0).then_some(value)
    }

    let system = kAudioObjectSystemObject as AudioObjectID;
    let mut a = addr(kAudioHardwarePropertyProcessObjectList);
    let mut size: u32 = 0;
    // SAFETY: the address and size are live locals.
    let status = unsafe { AudioObjectGetPropertyDataSize(system, NonNull::from(&mut a), 0, null(), NonNull::from(&mut size)) };
    if status != 0 {
        return None;
    }
    let each = std::mem::size_of::<AudioObjectID>();
    // room for apps that start between the two calls; Core Audio writes back how much it filled
    let mut ids: Vec<AudioObjectID> = vec![0; size as usize / each + 8];
    let mut filled = (ids.len() * each) as u32;
    if !ids.is_empty() {
        // SAFETY: `ids` holds `filled` bytes, and Core Audio writes at most that many.
        let status = unsafe {
            AudioObjectGetPropertyData(
                system,
                NonNull::from(&mut a),
                0,
                null(),
                NonNull::from(&mut filled),
                NonNull::new(ids.as_mut_ptr()).expect("a non-empty Vec").cast::<c_void>(),
            )
        };
        if status != 0 {
            return None;
        }
    }
    ids.truncate(filled as usize / each);
    let me = std::process::id() as i32;
    let mut out = Vec::new();
    for id in ids {
        // an app that quit between the list and this read just drops out
        let Some(pid) = read_u32(id, kAudioProcessPropertyPID).map(|p| p as i32) else { continue };
        if pid == me {
            continue;
        }
        let input = read_u32(id, kAudioProcessPropertyIsRunningInput).unwrap_or(0) != 0;
        let output = read_u32(id, kAudioProcessPropertyIsRunningOutput).unwrap_or(0) != 0;
        if input || output {
            out.push(Proc { pid, input, output });
        }
    }
    Some(out)
}

/// The input devices (their UIDs) that the given apps have open right now, per Core Audio's process
/// objects (macOS 14.2+). Empty when macOS does not say. Reads no sound, needs no permission.
#[cfg(target_os = "macos")]
pub fn input_device_uids(pids: &[i32]) -> Vec<String> {
    use objc2_core_audio::{
        kAudioDevicePropertyDeviceUID, kAudioHardwarePropertyProcessObjectList, kAudioObjectPropertyElementMain,
        kAudioObjectPropertyScopeGlobal, kAudioObjectPropertyScopeInput, kAudioObjectSystemObject,
        kAudioProcessPropertyDevices, kAudioProcessPropertyIsRunningInput, kAudioProcessPropertyPID,
        AudioObjectGetPropertyData, AudioObjectGetPropertyDataSize, AudioObjectID, AudioObjectPropertyAddress,
    };
    use objc2_core_foundation::{CFRetained, CFString};
    use std::ffi::c_void;
    use std::ptr::{null, null_mut, NonNull};

    fn addr(selector: u32, scope: u32) -> AudioObjectPropertyAddress {
        AudioObjectPropertyAddress { mSelector: selector, mScope: scope, mElement: kAudioObjectPropertyElementMain }
    }
    fn read_u32(object: AudioObjectID, selector: u32) -> Option<u32> {
        let mut a = addr(selector, kAudioObjectPropertyScopeGlobal);
        let mut value: u32 = 0;
        let mut size = std::mem::size_of::<u32>() as u32;
        // SAFETY: the address, size and value are live locals of the size Core Audio is told.
        let status = unsafe {
            AudioObjectGetPropertyData(object, NonNull::from(&mut a), 0, null(), NonNull::from(&mut size), NonNull::from(&mut value).cast::<c_void>())
        };
        (status == 0).then_some(value)
    }
    /// A list of object ids (a property whose value is an array of AudioObjectID).
    fn read_ids(object: AudioObjectID, selector: u32, scope: u32) -> Option<Vec<AudioObjectID>> {
        let mut a = addr(selector, scope);
        let mut size: u32 = 0;
        // SAFETY: the address and size are live locals.
        let status = unsafe { AudioObjectGetPropertyDataSize(object, NonNull::from(&mut a), 0, null(), NonNull::from(&mut size)) };
        if status != 0 {
            return None;
        }
        let each = std::mem::size_of::<AudioObjectID>();
        let mut ids: Vec<AudioObjectID> = vec![0; size as usize / each + 8];
        let mut filled = (ids.len() * each) as u32;
        // SAFETY: `ids` holds `filled` bytes, and Core Audio writes at most that many.
        let status = unsafe {
            AudioObjectGetPropertyData(
                object,
                NonNull::from(&mut a),
                0,
                null(),
                NonNull::from(&mut filled),
                NonNull::new(ids.as_mut_ptr())?.cast::<c_void>(),
            )
        };
        if status != 0 {
            return None;
        }
        ids.truncate(filled as usize / each);
        Some(ids)
    }
    fn device_uid(device: AudioObjectID) -> Option<String> {
        let mut a = addr(kAudioDevicePropertyDeviceUID, kAudioObjectPropertyScopeGlobal);
        let mut uid: *mut CFString = null_mut();
        let mut size = std::mem::size_of::<*mut CFString>() as u32;
        // SAFETY: Core Audio writes one retained CFString pointer for this property; the status is
        // checked and the pointer tested for null before it is taken over.
        let status = unsafe {
            AudioObjectGetPropertyData(device, NonNull::from(&mut a), 0, null(), NonNull::from(&mut size), NonNull::from(&mut uid).cast::<c_void>())
        };
        if status != 0 {
            return None;
        }
        let uid = NonNull::new(uid)?;
        // SAFETY: the call succeeded and returned a non-null +1 reference.
        Some(unsafe { CFRetained::from_raw(uid) }.to_string())
    }

    let Some(procs) = read_ids(kAudioObjectSystemObject as AudioObjectID, kAudioHardwarePropertyProcessObjectList, kAudioObjectPropertyScopeGlobal) else {
        return Vec::new();
    };
    let mut out = Vec::new();
    for p in procs {
        let Some(pid) = read_u32(p, kAudioProcessPropertyPID).map(|x| x as i32) else { continue };
        if !pids.contains(&pid) || read_u32(p, kAudioProcessPropertyIsRunningInput).unwrap_or(0) == 0 {
            continue;
        }
        for d in read_ids(p, kAudioProcessPropertyDevices, kAudioObjectPropertyScopeInput).unwrap_or_default() {
            if let Some(u) = device_uid(d) {
                if !out.contains(&u) {
                    out.push(u);
                }
            }
        }
    }
    out
}

#[cfg(not(target_os = "macos"))]
pub fn input_device_uids(_pids: &[i32]) -> Vec<String> {
    Vec::new()
}

/// The microphone to record from: the input the call app has open when that is not the default
/// input, else None (follow the default). `inputs` are the ids of the Mac's input devices as cpal
/// names them (they contain the Core Audio UID); `call_uids` what the call app has open. Pure: tested.
pub fn pick_input(default_id: Option<&str>, call_uids: &[String], inputs: &[String]) -> Option<String> {
    let is_call = |id: &str| call_uids.iter().any(|u| !u.is_empty() && id.contains(u.as_str()));
    if default_id.is_some_and(is_call) {
        return None; // the call is on the default input already
    }
    inputs.iter().find(|i| is_call(i)).cloned()
}

#[cfg(not(target_os = "macos"))]
pub fn sound_procs() -> Option<Vec<Proc>> {
    None
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_short_use_of_the_microphone_is_not_a_call() {
        let mut w = Watch::default();
        assert!(!w.step(true, true, 0));
        assert!(!w.step(true, true, 10));
        assert!(!w.step(false, true, 14));
        assert!(!w.step(true, true, 20));
        assert!(!w.step(true, true, 30));
    }

    #[test]
    fn a_call_is_offered_once_until_the_microphone_has_been_quiet() {
        let mut w = Watch::default();
        assert!(!w.step(true, true, 0));
        assert!(w.step(true, true, HOLD_S));
        assert!(!w.step(true, true, HOLD_S + 300));
        assert!(!w.step(false, true, 400));
        assert!(!w.step(true, true, 420), "a dropped call that reconnects is one call");
        assert!(!w.step(true, true, 420 + HOLD_S));
        assert!(!w.step(false, true, 500));
        assert!(!w.step(false, true, 500 + QUIET_S));
        assert!(!w.step(true, true, 700));
        assert!(w.step(true, true, 700 + HOLD_S), "the next call is offered");
    }

    #[test]
    fn our_own_recording_is_never_offered_even_after_it_stops() {
        let mut w = Watch::default();
        assert!(!w.step(true, false, 0));
        assert!(!w.step(true, false, 60));
        assert!(!w.step(true, true, 120), "stopped mid-call: this call was already handled");
        assert!(!w.step(true, true, 240));
    }

    fn p(pid: i32, input: bool, output: bool) -> Proc {
        Proc { pid, input, output }
    }

    #[test]
    fn the_recording_stops_when_the_call_app_leaves_the_microphone() {
        let mut w = EndWatch::default();
        let call = [p(7, true, true)];
        assert!(!w.step(Some(&call), 0));
        assert!(!w.step(Some(&call), HOLD_S));
        assert!(!w.step(Some(&call), 1800));
        assert!(!w.step(Some(&[]), 1805), "just hung up: wait out a reconnect");
        assert!(!w.step(Some(&[]), 1805 + END_S - 1));
        assert!(w.step(Some(&[]), 1805 + END_S));
    }

    #[test]
    fn a_recording_with_no_call_app_never_stops_by_itself() {
        let mut w = EndWatch::default();
        assert!(!w.step(Some(&[]), 0));
        assert!(!w.step(Some(&[p(3, false, true)]), 600), "music is not a call");
        assert!(!w.step(Some(&[]), 7200));
        assert!(!w.saw_call());
    }

    #[test]
    fn a_short_use_of_the_microphone_by_another_app_is_not_the_call() {
        let mut w = EndWatch::default();
        assert!(!w.step(Some(&[p(5, true, false)]), 0));
        assert!(!w.step(Some(&[p(5, true, false)]), 10));
        assert!(!w.step(Some(&[]), 15));
        assert!(!w.step(Some(&[]), 15 + END_S + 60), "dictation ending does not stop the recording");
        // and its two short uses do not add up to a call
        assert!(!w.step(Some(&[p(5, true, false)]), 200));
        assert!(!w.step(Some(&[]), 205));
        assert!(!w.step(Some(&[]), 400));
    }

    #[test]
    fn a_call_that_drops_and_rejoins_keeps_recording() {
        let mut w = EndWatch::default();
        let call = [p(7, true, true)];
        w.step(Some(&call), 0);
        w.step(Some(&call), HOLD_S);
        assert!(!w.step(Some(&[]), 100));
        assert!(!w.step(Some(&call), 100 + END_S - 5), "rejoined in time");
        assert!(!w.step(Some(&[]), 300));
        assert!(!w.step(Some(&[]), 300 + END_S - 1), "the wait starts again from the new drop");
        assert!(w.step(Some(&[]), 300 + END_S));
    }

    #[test]
    fn a_call_app_still_playing_sound_keeps_recording() {
        let mut w = EndWatch::default();
        w.step(Some(&[p(7, true, true)]), 0);
        w.step(Some(&[p(7, true, true)]), HOLD_S);
        // off the microphone but still playing the others (an app that lets go of it on mute)
        assert!(!w.step(Some(&[p(7, false, true)]), 100));
        assert!(!w.step(Some(&[p(7, false, true)]), 100 + END_S * 10));
        // another app's music does not hold it open once the call app is silent
        assert!(!w.step(Some(&[p(3, false, true)]), 1000));
        assert!(w.step(Some(&[p(3, false, true)]), 1000 + END_S));
    }

    #[test]
    fn moving_the_call_to_another_app_keeps_recording() {
        let mut w = EndWatch::default();
        w.step(Some(&[p(7, true, true)]), 0);
        w.step(Some(&[p(7, true, true)]), HOLD_S);
        assert!(!w.step(Some(&[p(9, true, true)]), 100));
        assert!(!w.step(Some(&[p(9, true, true)]), 100 + END_S * 3), "someone is still on a microphone");
        assert!(!w.step(Some(&[]), 500));
        assert!(w.step(Some(&[]), 500 + END_S));
    }

    #[test]
    fn a_mac_that_cannot_say_never_stops_the_recording() {
        let mut w = EndWatch::default();
        w.step(Some(&[p(7, true, true)]), 0);
        w.step(Some(&[p(7, true, true)]), HOLD_S);
        assert!(!w.step(Some(&[]), 100));
        assert!(!w.step(None, 100 + END_S));
        assert!(!w.step(Some(&[]), 100 + END_S + 5), "the wait starts over after a failed read");
    }

    #[test]
    fn the_mic_follows_the_call_app_only_when_it_is_not_the_default_input() {
        let inputs = vec!["coreaudio:BuiltInMic".to_string(), "coreaudio:UsbHeadset-01".to_string()];
        let call = vec!["UsbHeadset-01".to_string()];
        // the call has the headset open, the default is the laptop microphone: record the headset
        assert_eq!(pick_input(Some("coreaudio:BuiltInMic"), &call, &inputs).as_deref(), Some("coreaudio:UsbHeadset-01"));
        // the call is on the default input: keep following the default
        assert_eq!(pick_input(Some("coreaudio:UsbHeadset-01"), &call, &inputs), None);
        // macOS did not say which input the call has open: keep following the default
        assert_eq!(pick_input(Some("coreaudio:BuiltInMic"), &[], &inputs), None);
        // an input that is not listed any more (unplugged): nothing to pick
        assert_eq!(pick_input(Some("coreaudio:BuiltInMic"), &call, &inputs[..1]), None);
        // an empty UID never matches everything
        assert_eq!(pick_input(Some("coreaudio:BuiltInMic"), &["".to_string()], &inputs), None);
    }

    #[test]
    fn the_call_apps_are_the_ones_that_held_a_microphone() {
        let mut w = EndWatch::default();
        w.step(Some(&[p(7, true, true), p(5, true, false)]), 0);
        w.step(Some(&[p(7, true, true)]), HOLD_S);
        assert_eq!(w.call_pids(), vec![7]);
    }

    #[cfg(target_os = "macos")]
    #[test]
    fn this_mac_lists_the_apps_using_sound_and_leaves_itself_out() {
        // macOS 14.2+: the list reads; earlier: None. Either way it must not crash or name us.
        if let Some(procs) = sound_procs() {
            let me = std::process::id() as i32;
            assert!(procs.iter().all(|p| p.pid != me && (p.input || p.output)));
        }
    }
}
