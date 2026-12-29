//! Capture: the microphone and what the Mac plays, as two separate tracks. No bot joins anything.
//!
//!   mic     the input the call app has open when macOS says and it is not the default, else the
//!           default input device (cpal / Core Audio)              → "me"
//!   system  a global Core Audio process tap (tap.rs) in a private aggregate device, read with cpal
//!           as an input → the other participants (macOS 14.4+; permission "System Audio Recording")
//!
//! Per track: the device callback folds the audio to mono and hands it to a writer thread over a
//! bounded channel (never blocking the real-time thread: a full channel drops the block and counts
//! it); the writer resamples to 16 kHz, meters it, and writes chunks (wav.rs) unless paused.
//!
//! KEEPING THE TWO TRACKS ON ONE TIMELINE. Each writer compares what it has written with the call
//! clock (machine.rs: wall time minus pauses) every half second: behind by more than 0.4 s (a
//! device that started late, a tap that delivers nothing while nothing plays, a device switch)
//! → silence is written to catch up; ahead → samples are skipped. So minute 12:34 is the same
//! moment on both tracks, whatever the devices did.
//!
//! DEVICE CHANGES. A stream error, or the default input changing (a headset plugged in, AirPods
//! connecting), rebuilds that track's stream. The Mac's sound is rebuilt (stream, then aggregate
//! device, then tap, then all three made anew) when the default output or the list of audio devices
//! changes (follow.rs), because a global tap can go on delivering exact zeros after the sound moves.
//! A gap is filled with silence by the clock check above. The recording never stops by itself.

use std::sync::atomic::{AtomicBool, AtomicU32, AtomicU64, Ordering};
use std::sync::mpsc::{sync_channel, Receiver, RecvTimeoutError, SyncSender, TrySendError};
use std::sync::{Arc, Mutex};
use std::thread::JoinHandle;
use std::time::{Duration, Instant};

use cpal::traits::{DeviceTrait, HostTrait, StreamTrait};

use super::dsp::{downmix, Resampler, TARGET_RATE};
use super::machine::Machine;
use super::wav::ChunkWriter;
use crate::lock;

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Kind {
    Mic,
    System,
}

impl Kind {
    pub fn folder(self) -> &'static str {
        match self {
            Kind::Mic => "mic",
            Kind::System => "system",
        }
    }
}

/// What the UI reads about one track, updated by the threads.
#[derive(Default)]
pub struct TrackState {
    level_bits: AtomicU32,
    pub samples: AtomicU64,
    pub dropped_blocks: AtomicU64,
    pub heard: AtomicBool,
    pub running: AtomicBool,
    pub error: Mutex<Option<String>>,
    pub device: Mutex<Option<String>>,
    pub chunks_closed: AtomicU64,
    /// cg212: "Mute my side" (the mic track only): the writer writes silence of the same length
    pub muted: AtomicBool,
    /// when non-zero sound last arrived, in milliseconds since the recording's t0 (0: not yet)
    last_sound_ms: AtomicU64,
    /// the track runs but has delivered only exact zeros for this many seconds while another app
    /// plays sound (0: no warning). An `error` means the track is not running; this means it hears nothing.
    silent_warn_s: AtomicU64,
    /// A failed write dropped audio (the silence-fill covers the hole): the final record says so even
    /// after the live `error` has cleared.
    pub write_lost: AtomicBool,
}

impl TrackState {
    pub fn level(&self) -> f32 {
        f32::from_bits(self.level_bits.load(Ordering::Relaxed))
    }
    /// Seconds of exact silence worth telling the person about, if any.
    pub fn silent_warning(&self) -> Option<u64> {
        Some(self.silent_warn_s.load(Ordering::Relaxed)).filter(|s| *s > 0)
    }
    fn set_level(&self, v: f32) {
        self.level_bits.store(v.to_bits(), Ordering::Relaxed);
    }
}

pub struct Shared {
    pub stop: AtomicBool,
    pub paused: AtomicBool,
    pub clock: Arc<Mutex<Machine>>,
    pub t0: Instant,
    pub mic: TrackState,
    pub system: TrackState,
}

