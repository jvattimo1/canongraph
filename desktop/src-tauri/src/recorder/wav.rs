//! One track of a recording, written as short WAV files so a crash costs seconds, not the call.
//!
//!     <session>/<track>/000001.wav       a finished chunk: exactly `chunk_secs` of 16 kHz mono PCM
//!     <session>/<track>/000002.wav.part  the chunk being written; a valid WAV at every flush
//!
//! Chunk `k` holds samples `[(k-1)·N, k·N)` of the track's timeline (N = chunk_secs × 16 000), so
//! the engine knows where a chunk sits from its NUMBER alone — no side table that could disagree.
//! A chunk is closed by renaming `.part` to `.wav` (atomic on one volume): whatever reads the
//! folder sees a closed chunk whole or not at all.
//!
//! The header's two length fields are rewritten at every flush (about once a second), so even the
//! `.part` file a crash leaves behind opens as a WAV holding everything up to the last flush;
//! `repair_part` also recomputes them from the file length for a writer that died mid-flush.

use std::fs::{self, File, OpenOptions};
use std::io::{self, Seek, SeekFrom, Write};
use std::path::{Path, PathBuf};

use super::dsp::{to_i16, TARGET_RATE};

pub const HEADER_BYTES: u64 = 44;

pub fn header(data_bytes: u32) -> [u8; 44] {
    let mut h = [0u8; 44];
    let rate = TARGET_RATE;
    h[0..4].copy_from_slice(b"RIFF");
    h[4..8].copy_from_slice(&(36u32.saturating_add(data_bytes)).to_le_bytes());
    h[8..12].copy_from_slice(b"WAVE");
    h[12..16].copy_from_slice(b"fmt ");
    h[16..20].copy_from_slice(&16u32.to_le_bytes());
    h[20..22].copy_from_slice(&1u16.to_le_bytes()); // PCM
    h[22..24].copy_from_slice(&1u16.to_le_bytes()); // mono
    h[24..28].copy_from_slice(&rate.to_le_bytes());
    h[28..32].copy_from_slice(&(rate * 2).to_le_bytes()); // byte rate
    h[32..34].copy_from_slice(&2u16.to_le_bytes()); // block align
    h[34..36].copy_from_slice(&16u16.to_le_bytes()); // bits
    h[36..40].copy_from_slice(b"data");
    h[40..44].copy_from_slice(&data_bytes.to_le_bytes());
    h
}

pub fn chunk_name(index: u32) -> String {
    format!("{index:06}.wav")
}

/// What the writer needs of its file beyond `Write + Seek`: cut it back to a length. A hook so the
/// retry logic is testable over a fake file that fails part-way.
pub trait SetLen {
    fn set_len_to(&mut self, len: u64) -> io::Result<()>;
}

impl SetLen for File {
    fn set_len_to(&mut self, len: u64) -> io::Result<()> {
        self.set_len(len)
    }
}

/// Append `pending` to a file whose last length known good is `good_len`. Writes from `good_len`
/// (never from the end: a failed earlier try may have left a prefix there) and, when the write
/// fails part-way, cuts the file back to `good_len` so a retry never duplicates a stretch.
/// Returns the new known-good length.
fn append_from_good<W: Write + Seek + SetLen>(f: &mut W, good_len: u64, pending: &[u8]) -> io::Result<u64> {
    f.seek(SeekFrom::Start(good_len))?;
    if let Err(e) = f.write_all(pending) {
        let _ = f.set_len_to(good_len);
        return Err(e);
    }
    Ok(good_len + pending.len() as u64)
}

/// The bytes of the open `.part` that are not on disk yet, and what is known good on it. The disk side
/// of a flush lives here so it can be driven over a fake file.
pub struct Buffered {
    /// Bytes of the `.part` known to be on disk whole (header plus flushed samples).
    good_len: u64,
    pending: Vec<u8>,
    /// A commit reached the disk since this was last taken.
    flushed: bool,
}

impl Buffered {
    fn new() -> Self {
        Buffered { good_len: HEADER_BYTES, pending: Vec::with_capacity(64 * 1024), flushed: false }
    }

