//! A local model server left running by an app that died (force quit, crash, killed under memory
//! pressure) is found and stopped at the next start, instead of a second one being started beside it.
//!
//! WHAT IS WRITTEN. When the app starts the model server it writes ONE small file beside the model
//! settings (`llm-child.json`): the child's pid, its start time and its executable, as the system's
//! own process listing reported them right after the spawn. If the listing cannot be read then, no
//! file is written: a process that cannot be identified later is never touched.
//!
//! WHAT IS DONE AT THE NEXT START. Before a new server is started, the file is read. A process is
//! asked to stop (SIGTERM, a short wait, then SIGKILL of that same pid) ONLY when it still exists AND
//! its start time AND its executable both equal what was recorded. Pids are reused, so a pid on its
//! own proves nothing. In every other case (no such process, any mismatch, the file unreadable or
//! damaged, the listing unavailable) nothing is killed and the file is removed.
//!
//! The decision is a pure function (`decide`); the rest takes the process listing and the signals as
//! arguments so tests never look at, or signal, a real process.

use std::path::{Path, PathBuf};
use std::time::Duration;

use serde::{Deserialize, Serialize};

const FILE: &str = "llm-child.json";
/// How long a stopped server gets to exit before SIGKILL, and how often that is checked.
pub const GRACE: Duration = Duration::from_secs(5);
pub const POLL: Duration = Duration::from_millis(200);

/// What identifies a process beyond its pid.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct ProcId {
    /// The start time as the process listing prints it (second resolution).
    pub started: String,
    /// The executable path as the process listing prints it.
    pub exe: String,
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct ChildRecord {
    pub pid: u32,
    #[serde(flatten)]
    pub id: ProcId,
}

/// What a live process looks like to the reaper: its identity and its parent.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Live {
    pub id: ProcId,
    pub ppid: u32,
}

#[derive(Debug, PartialEq, Eq)]
pub enum Verdict {
    /// Provably a model server this app started before, left behind by an app that is gone: ask it to stop.
    Stop,
    /// Nothing to kill and the record is spent (no such process, any mismatch, a damaged file).
    Leave,
    /// It is the recorded server but it is not an orphan (its parent is alive: a running copy of the app
    /// owns it, or it is our own child): kill nothing and leave the record alone.
    Keep,
}

/// The parent a process has once the app that started it is gone (launchd).
const ORPHAN_PPID: u32 = 1;

/// Is the process now at the recorded pid the one that was recorded, AND an orphan? Pure.
/// `record` is None for a missing or damaged file, `live` is None when no such process exists or it
/// could not be identified. `own_pid` is a child this app holds right now.
pub fn decide(record: Option<&ChildRecord>, live: Option<&Live>, own_pid: Option<u32>) -> Verdict {
    let (Some(rec), Some(live)) = (record, live) else { return Verdict::Leave };
    if rec.pid == 0 || rec.id.started.is_empty() || rec.id.exe.is_empty() || rec.id != live.id {
        return Verdict::Leave;
    }
    if Some(rec.pid) == own_pid || live.ppid != ORPHAN_PPID {
        return Verdict::Keep;
    }
    Verdict::Stop
}

/// Build a `ProcId` from the two listing columns; None if either is empty. Pure.
pub fn parse_listing(started: &str, exe: &str) -> Option<ProcId> {
    let (started, exe) = (started.trim(), exe.trim());
    if started.is_empty() || exe.is_empty() {
        return None;
    }
    Some(ProcId { started: started.to_string(), exe: exe.to_string() })
}

fn file(dir: &Path) -> PathBuf {
    dir.join(FILE)
}

/// None for a missing, unreadable or damaged file.
pub fn read_record(dir: &Path) -> Option<ChildRecord> {
    serde_json::from_slice(&std::fs::read(file(dir)).ok()?).ok()
}

pub fn write_record(dir: &Path, rec: &ChildRecord) {
    let _ = std::fs::create_dir_all(dir);
    if let Ok(body) = serde_json::to_vec(rec) {
        let tmp = file(dir).with_extension("tmp");
        if std::fs::write(&tmp, body).is_ok() {
            let _ = std::fs::rename(tmp, file(dir));
        }
    }
}

pub fn remove_record(dir: &Path) {
    let _ = std::fs::remove_file(file(dir));
}

/// The signals and the listing, as arguments.
pub struct Os<'a> {
    /// Identify the process at this pid, or None (no such process, cannot tell).
    pub probe: &'a dyn Fn(u32) -> Option<Live>,
    pub terminate: &'a dyn Fn(u32),
    pub kill: &'a dyn Fn(u32),
    pub sleep: &'a dyn Fn(Duration),
}