impl Shared {
    pub fn track(&self, k: Kind) -> &TrackState {
        match k {
            Kind::Mic => &self.mic,
            Kind::System => &self.system,
        }
    }
    pub fn now(&self) -> f64 {
        self.t0.elapsed().as_secs_f64()
    }
    /// Call time now, in samples at 16 kHz.
    fn call_samples(&self) -> u64 {
        let t = lock(&self.clock).elapsed(self.now());
        (t * f64::from(TARGET_RATE)) as u64
    }
}

enum Msg {
    /// a (re)built stream: its rate
    Format(u32),
    Audio(Vec<f32>),
}

pub struct Capture {
    pub shared: Arc<Shared>,
    threads: Vec<JoinHandle<()>>,
}

impl Capture {
    /// Start both tracks. Never fails as a whole: a track that cannot start records its reason in
    /// its state (the UI shows it) and the other track carries on.
    pub fn start(shared: Arc<Shared>, session_dir: &std::path::Path, chunk_secs: u32, want_system: bool) -> Result<Capture, String> {
        let mut threads = Vec::new();
        let kinds: &[Kind] = if want_system { &[Kind::Mic, Kind::System] } else { &[Kind::Mic] };
        for &k in kinds {
            let (tx, rx) = sync_channel::<Msg>(512);
            let dir = session_dir.join(k.folder());
            let sh = shared.clone();
            match ChunkWriter::new(&dir, chunk_secs, 1) {
                Ok(w) => {
                    match std::thread::Builder::new()
                        .name(format!("cg-rec-write-{}", k.folder()))
                        .spawn(move || writer_loop(sh, k, w, rx))
                    {
                        Ok(t) => threads.push(t),
                        Err(e) => return Self::abandon(shared, threads, e),
                    }
                }
                Err(e) => {
                    *lock(&shared.track(k).error) = Some(format!("could not write the recording: {e}"));
                    continue;
                }
            }
            let sh = shared.clone();
            match std::thread::Builder::new()
                .name(format!("cg-rec-capture-{}", k.folder()))
                .spawn(move || stream_loop(sh, k, tx))
            {
                Ok(t) => threads.push(t),
                Err(e) => return Self::abandon(shared, threads, e),
            }
        }
        if !want_system {
            *lock(&shared.system.error) = Some("recording the Mac's sound needs macOS 14.4 or later".into());
        }
        Ok(Capture { shared, threads })
    }

    /// A thread could not be spawned: stop and join those already running, report the failure.
    fn abandon(shared: Arc<Shared>, threads: Vec<JoinHandle<()>>, e: std::io::Error) -> Result<Capture, String> {
        shared.stop.store(true, Ordering::SeqCst);
        for t in threads {
            let _ = t.join();
        }
        Err(format!("could not start recording: {e}"))
    }

    /// Stop capturing and wait for the writers to close their last chunks.
    pub fn stop(self) {
        self.shared.stop.store(true, Ordering::SeqCst);
        for t in self.threads {
            let _ = t.join();
        }
    }
}

/// The device a track records from. The mic: the default input. The Mac's sound: the private
/// aggregate device holding the global tap (tap.rs), created on first use and kept in `tap`.
fn device_for(
    host: &cpal::Host,
    k: Kind,
    tap: &mut Option<super::tap::SystemTap>,
    mic_id: Option<&str>,
) -> Result<cpal::Device, String> {
    match k {
        Kind::Mic => {
            // the input the call app uses, when it is still there; else the default input
            if let (Some(id), Ok(devs)) = (mic_id, host.input_devices()) {
                for d in devs {
                    if device_key(&d) == id {
                        return Ok(d);
                    }
                }
            }
            host.default_input_device().ok_or_else(|| "no microphone is available".to_string())
        }
        Kind::System => {
            if tap.is_none() {
                *tap = Some(super::tap::SystemTap::create()?);
            }
            let uid = tap.as_ref().map(|t| t.uid.clone()).unwrap_or_default();
            // a freshly created aggregate device can take a moment to be listed
            for _ in 0..20 {
                if let Ok(devs) = host.input_devices() {
                    for d in devs {
                        if device_key(&d).contains(&uid) {
                            return Ok(d);
                        }
                    }
                }
                std::thread::sleep(Duration::from_millis(50));
            }
            *tap = None; // destroy it; the next attempt makes a new one
            Err("the Mac's sound device did not appear".to_string())
        }
    }
}