    /// Put the pending bytes on disk and rewrite the header lengths. On failure nothing is lost: the
    /// bytes stay pending and the file is cut back, so the next commit writes them once.
    fn commit<W: Write + Seek + SetLen>(&mut self, f: &mut W, data_bytes: u32) -> io::Result<()> {
        if !self.pending.is_empty() {
            self.good_len = append_from_good(f, self.good_len, &self.pending)?;
            self.pending.clear();
        }
        f.seek(SeekFrom::Start(0))?;
        f.write_all(&header(data_bytes))?;
        f.flush()?;
        self.flushed = true;
        Ok(())
    }
}

pub struct ChunkWriter {
    dir: PathBuf,
    per_chunk: u64,
    index: u32,
    in_chunk: u64,
    total: u64,
    file: Option<File>,
    buf: Buffered,
    /// Samples were dropped by a failed write (not just delayed): the track has a hole the silence-fill
    /// covers.
    lost: bool,
    since_flush: u64,
    flush_every: u64,
    closed: Vec<PathBuf>,
}

impl ChunkWriter {
    /// `dir` is the track folder (created). `start_index` > 1 continues a track (after a crash the
    /// writer resumes numbering past the chunks already on disk).
    pub fn new(dir: &Path, chunk_secs: u32, start_index: u32) -> io::Result<Self> {
        crate::private_fs::create_private_dir_all(dir)?;
        let per_chunk = u64::from(chunk_secs.max(1)) * u64::from(TARGET_RATE);
        let first = start_index.max(1);
        Ok(ChunkWriter {
            dir: dir.to_path_buf(),
            per_chunk,
            index: first,
            in_chunk: 0,
            total: u64::from(first - 1) * per_chunk,
            file: None,
            buf: Buffered::new(),
            lost: false,
            since_flush: 0,
            flush_every: u64::from(TARGET_RATE), // about once a second
            closed: Vec::new(),
        })
    }

    /// Samples written to the track's timeline so far (including chunks before `start_index`).
    pub fn samples(&self) -> u64 {
        self.total
    }

    #[allow(dead_code)]
    pub fn seconds(&self) -> f64 {
        self.total as f64 / f64::from(TARGET_RATE)
    }

    /// Did a write reach the disk since the last call? Only then is a write error over. Resets.
    pub fn take_flushed(&mut self) -> bool {
        std::mem::take(&mut self.buf.flushed)
    }

    /// Was any audio dropped (not merely delayed) by a failed write?
    pub fn lost(&self) -> bool {
        self.lost
    }

    /// Chunks closed since the last call (their final `.wav` paths).
    pub fn take_closed(&mut self) -> Vec<PathBuf> {
        std::mem::take(&mut self.closed)
    }

    fn part_path(&self) -> PathBuf {
        self.dir.join(format!("{}.part", chunk_name(self.index)))
    }

    fn open(&mut self) -> io::Result<()> {
        if self.file.is_none() {
            let mut f = crate::private_fs::private_open_options().create(true).write(true).truncate(true).open(self.part_path())?;
            f.write_all(&header(0))?;
            self.file = Some(f);
            self.buf.good_len = HEADER_BYTES;
            self.in_chunk = 0;
        }
        Ok(())
    }

    /// Write 16 kHz mono samples; rotates to a new chunk at every chunk boundary.
    pub fn write(&mut self, mut samples: &[f32]) -> io::Result<()> {
        while !samples.is_empty() {
            if let Err(e) = self.open() {
                self.lost = true; // this block and the rest of the slice are dropped
                return Err(e);
            }
            let room = (self.per_chunk - self.in_chunk) as usize;
            let take = room.min(samples.len());
            for &s in &samples[..take] {
                self.buf.pending.extend_from_slice(&to_i16(s).to_le_bytes());
            }
            self.in_chunk += take as u64;
            self.total += take as u64;
            self.since_flush += take as u64;
            samples = &samples[take..];
            let done = if self.in_chunk >= self.per_chunk {
                self.close_chunk()
            } else if self.since_flush >= self.flush_every {
                self.flush()
            } else {
                Ok(())
            };
            if let Err(e) = done {
                if !samples.is_empty() {
                    self.lost = true; // the rest of the slice is dropped (taken ones stay buffered)
                }
                return Err(e);
            }
        }
        Ok(())
    }

