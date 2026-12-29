// The stable MCP launcher (2.1 distribution: "connect works without a developer install").
//
// WHY THIS EXISTS. An AI client (Claude Desktop, Cursor, Codex, Claude Code) starts CanonGraph's
// MCP server from a COMMAND written into its own config file. A developer has the `canongraph`
// CLI for that (`uv tool install canongraph`); a person who downloaded the app has no Python, no
// uv and no terminal habit — but the app already carries a complete engine. So the engine grew a
// stdio MCP mode (`cg-sidecar mcp`, desktop/sidecar.py), and this module installs a tiny shell
// script at a path that NEVER MOVES:
//
//     ~/Library/Application Support/CanonGraph/bin/canongraph-mcp
//
// which execs the bundled engine wherever the app currently lives. A client config pointing
// INTO CanonGraph.app would break the moment the user moved the app, reinstalled it, or ran it
// from the DMG once — the script resolves the app at every start instead:
//
//   1. the bundle path this app RECORDS on every launch (`app-path`, next to `bin/`),
//   2. else Spotlight, by bundle identifier (`mdfind`), skipping mounted volumes and App
//      Translocation copies on the first pass,
//   3. else /Applications and ~/Applications.
//
// The engine's `/v1/clients/connect` prefers an installed CLI and falls back to this launcher
// (canongraph/clients_rest.py); the Rust shell tells its engine where the launcher is through
// `CG_MCP_LAUNCHER`. The script carries no token and no secret: stdio MCP needs none.
//
// NO ACCOUNT. Nothing is gated on a sign-in: the engine the launcher execs starts without any
// entitlement file, verifier or Keychain read.

use std::path::{Path, PathBuf};
use std::sync::OnceLock;

pub(crate) const LAUNCHER_NAME: &str = "canongraph-mcp";
/// The second launcher: the `canongraph` COMMAND LINE from the same engine (`cg-sidecar cli`).
/// The Claude Code integration's hooks call it (`digest`, `spool-transcript`) — a person who only
/// has the app has no other `canongraph` to run.
pub(crate) const CLI_NAME: &str = "canongraph";
pub(crate) const BUNDLE_ID: &str = "com.canongraph.desktop";

/// Where the launcher was installed this run (None: not running from an .app bundle, or the
/// install failed — the engine then falls back to the default path check on its own).
static INSTALLED: OnceLock<PathBuf> = OnceLock::new();

pub(crate) fn installed() -> Option<&'static PathBuf> {
    INSTALLED.get()
}

/// `~/Library/Application Support/CanonGraph` for a given home.
pub(crate) fn support_dir(home: &Path) -> PathBuf {
    home.join("Library").join("Application Support").join("CanonGraph")
}

pub(crate) fn launcher_path(home: &Path) -> PathBuf {
    support_dir(home).join("bin").join(LAUNCHER_NAME)
}

pub(crate) fn cli_path(home: &Path) -> PathBuf {
    support_dir(home).join("bin").join(CLI_NAME)
}

/// `<support>/hookbin/python3` — the bundled interpreter as a minimal `python3` for the Claude
/// Code hooks (they format JSON with stdlib snippets; a Mac with only the app has no python3 —
/// `/usr/bin/python3` is a stub that asks to install the developer tools). The app-installed hook
/// commands put `hookbin` first on PATH. Deliberately NOT in `bin/`, so nothing else picks it up.
pub(crate) fn hook_python_path(home: &Path) -> PathBuf {
    support_dir(home).join("hookbin").join("python3")
}

/// Which engine mode a launcher execs.
#[derive(Clone, Copy, PartialEq, Debug)]
pub(crate) enum Mode {
    /// `canongraph-mcp [serve] --profile X` → `cg-sidecar mcp --profile X` (stdio MCP)
    Mcp,
    /// `canongraph <args>` → `cg-sidecar cli <args>` (the CLI; `canongraph serve` is MCP too)
    Cli,
    /// `hookbin/python3 <args>` → `cg-sidecar py <args>` (the hooks' JSON snippets)
    Py,
}

/// The `.app` bundle an executable lives in: `<X>.app/Contents/MacOS/<exe>` → `<X>.app`.
/// None for anything else (`cargo tauri dev`, a test binary) — a dev build must not record
/// `target/debug` as "where the app lives".
pub(crate) fn app_bundle_of(exe: &Path) -> Option<PathBuf> {
    let macos = exe.parent()?;
    let contents = macos.parent()?;
    let bundle = contents.parent()?;
    let is_app = bundle.extension().map(|e| e == "app").unwrap_or(false);
    (macos.file_name()? == "MacOS" && contents.file_name()? == "Contents" && is_app)
        .then(|| bundle.to_path_buf())
}