/// Reap a leftover model server, if the record proves it is ours AND its app is gone. A spent record is
/// removed; a record naming a server some living process owns is left alone. Returns whether a process
/// was asked to stop.
pub fn reap(dir: &Path, own_pid: Option<u32>, os: &Os) -> bool {
    let record = read_record(dir);
    let live = record.as_ref().and_then(|r| (os.probe)(r.pid));
    let mut stopped = false;
    match (decide(record.as_ref(), live.as_ref(), own_pid), record.as_ref()) {
        (Verdict::Keep, _) => return false,
        (Verdict::Stop, Some(rec)) => {
            (os.terminate)(rec.pid);
            let mut waited = Duration::ZERO;
            // Each look re-checks identity: if the pid has gone, or was taken by another program in
            // the meantime, SIGKILL is not sent.
            let same = || (os.probe)(rec.pid).map(|l| l.id).as_ref() == Some(&rec.id);
            while waited < GRACE && same() {
                (os.sleep)(POLL);
                waited += POLL;
            }
            if same() {
                (os.kill)(rec.pid);
            }
            stopped = true;
        }
        _ => {}
    }
    remove_record(dir);
    stopped
}

// ── the real process listing and signals (unix only; elsewhere: cannot verify, kill nothing) ────

/// The `ps` call for one column of one pid. The time zone and the locale are pinned in ITS environment, so
/// a start time recorded in one place compares equal when read in another. Pure to build: tested.
#[cfg(unix)]
fn ps_command(field: &str, pid: u32) -> std::process::Command {
    let mut c = std::process::Command::new("/bin/ps");
    c.args(["-ww", "-o", &format!("{field}="), "-p", &pid.to_string()]).env("TZ", "UTC").env("LC_ALL", "C");
    c
}

#[cfg(unix)]
fn ps(field: &str, pid: u32) -> Option<String> {
    use std::process::Stdio;
    let out = ps_command(field, pid).stdin(Stdio::null()).stderr(Stdio::null()).output().ok()?;
    out.status.success().then(|| String::from_utf8_lossy(&out.stdout).trim().to_string())
}

#[cfg(unix)]
pub fn probe(pid: u32) -> Option<Live> {
    let id = parse_listing(&ps("lstart", pid)?, &ps("comm", pid)?)?;
    let ppid = ps("ppid", pid)?.trim().parse().ok()?;
    Some(Live { id, ppid })
}

#[cfg(not(unix))]
pub fn probe(_pid: u32) -> Option<Live> {
    None
}

#[cfg(unix)]
fn signal(flag: &str, pid: u32) {
    use std::process::{Command, Stdio};
    let _ = Command::new("/bin/kill")
        .args([flag, &pid.to_string()])
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .status();
}

pub fn terminate(pid: u32) {
    #[cfg(unix)]
    signal("-TERM", pid);
    #[cfg(not(unix))]
    let _ = pid;
}

pub fn kill(pid: u32) {
    #[cfg(unix)]
    signal("-KILL", pid);
    #[cfg(not(unix))]
    let _ = pid;
}

/// `reap` against the real system.
pub fn reap_real(dir: &Path, own_pid: Option<u32>) -> bool {
    reap(dir, own_pid, &Os { probe: &probe, terminate: &terminate, kill: &kill, sleep: &std::thread::sleep })
}