    /// Write `n` samples of silence (aligning a track that started late).
    pub fn write_silence(&mut self, n: u64) -> io::Result<()> {
        let block = vec![0.0f32; 4096];
        let mut left = n;
        while left > 0 {
            let k = left.min(block.len() as u64) as usize;
            self.write(&block[..k])?;
            left -= k as u64;
        }
        Ok(())
    }

    /// Push buffered bytes to disk and rewrite the header lengths: the `.part` file is a valid
    /// WAV of everything written so far.
    pub fn flush(&mut self) -> io::Result<()> {
        self.since_flush = 0;
        let Some(f) = self.file.as_mut() else { return Ok(()) };
        let data = (self.in_chunk * 2) as u32;
        self.buf.commit(f, data)?;
        Ok(())
    }

    fn close_chunk(&mut self) -> io::Result<()> {
        self.flush()?;
        if let Some(f) = self.file.take() {
            f.sync_all()?;
        }
        let part = self.part_path();
        let done = self.dir.join(chunk_name(self.index));
        fs::rename(&part, &done)?;
        self.closed.push(done);
        self.index += 1;
        self.in_chunk = 0;
        Ok(())
    }

    /// Close the current chunk (a short last chunk is fine; an empty one is removed).
    pub fn finish(&mut self) -> io::Result<()> {
        if self.file.is_some() {
            if self.in_chunk == 0 && self.buf.pending.is_empty() {
                self.file = None;
                let _ = fs::remove_file(self.part_path());
            } else {
                self.close_chunk()?;
            }
        }
        Ok(())
    }
}

/// Make a `.part` left by a crash into a closed chunk: lengths recomputed from the file size (an odd
/// trailing byte dropped). Returns the `.wav` path, or None when the file held no audio (removed).
pub fn repair_part(part: &Path) -> io::Result<Option<PathBuf>> {
    let len = fs::metadata(part)?.len();
    if len <= HEADER_BYTES {
        fs::remove_file(part)?;
        return Ok(None);
    }
    let data = (len - HEADER_BYTES) & !1;
    let mut f = OpenOptions::new().write(true).open(part)?;
    f.set_len(HEADER_BYTES + data)?;
    f.seek(SeekFrom::Start(0))?;
    f.write_all(&header(data as u32))?;
    f.sync_all()?;
    let name = part.file_name().and_then(|n| n.to_str()).unwrap_or("").trim_end_matches(".part").to_string();
    let done = part.with_file_name(name);
    fs::rename(part, &done)?;
    Ok(Some(done))
}

