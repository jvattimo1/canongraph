//! A recording session on disk: one folder per call under the app's support folder.
//!
//!     ~/Library/Application Support/CanonGraph/recordings/<id>/
//!         session.json      what the call is (title, memory, layout, consent, attendees, pauses, state)
//!         notes.json        the notes typed during the call, each at its call time
//!         mic/000001.wav …  the microphone ("me")
//!         system/…          what the Mac played (the other participants)
//!
//! The engine (canongraph/calls/recording.py) reads the same folder: it transcribes closed chunks
//! while the call runs and, after stop, the whole thing. Every write here is write-temp-then-rename,
//! so a crash never leaves a half-written manifest. A session whose manifest still says
//! "recording" when the app starts was interrupted: `recover_all` closes its last chunks and marks it
//! so the Calls tab can offer to finish (transcribe) or discard it.

use std::fs;
use std::io;
use std::path::{Path, PathBuf};
use std::time::{SystemTime, UNIX_EPOCH};

use serde::{Deserialize, Serialize};

use super::machine::Pause;
use super::wav;

pub const TRACKS: [&str; 2] = ["mic", "system"];

#[derive(Clone, Debug, Serialize, Deserialize, Default, PartialEq)]
pub struct TrackInfo {
    /// the device it was captured from, as macOS names it
    pub device: Option<String>,
    /// capture is running (false: refused permission, no device, failed)
    pub ok: bool,
    pub error: Option<String>,
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq)]
pub struct Manifest {
    pub v: u32,
    pub id: String,
    pub title: String,
    /// the memory (profile name) the call goes into; None = the active one
    pub memory: Option<String>,
    /// cg154/155: the person chose "Decide later": the call is filed into no project when it is
    /// transcribed and waits under Calls › To sort. The engine reads this key from session.json, so
    /// it must survive every re-save (an unknown key would be dropped by serde).
    #[serde(default)]
    pub unsorted: bool,
    pub layout: String,
    /// the person's name for the microphone track
    pub user_name: String,
    /// "I've told the participants" — the person's own statement, recorded with the call
    pub consent_told: bool,
    pub attendees: Vec<String>,
    /// the calendar event the recording started inside of (invited people, start time): from the
    /// Mac's calendar, only when the person allowed it
    #[serde(default)]
    pub calendar: Option<super::calendar::CalendarEvent>,
    /// local calendar day of the call (YYYY-MM-DD), from the app
    pub local_date: Option<String>,
    pub started_at: String,
    pub stopped_at: Option<String>,
    pub chunk_secs: u32,
    pub sample_rate: u32,
    /// recording | paused | stopped | interrupted | submitted | discarded
    pub state: String,
    pub duration_s: f64,
    pub pauses: Vec<PauseRow>,
    pub mic: TrackInfo,
    pub system: TrackInfo,
    /// cg212: the stretches (call time) in which the person muted their side in CanonGraph; the
    /// microphone track is silence there, so the transcript has no "Me" lines in them
    #[serde(default)]
    pub mic_muted: Vec<super::mute::MuteSpan>,
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq)]
pub struct PauseRow {
    pub at_s: f64,
    pub for_s: Option<f64>,
}

impl From<&Pause> for PauseRow {
    fn from(p: &Pause) -> Self {
        PauseRow { at_s: p.at_s, for_s: p.for_s }
    }
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq)]
pub struct Note {
    pub id: String,
    pub at_s: f64,
    pub text: String,
}

/// Where sessions live. `CG_SUPPORT_DIR` (also read by the engine) moves it for tests.
pub fn root() -> PathBuf {
    if let Ok(d) = std::env::var("CG_SUPPORT_DIR") {
        if !d.trim().is_empty() {
            return PathBuf::from(d.trim()).join("recordings");
        }
    }
    let home = std::env::var("HOME").unwrap_or_else(|_| "/tmp".into());
    PathBuf::from(home).join("Library/Application Support/CanonGraph/recordings")
}

/// A session id: `YYYYMMDD-HHMMSS-xxxxxx` (UTC + 6 hex). The engine accepts nothing else.
pub fn new_id(now: SystemTime, rand_hex: &str) -> String {
    let (date, time) = utc_parts(now);
    format!("{}-{}-{}", date.replace('-', ""), time.replace(':', ""), &rand_hex[..6.min(rand_hex.len())])
}

pub fn valid_id(id: &str) -> bool {
    let b = id.as_bytes();
    b.len() == 22
        && b[8] == b'-'
        && b[15] == b'-'
        && b.iter().enumerate().all(|(i, c)| match i {
            8 | 15 => true,
            16..=21 => c.is_ascii_hexdigit() && !c.is_ascii_uppercase(),
            _ => c.is_ascii_digit(),
        })
}

