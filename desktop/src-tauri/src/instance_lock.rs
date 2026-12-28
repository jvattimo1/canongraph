//! One app at a time: an exclusive lock on a file in the app's support folder, held for the life
//! of the process. A second copy (a restart racing the old process, `open -n`, a copy from the
//! DMG) would otherwise recover the first copy's recording as "interrupted" and share its watch
//! list. The folder is an argument so tests use a temp dir.

use std::fs::{File, OpenOptions, TryLockError};
use std::path::Path;
use std::time::{Duration, Instant};

pub(crate) const LOCK_FILE: &str = "instance.lock";
/// An update or restart may still be closing the old process: wait this long before giving up.
pub(crate) const RETRY_FOR: Duration = Duration::from_secs(15);
pub(crate) const RETRY_STEP: Duration = Duration::from_millis(250);

#[derive(Debug)]
pub(crate) enum Guard {
    /// We hold the lock; keep the file open for the life of the process.
    Held(File),
    /// The lock could not be set up (read-only folder, no such folder): carry on without a guard.
    Unguarded,
    /// Another running copy holds it.
    Busy,
}

/// Take the lock, retrying while another process holds it, for at most `retry_for`.
pub(crate) fn acquire(dir: &Path, retry_for: Duration, step: Duration) -> Guard {
    if std::fs::create_dir_all(dir).is_err() {
        return Guard::Unguarded;
    }
    let file = match OpenOptions::new().create(true).truncate(false).write(true).open(dir.join(LOCK_FILE)) {
        Ok(f) => f,
        Err(_) => return Guard::Unguarded,
    };
    let began = Instant::now();
    loop {
        match file.try_lock() {
            Ok(()) => return Guard::Held(file),
            Err(TryLockError::WouldBlock) => {
                if began.elapsed() >= retry_for {
                    return Guard::Busy;
                }
                std::thread::sleep(step);
            }
            // the filesystem does not support locks: carry on without the guard
            Err(TryLockError::Error(_)) => return Guard::Unguarded,
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn tmp(tag: &str) -> std::path::PathBuf {
        let d = std::env::temp_dir().join(format!("cg-s9a-lock-{tag}-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&d);
        std::fs::create_dir_all(&d).unwrap();
        d
    }

    #[test]
    fn s9a_a_second_taker_is_refused_until_the_first_lets_go() {
        let d = tmp("two");
        let first = acquire(&d, Duration::ZERO, Duration::from_millis(1));
        assert!(matches!(first, Guard::Held(_)));
        let second = acquire(&d, Duration::from_millis(30), Duration::from_millis(5));
        assert!(matches!(second, Guard::Busy), "{second:?}");
        drop(first);
        assert!(matches!(acquire(&d, Duration::ZERO, Duration::from_millis(1)), Guard::Held(_)));
        let _ = std::fs::remove_dir_all(&d);
    }

    #[test]
    fn s9a_a_taker_waits_for_a_closing_old_process() {
        let d = tmp("wait");
        let first = acquire(&d, Duration::ZERO, Duration::from_millis(1));
        let t = std::thread::spawn(move || {
            std::thread::sleep(Duration::from_millis(100));
            drop(first);
        });
        let got = acquire(&d, Duration::from_secs(5), Duration::from_millis(10));
        assert!(matches!(got, Guard::Held(_)), "{got:?}");
        t.join().unwrap();
        let _ = std::fs::remove_dir_all(&d);
    }

    #[test]
    fn s9a_a_lock_that_cannot_be_made_does_not_stop_the_app() {
        let d = tmp("ro");
        // a FILE where the folder should be: neither the folder nor the lock file can be made
        let blocker = d.join("not-a-folder");
        std::fs::write(&blocker, b"x").unwrap();
        let got = acquire(&blocker.join("inner"), Duration::from_millis(30), Duration::from_millis(5));
        assert!(matches!(got, Guard::Unguarded), "{got:?}");
        let _ = std::fs::remove_dir_all(&d);
    }
}