/// The launcher script. Static text — no path is interpolated into it (the app's location is
/// DATA in `app-path`, read at run time), so nothing about where the user put the app can ever
/// become shell syntax.
pub(crate) fn launcher_script(mode: Mode) -> String {
    let tail = match mode {
        Mode::Mcp => "# Clients are configured as `canongraph-mcp serve --profile <memory>` (the CLI's own shape).\n\
                      case \"${1:-}\" in serve|mcp) shift ;; esac\n\
                      exec \"$app/$rel\" mcp \"$@\"\n",
        Mode::Cli => "exec \"$app/$rel\" cli \"$@\"\n",
        Mode::Py => "exec \"$app/$rel\" py \"$@\"\n",
    };
    let what = match mode {
        Mode::Mcp => "start CanonGraph's MCP server over stdio",
        Mode::Cli => "run the canongraph command line (the Claude Code hooks use it)",
        Mode::Py => "give the Claude Code hooks a python3 (the app's bundled interpreter)",
    };
    format!(
        r#"#!/bin/sh
# CanonGraph launcher — installed by the CanonGraph app; safe to delete (the app reinstalls it
# on its next launch). Runs to {what}. It execs the engine bundled INSIDE the app, wherever the app currently lives, so moving or
# updating the app does not break the client's configuration.
rel="Contents/Resources/engine/cg-sidecar"
# Started through a symlink (e.g. ~/.local/bin/canongraph -> this file), find the real file first:
# the recorded app path lives next to OUR bin/, not the link's.
self="$0"; n=0
while [ -L "$self" ] && [ "$n" -lt 8 ]; do
  t="$(/usr/bin/readlink "$self" 2>/dev/null)" || break
  case "$t" in /*) self="$t" ;; *) self="$(dirname "$self")/$t" ;; esac
  n=$((n + 1))
done
here="$(cd "$(dirname "$self")/.." 2>/dev/null && pwd)"
app=""
if [ -n "$here" ] && [ -f "$here/app-path" ]; then
  app="$(/bin/cat "$here/app-path" 2>/dev/null)"
fi
if [ -z "$app" ] || [ ! -x "$app/$rel" ]; then
  app="$(
    {{
      if [ "${{CG_LAUNCHER_SPOTLIGHT:-1}}" = "1" ] && [ -x /usr/bin/mdfind ]; then
        found="$(/usr/bin/mdfind "kMDItemCFBundleIdentifier == '{bundle}'" 2>/dev/null)"
        # installed copies first; a mounted DMG or an App Translocation copy only as a last resort
        printf '%s\n' "$found" | /usr/bin/grep -v -e '^/Volumes/' -e '/AppTranslocation/'
        printf '%s\n' "/Applications/CanonGraph.app" "$HOME/Applications/CanonGraph.app"
        printf '%s\n' "$found"
      else
        printf '%s\n' "/Applications/CanonGraph.app" "$HOME/Applications/CanonGraph.app"
      fi
    }} | while IFS= read -r c; do
      if [ -n "$c" ] && [ -x "$c/$rel" ]; then printf '%s\n' "$c"; break; fi
    done
  )"
fi
if [ -z "$app" ] || [ ! -x "$app/$rel" ]; then
  echo "canongraph-mcp: the CanonGraph app was not found. Open CanonGraph once (it records where it lives), or reinstall it." >&2
  exit 127
fi
{tail}"#,
        bundle = BUNDLE_ID,
        what = what,
        tail = tail
    )
}

/// Write `contents` to `path` atomically, only when it differs; `mode` applied on write.
fn write_if_changed(path: &Path, contents: &str, mode: u32) -> Result<bool, String> {
    if std::fs::read_to_string(path).map(|s| s == contents).unwrap_or(false) {
        return Ok(false);
    }
    let tmp = path.with_extension(format!("tmp-{}", std::process::id()));
    std::fs::write(&tmp, contents).map_err(|e| format!("could not write {}: {e}", tmp.display()))?;
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        std::fs::set_permissions(&tmp, std::fs::Permissions::from_mode(mode))
            .map_err(|e| format!("could not chmod {}: {e}", tmp.display()))?;
    }
    std::fs::rename(&tmp, path).map_err(|e| format!("could not install {}: {e}", path.display()))?;
    Ok(true)
}

/// Install (or refresh) the launcher under `home`, recording `app_bundle` as where the app lives.
/// Idempotent: unchanged files are not rewritten.
pub(crate) fn install(home: &Path, app_bundle: &Path) -> Result<PathBuf, String> {
    let bin = support_dir(home).join("bin");
    std::fs::create_dir_all(&bin).map_err(|e| format!("could not create {}: {e}", bin.display()))?;
    let record = support_dir(home).join("app-path");
    write_if_changed(&record, &format!("{}\n", app_bundle.display()), 0o644)?;
    write_if_changed(&cli_path(home), &launcher_script(Mode::Cli), 0o755)?;
    let hookbin = support_dir(home).join("hookbin");
    std::fs::create_dir_all(&hookbin).map_err(|e| format!("could not create {}: {e}", hookbin.display()))?;
    write_if_changed(&hook_python_path(home), &launcher_script(Mode::Py), 0o755)?;
    let path = launcher_path(home);
    write_if_changed(&path, &launcher_script(Mode::Mcp), 0o755)?;
    Ok(path)
}

/// Called once at startup: install for THIS app, remember the path for the engine's environment.
/// Returns why nothing was installed, for the engine log; never fatal.
pub(crate) fn install_for_this_app() -> Result<PathBuf, String> {
    let exe = std::env::current_exe().map_err(|e| format!("no current exe: {e}"))?;
    let bundle = app_bundle_of(&exe)
        .ok_or_else(|| "not running from an .app bundle — MCP launcher not installed".to_string())?;
    let home = std::env::var_os("HOME")
        .map(PathBuf::from)
        .ok_or_else(|| "HOME is not set — MCP launcher not installed".to_string())?;
    let path = install(&home, &bundle)?;
    let _ = INSTALLED.set(path.clone());
    Ok(path)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::process::Command;

    fn tmp(name: &str) -> PathBuf {
        let d = std::env::temp_dir().join(format!(
            "cg-launcher-{name}-{}-{}",
            std::process::id(),
            rand::random::<u32>()
        ));
        std::fs::create_dir_all(&d).unwrap();
        d
    }

    /// A fake CanonGraph.app whose "engine" prints its argv — enough to prove what the launcher
    /// execs, without starting a real engine.
    fn fake_app(dir: &Path) -> PathBuf {
        let app = dir.join("Some Folder").join("CanonGraph.app");
        let engine = app.join("Contents/Resources/engine");
        std::fs::create_dir_all(&engine).unwrap();
        let bin = engine.join("cg-sidecar");
        std::fs::write(&bin, "#!/bin/sh\necho \"engine:$0|$*\"\n").unwrap();
        use std::os::unix::fs::PermissionsExt;
        std::fs::set_permissions(&bin, std::fs::Permissions::from_mode(0o755)).unwrap();
        app
    }

    fn run(launcher: &Path, home: &Path, args: &[&str]) -> (i32, String, String) {
        let out = Command::new(launcher)
            .args(args)
            .env_clear()
            .env("HOME", home)
            .env("PATH", "/usr/bin:/bin")
            .env("CG_LAUNCHER_SPOTLIGHT", "0") // never find the developer's real app in a test
            .output()
            .unwrap();
        (
            out.status.code().unwrap_or(-1),
            String::from_utf8_lossy(&out.stdout).into_owned(),
            String::from_utf8_lossy(&out.stderr).into_owned(),
        )
    }

    #[test]
    fn the_bundle_is_found_only_from_contents_macos() {
        let b = app_bundle_of(Path::new("/Applications/CanonGraph.app/Contents/MacOS/canongraph-desktop"));
        assert_eq!(b, Some(PathBuf::from("/Applications/CanonGraph.app")));
        assert_eq!(app_bundle_of(Path::new("/repo/target/debug/canongraph-desktop")), None);
        assert_eq!(app_bundle_of(Path::new("/x/Foo/Contents/MacOS/bin")), None);
    }

    #[test]
    fn the_script_interpolates_no_path_and_names_the_bundle_id() {
        for (mode, exec) in [
            (Mode::Mcp, "exec \"$app/$rel\" mcp \"$@\""),
            (Mode::Cli, "exec \"$app/$rel\" cli \"$@\""),
            (Mode::Py, "exec \"$app/$rel\" py \"$@\""),
        ] {
            let s = launcher_script(mode);
            assert!(s.starts_with("#!/bin/sh\n"));
            assert!(s.contains(BUNDLE_ID));
            assert!(!s.contains("/Users/"), "no machine path may be baked into the script");
            assert!(s.contains(exec), "{mode:?}: {s}");
        }
    }

    #[test]
    fn it_execs_the_recorded_app_in_mcp_mode_even_with_spaces_in_the_path() {
        let home = tmp("rec");
        let app = fake_app(&home);
        let l = install(&home, &app).unwrap();
        assert_eq!(l, home.join("Library/Application Support/CanonGraph/bin/canongraph-mcp"));
        let (code, out, err) = run(&l, &home, &["serve", "--profile", "my memory"]);
        assert_eq!(code, 0, "stderr: {err}");
        assert!(out.contains("/Some Folder/CanonGraph.app/Contents/Resources/engine/cg-sidecar"), "{out}");
        assert!(out.trim_end().ends_with("|mcp --profile my memory"), "{out}");
        // the CLI launcher passes everything through, `serve` included
        let (code, out, _) = run(&cli_path(&home), &home, &["digest", "--json"]);
        assert_eq!(code, 0);
        assert!(out.trim_end().ends_with("|cli digest --json"), "{out}");
        // hookbin/python3 resolves the app too (its `..` is the support dir, like bin/'s)
        let (code, out, _) = run(&hook_python_path(&home), &home, &["-c", "print(1)"]);
        assert_eq!(code, 0);
        assert!(out.trim_end().ends_with("|py -c print(1)"), "{out}");
        std::fs::remove_dir_all(&home).ok();
    }

    #[test]
    fn a_moved_app_is_found_again_and_a_missing_one_says_so() {
        if Path::new("/Applications/CanonGraph.app").exists() {
            return; // the real app is installed on this Mac, and the launcher would rightly find it first
        }
        let home = tmp("moved");
        let app = fake_app(&home);
        let l = install(&home, &app).unwrap();
        // the user drags the app to ~/Applications: the recorded path is now stale
        let moved = home.join("Applications").join("CanonGraph.app");
        std::fs::create_dir_all(moved.parent().unwrap()).unwrap();
        std::fs::rename(&app, &moved).unwrap();
        let (code, out, _) = run(&l, &home, &["--profile", "x"]);
        assert_eq!(code, 0);
        assert!(out.contains("/Applications/CanonGraph.app/Contents/Resources/engine/cg-sidecar"), "{out}");
        assert!(out.trim_end().ends_with("|mcp --profile x"), "{out}");
        // ...and then deletes it: a sentence on stderr and exit 127, never a hang
        std::fs::remove_dir_all(&moved).unwrap();
        let (code, _, err) = run(&l, &home, &["serve"]);
        assert_eq!(code, 127);
        assert!(err.contains("CanonGraph app was not found"), "{err}");
        std::fs::remove_dir_all(&home).ok();
    }

    #[test]
    fn started_through_a_symlink_it_still_reads_its_own_record() {
        // DELIBERATE-BREAK (applied, failed, restored): resolving `..` from "$0" again.
        // `~/.local/bin/canongraph -> <support>/bin/canongraph` (what the Connections card's Fix
        // writes). The app lives somewhere ONLY the record knows (no Spotlight, not in
        // /Applications), so resolving `..` from the LINK's directory would not find it.
        let home = tmp("symlink");
        let app = fake_app(&home);
        install(&home, &app).unwrap();
        let bin = home.join(".local/bin");
        std::fs::create_dir_all(&bin).unwrap();
        let link = bin.join("canongraph");
        std::os::unix::fs::symlink(cli_path(&home), &link).unwrap();
        // ...and a relative, two-hop chain for good measure
        let hop = home.join("hop");
        std::os::unix::fs::symlink("Library/Application Support/CanonGraph/bin/canongraph-mcp", &hop).unwrap();
        let hop2 = bin.join("canongraph-mcp");
        std::os::unix::fs::symlink(&hop, &hop2).unwrap();
        let (code, out, err) = run(&link, &home, &["serve", "--profile", "x"]);
        assert_eq!(code, 0, "stderr: {err}");
        assert!(out.contains("/Some Folder/CanonGraph.app/"), "{out}");
        assert!(out.trim_end().ends_with("|cli serve --profile x"), "{out}");
        let (code, out, err) = run(&hop2, &home, &["serve", "--profile", "y"]);
        assert_eq!(code, 0, "stderr: {err}");
        assert!(out.trim_end().ends_with("|mcp --profile y"), "{out}");
        std::fs::remove_dir_all(&home).ok();
    }

    #[test]
    fn reinstalling_is_idempotent_and_updates_the_record() {
        let home = tmp("idem");
        let app = fake_app(&home);
        let l = install(&home, &app).unwrap();
        let m1 = std::fs::metadata(&l).unwrap().modified().unwrap();
        std::thread::sleep(std::time::Duration::from_millis(20));
        install(&home, &app).unwrap();
        assert_eq!(std::fs::metadata(&l).unwrap().modified().unwrap(), m1, "unchanged script rewritten");
        let other = home.join("Elsewhere.app");
        install(&home, &other).unwrap();
        let rec = std::fs::read_to_string(support_dir(&home).join("app-path")).unwrap();
        assert_eq!(rec.trim_end(), other.display().to_string());
        use std::os::unix::fs::PermissionsExt;
        assert_eq!(std::fs::metadata(&l).unwrap().permissions().mode() & 0o777, 0o755);
        std::fs::remove_dir_all(&home).ok();
    }
}