/// Record the child just spawned, if it can be identified.
pub fn record_child(dir: &Path, pid: u32) {
    if let Some(live) = probe(pid) {
        write_record(dir, &ChildRecord { pid, id: live.id });
    } else {
        remove_record(dir);
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::cell::RefCell;

    fn tmp(tag: &str) -> PathBuf {
        let d = std::env::temp_dir().join(format!("cg-s9b-orphan-{tag}-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&d);
        std::fs::create_dir_all(&d).unwrap();
        d
    }

    fn id(started: &str, exe: &str) -> ProcId {
        ProcId { started: started.into(), exe: exe.into() }
    }

    fn lv(id: ProcId) -> Live {
        Live { id, ppid: 1 }
    }

    fn lv_of(id: ProcId, ppid: u32) -> Live {
        Live { id, ppid }
    }

    fn rec(pid: u32) -> ChildRecord {
        ChildRecord { pid, id: id("Sat Dec 20 09:00:00 2026", "/opt/larch/model-server") }
    }

    #[test]
    fn s9b_decide_kills_only_on_a_full_match() {
        let r = rec(4242);
        assert_eq!(decide(Some(&r), Some(&lv(r.id.clone())), None), Verdict::Stop, "same pid, start and program");
        // the pid was reused by another program
        assert_eq!(decide(Some(&r), Some(&lv(id("Sat Dec 20 09:00:00 2026", "/usr/bin/alder"))), None), Verdict::Leave);
        // the same program started at another time (a newer copy, not the recorded one)
        assert_eq!(decide(Some(&r), Some(&lv(id("Sat Dec 20 11:30:00 2026", "/opt/larch/model-server"))), None), Verdict::Leave);
        // no such process, or it cannot be identified
        assert_eq!(decide(Some(&r), None, None), Verdict::Leave);
        // the file is damaged or missing
        assert_eq!(decide(None, Some(&lv(r.id.clone())), None), Verdict::Leave);
        // never the child this app holds right now
        assert_eq!(decide(Some(&r), Some(&lv(r.id.clone())), Some(4242)), Verdict::Keep);
        // the recorded server, but its parent is alive: a running copy of the app owns it
        assert_eq!(decide(Some(&r), Some(&lv_of(r.id.clone(), 5150)), None), Verdict::Keep);
        assert_eq!(decide(Some(&r), Some(&lv_of(r.id.clone(), 1)), None), Verdict::Stop, "reparented to launchd: an orphan");
        // a record with an empty field proves nothing
        let blank = ChildRecord { pid: 7, id: id("", "") };
        assert_eq!(decide(Some(&blank), Some(&lv(blank.id.clone())), None), Verdict::Leave);
    }

    #[test]
    fn s9b_a_listing_with_a_blank_column_is_not_an_identity() {
        assert_eq!(parse_listing("  ", "/x"), None);
        assert_eq!(parse_listing("Sat Dec 20 09:00:00 2026", ""), None);
        assert_eq!(parse_listing(" Sat Dec 20 09:00:00 2026\n", " /x\n"), Some(id("Sat Dec 20 09:00:00 2026", "/x")));
    }

    #[test]
    fn s9b_a_damaged_or_missing_file_reads_as_none() {
        let d = tmp("damaged");
        assert!(read_record(&d).is_none());
        std::fs::write(file(&d), b"{ torn").unwrap();
        assert!(read_record(&d).is_none());
        std::fs::write(file(&d), b"").unwrap();
        assert!(read_record(&d).is_none());
        write_record(&d, &rec(5));
        assert_eq!(read_record(&d), Some(rec(5)));
        remove_record(&d);
        assert!(read_record(&d).is_none());
        let _ = std::fs::remove_dir_all(&d);
    }

    /// A fake system: one process table, and a log of the signals "sent".
    struct Sys {
        table: RefCell<Vec<(u32, Live)>>,
        sent: RefCell<Vec<String>>,
        /// the process exits after this many sleeps (None: ignores SIGTERM)
        exits_after_sleeps: Option<usize>,
        sleeps: RefCell<usize>,
    }

    impl Sys {
        fn new(table: Vec<(u32, Live)>, exits_after_sleeps: Option<usize>) -> Sys {
            Sys { table: RefCell::new(table), sent: RefCell::new(vec![]), exits_after_sleeps, sleeps: RefCell::new(0) }
        }
        fn run(&self, dir: &Path, own: Option<u32>) -> bool {
            let probe = |pid: u32| self.table.borrow().iter().find(|(p, _)| *p == pid).map(|(_, i)| i.clone());
            let term = |pid: u32| self.sent.borrow_mut().push(format!("TERM {pid}"));
            let kill = |pid: u32| {
                self.sent.borrow_mut().push(format!("KILL {pid}"));
                self.table.borrow_mut().retain(|(p, _)| *p != pid);
            };
            let sleep = |_d: Duration| {
                *self.sleeps.borrow_mut() += 1;
                if Some(*self.sleeps.borrow()) == self.exits_after_sleeps {
                    self.table.borrow_mut().clear();
                }
            };
            reap(dir, own, &Os { probe: &probe, terminate: &term, kill: &kill, sleep: &sleep })
        }
    }

    #[test]
    fn s9b_a_matching_leftover_gets_term_then_exits_without_kill() {
        let d = tmp("match");
        write_record(&d, &rec(4242));
        let sys = Sys::new(vec![(4242, lv(rec(4242).id))], Some(2));
        assert!(sys.run(&d, None));
        assert_eq!(*sys.sent.borrow(), vec!["TERM 4242"], "it exited by itself: no SIGKILL");
        assert!(read_record(&d).is_none(), "the record is spent");
    }

    #[test]
    fn s9b_a_leftover_that_ignores_term_is_killed_after_the_wait() {
        let d = tmp("stubborn");
        write_record(&d, &rec(4242));
        let sys = Sys::new(vec![(4242, lv(rec(4242).id))], None);
        assert!(sys.run(&d, None));
        assert_eq!(*sys.sent.borrow(), vec!["TERM 4242", "KILL 4242"]);
        assert!(!file(&d).exists());
    }

    #[test]
    fn s9b_a_reused_pid_or_a_different_start_is_never_signalled() {
        for (tag, live) in [
            ("reused", id("Sat Dec 20 09:00:00 2026", "/usr/bin/alder")),
            ("restarted", id("Sat Dec 20 12:00:00 2026", "/opt/larch/model-server")),
        ] {
            let d = tmp(tag);
            write_record(&d, &rec(4242));
            let sys = Sys::new(vec![(4242, lv(live))], None);
            assert!(!sys.run(&d, None), "{tag}");
            assert!(sys.sent.borrow().is_empty(), "{tag}: nothing signalled");
            assert!(!file(&d).exists(), "{tag}: record removed");
            let _ = std::fs::remove_dir_all(&d);
        }
    }

    #[test]
    fn s9b_a_pid_taken_over_during_the_wait_is_not_killed() {
        let d = tmp("takeover");
        write_record(&d, &rec(4242));
        let sys = Sys::new(vec![(4242, lv(rec(4242).id))], None);
        // after TERM the old process exits and another program gets the pid
        let probe_calls = RefCell::new(0u32);
        let probe = |pid: u32| {
            *probe_calls.borrow_mut() += 1;
            if *probe_calls.borrow() <= 2 {
                Some(lv(rec(pid).id))
            } else {
                Some(lv(id("Sat Dec 20 09:00:03 2026", "/usr/bin/sorrel")))
            }
        };
        let term = |pid: u32| sys.sent.borrow_mut().push(format!("TERM {pid}"));
        let kill = |pid: u32| sys.sent.borrow_mut().push(format!("KILL {pid}"));
        let sleep = |_d: Duration| {};
        reap(&d, None, &Os { probe: &probe, terminate: &term, kill: &kill, sleep: &sleep });
        assert_eq!(*sys.sent.borrow(), vec!["TERM 4242"], "no SIGKILL for the new owner of the pid");
        let _ = std::fs::remove_dir_all(&d);
    }

    #[test]
    fn s9b_a_damaged_file_kills_nothing_and_is_removed() {
        let d = tmp("torn");
        std::fs::write(file(&d), b"{ torn").unwrap();
        let sys = Sys::new(vec![(4242, lv(rec(4242).id))], None);
        assert!(!sys.run(&d, None));
        assert!(sys.sent.borrow().is_empty());
        assert!(!file(&d).exists());
        let _ = std::fs::remove_dir_all(&d);
    }

    #[test]
    fn s9b_our_own_live_child_is_left_and_its_record_kept() {
        let d = tmp("own");
        write_record(&d, &rec(4242));
        let sys = Sys::new(vec![(4242, lv(rec(4242).id))], None);
        assert!(!sys.run(&d, Some(4242)));
        assert!(sys.sent.borrow().is_empty());
        assert!(read_record(&d).is_some());
        let _ = std::fs::remove_dir_all(&d);
    }

    #[test]
    fn s9b_a_matching_server_with_a_living_parent_is_not_touched_and_its_record_stays() {
        let d = tmp("living-parent");
        write_record(&d, &rec(4242));
        let sys = Sys::new(vec![(4242, lv_of(rec(4242).id, 5150))], None);
        assert!(!sys.run(&d, None));
        assert!(sys.sent.borrow().is_empty(), "a running copy owns it: no signal");
        assert_eq!(read_record(&d), Some(rec(4242)), "the record is left alone");
        let _ = std::fs::remove_dir_all(&d);
    }

    #[cfg(unix)]
    #[test]
    fn s9b_every_ps_call_pins_the_time_zone_and_the_locale() {
        for field in ["lstart", "comm", "ppid"] {
            let c = ps_command(field, 1);
            let env: std::collections::HashMap<_, _> = c.get_envs().map(|(k, v)| (k.to_os_string(), v.map(|v| v.to_os_string()))).collect();
            assert_eq!(env.get(std::ffi::OsStr::new("TZ")), Some(&Some("UTC".into())), "{field}");
            assert_eq!(env.get(std::ffi::OsStr::new("LC_ALL")), Some(&Some("C".into())), "{field}");
        }
    }

    #[test]
    fn s9b_the_wiring_reaps_before_spawning_and_removes_the_record_on_a_clean_stop() {
        let src = include_str!("llm_server.rs");
        let spawn = &src[src.find("fn spawn_child(").unwrap()..];
        let spawn = &spawn[..spawn.find("\n}\n").unwrap()];
        let reap = spawn.find("llm_orphan::reap_real").unwrap();
        assert!(reap < spawn.find("cmd.spawn()").unwrap(), "reap before the new server starts");
        assert!(spawn.contains("llm_orphan::record_child"));
        let stop = &src[src.find("pub fn stop(").unwrap()..];
        assert!(stop[..stop.find("\n}\n").unwrap()].contains("llm_orphan::remove_record"));
    }
}
