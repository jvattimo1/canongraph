//! The two macOS permissions a recording needs, and the way to the right System Settings pane.
//!
//!   Microphone              TCC "Microphone" (Info.plist NSMicrophoneUsageDescription). Readable
//!                           and requestable through AVFoundation.
//!   System Audio Recording  TCC "Audio Capture" (NSAudioCaptureUsageDescription). macOS offers NO
//!                           public way to read it: it is asked the first time the tap's device
//!                           starts, and a refusal shows up as silence. So its state here is
//!                           "unknown" until a recording has heard something from it.
//!
//! TCC remembers a grant against the app's code signature. An ad-hoc signed build (every local
//! build until a Developer ID is set up) has a different signature after every rebuild, so macOS
//! treats each build as a new app and asks again — see the calls2b report.

use serde::Serialize;

#[derive(Serialize, Clone, Debug)]
pub struct Permissions {
    /// "granted" | "denied" | "restricted" | "not_determined" | "unknown"
    pub microphone: &'static str,
    /// always "unknown" before a recording (see the module notes); the recorder reports "heard"
    pub system_audio: &'static str,
    /// macOS can record its own output (14.4 or later)
    pub system_audio_supported: bool,
    pub macos: String,
}

#[cfg(target_os = "macos")]
pub fn microphone() -> &'static str {
    use objc2_av_foundation::{AVAuthorizationStatus, AVCaptureDevice, AVMediaTypeAudio};
    let Some(kind) = (unsafe { AVMediaTypeAudio }) else { return "unknown" };
    let st = unsafe { AVCaptureDevice::authorizationStatusForMediaType(kind) };
    match st {
        AVAuthorizationStatus::Authorized => "granted",
        AVAuthorizationStatus::Denied => "denied",
        AVAuthorizationStatus::Restricted => "restricted",
        AVAuthorizationStatus::NotDetermined => "not_determined",
        _ => "unknown",
    }
}

#[cfg(not(target_os = "macos"))]
pub fn microphone() -> &'static str {
    "unknown"
}

/// Ask for the microphone (shows the macOS prompt once; afterwards it answers from TCC).
#[cfg(target_os = "macos")]
pub fn request_microphone() {
    use block2::RcBlock;
    use objc2::runtime::Bool;
    use objc2_av_foundation::{AVCaptureDevice, AVMediaTypeAudio};
    let Some(kind) = (unsafe { AVMediaTypeAudio }) else { return };
    let block = RcBlock::new(|_granted: Bool| {});
    unsafe { AVCaptureDevice::requestAccessForMediaType_completionHandler(kind, &block) };
}

#[cfg(not(target_os = "macos"))]
pub fn request_microphone() {}

pub fn macos_version() -> String {
    std::process::Command::new("/usr/bin/sw_vers")
        .arg("-productVersion")
        .output()
        .map(|o| String::from_utf8_lossy(&o.stdout).trim().to_string())
        .unwrap_or_default()
}

pub fn status() -> Permissions {
    let v = macos_version();
    Permissions {
        microphone: microphone(),
        system_audio: "unknown",
        system_audio_supported: super::capture::supported_version(&v),
        macos: v,
    }
}

/// The System Settings pane for a permission. Fixed strings only: the page names a pane, never a URL.
pub fn settings_url(pane: &str) -> Option<&'static str> {
    match pane {
        "microphone" => Some("x-apple.systempreferences:com.apple.preference.security?Privacy_Microphone"),
        "system_audio" => Some("x-apple.systempreferences:com.apple.preference.security?Privacy_AudioCapture"),
        "calendars" => Some("x-apple.systempreferences:com.apple.preference.security?Privacy_Calendars"),
        _ => None,
    }
}

pub fn open_settings(pane: &str) -> Result<(), String> {
    let url = settings_url(pane).ok_or_else(|| format!("unknown settings pane {pane:?}"))?;
    std::process::Command::new("/usr/bin/open")
        .arg(url)
        .spawn()
        .map(|_| ())
        .map_err(|e| format!("could not open System Settings: {e}"))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_known_panes_open() {
        assert!(settings_url("microphone").unwrap().ends_with("Privacy_Microphone"));
        assert!(settings_url("system_audio").unwrap().ends_with("Privacy_AudioCapture"));
        assert!(settings_url("calendars").is_some());
        assert!(settings_url("https://example.com").is_none());
        assert!(settings_url("").is_none());
    }
}