/// Where the Mac's sound goes now; None when the host would not say (never read as a change).
fn route_now(host: &cpal::Host) -> Option<super::follow::Route> {
    let devices = host.devices().ok()?;
    let output = host.default_output_device().map(|d| device_key(&d));
    Some(super::follow::route_of(output, devices.map(|d| device_key(&d))))
}

fn device_key(d: &cpal::Device) -> String {
    d.id().map(|i| i.to_string()).unwrap_or_default()
}

fn device_name(d: &cpal::Device) -> Option<String> {
    d.description().ok().map(|x| x.name().to_string())
}

fn build(
    shared: &Arc<Shared>,
    k: Kind,
    device: &cpal::Device,
    tx: &SyncSender<Msg>,
    broken: &Arc<AtomicBool>,
) -> Result<cpal::Stream, String> {
    let cfg = device.default_input_config().map_err(|e| format!("{e}"))?;
    let channels = cfg.channels() as usize;
    let rate = cfg.sample_rate();
    let fmt = cfg.sample_format();
    let config: cpal::StreamConfig = cfg.into();
    let _ = tx.try_send(Msg::Format(rate));
    let err_flag = broken.clone();
    let sh_err = shared.clone();
    let on_err = move |e: cpal::Error| {
        *lock(&sh_err.track(k).error) = Some(format!("{e}"));
        err_flag.store(true, Ordering::SeqCst);
    };
    macro_rules! stream_of {
        ($t:ty, $conv:expr) => {{
            let tx2 = tx.clone();
            let sh2 = shared.clone();
            let mut mono = Vec::with_capacity(4096);
            let mut scratch: Vec<f32> = Vec::with_capacity(8192);
            device.build_input_stream::<$t, _, _>(
                config.clone(),
                move |data: &[$t], _: &cpal::InputCallbackInfo| {
                    scratch.clear();
                    scratch.extend(data.iter().map($conv));
                    downmix(&scratch, channels, &mut mono);
                    match tx2.try_send(Msg::Audio(mono.clone())) {
                        Ok(()) => {}
                        Err(TrySendError::Full(_)) => {
                            sh2.track(k).dropped_blocks.fetch_add(1, Ordering::Relaxed);
                        }
                        Err(TrySendError::Disconnected(_)) => {}
                    }
                },
                on_err,
                None,
            )
        }};
    }
    let stream = match fmt {
        cpal::SampleFormat::F32 => stream_of!(f32, |s: &f32| *s),
        cpal::SampleFormat::I16 => stream_of!(i16, |s: &i16| f32::from(*s) / 32768.0),
        cpal::SampleFormat::I32 => stream_of!(i32, |s: &i32| *s as f32 / 2_147_483_648.0),
        cpal::SampleFormat::U16 => stream_of!(u16, |s: &u16| (f32::from(*s) - 32768.0) / 32768.0),
        other => return Err(format!("unsupported sample format {other:?}")),
    }
    .map_err(|e| format!("{e}"))?;
    stream.play().map_err(|e| format!("{e}"))?;
    Ok(stream)
}