/// The closed chunks of a track folder, in order, and the next free index.
pub fn scan_track(dir: &Path) -> (Vec<PathBuf>, u32) {
    let mut out: Vec<(u32, PathBuf)> = Vec::new();
    if let Ok(rd) = fs::read_dir(dir) {
        for e in rd.flatten() {
            let p = e.path();
            let name = p.file_name().and_then(|n| n.to_str()).unwrap_or("");
            if let Some(stem) = name.strip_suffix(".wav") {
                if let Ok(n) = stem.parse::<u32>() {
                    out.push((n, p));
                }
            }
        }
    }
    out.sort();
    let next = out.last().map(|(n, _)| n + 1).unwrap_or(1);
    (out.into_iter().map(|(_, p)| p).collect(), next)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn tmp(name: &str) -> PathBuf {
        let d = std::env::temp_dir().join(format!("cg-rec-wav-{name}-{}", std::process::id()));
        let _ = fs::remove_dir_all(&d);
        d
    }

    fn data_len(p: &Path) -> u32 {
        let b = fs::read(p).unwrap();
        assert_eq!(&b[0..4], b"RIFF");
        assert_eq!(&b[8..12], b"WAVE");
        let riff = u32::from_le_bytes(b[4..8].try_into().unwrap());
        let data = u32::from_le_bytes(b[40..44].try_into().unwrap());
        assert_eq!(riff, 36 + data, "RIFF size must match the data size");
        assert_eq!(b.len() as u32, 44 + data, "file length must match the header");
        data
    }

    #[test]
    fn chunks_rotate_at_exact_sample_boundaries() {
        let d = tmp("rotate");
        let mut w = ChunkWriter::new(&d, 1, 1).unwrap();
        // 2.5 s in odd-sized blocks
        let block = vec![0.25f32; 777];
        let mut left = 40_000usize;
        while left > 0 {
            let k = left.min(block.len());
            w.write(&block[..k]).unwrap();
            left -= k;
        }
        let closed = w.take_closed();
        assert_eq!(closed.len(), 2);
        assert_eq!(data_len(&closed[0]), 32_000);
        assert_eq!(data_len(&closed[1]), 32_000);
        w.finish().unwrap();
        let (all, next) = scan_track(&d);
        assert_eq!(all.len(), 3);
        assert_eq!(next, 4);
        assert_eq!(data_len(&all[2]), 16_000); // the short last half second
        assert_eq!(w.samples(), 40_000);
        let _ = fs::remove_dir_all(&d);
    }

    #[test]
    fn a_part_file_is_a_valid_wav_after_each_flush() {
        let d = tmp("flush");
        let mut w = ChunkWriter::new(&d, 30, 1).unwrap();
        w.write(&vec![0.1f32; 20_000]).unwrap(); // passes the 1 s flush mark
        let part = d.join("000001.wav.part");
        assert!(part.exists());
        assert_eq!(data_len(&part), 40_000); // flushed when the 1 s mark was crossed, whole block
        // simulate a crash: the writer is dropped without finish()
        w.write(&vec![0.1f32; 100]).unwrap();
        drop(w);
        let fixed = repair_part(&part).unwrap().unwrap();
        assert!(fixed.ends_with("000001.wav"));
        assert_eq!(data_len(&fixed), 40_000); // unflushed tail lost: at most about a second
        let _ = fs::remove_dir_all(&d);
    }

    #[test]
    fn repair_drops_a_torn_byte_and_an_empty_part() {
        let d = tmp("torn");
        fs::create_dir_all(&d).unwrap();
        let p = d.join("000003.wav.part");
        let mut bytes = header(0).to_vec();
        bytes.extend_from_slice(&[1, 2, 3, 4, 5]);
        fs::write(&p, &bytes).unwrap();
        let fixed = repair_part(&p).unwrap().unwrap();
        assert_eq!(data_len(&fixed), 4);
        let e = d.join("000004.wav.part");
        fs::write(&e, header(0)).unwrap();
        assert!(repair_part(&e).unwrap().is_none());
        assert!(!e.exists());
        let _ = fs::remove_dir_all(&d);
    }

    #[test]
    fn resuming_continues_the_numbering_and_the_timeline() {
        let d = tmp("resume");
        let mut w = ChunkWriter::new(&d, 1, 4).unwrap();
        assert_eq!(w.samples(), 48_000);
        w.write(&vec![0.0f32; 16_000]).unwrap();
        assert!(d.join("000004.wav").exists());
        assert_eq!(w.seconds(), 4.0);
        let _ = fs::remove_dir_all(&d);
    }

    #[test]
    fn silence_pads_the_timeline() {
        let d = tmp("silence");
        let mut w = ChunkWriter::new(&d, 10, 1).unwrap();
        w.write_silence(8_000).unwrap();
        assert_eq!(w.samples(), 8_000);
        w.finish().unwrap();
        let (all, _) = scan_track(&d);
        assert_eq!(data_len(&all[0]), 16_000);
        let _ = fs::remove_dir_all(&d);
    }

    #[test]
    fn finishing_an_empty_chunk_leaves_nothing() {
        let d = tmp("empty");
        let mut w = ChunkWriter::new(&d, 1, 1).unwrap();
        w.write(&vec![0.0f32; 16_000]).unwrap(); // exactly one chunk; next not opened yet
        w.finish().unwrap();
        let (all, _) = scan_track(&d);
        assert_eq!(all.len(), 1);
        assert!(!d.join("000002.wav.part").exists());
        let _ = fs::remove_dir_all(&d);
    }

    /// A file that takes `room` more bytes and then reports a full disk.
    struct Full {
        bytes: Vec<u8>,
        pos: usize,
        room: usize,
        cut_fails: bool,
    }

    impl Write for Full {
        fn write(&mut self, b: &[u8]) -> io::Result<usize> {
            if self.room == 0 {
                return Err(io::Error::other("no space left on device"));
            }
            let n = b.len().min(self.room);
            if self.bytes.len() < self.pos + n {
                self.bytes.resize(self.pos + n, 0);
            }
            self.bytes[self.pos..self.pos + n].copy_from_slice(&b[..n]);
            self.pos += n;
            self.room -= n;
            Ok(n)
        }
        fn flush(&mut self) -> io::Result<()> {
            Ok(())
        }
    }

    impl Seek for Full {
        fn seek(&mut self, to: SeekFrom) -> io::Result<u64> {
            self.pos = match to {
                SeekFrom::Start(n) => n as usize,
                SeekFrom::End(d) => (self.bytes.len() as i64 + d) as usize,
                SeekFrom::Current(d) => (self.pos as i64 + d) as usize,
            };
            Ok(self.pos as u64)
        }
    }

    impl SetLen for Full {
        fn set_len_to(&mut self, len: u64) -> io::Result<()> {
            if self.cut_fails {
                return Err(io::Error::other("cannot cut"));
            }
            self.bytes.truncate(len as usize);
            Ok(())
        }
    }

    #[test]
    fn s9b_a_failed_partial_write_is_never_duplicated_on_retry() {
        for cut_fails in [false, true] {
            let mut f = Full { bytes: vec![9u8; 44], pos: 44, room: 3, cut_fails };
            let pending: Vec<u8> = (1..=10).collect();
            assert!(append_from_good(&mut f, 44, &pending).is_err());
            if !cut_fails {
                assert_eq!(f.bytes.len(), 44, "cut back to the last good length");
            }
            f.room = 100; // space came back; the same bytes are written again
            let good = append_from_good(&mut f, 44, &pending).unwrap();
            assert_eq!(good, 54);
            assert_eq!(f.bytes.len(), 54, "cut_fails={cut_fails}: no stretch twice");
            assert_eq!(&f.bytes[44..], &pending[..]);
        }
    }

    #[test]
    fn s9b_a_flush_that_fails_keeps_the_bytes_and_only_a_good_one_counts_as_on_disk() {
        let mut f = Full { bytes: vec![0u8; 44], pos: 0, room: 3, cut_fails: false };
        let mut b = Buffered::new();
        b.pending.extend_from_slice(&[1, 2, 3, 4, 5, 6]);
        assert!(b.commit(&mut f, 6).is_err());
        assert!(!std::mem::take(&mut b.flushed), "a failed flush is not on disk");
        assert_eq!(b.pending.len(), 6, "kept for the retry");
        assert_eq!(f.bytes.len(), 44, "cut back to the last good length");
        // more samples arrive while the disk is still full: buffered only, still not on disk
        b.pending.extend_from_slice(&[7, 8]);
        assert!(!std::mem::take(&mut b.flushed));
        f.room = 1000; // space is back
        b.commit(&mut f, 8).unwrap();
        assert!(std::mem::take(&mut b.flushed), "now it reached the disk");
        assert_eq!(&f.bytes[44..], &[1, 2, 3, 4, 5, 6, 7, 8], "written once, in order");
        assert_eq!(u32::from_le_bytes(f.bytes[40..44].try_into().unwrap()), 8, "header agrees");
        assert!(!std::mem::take(&mut b.flushed), "taking resets");
    }

    #[test]
    fn s9b_a_good_write_moves_the_good_length_by_exactly_its_size() {
        let mut f = Full { bytes: vec![0u8; 44], pos: 0, room: 1000, cut_fails: false };
        let a = append_from_good(&mut f, 44, &[1, 2, 3, 4]).unwrap();
        let b = append_from_good(&mut f, a, &[5, 6]).unwrap();
        assert_eq!((a, b), (48, 50));
        assert_eq!(&f.bytes[44..], &[1, 2, 3, 4, 5, 6]);
    }

    #[cfg(unix)]
    #[test]
    fn audio_chunks_and_their_folder_are_private() {
        use std::os::unix::fs::PermissionsExt;
        let mode = |p: &std::path::Path| std::fs::metadata(p).unwrap().permissions().mode() & 0o777;
        let d = tmp("priv");
        let track = d.join("mic");
        let mut w = ChunkWriter::new(&track, 1, 1).unwrap();
        w.write(&vec![0.1f32; 40_000]).unwrap();
        let part = w.part_path();
        assert_eq!(mode(&part), 0o600, "the chunk being written");
        w.finish().unwrap();
        assert_eq!(mode(&track), 0o700);
        for c in w.take_closed() {
            assert_eq!(mode(&c), 0o600, "{c:?}");
        }
        let _ = fs::remove_dir_all(&d);
    }
}
