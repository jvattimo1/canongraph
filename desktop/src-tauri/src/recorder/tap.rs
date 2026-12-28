//! What the Mac plays, as an input device: a Core Audio process tap (macOS 14.4+) inside a private
//! aggregate device. Written against Apple's public API (`CATapDescription`,
//! `AudioHardwareCreateProcessTap`, `AudioHardwareCreateAggregateDevice`) through objc2-core-audio.
//!
//! WHY NOT cpal's own loopback. cpal records the output device through a tap only when that device
//! has NO input of its own; a USB headset or a pair of AirPods is one device with both, and cpal
//! would then record its MICROPHONE as "the Mac's sound" — the other participants would be missing
//! and "me" doubled. So the tap is made here, GLOBAL (every process's output, mixed to stereo,
//! whatever the output device is — so switching to headphones mid-call does not lose the other
//! side), and the aggregate device it lives in is handed to cpal as an ordinary input device.
//!
//! The tap is private (only this process sees the aggregate device) and unmuted (the person still
//! hears the call). Permission: "System Audio Recording" (Info.plist NSAudioCaptureUsageDescription);
//! macOS asks the first time the tap's device starts. Dropped = destroyed.

use std::ptr::NonNull;
use std::sync::atomic::{AtomicU32, Ordering};

use objc2::rc::Retained;
use objc2::runtime::AnyObject;
use objc2::AnyThread;
use objc2_core_audio::{
    kAudioAggregateDeviceIsPrivateKey, kAudioAggregateDeviceNameKey, kAudioAggregateDeviceTapAutoStartKey,
    kAudioAggregateDeviceTapListKey, kAudioAggregateDeviceUIDKey, kAudioSubTapDriftCompensationKey, kAudioSubTapUIDKey,
    AudioHardwareCreateAggregateDevice, AudioHardwareCreateProcessTap, AudioHardwareDestroyAggregateDevice,
    AudioHardwareDestroyProcessTap, AudioObjectID, CATapDescription, CATapMuteBehavior,
};
use objc2_core_foundation::CFDictionary;
use objc2_foundation::{NSArray, NSDictionary, NSMutableDictionary, NSNumber, NSString};

static COUNTER: AtomicU32 = AtomicU32::new(0);

pub struct SystemTap {
    tap_id: AudioObjectID,
    aggregate_id: AudioObjectID,
    /// the aggregate device's UID: how cpal finds it
    pub uid: String,
}

fn key(c: &std::ffi::CStr) -> Retained<NSString> {
    NSString::from_str(c.to_str().unwrap_or_default())
}

impl SystemTap {
    pub fn create() -> Result<SystemTap, String> {
        let pid = std::process::id();
        let n = COUNTER.fetch_add(1, Ordering::Relaxed);
        let uid = format!("com.canongraph.desktop.calltap.{pid}.{n}");
        unsafe {
            let none: Retained<NSArray<NSNumber>> = NSArray::new();
            let desc = CATapDescription::initStereoGlobalTapButExcludeProcesses(CATapDescription::alloc(), &none);
            desc.setName(&NSString::from_str("CanonGraph call recording"));
            desc.setPrivate(true);
            desc.setMuteBehavior(CATapMuteBehavior::Unmuted);
            let mut tap_id: AudioObjectID = 0;
            let st = AudioHardwareCreateProcessTap(Some(&desc), &mut tap_id);
            if st != 0 || tap_id == 0 {
                return Err(format!(
                    "macOS refused to share the Mac's sound (status {st}) — allow CanonGraph under System Settings › Privacy & Security › System Audio Recording"
                ));
            }
            let tap_uid = desc.UUID().UUIDString();

            let sub: Retained<NSMutableDictionary<NSString, AnyObject>> = NSMutableDictionary::new();
            sub.insert(&*key(kAudioSubTapUIDKey), &*tap_uid as &AnyObject);
            sub.insert(&*key(kAudioSubTapDriftCompensationKey), &*NSNumber::new_bool(true) as &AnyObject);
            let sub_dict: &NSDictionary<NSString, AnyObject> = &sub;
            let taps = NSArray::from_slice(&[sub_dict]);

            let agg: Retained<NSMutableDictionary<NSString, AnyObject>> = NSMutableDictionary::new();
            agg.insert(&*key(kAudioAggregateDeviceNameKey), &*NSString::from_str("CanonGraph call audio") as &AnyObject);
            agg.insert(&*key(kAudioAggregateDeviceUIDKey), &*NSString::from_str(&uid) as &AnyObject);
            agg.insert(&*key(kAudioAggregateDeviceTapListKey), &*taps as &AnyObject);
            agg.insert(&*key(kAudioAggregateDeviceTapAutoStartKey), &*NSNumber::new_bool(true) as &AnyObject);
            agg.insert(&*key(kAudioAggregateDeviceIsPrivateKey), &*NSNumber::new_bool(true) as &AnyObject);
            // NSDictionary and CFDictionary are toll-free bridged
            let cf: &CFDictionary = &*((&*agg) as *const NSMutableDictionary<NSString, AnyObject> as *const CFDictionary);
            let mut agg_id: AudioObjectID = 0;
            let st = AudioHardwareCreateAggregateDevice(cf, NonNull::from(&mut agg_id));
            if st != 0 || agg_id == 0 {
                let _ = AudioHardwareDestroyProcessTap(tap_id);
                return Err(format!("could not set up recording of the Mac's sound (status {st})"));
            }
            Ok(SystemTap { tap_id, aggregate_id: agg_id, uid })
        }
    }
}

impl Drop for SystemTap {
    fn drop(&mut self) {
        unsafe {
            let _ = AudioHardwareDestroyAggregateDevice(self.aggregate_id);
            let _ = AudioHardwareDestroyProcessTap(self.tap_id);
        }
    }
}