/// Owns the cpal stream of one track for the life of the recording; rebuilds it on error or when
/// the default device changes.
fn stream_loop(shared: Arc<Shared>, k: Kind, tx: SyncSender<Msg>) {
    let host = cpal::default_host();
    let st = shared.track(k);
    let broken = Arc::new(AtomicBool::new(false));
    let mut stream: Option<cpal::Stream> = None;
    let mut tap: Option<super::tap::SystemTap> = None;
    let mut current_key = String::new();
    let mut route: Option<super::follow::Route> = None;
    let mut silence = super::follow::SilenceWatch::default();
    // the mic: which apps hold a microphone, and the input the call app has open (sticky: kept until
    // macOS names another, a failed build drops it and the default input is used)
    let mut mic_calls = super::micwatch::EndWatch::default();
    let mut mic_target: Option<String> = None;
    // an input the call app uses that could not be opened: not tried again while the call app stays
    // on it (trying it at every poll would drop the working default stream each time)
    let mut mic_bad: Option<String> = None;
    let mut playing: Option<bool> = None;
    let mut last_playing = Instant::now() - Duration::from_secs(10);
    let mut last_check = Instant::now();
    let mut backoff = Duration::from_millis(0);
    let mut last_try = Instant::now() - Duration::from_secs(10);
    while !shared.stop.load(Ordering::SeqCst) {
        let mut rebuild = stream.is_none() || broken.swap(false, Ordering::SeqCst);
        if k == Kind::System && stream.is_some() {
            // silence watchdog: only exact zeros while another app plays sound means the tap is
            // deaf (see follow.rs); the same poll that tells the person
            if last_playing.elapsed() >= Duration::from_secs(2) {
                last_playing = Instant::now();
                playing = super::micwatch::sound_procs().map(|ps| ps.iter().any(|p| p.output));
            }
            let now_ms = (shared.now() * 1000.0) as u64;
            let zero = now_ms.saturating_sub(st.last_sound_ms.load(Ordering::Relaxed)) >= super::follow::ZERO_AFTER_MS;
            let paused = shared.paused.load(Ordering::SeqCst);
            let step = silence.step(zero && !paused, if paused { None } else { playing }, now_ms);
            st.silent_warn_s.store(step.warn_s.unwrap_or(0), Ordering::Relaxed);
            if step.rebuild {
                rebuild = true;
            }
        }
        if last_check.elapsed() >= Duration::from_secs(2) {
            last_check = Instant::now();
            if k == Kind::Mic {
                // the mic records the input the call app uses when macOS says which and it is not
                // the default; otherwise it follows the default input (headset plugged in)
                let procs = super::micwatch::sound_procs();
                mic_calls.step(procs.as_deref(), shared.now() as u64);
                let pids = mic_calls.call_pids();
                let inputs: Vec<String> =
                    host.input_devices().map(|it| it.map(|d| device_key(&d)).collect()).unwrap_or_default();
                let default_id = host.default_input_device().map(|d| device_key(&d));
                if !pids.is_empty() {
                    let uids = super::micwatch::input_device_uids(&pids);
                    if !uids.is_empty() {
                        mic_target = super::micwatch::pick_input(default_id.as_deref(), &uids, &inputs);
                        if mic_target.is_some() && mic_target == mic_bad {
                            mic_target = None;
                        } else if mic_target.is_some() {
                            mic_bad = None; // the call app moved to another input: that one may be tried
                        }
                    }
                }
                // a target that was unplugged is no target (device_for falls back to the default)
                let wanted = mic_target.clone().filter(|t| inputs.contains(t)).or(default_id);
                if wanted.is_some_and(|w| w != current_key) {
                    rebuild = true;
                }
            } else {
                // the Mac's sound follows the route: a new default output or another audio device
                // appearing or leaving means a new tap and aggregate device
                let now_route = route_now(&host);
                if route.is_none() {
                    route = now_route;
                } else if super::follow::route_changed(route.as_ref(), now_route.as_ref()) {
                    rebuild = true;
                }
            }
        }
        if rebuild && last_try.elapsed() >= backoff {
            last_try = Instant::now();
            // tear down in this order: the stream, then the aggregate device, then the tap (the
            // tap's drop destroys them in that order); a system rebuild always makes both anew
            drop(stream.take());
            if k == Kind::System {
                tap = None;
            }
            st.running.store(false, Ordering::SeqCst);
            if k == Kind::System {
                route = route_now(&host);
            }
            match device_for(&host, k, &mut tap, mic_target.as_deref()).and_then(|d| build(&shared, k, &d, &tx, &broken).map(|s| (d, s))) {
                Ok((d, s)) => {
                    current_key = device_key(&d);
                    *lock(&st.device) = if k == Kind::System { Some("All sound this Mac plays".into()) } else { device_name(&d) };
                    *lock(&st.error) = None;
                    st.running.store(true, Ordering::SeqCst);
                    stream = Some(s);
                    backoff = Duration::from_millis(0);
                }
                Err(e) => {
                    *lock(&st.error) = Some(e);
                    if k == Kind::System {
                        tap = None;
                    } else if mic_target.is_some() {
                        // that input did not work: the default input next time, and not this one again
                        mic_bad = mic_target.take();
                    }
                    backoff = (backoff * 2).clamp(Duration::from_secs(1), Duration::from_secs(10));
                }
            }
        }
        std::thread::sleep(Duration::from_millis(250));
    }
    drop(stream);
    drop(tap);
    st.running.store(false, Ordering::SeqCst);
    st.silent_warn_s.store(0, Ordering::Relaxed);
}

