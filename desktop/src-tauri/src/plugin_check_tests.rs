// Tests for plugin_check.rs. Every test builds a whole fake Mac in a temp dir — a HOME with a
// Claude Code plugin cache, a uv-style venv engine, the app's launchers, ~/.canongraph — and a
// fake login PATH. Nothing under the real ~/.claude, ~/.local, ~/Library or ~/.canongraph is read
// or written.

use super::*;
use std::os::unix::fs::{symlink, PermissionsExt};

const PINNED: &str = r#"{
  "mcpServers": {
    "canongraph": {
      "command": "canongraph",
      "args": ["serve", "--profile", "default"]
    }
  }
}
"#;

struct M {
    root: PathBuf,
}

impl Drop for M {
    fn drop(&mut self) {
        std::fs::remove_dir_all(&self.root).ok();
    }
}

impl M {
    fn new(name: &str) -> M {
        let root = std::env::temp_dir().join(format!(
            "cg-plugincheck-{name}-{}-{}",
            std::process::id(),
            rand::random::<u32>()
        ));
        std::fs::create_dir_all(root.join("home")).unwrap();
        M { root: std::fs::canonicalize(&root).unwrap() }
    }
    fn home(&self) -> PathBuf {
        self.root.join("home")
    }
    fn cg_home(&self) -> PathBuf {
        self.home().join(".canongraph")
    }
    fn local_bin(&self) -> PathBuf {
        self.home().join(".local/bin")
    }
    fn ctx(&self, dirs: &[PathBuf]) -> Ctx {
        Ctx {
            home: self.home(),
            cg_home: self.cg_home(),
            path_dirs: dirs.to_vec(),
            path_source: "login_shell",
            app_compat: 1,
            app_schema: 18,
        }
    }
    /// The usual login PATH: ~/.local/bin first, then a Homebrew-ish dir, then the system.
    fn std_ctx(&self) -> Ctx {
        self.ctx(&[self.local_bin(), self.root.join("brew/bin"), PathBuf::from("/usr/bin")])
    }
    fn write(&self, p: &Path, body: &str) -> PathBuf {
        std::fs::create_dir_all(p.parent().unwrap()).unwrap();
        std::fs::write(p, body).unwrap();
        p.to_path_buf()
    }
    fn exe(&self, p: &Path, body: &str) -> PathBuf {
        self.write(p, body);
        std::fs::set_permissions(p, std::fs::Permissions::from_mode(0o755)).unwrap();
        p.to_path_buf()
    }
    /// The Claude Code plugin, registered in installed_plugins.json like the real client does.
    fn plugin(&self, mcp_json: &str) -> PathBuf {
        let dir = self.home().join(".claude/plugins/cache/canongraph/canongraph/0.1.0");
        self.write(&dir.join(".claude-plugin/plugin.json"), r#"{"name": "canongraph", "version": "0.1.0"}"#);
        self.write(&dir.join(".mcp.json"), mcp_json);
        let reg = serde_json::json!({"version": 2, "plugins": {"canongraph@canongraph": [
            {"scope": "user", "installPath": dir, "version": "0.1.0"}]}});
        self.write(&self.home().join(".claude/plugins/installed_plugins.json"), &reg.to_string());
        dir
    }
    /// The app's launchers, as launcher::install writes them.
    fn app(&self) {
        launcher::install(&self.home(), &self.root.join("CanonGraph.app")).unwrap();
    }
    /// A `uv tool install canongraph` venv; returns its console script.
    fn uv_engine(&self, compat: Option<u32>, schema: u32) -> PathBuf {
        let venv = self.home().join(".local/share/uv/tools/canongraph");
        self.exe(&venv.join("bin/python"), "#!/bin/sh\nexit 0\n");
        let sp = venv.join("lib/python3.13/site-packages");
        self.write(&sp.join("canongraph-2.1.0.dist-info/METADATA"), "Name: canongraph\nVersion: 2.1.0\n");
        self.write(&sp.join("canongraph/backends/log_base.py"), &migrations(schema));
        if let Some(c) = compat {
            self.write(&sp.join("canongraph/engine_compat.py"), &format!("COMPAT_LEVEL = {c}\n"));
        }
        self.exe(
            &venv.join("bin/canongraph"),
            &format!("#!{}\n# -*- coding: utf-8 -*-\nimport sys\n", venv.join("bin/python").display()),
        )
    }
    /// ~/.local/bin/canongraph -> the venv's script (what uv does).
    fn uv_on_path(&self, compat: Option<u32>, schema: u32) -> PathBuf {
        let script = self.uv_engine(compat, schema);
        std::fs::create_dir_all(self.local_bin()).unwrap();
        let link = self.local_bin().join("canongraph");
        symlink(&script, &link).unwrap();
        link
    }
    fn memories(&self, names: &[&str], active: Option<&str>) {
        for n in names {
            self.write(&self.cg_home().join(n).join("topology.yaml"), "vertical: x\n");
        }
        if let Some(a) = active {
            self.write(&self.cg_home().join("config.json"), &format!("{{\"active\": \"{a}\"}}"));
        }
    }
    /// The owner's Mac on the day of the bug.
    fn owners_mac(&self) -> PathBuf {
        let dir = self.plugin(PINNED);
        self.app();
        self.uv_on_path(None, 18);
        self.memories(&["default", "Harborview"], Some("Harborview"));
        dir
    }
}

fn migrations(n: u32) -> String {
    let mut s = String::from("SCHEMA = \"\"\"\nCREATE TABLE x (\n    (1, 2)\n);\n\"\"\"\n\n_MIGRATIONS = [\n    (1, SCHEMA),\n");
    for v in 2..=n {
        s.push_str(&format!("    ({v}, \"\"\"\nALTER TABLE t ADD COLUMN c{v} TEXT;\n\"\"\"),\n"));
    }
    s.push_str("]\n\n_DATA_MIGRATIONS = frozenset({15})\nSCHEMA_VERSION = _MIGRATIONS[-1][0]\n    (99, 'after the list')\n");
    s
}

// ── the parsers ────────────────────────────────────────────────────────────────────────────────

#[test]
fn the_baked_in_identity_is_this_trees_engine() {
    // build.rs read the same two files; the test re-reads them so a parser that drifts from the
    // source layout fails HERE, not in the field.
    let compat = include_str!("../../../canongraph/engine_compat.py");
    let log_base = include_str!("../../../canongraph/backends/log_base.py");
    assert_eq!(parse_compat_level(compat), Some(app_compat_level()));
    assert_eq!(parse_schema_version(log_base), Some(app_schema_version()));
    assert!(app_compat_level() >= 1);
    assert!(app_schema_version() >= 18);
}

#[test]
fn the_schema_parser_reads_only_the_migrations_list() {
    assert_eq!(parse_schema_version(&migrations(18)), Some(18));
    assert_eq!(parse_schema_version(&migrations(3)), Some(3));
    assert_eq!(parse_schema_version("no list here"), None);
    assert_eq!(parse_compat_level("x = 1\nCOMPAT_LEVEL = 7  # why\n"), Some(7));
    assert_eq!(parse_compat_level("    COMPAT_LEVEL = 7\n"), None, "only a top-level assignment counts");
    assert_eq!(parse_compat_level(""), None);
}

#[test]
fn stamps_are_utc_calendar_times() {
    assert_eq!(stamp(0), "19700101-000000");
    assert_eq!(stamp(1_790_000_000), "20260921-141320");
    assert_eq!(stamp(951_782_400), "20000229-000000"); // a leap day
}

// ── the login PATH ─────────────────────────────────────────────────────────────────────────────

#[test]
fn the_login_shells_path_is_read_between_the_markers() {
    let m = M::new("shell");
    // A "shell" whose rc prints noise, then runs the probe with a PATH only it knows.
    let sh = m.exe(
        &m.root.join("fake-zsh"),
        "#!/bin/sh\necho 'Welcome back!'\n[ \"$1 $2 $3\" = '-l -i -c' ] || exit 3\nPATH=/from/login:/opt/x/bin; export PATH\neval \"$4\"\necho 'bye'\n",
    );
    let dirs = login_shell_path(&sh, &m.home(), Duration::from_secs(5)).expect("a PATH");
    assert_eq!(dirs, vec![PathBuf::from("/from/login"), PathBuf::from("/opt/x/bin")]);
    assert_eq!(parse_marked_path("junk __CG_PATH_BEGIN__/a:/b__CG_PATH_END__\n"), Some("/a:/b".into()));
    assert_eq!(parse_marked_path("no markers"), None);
}

#[test]
fn a_hanging_shell_is_abandoned_not_waited_for() {
    // DELIBERATE-BREAK (applied, failed, restored): a plain blocking recv() waited the full 30s.
    let m = M::new("hang");
    let sh = m.exe(&m.root.join("slow-zsh"), "#!/bin/sh\nsleep 30\n");
    let t = std::time::Instant::now();
    assert_eq!(login_shell_path(&sh, &m.home(), Duration::from_millis(300)), None);
    assert!(t.elapsed() < Duration::from_secs(5), "waited {:?}", t.elapsed());
    assert_eq!(login_shell_path(&m.root.join("no-such-shell"), &m.home(), Duration::from_secs(1)), None);
}

#[test]
fn the_fallback_puts_the_users_dirs_first_then_the_process_path() {
    let h = PathBuf::from("/Users/x");
    let v = fallback_path(&h, "/usr/bin:/bin:/opt/homebrew/bin");
    assert_eq!(v[0], h.join(".local/bin"));
    let brew = v.iter().position(|d| d == Path::new("/opt/homebrew/bin")).unwrap();
    let usr = v.iter().position(|d| d == Path::new("/usr/bin")).unwrap();
    assert!(brew < usr);
    assert_eq!(v.iter().filter(|d| *d == Path::new("/opt/homebrew/bin")).count(), 1, "no duplicates");
}

#[test]
fn which_takes_the_first_executable_file_on_the_path() {
    let m = M::new("which");
    let a = m.root.join("a");
    let b = m.root.join("b");
    let c = m.root.join("c");
    m.write(&a.join("canongraph"), "not executable");
    std::fs::create_dir_all(b.join("canongraph")).unwrap(); // a directory by that name
    let real = m.exe(&c.join("canongraph"), "#!/bin/sh\n");
    let dirs = vec![a.clone(), b.clone(), c.clone()];
    assert_eq!(which_in("canongraph", &dirs), Some(real.clone()));
    assert_eq!(which_in(real.to_str().unwrap(), &[]), Some(real.clone()), "a full path is taken as is");
    assert_eq!(which_in("canongraph", &[a, b]), None);
    assert_eq!(which_in("", &dirs), None);
}

// ── the owner's Mac ────────────────────────────────────────────────────────────────────────────

#[test]
fn the_owners_mac_is_reported_as_an_older_engine_on_another_memory() {
    // DELIBERATE-BREAK (applied, failed, restored): `is_app_engine` returning true for any file
    // turned this into "app" — the exact lie the card used to tell.
    let m = M::new("owner");
    let dir = m.owners_mac();
    let c = check(&m.std_ctx(), "Harborview", 1_790_000_000);
    assert!(c.plugin);
    assert_eq!(c.plugin_dir.as_deref(), Some(dir.to_str().unwrap()));
    assert_eq!(c.plugin_version.as_deref(), Some("0.1.0"));
    assert_eq!(c.command.as_deref(), Some("canongraph"));
    assert_eq!(c.args, vec!["serve", "--profile", "default"]);
    assert_eq!(c.resolved.as_deref(), Some(m.local_bin().join("canongraph").to_str().unwrap()));
    assert_eq!(c.engine_state, "older");
    let e = c.engine.as_ref().unwrap();
    assert_eq!(e.version.as_deref(), Some("2.1.0"), "same version string as the app — not what decides");
    assert_eq!(e.compat_level, Some(0), "no engine_compat.py: predates the marker");
    assert_eq!(e.schema_version, Some(18));
    assert!(e.real_path.ends_with(".local/share/uv/tools/canongraph/bin/canongraph"), "{}", e.real_path);
    assert!(e.installed_at.is_some());
    // Fix: back up the PATH entry (the link itself), link the app's CLI launcher there.
    let fix = c.fix.as_ref().expect("a fix");
    assert_eq!(fix.link, m.local_bin().join("canongraph").to_str().unwrap());
    assert_eq!(fix.backup.as_deref(), Some(m.local_bin().join("canongraph.backup-20260921-141320").to_str().unwrap()));
    assert_eq!(fix.target, launcher::cli_path(&m.home()).to_str().unwrap());
    // ...and the memory: pinned to `default` while Harborview is open.
    assert_eq!(c.profile.as_deref(), Some("default"));
    assert_eq!(c.profile_source.as_deref(), Some("arg"));
    assert!(!c.same_memory);
    let sw = c.switch.as_ref().expect("a switch");
    assert_eq!((sw.from.as_str(), sw.to.as_str()), ("default", "Harborview"));
    assert_eq!(sw.files, vec![dir.join(".mcp.json").to_str().unwrap().to_string()]);
    assert!(c.undo_fix.is_none() && c.undo_switch.is_empty());
}

#[test]
fn fix_backs_up_links_the_app_and_undo_puts_it_back() {
    // DELIBERATE-BREAK (applied, failed, restored): replacing the rename with remove_file (the
    // "just delete the old one" shortcut) fails the backup assertions below.
    let m = M::new("fix");
    m.owners_mac();
    let ctx = m.std_ctx();
    let link = m.local_bin().join("canongraph");
    let old_target = std::fs::read_link(&link).unwrap();
    let done = fix_engine(&ctx, "Harborview", 1_790_000_000).unwrap();
    assert_eq!(done.changed, vec![link.to_str().unwrap().to_string()]);
    let backup = PathBuf::from(&done.backups[0]);
    // the old one is still there, still the same symlink to the same venv
    assert_eq!(std::fs::read_link(&backup).unwrap(), old_target);
    assert_eq!(std::fs::read_link(&link).unwrap(), launcher::cli_path(&m.home()));
    // detection now tells the truth the other way
    let c = check(&ctx, "Harborview", 1_790_000_100);
    assert_eq!(c.engine_state, "app");
    assert!(c.fix.is_none());
    assert_eq!(c.undo_fix.as_deref(), Some(backup.to_str().unwrap()));
    // a second Fix has nothing to do — and says so
    assert!(fix_engine(&ctx, "Harborview", 1_790_000_200).unwrap_err().contains("already runs"));
    // Undo
    undo_engine(&ctx, "Harborview", 1_790_000_300).unwrap();
    assert_eq!(std::fs::read_link(&link).unwrap(), old_target);
    assert!(backup.symlink_metadata().is_err(), "the backup was moved back, not copied");
    assert_eq!(check(&ctx, "Harborview", 1_790_000_400).engine_state, "older");
}

#[test]
fn undo_touches_only_the_apps_own_link() {
    let m = M::new("undo-guard");
    m.owners_mac();
    let ctx = m.std_ctx();
    fix_engine(&ctx, "Harborview", 1_790_000_000).unwrap();
    // the user (or uv) replaces our link with something else
    let link = m.local_bin().join("canongraph");
    std::fs::remove_file(&link).unwrap();
    m.exe(&link, "#!/bin/sh\necho mine\n");
    let err = undo_engine(&ctx, "Harborview", 1_790_000_100).unwrap_err();
    assert!(err.contains("no CanonGraph backup"), "{err}");
    assert_eq!(std::fs::read_to_string(&link).unwrap(), "#!/bin/sh\necho mine\n");
}

#[test]
fn a_failed_link_restores_the_original() {
    let m = M::new("fix-fail");
    m.owners_mac();
    let link = m.local_bin().join("canongraph");
    let before = std::fs::read_link(&link).unwrap();
    // a read-only bin dir: the rename itself fails, and nothing moves
    std::fs::set_permissions(m.local_bin(), std::fs::Permissions::from_mode(0o555)).unwrap();
    let r = fix_engine(&m.std_ctx(), "Harborview", 1_790_000_000);
    std::fs::set_permissions(m.local_bin(), std::fs::Permissions::from_mode(0o755)).unwrap();
    assert!(r.unwrap_err().contains("could not move"));
    assert_eq!(std::fs::read_link(&link).unwrap(), before);
}

// ── engine states ──────────────────────────────────────────────────────────────────────────────

#[test]
fn the_apps_launcher_by_symlink_or_copy_is_the_app_engine() {
    let m = M::new("app");
    m.plugin(PINNED);
    m.app();
    m.memories(&["default"], None);
    std::fs::create_dir_all(m.local_bin()).unwrap();
    // the owner's manual repair: a symlink
    symlink(launcher::cli_path(&m.home()), m.local_bin().join("canongraph")).unwrap();
    let c = check(&m.std_ctx(), "default", 0);
    assert_eq!(c.engine_state, "app");
    assert!(c.engine.is_none() && c.fix.is_none() && c.fix_blocked.is_none());
    assert!(c.same_memory);
    assert!(c.undo_fix.is_none(), "no backup of ours exists");
    // a byte-identical copy elsewhere on PATH
    std::fs::remove_file(m.local_bin().join("canongraph")).unwrap();
    m.exe(&m.root.join("brew/bin/canongraph"), &launcher::launcher_script(launcher::Mode::Cli));
    assert_eq!(check(&m.std_ctx(), "default", 0).engine_state, "app");
    // a copy of an OLDER launcher script is not the app's engine
    m.exe(&m.root.join("brew/bin/canongraph"), "#!/bin/sh\nexec something\n");
    assert_eq!(check(&m.std_ctx(), "default", 0).engine_state, "unknown");
}

#[test]
fn a_same_generation_engine_is_compatible_and_left_alone() {
    let m = M::new("compat");
    m.plugin(PINNED);
    m.app();
    m.uv_on_path(Some(1), 18);
    m.memories(&["default"], None);
    let c = check(&m.std_ctx(), "default", 0);
    assert_eq!(c.engine_state, "compatible");
    assert!(c.fix.is_none() && c.fix_blocked.is_none());
    assert_eq!(c.engine.unwrap().compat_level, Some(1));
}

#[test]
fn older_and_newer_are_told_apart_on_either_axis() {
    // DELIBERATE-BREAK (applied, failed, restored): comparing only the schema version (the first
    // idea) calls the owner's engine — same schema 18, no compat marker — "compatible".
    let e = |c, s| Engine {
        real_path: String::new(),
        version: None,
        compat_level: c,
        schema_version: s,
        installed_at: None,
        package_dir: None,
    };
    assert_eq!(classify(&e(Some(0), Some(18)), 1, 18), "older");
    assert_eq!(classify(&e(Some(1), Some(17)), 1, 18), "older");
    assert_eq!(classify(&e(Some(2), Some(18)), 1, 18), "newer");
    assert_eq!(classify(&e(Some(1), Some(19)), 1, 18), "newer");
    assert_eq!(classify(&e(Some(1), Some(18)), 1, 18), "compatible");
    assert_eq!(classify(&e(None, Some(18)), 1, 18), "unknown");
    assert_eq!(classify(&e(Some(1), None), 1, 18), "unknown");
}

#[test]
fn a_newer_engine_is_flagged_too() {
    let m = M::new("newer");
    m.plugin(PINNED);
    m.app();
    m.uv_on_path(Some(2), 19);
    m.memories(&["default"], None);
    let c = check(&m.std_ctx(), "default", 0);
    assert_eq!(c.engine_state, "newer");
    assert!(c.fix.is_some());
}

#[test]
fn an_editable_install_is_read_from_its_source_tree() {
    let m = M::new("editable");
    let venv = m.root.join("venv");
    m.exe(&venv.join("bin/python"), "#!/bin/sh\n");
    let src = m.root.join("my repo");
    m.write(&src.join("canongraph/backends/log_base.py"), &migrations(18));
    m.write(&src.join("canongraph/engine_compat.py"), "COMPAT_LEVEL = 1\n");
    let dist = venv.join("lib/python3.12/site-packages/canongraph-2.2.0.dev0.dist-info");
    m.write(&dist.join("METADATA"), "Version: 2.2.0.dev0\n");
    let url = url::Url::from_file_path(&src).unwrap();
    m.write(&dist.join("direct_url.json"), &format!(r#"{{"url": "{url}", "dir_info": {{"editable": true}}}}"#));
    let script = m.exe(&venv.join("bin/canongraph"), &format!("#!{}\n", venv.join("bin/python").display()));
    let e = identify(&script);
    assert_eq!(e.version.as_deref(), Some("2.2.0.dev0"));
    assert_eq!((e.compat_level, e.schema_version), (Some(1), Some(18)));
    assert_eq!(e.package_dir.as_deref(), Some(src.join("canongraph").to_str().unwrap()));
}

#[test]
fn pips_long_path_trampoline_is_followed() {
    let m = M::new("trampoline");
    let venv = m.root.join("a very long venv path");
    m.exe(&venv.join("bin/python"), "#!/bin/sh\n");
    m.write(&venv.join("lib/python3.11/site-packages/canongraph-2.0.0.dist-info/METADATA"), "");
    m.write(&venv.join("lib/python3.11/site-packages/canongraph/backends/log_base.py"), &migrations(12));
    let script = m.exe(
        &venv.join("bin/canongraph"),
        &format!("#!/bin/sh\n'''exec' \"{}\" \"$0\" \"$@\"\n' '''\nimport sys\n", venv.join("bin/python").display()),
    );
    let e = identify(&script);
    assert_eq!(e.version.as_deref(), Some("2.0.0"));
    assert_eq!((e.compat_level, e.schema_version), (Some(0), Some(12)));
    assert_eq!(classify(&e, 1, 18), "older");
}

#[test]
fn an_unrecognisable_engine_is_unknown_and_fixable() {
    let m = M::new("unknown");
    m.plugin(PINNED);
    m.app();
    m.memories(&["default"], None);
    m.exe(&m.local_bin().join("canongraph"), "\u{7f}ELF not a script");
    let c = check(&m.std_ctx(), "default", 0);
    assert_eq!(c.engine_state, "unknown");
    let e = c.engine.unwrap();
    assert_eq!((e.version, e.compat_level), (None, None));
    assert!(c.fix.unwrap().backup.is_some());
}

#[test]
fn a_missing_command_is_fixed_by_linking_into_a_user_bin_on_the_path() {
    let m = M::new("missing");
    m.plugin(PINNED);
    m.app();
    m.memories(&["default"], None);
    let c = check(&m.std_ctx(), "default", 0);
    assert_eq!(c.engine_state, "missing");
    let fix = c.fix.unwrap();
    assert_eq!(fix.link, m.local_bin().join("canongraph").to_str().unwrap());
    assert_eq!(fix.backup, None);
    let done = fix_engine(&m.std_ctx(), "default", 0).unwrap();
    assert!(done.backups.is_empty());
    assert_eq!(check(&m.std_ctx(), "default", 0).engine_state, "app");
    // with no user bin dir on the login PATH there is nowhere to put it
    let m2 = M::new("missing2");
    m2.plugin(PINNED);
    m2.app();
    let c = check(&m2.ctx(&[PathBuf::from("/usr/bin")]), "default", 0);
    assert_eq!(c.engine_state, "missing");
    assert!(c.fix.is_none());
    assert!(c.fix_blocked.unwrap().contains("login PATH"));
}

#[test]
fn fix_is_blocked_without_the_apps_launcher_or_for_another_command() {
    let m = M::new("blocked");
    m.plugin(PINNED);
    m.uv_on_path(None, 18);
    let c = check(&m.std_ctx(), "default", 0);
    assert_eq!(c.engine_state, "older");
    assert!(c.fix.is_none());
    assert!(c.fix_blocked.unwrap().contains("reopen CanonGraph"));
    assert!(fix_engine(&m.std_ctx(), "default", 0).is_err());
    m.app();
    m.plugin(r#"{"mcpServers": {"canongraph": {"command": "uvx", "args": ["canongraph", "serve"]}}}"#);
    m.exe(&m.local_bin().join("uvx"), "#!/bin/sh\n");
    let c = check(&m.std_ctx(), "default", 0);
    assert!(c.fix_blocked.unwrap().contains("`uvx`"));
}

// ── memories ───────────────────────────────────────────────────────────────────────────────────

#[test]
fn the_served_memory_follows_profile_rs_precedence() {
    let m = M::new("profiles");
    let e = |args: &[&str], env: serde_json::Value| Entry {
        file: PathBuf::new(),
        command: "canongraph".into(),
        args: args.iter().map(|s| s.to_string()).collect(),
        env: env.as_object().cloned().unwrap_or_default(),
    };
    let none = serde_json::json!({});
    assert_eq!(served_profile(&e(&["serve", "--profile", "a"], none.clone()), &m.cg_home()), ("a".into(), "arg"));
    assert_eq!(served_profile(&e(&["serve", "-p", "b"], none.clone()), &m.cg_home()), ("b".into(), "arg"));
    assert_eq!(served_profile(&e(&["serve", "--profile=c"], none.clone()), &m.cg_home()), ("c".into(), "arg"));
    let env = serde_json::json!({"CANONGRAPH_PROFILE": "d"});
    assert_eq!(served_profile(&e(&["serve", "-p", "b"], env.clone()), &m.cg_home()), ("b".into(), "arg"));
    assert_eq!(served_profile(&e(&["serve"], env), &m.cg_home()), ("d".into(), "env"));
    assert_eq!(served_profile(&e(&["serve"], none.clone()), &m.cg_home()), ("default".into(), "default"));
    m.memories(&["Harborview"], Some("Harborview"));
    assert_eq!(served_profile(&e(&["serve"], none), &m.cg_home()), ("Harborview".into(), "active"));
}

#[test]
fn an_unpinned_plugin_follows_the_open_memory() {
    let m = M::new("unpinned");
    m.plugin(r#"{"mcpServers": {"canongraph": {"command": "canongraph", "args": ["serve"]}}}"#);
    m.app();
    std::fs::create_dir_all(m.local_bin()).unwrap();
    symlink(launcher::cli_path(&m.home()), m.local_bin().join("canongraph")).unwrap();
    m.memories(&["default", "Harborview"], Some("Harborview"));
    let c = check(&m.std_ctx(), "Harborview", 0);
    assert_eq!((c.profile.as_deref(), c.profile_source.as_deref()), (Some("Harborview"), Some("active")));
    assert!(c.same_memory && c.switch.is_none() && c.switch_blocked.is_none());
}

#[test]
fn plugin_json_is_read_when_there_is_no_mcp_json() {
    let m = M::new("pluginjson");
    let dir = m.plugin(PINNED);
    std::fs::remove_file(dir.join(".mcp.json")).unwrap();
    m.write(
        &dir.join(".claude-plugin/plugin.json"),
        r#"{"name": "canongraph", "mcpServers": {"canongraph": {"command": "canongraph", "args": ["serve", "--profile", "work"]}}}"#,
    );
    let c = check(&m.std_ctx(), "work", 0);
    assert!(c.config_file.unwrap().ends_with("plugin.json"));
    assert_eq!(c.profile.as_deref(), Some("work"));
}

#[test]
fn the_newest_cached_plugin_is_used_when_the_registry_is_missing() {
    let m = M::new("cache");
    for v in ["0.9.0", "0.10.0"] {
        m.write(&m.home().join(format!(".claude/plugins/cache/mk/canongraph/{v}/.claude-plugin/plugin.json")), "{}");
    }
    let (dir, ver) = find_plugin(&m.home()).unwrap();
    assert!(dir.ends_with("0.10.0"), "{}", dir.display());
    assert_eq!(ver.as_deref(), Some("0.10.0"));
    assert!(find_plugin(&M::new("none").home()).is_none());
}

#[test]
fn switch_unpins_the_plugin_keeping_everything_else_and_undo_restores_it() {
    // DELIBERATE-BREAK (applied, failed, restored): re-serializing with serde_json (instead of
    // the text edit) reordered the keys — the byte-for-byte assertion below caught it.
    let m = M::new("switch");
    let original = r#"{
  "mcpServers": {
    "other": {"command": "x", "args": ["--profile", "default"]},
    "canongraph": {
      "command": "canongraph",
      "args": ["serve", "--profile", "default"],
      "env": {"A": "1"}
    }
  },
  "zzz": true
}
"#;
    let dir = m.plugin(original);
    m.app();
    std::fs::create_dir_all(m.local_bin()).unwrap();
    symlink(launcher::cli_path(&m.home()), m.local_bin().join("canongraph")).unwrap();
    m.memories(&["default", "Harborview"], Some("Harborview"));
    let ctx = m.std_ctx();
    let done = switch_memory(&ctx, "Harborview", 0).unwrap();
    let mcp = dir.join(".mcp.json");
    let now = std::fs::read_to_string(&mcp).unwrap();
    assert_eq!(now, original.replace(r#"["serve", "--profile", "default"]"#, r#"["serve"]"#));
    assert_eq!(done.backups, vec![format!("{}.canongraph-bak", mcp.display())]);
    assert_eq!(std::fs::read_to_string(&done.backups[0]).unwrap(), original);
    let c = check(&ctx, "Harborview", 0);
    assert!(c.same_memory, "{c:?}");
    assert_eq!(c.profile_source.as_deref(), Some("active"));
    assert_eq!(c.undo_switch, vec![mcp.to_str().unwrap().to_string()]);
    // switching memories in the app later needs nothing more: it follows the pointer
    m.memories(&[], Some("default"));
    assert!(check(&ctx, "default", 0).same_memory);
    // a second Switch has nothing to do
    assert!(switch_memory(&ctx, "default", 0).unwrap_err().contains("already uses"));
    // Undo
    undo_memory(&ctx).unwrap();
    assert_eq!(std::fs::read_to_string(&mcp).unwrap(), original);
    assert!(!Path::new(&done.backups[0]).exists());
    assert!(undo_memory(&ctx).is_err());
}

#[test]
fn switch_refuses_an_unknown_memory_or_an_env_pin() {
    let m = M::new("switch-no");
    m.plugin(PINNED);
    m.memories(&["default"], None);
    let c = check(&m.std_ctx(), "Nope", 0);
    assert!(c.switch.is_none());
    assert!(c.switch_blocked.unwrap().contains("no project named"));
    assert!(switch_memory(&m.std_ctx(), "Nope", 0).is_err());
    assert_eq!(std::fs::read_to_string(m.plugin_dir().join(".mcp.json")).unwrap(), PINNED);
    m.plugin(r#"{"mcpServers": {"canongraph": {"command": "canongraph", "args": ["serve"], "env": {"CANONGRAPH_PROFILE": "x"}}}}"#);
    m.memories(&["Harborview"], None);
    let c = check(&m.std_ctx(), "Harborview", 0);
    assert!(c.switch.is_none());
    assert!(c.switch_blocked.unwrap().contains("CANONGRAPH_PROFILE"));
}

impl M {
    fn plugin_dir(&self) -> PathBuf {
        self.home().join(".claude/plugins/cache/canongraph/canongraph/0.1.0")
    }
}

#[test]
fn the_unpin_edit_handles_every_spelling_and_refuses_the_rest() {
    let cases = [
        (r#"{"mcpServers":{"canongraph":{"command":"c","args":["serve","--profile","a b"]}}}"#,
         r#"{"mcpServers":{"canongraph":{"command":"c","args":["serve"]}}}"#),
        (r#"{"mcpServers":{"canongraph":{"command":"c","args":["--profile", "x", "serve"]}}}"#,
         r#"{"mcpServers":{"canongraph":{"command":"c","args":["serve"]}}}"#),
        (r#"{"mcpServers":{"canongraph":{"command":"c","args":["serve","-p","x"]}}}"#,
         r#"{"mcpServers":{"canongraph":{"command":"c","args":["serve"]}}}"#),
        (r#"{"mcpServers":{"canongraph":{"command":"c","args":["serve", "--profile=x"]}}}"#,
         r#"{"mcpServers":{"canongraph":{"command":"c","args":["serve"]}}}"#),
        // flat .mcp.json (no mcpServers wrapper)
        (r#"{"canongraph":{"command":"c","args":["serve","--profile","x"]}}"#,
         r#"{"canongraph":{"command":"c","args":["serve"]}}"#),
        // another server with the SAME tokens first: only canongraph's are removed
        (r#"{"mcpServers":{"o":{"args":["serve","--profile","x"]},"canongraph":{"args":["serve","--profile","x"]}}}"#,
         r#"{"mcpServers":{"o":{"args":["serve","--profile","x"]},"canongraph":{"args":["serve"]}}}"#),
    ];
    for (i, o) in cases {
        assert_eq!(unpin_text(i).unwrap(), o, "input: {i}");
    }
    assert!(unpin_text("{not json").unwrap_err().contains("not valid JSON"));
    assert!(unpin_text(r#"{"mcpServers":{"canongraph":{"args":["serve"]}}}"#).unwrap_err().contains("does not pin"));
    assert!(unpin_text(r#"{"mcpServers":{}}"#).is_err());
}

#[test]
fn memory_names_from_the_page_are_checked() {
    assert!(valid_memory_name("Harborview") && valid_memory_name("a.b-c_d"));
    for bad in ["", ".", "..", "../x", "a/b", "a b"] {
        assert!(!valid_memory_name(bad), "{bad}");
    }
}
