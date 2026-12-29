//! The computer's own sound where there is no Core Audio tap (tap.rs): not built yet, so a recording
//! says so. Windows can record it with WASAPI loopback.

pub struct SystemTap {
    pub uid: String,
}

impl SystemTap {
    pub fn create() -> Result<SystemTap, String> {
        Err("recording the computer's sound is not available on this system yet".into())
    }
}