/// The text a failed write puts in a track's `error` (the stream thread sets other texts).
const WRITE_ERROR: &str = "could not write the recording";

/// After a successful write: drop the track's error only if it is the write error. Pure: tested.
fn clear_write_error(slot: &mut Option<String>) {
    if slot.as_deref().is_some_and(|e| e.starts_with(WRITE_ERROR)) {
        *slot = None;
    }
}

const SLACK: u64 = TARGET_RATE as u64 * 4 / 10; // 0.4 s

fn writer_loop(shared: Arc<Shared>, k: Kind, mut w: ChunkWriter, rx: Receiver<Msg>) {
    let st = shared.track(k);
    let mut rs: Option<Resampler> = None;
    let mut out: Vec<f32> = Vec::with_capacity(8192);
    let mut last_sync = Instant::now();
    let mut skip: u64 = 0;
    let fail = |e: std::io::Error| {
        *lock(&st.error) = Some(format!("{WRITE_ERROR}: {e}"));
    };
    let ok = || clear_write_error(&mut lock(&st.error));
    loop {
        let stopping = shared.stop.load(Ordering::SeqCst);
        match rx.recv_timeout(Duration::from_millis(100)) {
            Ok(Msg::Format(rate)) => {
                if rs.as_ref().map(|r| r.from_rate()) != Some(rate) {
                    rs = Some(Resampler::new(rate));
                }
            }
            Ok(Msg::Audio(block)) => {
                // any sample that is not exactly zero is sound (the silence watch reads this)
                if block.iter().any(|s| *s != 0.0) {
                    st.last_sound_ms.store((shared.now() * 1000.0) as u64, Ordering::Relaxed);
                }
                let Some(r) = rs.as_mut() else { continue };
                out.clear();
                r.process(&block, &mut out);
                // muted: zeros of the same length, so the timeline and the chunks stay intact
                let lv = super::mute::shape_block(&mut out, k == Kind::Mic && st.muted.load(Ordering::Relaxed));
                st.set_level(lv);
                if lv > 0.05 {
                    st.heard.store(true, Ordering::Relaxed);
                }
                if shared.paused.load(Ordering::SeqCst) {
                    continue;
                }
                let mut from = 0usize;
                if skip > 0 {
                    let n = (skip as usize).min(out.len());
                    skip -= n as u64;
                    from = n;
                }
                if let Err(e) = w.write(&out[from..]) {
                    w.take_flushed();
                    fail(e);
                } else if w.take_flushed() {
                    ok(); // only a write that reached the disk ends the error, never one that filled the buffer
                }
            }
            Err(RecvTimeoutError::Timeout) => st.set_level(st.level() * 0.5),
            Err(RecvTimeoutError::Disconnected) => {}
        }
        // keep this track on the call clock (see the module notes)
        if last_sync.elapsed() >= Duration::from_millis(500) && !shared.paused.load(Ordering::SeqCst) && !stopping {
            last_sync = Instant::now();
            let want = shared.call_samples();
            let have = w.samples().saturating_sub(skip);
            if want > have + SLACK {
                if let Err(e) = w.write_silence(want - have) {
                    w.take_flushed();
                    fail(e);
                } else if w.take_flushed() {
                    ok();
                }
            } else if have > want + SLACK {
                skip += have - want;
            }
        }
        let closed = w.take_closed();
        if !closed.is_empty() {
            st.chunks_closed.fetch_add(closed.len() as u64, Ordering::Relaxed);
        }
        if w.lost() {
            st.write_lost.store(true, Ordering::Relaxed);
        }
        st.samples.store(w.samples(), Ordering::Relaxed);
        if stopping {
            // drain what the device already delivered, then close the last chunk
            while let Ok(m) = rx.try_recv() {
                if let (Msg::Audio(block), Some(r)) = (m, rs.as_mut()) {
                    out.clear();
                    r.process(&block, &mut out);
                    super::mute::shape_block(&mut out, k == Kind::Mic && st.muted.load(Ordering::Relaxed));
                    if !shared.paused.load(Ordering::SeqCst) {
                        let _ = w.write(&out);
                    }
                }
            }
            if let Err(e) = w.finish() {
                fail(e);
            }
            if w.lost() {
                st.write_lost.store(true, Ordering::Relaxed);
            }
            st.samples.store(w.samples(), Ordering::Relaxed);
            st.set_level(0.0);
            return;
        }
    }
}

