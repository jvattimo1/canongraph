//! Files the app keeps for the person alone: call audio, notes, session files and the plaintext
//! copies of dropped files. They are made readable by the owner only (folders 0700, files 0600),
//! so another account on the Mac, or a process running as a different user, cannot read them.
//! On non-unix targets these are plain std calls.

use std::fs::{self, File, OpenOptions};
use std::io;
use std::path::Path;

/// Create `dir` and any missing parents, each new folder 0700, then make sure `dir` itself is 0700
/// (a folder made by an older version has the default mode). Not recursive into existing contents.
pub fn create_private_dir_all(dir: &Path) -> io::Result<()> {
    #[cfg(unix)]
    {
        use std::os::unix::fs::DirBuilderExt;
        fs::DirBuilder::new().recursive(true).mode(0o700).create(dir)?;
    }
    #[cfg(not(unix))]
    fs::create_dir_all(dir)?;
    tighten_dir(dir)
}

/// Set an existing folder to 0700 (no-op off unix). Does not touch what is inside it.
pub fn tighten_dir(dir: &Path) -> io::Result<()> {
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        let mode = fs::metadata(dir)?.permissions().mode() & 0o777;
        if mode != 0o700 {
            fs::set_permissions(dir, fs::Permissions::from_mode(0o700))?;
        }
    }
    #[cfg(not(unix))]
    let _ = dir;
    Ok(())
}

/// `OpenOptions` whose new files are created 0600. (An existing file keeps its mode; callers that
/// reuse a path create it fresh.)
pub fn private_open_options() -> OpenOptions {
    let mut o = OpenOptions::new();
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        o.mode(0o600);
    }
    o
}

/// Write `bytes` to a new or truncated file that only the owner can read.
pub fn write_private(path: &Path, bytes: &[u8]) -> io::Result<()> {
    use std::io::Write;
    let mut f: File = private_open_options().create(true).write(true).truncate(true).open(path)?;
    f.write_all(bytes)
}

/// Like `write_private`, and the bytes are on disk (fsync) before the caller renames the file over a
/// good one: a power loss cannot leave a zero-length file under the final name.
pub fn write_private_synced(path: &Path, bytes: &[u8]) -> io::Result<()> {
    use std::io::Write;
    let mut f: File = private_open_options().create(true).write(true).truncate(true).open(path)?;
    f.write_all(bytes)?;
    f.sync_all()
}

/// Where an unreadable state file goes: `<name>.bad`, else `<name>.bad.1`; None when both are taken (the
/// oldest evidence is never overwritten). Pure over the folder: tested.
pub fn bad_name(path: &Path) -> Option<std::path::PathBuf> {
    let mut first = path.as_os_str().to_owned();
    first.push(".bad");
    let first = std::path::PathBuf::from(first);
    if !first.exists() {
        return Some(first);
    }
    let mut second = first.as_os_str().to_owned();
    second.push(".1");
    let second = std::path::PathBuf::from(second);
    (!second.exists()).then_some(second)
}

/// Move an unreadable file aside without overwriting an earlier one. False: both names taken, the
/// file was left where it is.
pub fn set_aside_bad(path: &Path) -> bool {
    match bad_name(path) {
        Some(to) => fs::rename(path, to).is_ok(),
        None => false,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn tmp(tag: &str) -> std::path::PathBuf {
        let d = std::env::temp_dir().join(format!("cg-private-{}-{tag}", std::process::id()));
        let _ = fs::remove_dir_all(&d);
        fs::create_dir_all(&d).unwrap();
        d
    }

    #[cfg(unix)]
    fn mode(p: &Path) -> u32 {
        use std::os::unix::fs::PermissionsExt;
        fs::metadata(p).unwrap().permissions().mode() & 0o777
    }

    #[cfg(unix)]
    #[test]
    fn new_folders_are_0700_and_new_files_0600() {
        let base = tmp("new");
        let dir = base.join("a").join("b");
        create_private_dir_all(&dir).unwrap();
        assert_eq!(mode(&dir), 0o700);
        assert_eq!(mode(&base.join("a")), 0o700);
        let f = dir.join("x.json");
        write_private(&f, b"{}").unwrap();
        assert_eq!(mode(&f), 0o600);
        let _ = fs::remove_dir_all(&base);
    }

    #[cfg(unix)]
    #[test]
    fn an_existing_open_folder_is_tightened() {
        use std::os::unix::fs::PermissionsExt;
        let base = tmp("old");
        let dir = base.join("recordings");
        fs::create_dir_all(&dir).unwrap();
        fs::set_permissions(&dir, fs::Permissions::from_mode(0o755)).unwrap();
        create_private_dir_all(&dir).unwrap();
        assert_eq!(mode(&dir), 0o700);
        let _ = fs::remove_dir_all(&base);
    }
}