/// ("YYYY-MM-DD", "HH:MM:SS") in UTC. No date crate: days-from-civil inverted (Hinnant).
pub fn utc_parts(t: SystemTime) -> (String, String) {
    let secs = t.duration_since(UNIX_EPOCH).map(|d| d.as_secs() as i64).unwrap_or(0);
    let days = secs.div_euclid(86_400);
    let rem = secs.rem_euclid(86_400);
    let z = days + 719_468;
    let era = z.div_euclid(146_097);
    let doe = z - era * 146_097;
    let yoe = (doe - doe / 1460 + doe / 36_524 - doe / 146_096) / 365;
    let y = yoe + era * 400;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let d = doy - (153 * mp + 2) / 5 + 1;
    let m = if mp < 10 { mp + 3 } else { mp - 9 };
    let y = if m <= 2 { y + 1 } else { y };
    (format!("{y:04}-{m:02}-{d:02}"), format!("{:02}:{:02}:{:02}", rem / 3600, (rem % 3600) / 60, rem % 60))
}

pub fn iso_utc(t: SystemTime) -> String {
    let (d, h) = utc_parts(t);
    format!("{d}T{h}Z")
}

#[cfg(test)]
thread_local! {
    /// How many durable (fsynced) writes this thread made: tests count them.
    static DURABLE_WRITES: std::cell::Cell<u32> = const { std::cell::Cell::new(0) };
}

/// Write-temp-then-rename. `durable` also fsyncs the bytes before the rename: only the two saves that
/// decide whether a call exists (start and stop) ask for it; every other save is as it was.
fn write_atomic(path: &Path, bytes: &[u8], durable: bool) -> io::Result<()> {
    let tmp = path.with_extension("json.tmp");
    if durable {
        #[cfg(test)]
        DURABLE_WRITES.with(|c| c.set(c.get() + 1));
        crate::private_fs::write_private_synced(&tmp, bytes)?;
    } else {
        crate::private_fs::write_private(&tmp, bytes)?;
    }
    fs::rename(&tmp, path)
}

pub fn dir_of(root: &Path, id: &str) -> PathBuf {
    root.join(id)
}

pub fn save(dir: &Path, m: &Manifest) -> io::Result<()> {
    save_with(dir, m, false)
}

/// `save`, fsynced: for the manifest written when a recording starts and when it stops.
pub fn save_synced(dir: &Path, m: &Manifest) -> io::Result<()> {
    save_with(dir, m, true)
}

fn save_with(dir: &Path, m: &Manifest, durable: bool) -> io::Result<()> {
    crate::private_fs::create_private_dir_all(dir)?;
    // the recordings folder itself (an older version made it with the default mode)
    if let Some(root) = dir.parent() {
        let _ = crate::private_fs::tighten_dir(root);
    }
    let body = serde_json::to_vec_pretty(m).map_err(io::Error::other)?;
    write_atomic(&dir.join("session.json"), &body, durable)
}

pub fn load(dir: &Path) -> Option<Manifest> {
    let raw = fs::read(dir.join("session.json")).ok()?;
    serde_json::from_slice(&raw).ok()
}

#[allow(dead_code)] // tests + recovery tooling
pub fn load_notes(dir: &Path) -> Vec<Note> {
    fs::read(dir.join("notes.json"))
        .ok()
        .and_then(|raw| serde_json::from_slice(&raw).ok())
        .unwrap_or_default()
}

pub fn save_notes(dir: &Path, notes: &[Note]) -> io::Result<()> {
    let body = serde_json::to_vec_pretty(notes).map_err(io::Error::other)?;
    write_atomic(&dir.join("notes.json"), &body, false)
}

pub const MAX_NOTE_CHARS: usize = 2000;
pub const MAX_NOTES: usize = 500;

/// Clean a note: one paragraph of text, bounded. None when nothing is left.
pub fn clean_note(text: &str) -> Option<String> {
    let t: String = text.chars().filter(|c| !c.is_control() || *c == '\n').collect();
    let t = t.trim();
    if t.is_empty() {
        return None;
    }
    Some(t.chars().take(MAX_NOTE_CHARS).collect())
}