/// Core Audio process taps exist from macOS 14.4 (cpal requires 14.6 for loopback; checked at
/// runtime by trying, this is the cheap pre-check that keeps the message clear on older systems).
pub fn system_audio_supported() -> bool {
    let out = std::process::Command::new("/usr/bin/sw_vers").arg("-productVersion").output();
    let Ok(out) = out else { return false };
    let v = String::from_utf8_lossy(&out.stdout);
    supported_version(v.trim())
}

pub fn supported_version(v: &str) -> bool {
    let mut it = v.split('.').map(|p| p.parse::<u32>().unwrap_or(0));
    let major = it.next().unwrap_or(0);
    let minor = it.next().unwrap_or(0);
    major > 14 || (major == 14 && minor >= 4)
}

#[cfg(test)]
mod tests {
    use super::*;

    /// Wait until `ms` after `t`: blocks arrive at the pace of the clock even where each sleep runs long
    /// (GitHub's Macs: ten sleeps of 100 ms took 1.5 s).
    fn until(t: Instant, ms: u64) {
        std::thread::sleep((t + Duration::from_millis(ms)).saturating_duration_since(Instant::now()));
    }

    /// A rebuild of the capture (a new tap, a new stream) delivers nothing for a moment. The writer's
    /// clock puts the track back on the call timeline: the gap is silence in place, not a shorter
    /// track. No audio device is touched: blocks are fed to the writer by hand.
    #[test]
    fn a_gap_while_the_capture_is_rebuilt_is_silence_in_place() {
        let dir = std::env::temp_dir().join(format!("cg-rec-gap-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        let shared = Arc::new(Shared {
            stop: AtomicBool::new(false),
            paused: AtomicBool::new(false),
            clock: Arc::new(Mutex::new(Machine::default())),
            t0: Instant::now(),
            mic: Default::default(),
            system: Default::default(),
        });
        lock(&shared.clock).start(shared.now()).unwrap();
        let (tx, rx) = sync_channel::<Msg>(512);
        let w = ChunkWriter::new(&dir, 15, 1).unwrap();
        let sh = shared.clone();
        let th = std::thread::spawn(move || writer_loop(sh, Kind::System, w, rx));
        tx.send(Msg::Format(16_000)).unwrap();
        let feed = |secs_x10: u32| {
            let t = Instant::now();
            for i in 0..secs_x10 {
                tx.send(Msg::Audio(vec![0.1; 1600])).unwrap();
                until(t, u64::from(i + 1) * 100);
            }
        };
        feed(10); // 1 s of sound
        std::thread::sleep(Duration::from_millis(1500)); // the rebuild: nothing arrives
        feed(10); // 1 s more
        let call_s = lock(&shared.clock).elapsed(shared.now());
        shared.stop.store(true, Ordering::SeqCst);
        th.join().unwrap();
        let wrote_s = shared.system.samples.load(Ordering::Relaxed) as f64 / f64::from(TARGET_RATE);
        let _ = std::fs::remove_dir_all(&dir);
        assert!(call_s > 3.4, "the call ran about 3.5 s: {call_s}");
        // without the clock the track would be only about 2 s long
        assert!((wrote_s - call_s).abs() < 0.7, "the track {wrote_s} s is on the call clock {call_s} s");
    }