/// Sessions left "recording" or "paused" by a crash or a force-quit: close their `.part` chunks and
/// mark them interrupted. Returns the manifests of every session not yet handed to the engine
/// (stopped or interrupted), newest first — the Calls tab offers to finish or discard them.
pub fn recover_all(root: &Path, live: Option<&str>) -> Vec<Manifest> {
    let mut out = Vec::new();
    let Ok(rd) = fs::read_dir(root) else { return out };
    for e in rd.flatten() {
        let dir = e.path();
        let Some(id) = dir.file_name().and_then(|n| n.to_str()).map(str::to_string) else { continue };
        // the session being recorded right now is NOT a crash: never touch its chunks
        if !valid_id(&id) || live == Some(id.as_str()) {
            continue;
        }
        let Some(mut m) = load(&dir).or_else(|| recovered_manifest(&dir, &id)) else { continue };
        if m.state == "recording" || m.state == "paused" {
            let mut dur: f64 = 0.0;
            for t in TRACKS {
                let td = dir.join(t);
                if let Ok(rd2) = fs::read_dir(&td) {
                    for f in rd2.flatten() {
                        let p = f.path();
                        if p.extension().and_then(|x| x.to_str()) == Some("part") {
                            let _ = wav::repair_part(&p);
                        }
                    }
                }
                dur = dur.max(track_seconds(&td));
            }
            m.state = "interrupted".into();
            m.duration_s = (dur * 10.0).round() / 10.0;
            let _ = save(&dir, &m);
        }
        if m.state == "stopped" || m.state == "interrupted" {
            out.push(m);
        }
    }
    out.sort_by(|a, b| b.id.cmp(&a.id));
    out
}

/// A folder that holds audio but whose `session.json` cannot be read (zero-length after a power loss,
/// damaged): the unreadable file is kept as `session.json.bad` and a plain manifest is made so the
/// recording is offered in the Calls tab instead of being skipped for ever. It says only what the
/// folder proves (the id gives the start; no project, no names, consent not claimed, to be sorted).
/// None when there is no such file or no audio.
fn recovered_manifest(dir: &Path, id: &str) -> Option<Manifest> {
    let has_audio = TRACKS.iter().any(|t| {
        fs::read_dir(dir.join(t)).map(|rd| rd.flatten().any(|f| matches!(f.path().extension().and_then(|x| x.to_str()), Some("wav" | "part")))).unwrap_or(false)
    });
    if !has_audio || !dir.join("session.json").exists() {
        return None;
    }
    // the older unreadable file is never overwritten; with both names taken nothing is rebuilt
    if !crate::private_fs::set_aside_bad(&dir.join("session.json")) {
        return None;
    }
    let started = format!("{}-{}-{}T{}:{}:{}Z", &id[0..4], &id[4..6], &id[6..8], &id[9..11], &id[11..13], &id[13..15]);
    Some(Manifest {
        v: 1,
        id: id.into(),
        title: "Recovered recording".into(),
        memory: None,
        unsorted: true,
        layout: "auto".into(),
        user_name: "Me".into(),
        consent_told: false,
        attendees: vec![],
        calendar: None,
        local_date: None,
        started_at: started,
        stopped_at: None,
        chunk_secs: super::CHUNK_SECS,
        sample_rate: 16_000,
        state: "recording".into(),
        duration_s: 0.0,
        pauses: vec![],
        mic: TrackInfo::default(),
        system: TrackInfo::default(),
        mic_muted: vec![],
    })
}

/// Seconds of audio in a track folder (closed chunks), from the WAV sizes.
pub fn track_seconds(dir: &Path) -> f64 {
    let (chunks, _) = wav::scan_track(dir);
    let bytes: u64 = chunks
        .iter()
        .filter_map(|p| fs::metadata(p).ok())
        .map(|m| m.len().saturating_sub(wav::HEADER_BYTES))
        .sum();
    bytes as f64 / 2.0 / 16_000.0
}