    /// cg212: a muted microphone track keeps its length (the call clock) and its chunks hold only
    /// zeros. No audio device is touched: blocks are fed to the writer by hand.
    #[test]
    fn a_muted_mic_track_is_silence_of_full_length() {
        let dir = std::env::temp_dir().join(format!("cg-rec-mute-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        let shared = Arc::new(Shared {
            stop: AtomicBool::new(false),
            paused: AtomicBool::new(false),
            clock: Arc::new(Mutex::new(Machine::default())),
            t0: Instant::now(),
            mic: Default::default(),
            system: Default::default(),
        });
        lock(&shared.clock).start(shared.now()).unwrap();
        let (tx, rx) = sync_channel::<Msg>(512);
        let w = ChunkWriter::new(&dir, 15, 1).unwrap();
        let sh = shared.clone();
        let th = std::thread::spawn(move || writer_loop(sh, Kind::Mic, w, rx));
        tx.send(Msg::Format(16_000)).unwrap();
        let t = Instant::now();
        for i in 0..10 {
            if i == 4 {
                shared.mic.muted.store(true, Ordering::SeqCst);
            }
            tx.send(Msg::Audio(vec![0.2; 1600])).unwrap();
            until(t, (i + 1) * 100);
        }
        let call_s = lock(&shared.clock).elapsed(shared.now());
        shared.stop.store(true, Ordering::SeqCst);
        th.join().unwrap();
        let wrote = shared.mic.samples.load(Ordering::Relaxed);
        assert!((wrote as f64 / 16_000.0 - call_s).abs() < 0.5, "length {wrote} on the call clock {call_s}");
        let (files, _) = crate::recorder::wav::scan_track(&dir);
        let mut pcm: Vec<i16> = Vec::new();
        for f in files {
            let b = std::fs::read(f).unwrap();
            pcm.extend(b[44..].chunks_exact(2).map(|c| i16::from_le_bytes([c[0], c[1]])));
        }
        let _ = std::fs::remove_dir_all(&dir);
        assert!(pcm.len() as u64 >= wrote - 1600);
        assert!(pcm[..6400].iter().any(|s| *s != 0), "before the mute the sound is there");
        assert!(pcm[8000..].iter().all(|s| *s == 0), "after the mute only zeros");
        assert_eq!(shared.mic.level(), 0.0, "the meter is flat");
    }

    #[test]
    fn system_audio_needs_14_4() {
        assert!(!supported_version("13.6.1"));
        assert!(!supported_version("14.3"));
        assert!(supported_version("14.4"));
        assert!(supported_version("15.0"));
        assert!(supported_version("26.6.2"));
        assert!(!supported_version(""));
    }
}

/// Real hardware, so not run by default: `cargo test -- --ignored recorder::capture::hw`.
#[cfg(test)]
mod hw {
    use super::*;

    #[test]
    #[ignore]
    fn the_system_tap_appears_as_an_input_device() {
        // Creating the tap and its aggregate device asks no permission (only starting audio does).
        let host = cpal::default_host();
        let mut tap = None;
        let d = device_for(&host, Kind::System, &mut tap, None).expect("tap device");
        let cfg = d.default_input_config().expect("input config");
        assert!(cfg.channels() >= 1);
        assert!(cfg.sample_rate() >= 8_000);
        drop(tap);
    }
}