/// Delete a session folder (only a valid id under `root`).
pub fn discard(root: &Path, id: &str) -> io::Result<()> {
    if !valid_id(id) {
        return Err(io::Error::new(io::ErrorKind::InvalidInput, "not a recording id"));
    }
    let dir = dir_of(root, id);
    if dir.exists() {
        fs::remove_dir_all(dir)?;
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::time::Duration;

    fn tmp(name: &str) -> PathBuf {
        let d = std::env::temp_dir().join(format!("cg-rec-sess-{name}-{}", std::process::id()));
        let _ = fs::remove_dir_all(&d);
        fs::create_dir_all(&d).unwrap();
        d
    }

    fn manifest(id: &str, state: &str) -> Manifest {
        Manifest {
            v: 1,
            id: id.into(),
            title: "Harbor Foods management call".into(),
            memory: Some("harbor".into()),
            unsorted: false,
            layout: "management".into(),
            user_name: "Priya Rao".into(),
            consent_told: true,
            attendees: vec!["Dana Kline".into()],
            calendar: None,
            local_date: Some("2026-09-14".into()),
            started_at: "2026-09-14T14:00:00Z".into(),
            stopped_at: None,
            chunk_secs: 15,
            sample_rate: 16_000,
            state: state.into(),
            duration_s: 0.0,
            pauses: vec![],
            mic: TrackInfo { device: Some("Built-in Microphone".into()), ok: true, error: None },
            system: TrackInfo::default(),
            mic_muted: vec![],
        }
    }

    #[test]
    fn s9b_an_unreadable_manifest_in_a_folder_with_audio_is_offered_not_skipped() {
        let root = tmp("badmanifest");
        let id = "20260914-140305-a1b2c3";
        let dir = root.join(id);
        let track = dir.join("mic");
        fs::create_dir_all(&track).unwrap();
        let mut bytes = wav::header(8).to_vec();
        bytes.extend_from_slice(&[1, 0, 2, 0, 3, 0, 4, 0]);
        fs::write(track.join("000001.wav"), &bytes).unwrap();
        fs::write(dir.join("session.json"), b"").unwrap(); // zero-length after a power loss
        let got = recover_all(&root, None);
        assert_eq!(got.len(), 1, "offered in the Calls list");
        assert_eq!(got[0].id, id);
        assert_eq!(got[0].state, "interrupted");
        assert_eq!(got[0].started_at, "2026-09-14T14:03:05Z");
        assert!(got[0].unsorted && !got[0].consent_told, "claims nothing it cannot know");
        assert!(dir.join("session.json.bad").exists(), "the unreadable file is kept");
        assert!(track.join("000001.wav").exists(), "the audio is untouched");
        assert_eq!(load(&dir).unwrap().id, id, "next time it reads normally");
        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn s9b_a_folder_without_audio_or_without_a_manifest_file_stays_skipped() {
        let root = tmp("nobadmanifest");
        let a = root.join("20260914-140305-a1b2c3");
        fs::create_dir_all(&a).unwrap();
        fs::write(a.join("session.json"), b"{ torn").unwrap(); // no audio: nothing to offer
        let b = root.join("20260915-140305-a1b2c3");
        fs::create_dir_all(b.join("mic")).unwrap();
        fs::write(b.join("mic/000001.wav"), wav::header(0)).unwrap(); // audio but no session.json
        assert!(recover_all(&root, None).is_empty());
        assert!(a.join("session.json").exists() && !a.join("session.json.bad").exists());
        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn s9b_only_the_start_and_stop_saves_are_synced() {
        let d = tmp("durable");
        let m = manifest("20260914-140305-a1b2c3", "recording");
        let before = DURABLE_WRITES.with(|c| c.get());
        save(&d, &m).unwrap();
        save_notes(&d, &[]).unwrap();
        assert_eq!(DURABLE_WRITES.with(|c| c.get()), before, "pause, resume, mute, notes, edits: no sync");
        save_synced(&d, &m).unwrap();
        assert_eq!(DURABLE_WRITES.with(|c| c.get()), before + 1);
        assert_eq!(load(&d).unwrap().id, m.id);
        let _ = fs::remove_dir_all(&d);
    }

    #[test]
    fn s9b_an_older_bad_manifest_is_never_overwritten() {
        let root = tmp("keepbad");
        let id = "20260914-140305-a1b2c3";
        let dir = root.join(id);
        fs::create_dir_all(dir.join("mic")).unwrap();
        fs::write(dir.join("mic/000001.wav"), wav::header(0)).unwrap();
        fs::write(dir.join("session.json.bad"), b"first").unwrap();
        fs::write(dir.join("session.json"), b"").unwrap();
        assert_eq!(recover_all(&root, None).len(), 1);
        assert_eq!(fs::read(dir.join("session.json.bad")).unwrap(), b"first");
        assert!(dir.join("session.json.bad.1").exists());
        // both names taken: nothing is rebuilt, the file stays
        fs::write(dir.join("session.json"), b"{ torn").unwrap();
        assert!(recover_all(&root, None).is_empty());
        assert_eq!(fs::read(dir.join("session.json")).unwrap(), b"{ torn");
        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn utc_calendar_math() {
        assert_eq!(utc_parts(UNIX_EPOCH), ("1970-01-01".into(), "00:00:00".into()));
        // 2026-09-14T14:03:05Z
        let t = UNIX_EPOCH + Duration::from_secs(1_789_394_585);
        assert_eq!(iso_utc(t), "2026-09-14T14:03:05Z");
        // a leap day
        let t = UNIX_EPOCH + Duration::from_secs(1_709_164_800);
        assert_eq!(utc_parts(t).0, "2024-02-29");
    }

    #[test]
    fn ids_are_strict() {
        let id = new_id(UNIX_EPOCH + Duration::from_secs(1_789_394_585), "a1b2c3d4");
        assert_eq!(id, "20260914-140305-a1b2c3");
        assert!(valid_id(&id));
        for bad in ["", "../etc", "20260914-140305-A1B2C3", "20260914_140305-a1b2c3", "20260914-140305-a1b2c", "20260914-140305-a1b2c3/.."] {
            assert!(!valid_id(bad), "{bad}");
        }
    }

    #[test]
    fn manifest_and_notes_round_trip() {
        let root = tmp("rt");
        let id = "20260914-140305-a1b2c3";
        let dir = dir_of(&root, id);
        let m = manifest(id, "recording");
        save(&dir, &m).unwrap();
        assert_eq!(load(&dir).unwrap(), m);
        let notes = vec![Note { id: "n1".into(), at_s: 12.5, text: "Ask for the cohort file".into() }];
        save_notes(&dir, &notes).unwrap();
        assert_eq!(load_notes(&dir), notes);
        assert!(!dir.join("session.json.tmp").exists());
        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn notes_are_cleaned() {
        assert_eq!(clean_note("   "), None);
        assert_eq!(clean_note(" churn 8.2%\u{7} "), Some("churn 8.2%".into()));
        assert_eq!(clean_note(&"x".repeat(5000)).unwrap().len(), MAX_NOTE_CHARS);
    }

    #[test]
    fn a_crashed_session_is_recovered_as_interrupted() {
        let root = tmp("recover");
        let id = "20260914-140305-a1b2c3";
        let dir = dir_of(&root, id);
        save(&dir, &manifest(id, "recording")).unwrap();
        let mut w = wav::ChunkWriter::new(&dir.join("mic"), 1, 1).unwrap();
        w.write(&vec![0.2f32; 24_000]).unwrap(); // one closed chunk + half a second
        w.flush().unwrap(); // the once-a-second flush
        drop(w); // crash: no finish()
        assert!(dir.join("mic/000002.wav.part").exists());
        // a finished session and a stray folder are left alone
        let done = "20260914-150000-bbbbbb";
        save(&dir_of(&root, done), &manifest(done, "submitted")).unwrap();
        fs::create_dir_all(root.join("not-a-session")).unwrap();

        // the live session is left alone
        assert!(recover_all(&root, Some(id)).is_empty());
        assert!(dir.join("mic/000002.wav.part").exists());
        let found = recover_all(&root, None);
        assert_eq!(found.len(), 1);
        assert_eq!(found[0].state, "interrupted");
        assert_eq!(found[0].duration_s, 1.5);
        assert!(dir.join("mic/000002.wav").exists());
        assert_eq!(load(&dir).unwrap().state, "interrupted");
        // a second start finds it again (still waiting for the person) and changes nothing
        assert_eq!(recover_all(&root, None).len(), 1);
        discard(&root, id).unwrap();
        assert!(!dir.exists());
        assert!(discard(&root, "../x").is_err());
        let _ = fs::remove_dir_all(&root);
    }

    #[cfg(unix)]
    #[test]
    fn session_files_are_private_and_an_open_recordings_folder_is_tightened() {
        use std::os::unix::fs::PermissionsExt;
        let mode = |p: &std::path::Path| std::fs::metadata(p).unwrap().permissions().mode() & 0o777;
        let root = tmp("priv");
        fs::set_permissions(&root, fs::Permissions::from_mode(0o755)).unwrap();
        let id = "20260914-140305-a1b2c3";
        let dir = dir_of(&root, id);
        save(&dir, &manifest(id, "recording")).unwrap();
        save_notes(&dir, &[Note { id: "n1".into(), at_s: 1.0, text: "a note".into() }]).unwrap();
        assert_eq!(mode(&root), 0o700, "the recordings folder");
        assert_eq!(mode(&dir), 0o700, "the session folder");
        assert_eq!(mode(&dir.join("session.json")), 0o600);
        for entry in fs::read_dir(&dir).unwrap().flatten() {
            assert_eq!(mode(&entry.path()) & 0o077, 0, "{:?} is readable by others", entry.path());
        }
        let _ = fs::remove_dir_all(&root);
    }
}
