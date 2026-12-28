// Handing a document to a coding agent in a Terminal window (`cg_launch_agent`): the launch gate
// and the macOS delivery script.

use super::*;

// ---- handing the work to a coding agent -------------------------------------------------------
//
// WHY THIS EXISTS. The engine contains NO LLM. It indexes, chunks, embeds and stores; it never
// reads a document and decides that "Acme Corp" is a company. That extraction is done by an AGENT
// — Claude Code, Codex — talking to the engine over MCP and PROPOSING facts, which a human then
// accepts in Review. A user who drops a PDF therefore gets a perfect index and a one-node graph,
// and nothing on screen explains why. `cg_launch_agent` is the handoff: it opens the agent the
// user already has, in a terminal, already holding the prompt for this document.
//
// THREE PROPERTIES THIS CODE EXISTS TO HOLD, in the order they matter:
//
//   1. THE PROMPT IS NEVER SHELL TEXT. It carries a document title and a memory name — both user
//      data, both arriving from a file someone else may have written. See RUN_COMMAND for the
//      whole mechanism; the short version is that no part of a launch is ever interpolated into
//      anything a shell parses.
//   2. ONLY AN AGENT BINARY IS LAUNCHED. `plan_agent_launch` is to this command what
//      `resolve_api_url` is to `cg_call`: the single gate, refusing anything that is not one of
//      the two programs this app knows, with a structural reason rather than prose.
//   3. THE WEBVIEW GAINS NOTHING. This is an app command (`generate_handler!`), so it is not
//      ACL-checked — exactly like `cg_pick_files` — and it adds no capability. The page still
//      cannot run programs: it can ask for THIS launch, of THESE programs, and nothing else.
//      `acl::the_webview_may_not_run_programs` is unchanged and still passes.

/// The agents this app can hand off to, as `(agent id, the file name its binary must have)`.
///
/// BOTH COLUMNS COME FROM THE ENGINE, and they are deliberately not the same string.
/// `GET /v1/agents` reports one row per agent as
/// `{name, id, wired, launchable, cli_path, config_path}`; the ids are
/// `canongraph/desktop_clients.py`'s `_RAIL_CLIENTS`, and the binary names are its `_AGENT_CLI`
/// map. Claude Code's id is `claude-code` while its binary is `claude` — mixing those two up is
/// the obvious mistake here, and it would produce an app that refuses the agent the user has.
///
/// The second column is the load-bearing half. The UI passes the `cli_path` the engine resolved
/// — we do not search PATH here and must not: a GUI-launched macOS app does not inherit the
/// shell's PATH, which is why the engine does that resolution at all (it is the same failure
/// `canongraph/server.py`'s `_write_canongraph_bin_marker` exists for, and `desktop_clients.py`'s
/// `_EXTRA_BIN_DIRS` is the agent-side answer to it). But "the UI passes it" is not "we trust
/// it": binding each agent id to the file name its binary must have is what makes
/// `cg_launch_agent` a launcher for two known programs rather than a general-purpose exec.
/// `/bin/sh` cannot be launched as `claude-code`.
///
/// WHAT IS ABSENT MATTERS AS MUCH AS WHAT IS PRESENT. `claude-desktop` and `cursor` are in the
/// engine's rail but not in its `_AGENT_CLI` map, so they always report `launchable: false` with
/// a null `cli_path` — they are GUI apps with no prompt-taking CLI. They are absent here too, so
/// a request to launch one is refused as `unknown_agent` even if the UI ever asked. Two
/// independent places would have to be wrong before a user could be sent to a button that
/// cannot work.
///
/// Verified on this machine, Aug 2026: `claude 2.1.235` at `~/.local/bin/claude` and
/// `codex 0.146.0` at `/opt/homebrew/bin/codex`. Both take the prompt as a positional argument
/// (`claude [options] [prompt]`, `codex [OPTIONS] [PROMPT]`) and start an INTERACTIVE session
/// with it, which is the behaviour this feature wants — the user watches the agent work and then
/// accepts its proposals in Review. Neither is run in a non-interactive/exec mode.
pub(crate) const AGENT_PROGRAMS: &[(&str, &str)] = &[("claude-code", "claude"), ("codex", "codex")];

/// The largest prompt we will hand over.
///
/// Not a security boundary — the prompt is never parsed by anything — but argv has an OS limit
/// (`ARG_MAX`, 1 MiB on macOS) and blowing it produces `E2BIG` from `exec`, which surfaces to the
/// user as a terminal window that flashes and vanishes. Refusing at a tenth of the limit turns
/// that into a sentence. A real prompt is a few kilobytes.
pub(crate) const MAX_PROMPT_BYTES: usize = 128 * 1024;

/// Why a launch was refused.
///
/// `reason` is a stable machine code and is what the UI branches on; `message` is the sentence it
/// shows. This is the split D1 requires of the engine's own refusals — the UI must never have to
/// parse prose — and it is the reason this command does not return a bare `String` the way
/// `cg_call` does. Deliberately does NOT echo any path we resolved: the caller already knows the
/// path it sent, and reporting what it resolved TO would volunteer filesystem layout it did not.
#[derive(Debug, Clone, PartialEq, serde::Serialize)]
pub(crate) struct LaunchRefusal {
    pub(crate) reason: &'static str,
    pub(crate) message: String,
}

impl LaunchRefusal {
    pub(crate) fn new(reason: &'static str, message: impl Into<String>) -> Self {
        LaunchRefusal { reason, message: message.into() }
    }
}

/// Exactly what will be executed, once it has been proved launchable.
///
/// `args` is a VECTOR, and it is the whole point of this type. There is no field anywhere in this
/// module that holds "the command line" as a string, because the moment such a field exists
/// someone builds one by concatenation and the injection hole is open again.
#[derive(Debug, Clone, PartialEq, serde::Serialize)]
pub(crate) struct AgentLaunch {
    /// The agent id, echoed from `AGENT_PROGRAMS` rather than from the caller.
    pub(crate) agent: &'static str,
    /// argv[0] — the engine's `cli_path`, verbatim, once we have proved it is that agent's
    /// binary. Deliberately NOT a canonicalized path: on this machine `~/.local/bin/claude`
    /// resolves to `.../versions/2.1.235` and `/opt/homebrew/bin/codex` to `.../bin/codex.js`,
    /// so launching a resolved path would pin today's version number into the launch and break at
    /// the agent's next auto-update — which is exactly why the engine does not realpath it either.
    pub(crate) program: String,
    /// argv[1..] — exactly one element, the prompt.
    pub(crate) args: Vec<String>,
    pub(crate) working_directory: String,
}

/// True for an absolute path in the one spelling we accept: no empty, `.` or `..` segments.
///
/// Written on the raw STRING rather than via `Path::components()` on purpose, and this is not
/// pedantry: `components()` normalizes `.` away silently, so `/opt/bin/claude/.` would pass a
/// component-based check, report `file_name() == "claude"`, and then fail at `exec` with
/// `ENOTDIR`. Checking the text means what we validate is the string we hand to `exec` — the same
/// "check what you send" rule `resolve_api_url` is built on.
pub(crate) fn is_normalized_absolute(path: &str) -> bool {
    path.starts_with('/')
        && path[1..].split('/').all(|seg| !seg.is_empty() && seg != "." && seg != "..")
}

/// THE GATE. Turn four caller-supplied strings into a launch, or refuse them.
///
/// This is `resolve_api_url`'s counterpart for the exec boundary, and it has the same shape:
/// every check is on the value we are actually going to use, and a refusal is typed rather than
/// a best-effort guess that something further down will catch it.
pub(crate) fn plan_agent_launch(
    agent: &str,
    program: &str,
    working_directory: &str,
    prompt: &str,
) -> Result<AgentLaunch, LaunchRefusal> {
    // 1. The agent must be one we know, and that choice fixes the file name its binary must have.
    let Some(&(agent_id, expected_name)) =
        AGENT_PROGRAMS.iter().find(|(id, _)| *id == agent)
    else {
        return Err(LaunchRefusal::new(
            "unknown_agent",
            format!("{agent:?} is not a coding agent this app knows how to start."),
        ));
    };

    // 2. The prompt. A NUL cannot survive argv (it terminates the C string) and would silently
    //    TRUNCATE the instructions rather than fail, which is the worst of the three outcomes.
    if prompt.contains('\0') {
        return Err(LaunchRefusal::new(
            "unusable_prompt",
            "The prompt contains a NUL byte, which cannot be passed to a program.",
        ));
    }
    if prompt.trim().is_empty() {
        return Err(LaunchRefusal::new(
            "empty_prompt",
            "There is no prompt to hand to the agent.",
        ));
    }
    if prompt.len() > MAX_PROMPT_BYTES {
        return Err(LaunchRefusal::new(
            "prompt_too_large",
            format!(
                "The prompt is {} bytes; the limit is {MAX_PROMPT_BYTES}.",
                prompt.len()
            ),
        ));
    }

    // 3. The program. Checked as a string first (spelling), then as a file (existence, kind,
    //    permission), because a path that is the right shape but points at nothing must produce
    //    "not found" and not a terminal window that closes instantly.
    if program.contains('\0') {
        return Err(LaunchRefusal::new(
            "unusable_program_path",
            "That program path contains a NUL byte.",
        ));
    }
    if !is_normalized_absolute(program) {
        return Err(LaunchRefusal::new(
            "program_not_absolute",
            "The agent's location must be an absolute path with no '.' or '..' in it.",
        ));
    }
    // The binding from (1). `..` is already gone, so the last segment IS the file name.
    if Path::new(program).file_name().and_then(|n| n.to_str()) != Some(expected_name) {
        return Err(LaunchRefusal::new(
            "program_is_not_the_agent",
            format!("That is not the {expected_name} program, so it will not be started."),
        ));
    }
    // NOT `canonicalize`. `std::fs::metadata` already follows symlinks, so it answers the only
    // question being asked here — "is there a real executable file at the end of this path" —
    // without ever producing a resolved path that could be used by mistake.
    //
    // That distinction is the engine's decision, not a preference of this file:
    // `desktop_clients.py::resolve_agent_cli` deliberately does NOT realpath a launch target,
    // because `~/.local/bin/claude` is a symlink into a VERSIONED directory
    // (`~/.local/share/claude/versions/2.1.235`) and baking today's version into a launch breaks
    // on the next auto-update. `/opt/homebrew/bin/codex` is the same shape, resolving to
    // `.../@openai/codex/bin/codex.js`. A launch target wants the stable name; only the identity
    // of a binary wants the realpath. So there is no resolved path in this function at all —
    // there is nothing to accidentally exec, and nothing to accidentally report.
    let meta = std::fs::metadata(program).map_err(|_| {
        LaunchRefusal::new("program_not_found", "The agent's program file could not be found.")
    })?;
    if !meta.is_file() {
        return Err(LaunchRefusal::new(
            "program_not_a_file",
            "The agent's location is not a file.",
        ));
    }
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        if meta.permissions().mode() & 0o111 == 0 {
            return Err(LaunchRefusal::new(
                "program_not_executable",
                "The agent's program file is not executable.",
            ));
        }
    }

    // 4. The working directory the agent will start in — this is what decides which project the
    //    agent can see, so a wrong one is not a cosmetic problem.
    if working_directory.contains('\0') {
        return Err(LaunchRefusal::new(
            "unusable_working_directory",
            "That folder path contains a NUL byte.",
        ));
    }
    // One trailing slash is an ordinary way to spell a folder; anything else must be normalized.
    // Trimmed BEFORE validation and carried in the plan, so the string we check is the one we cd
    // to. "/" itself trims to "" and is refused — the agent's cwd should be a project, not a disk.
    let directory = working_directory.strip_suffix('/').unwrap_or(working_directory);
    if !is_normalized_absolute(directory) {
        return Err(LaunchRefusal::new(
            "working_directory_not_absolute",
            "The working folder must be an absolute path with no '.' or '..' in it.",
        ));
    }
    match std::fs::metadata(directory) {
        Err(_) => {
            return Err(LaunchRefusal::new(
                "working_directory_not_found",
                "That working folder does not exist.",
            ))
        }
        Ok(meta) if !meta.is_dir() => {
            return Err(LaunchRefusal::new(
                "working_directory_not_a_folder",
                "The working folder is a file, not a folder.",
            ))
        }
        Ok(_) => {}
    }

    Ok(AgentLaunch {
        agent: agent_id,
        program: program.to_string(),
        // TRAILING NEWLINES ARE DROPPED HERE, and this is the one lossy step in the whole path.
        // `$(cat …)` in RUN_COMMAND strips trailing newlines — that is what command substitution
        // does, in every shell, and it is not something the quoting can prevent. Doing it here
        // rather than pretending otherwise means `args[0]` is EXACTLY the bytes the agent will
        // receive, so the value this command returns (and that the tests pin) is the truth. Only
        // '\n' is trimmed, because only '\n' is what the shell removes.
        args: vec![prompt.trim_end_matches('\n').to_string()],
        working_directory: directory.to_string(),
    })
}

/// The launcher script, and the reason there is no injection hole in this feature.
///
/// A terminal window on macOS genuinely requires a shell. `open -a Terminal <file>` is the
/// mechanism, and Terminal runs that file as a command — there is no API anywhere on the platform
/// that says "open a window and exec this argv". Since a shell cannot be avoided, the escape is
/// to make sure it never has anything to interpret:
///
///   THIS STRING IS A CONSTANT. It is not a format string, nothing is substituted into it, and it
///   is byte-identical for every launch. The three values a launch actually consists of — the
///   program, the folder, the prompt — are each written to a SIBLING FILE as raw bytes and read
///   back with `$(cat …)`.
///
/// That is what makes it safe, and it is a property of the shell rather than of our care: the
/// output of a command substitution is NOT re-parsed. It undergoes no word splitting inside
/// double quotes, no pathname expansion, no further expansion of any `$`, backtick or `;` it
/// happens to contain. So a prompt reading ``Extract from "Q3.pdf"; rm -rf $HOME`…`` arrives at
/// the agent as ONE argv element containing those characters, exactly as if it had been typed
/// into a quoted argument. `agent_launch::the_prompt_reaches_the_agent_as_one_argv_element` runs
/// that adversarial prompt through this very script and checks both halves — that argv is exact,
/// and that the injected commands did not run.
///
/// Two smaller decisions:
///   * `$0`, not an interpolated directory. Even OUR OWN temp path stays out of the script text,
///     so there is no spelling of `TMPDIR` that could put a quote where the parser can see it.
///   * The data files are deleted as soon as they have been read. The prompt names a document and
///     a memory; leaving it in a temp file after the agent has started is a copy nobody asked for.
///     The script itself is left behind, and is inert — it is this constant, holding no data, and
///     with its siblings gone it does nothing at all if it is ever run again.
#[cfg(target_os = "macos")]
pub(crate) const RUN_COMMAND: &str = r#"#!/bin/sh
# CanonGraph — starts a coding agent with a prepared prompt.
#
# This file is a CONSTANT and contains no part of the launch. The program, the folder and the
# prompt are read from sibling files as DATA. A shell does not re-parse the output of a command
# substitution, so nothing in any of them can become a command.
set -e
d=$(/usr/bin/dirname "$0")
cli=$(/bin/cat "$d/program")
dir=$(/bin/cat "$d/directory")
prompt=$(/bin/cat "$d/prompt")
agent=$(/bin/cat "$d/agent")
/bin/rm -f "$d/program" "$d/directory" "$d/prompt" "$d/agent"
cd "$dir" || exit 1
# The prompt carries text from the person's documents, so the session may only use CanonGraph's own
# tools (the way the curator is started, canongraph/curator/agents.py): Claude Code gets no built-in
# tools (no shell, no file access) and the CanonGraph server's tools pre-approved; Codex gets its
# read-only sandbox. `agent` is one of two fixed ids written by `stage_launch`, never the prompt.
case "$agent" in
  claude-code) exec "$cli" --tools "" --allowedTools mcp__canongraph -- "$prompt" ;;
  codex) exec "$cli" --sandbox read-only "$prompt" ;;
  *) exit 1 ;;
esac
"#;

/// Create `path` with `mode` from the start and write `bytes` into it.
///
/// `create_new` so a pre-existing file (or a symlink someone planted) is an error rather than a
/// target we write through, and `mode` at OPEN time rather than a `chmod` afterwards, so the file
/// is never briefly world-readable while it holds the prompt.
#[cfg(target_os = "macos")]
pub(crate) fn write_private(path: &Path, bytes: &[u8], mode: u32) -> std::io::Result<()> {
    use std::io::Write;
    use std::os::unix::fs::OpenOptionsExt;
    let mut file =
        std::fs::OpenOptions::new().write(true).create_new(true).mode(mode).open(path)?;
    file.write_all(bytes)?;
    file.flush()
}

/// Write a launch out as files under `root` and return the script that performs it.
///
/// The directory is created with `create` (not `create_all`), so a name collision fails instead of
/// reusing someone else's directory, and at mode 0700 from creation. On macOS `root` is the
/// per-user `$TMPDIR` under `/var/folders`, which is already private to this user; the 0700 and
/// the 0600s are the belt to that braces.
#[cfg(target_os = "macos")]
pub(crate) fn stage_launch(root: &Path, launch: &AgentLaunch) -> Result<PathBuf, LaunchRefusal> {
    use std::os::unix::fs::DirBuilderExt;

    let mut suffix = generate_token();
    suffix.truncate(16);
    let dir = root.join(format!("canongraph-agent-{}-{}", std::process::id(), suffix));

    let staged = (|| -> std::io::Result<PathBuf> {
        std::fs::DirBuilder::new().mode(0o700).create(&dir)?;
        write_private(&dir.join("program"), launch.program.as_bytes(), 0o600)?;
        write_private(&dir.join("directory"), launch.working_directory.as_bytes(), 0o600)?;
        // args[0] and not a join: one argument, written as the bytes it is.
        write_private(&dir.join("prompt"), launch.args[0].as_bytes(), 0o600)?;
        write_private(&dir.join("agent"), launch.agent.as_bytes(), 0o600)?;
        let script = dir.join("run.command");
        // `.command` is what Terminal binds, and 0700 because Terminal will not run a file that
        // is not executable — it opens it as text instead, which looks like nothing happened.
        write_private(&script, RUN_COMMAND.as_bytes(), 0o700)?;
        Ok(script)
    })();

    staged.map_err(|e| {
        let _ = std::fs::remove_dir_all(&dir);
        LaunchRefusal::new("could_not_prepare_launch", format!("Could not prepare the launch: {e}"))
    })
}

/// The macOS tool that opens a file with an application, by absolute path.
///
/// Absolute for the reason `send_terminate` prefers `/bin/kill` over a PATH lookup: a
/// GUI-launched app's PATH is not the shell's, and a PATH entry is something an attacker can
/// influence while `/usr/bin/open` is not. The cost of hardcoding it is that a WRONG path fails
/// only at runtime, inside the one function no test can reach without a window server — which is
/// exactly why `agent_launch::the_terminal_opener_is_where_this_code_thinks_it_is` pins it.
#[cfg(target_os = "macos")]
pub(crate) const TERMINAL_OPENER: &str = "/usr/bin/open";

/// Ask Terminal to run the staged script in a new window.
///
/// argv, never a string: `open` is spawned directly with its arguments as separate vector
/// elements, so even this call has no shell in it. The script path is one we generated under
/// `$TMPDIR` and it is absolute, so `open` cannot mistake it for an option.
#[cfg(target_os = "macos")]
pub(crate) fn open_in_terminal(script: &Path) -> Result<(), LaunchRefusal> {
    use std::process::Stdio;
    let status = std::process::Command::new(TERMINAL_OPENER)
        .arg("-a")
        .arg("Terminal")
        .arg(script)
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .status()
        .map_err(|e| {
            LaunchRefusal::new("terminal_unavailable", format!("Could not open Terminal: {e}"))
        })?;
    if !status.success() {
        return Err(LaunchRefusal::new(
            "terminal_unavailable",
            format!("Terminal could not be opened ({status})."),
        ));
    }
    Ok(())
}

/// Start the user's coding agent in a terminal, holding a prompt this app prepared.
///
/// Returns the launch it performed so the UI can say what it did (and so a test can pin argv).
#[cfg(target_os = "macos")]
#[tauri::command]
pub(crate) async fn cg_launch_agent(
    agent: String,
    program: String,
    working_directory: String,
    prompt: String,
) -> Result<AgentLaunch, LaunchRefusal> {
    // Refuse BEFORE touching the filesystem, so a bad request costs nothing and the reason it
    // gives is about the request rather than about a temp file we failed to write.
    let launch = plan_agent_launch(&agent, &program, &working_directory, &prompt)?;

    // Writing four files and waiting on `open` are both blocking, and `open` in particular waits
    // for LaunchServices. Off the async runtime, exactly as the picker and the walk are.
    let planned = launch.clone();
    tauri::async_runtime::spawn_blocking(move || {
        let script = stage_launch(&std::env::temp_dir(), &planned)?;
        open_in_terminal(&script)?;
        Ok(planned)
    })
    .await
    .map_err(|e| {
        LaunchRefusal::new("could_not_prepare_launch", format!("Could not start the agent: {e}"))
    })?
}

/// Every other platform, answered honestly rather than half-implemented.
///
/// The same choice `send_terminate` makes on Windows: say the mechanism is not there instead of
/// running something that cannot work. `open -a Terminal` is macOS-only, and the Windows and
/// Linux equivalents (`wt.exe`/`conhost`, or whichever of a dozen terminals a user has) are a
/// different design decision, not a spelling change — notably, most of them accept a COMMAND
/// LINE rather than an argv, which is precisely the interface this feature refuses to use.
#[cfg(not(target_os = "macos"))]
#[tauri::command]
pub(crate) async fn cg_launch_agent(
    agent: String,
    program: String,
    working_directory: String,
    prompt: String,
) -> Result<AgentLaunch, LaunchRefusal> {
    // Validated anyway, so that a caller developing on another platform still gets told about a
    // malformed request rather than only about the platform.
    let _ = plan_agent_launch(&agent, &program, &working_directory, &prompt)?;
    Err(LaunchRefusal::new(
        "unsupported_platform",
        "Starting a coding agent in a terminal is only supported on macOS today.",
    ))
}

/// Handing a document to a coding agent: what may be launched, and how the prompt gets there.
///
/// Two halves, and they are tested very differently. The GATE (`plan_agent_launch`) is pure and
/// is tested the way `resolve_api_url` is — every refusal pinned by its structural reason. The
/// DELIVERY is tested by actually running the generated script against a fake agent that records
/// its own argv, because the property under test ("the shell never interprets the prompt") is a
/// property of `/bin/sh`, not of our intentions about it, and reading the script and nodding is
/// exactly how injection holes survive review.
///
/// NOT tested here, and not claimable: that `open -a Terminal <script>` puts a window on screen.
/// That needs a window server and a human. What IS tested is everything up to it — the script is
/// exec'd directly, through its own shebang and exec bit, which is how Terminal runs it too.
#[cfg(test)]
mod agent_launch {
    use super::{is_normalized_absolute, plan_agent_launch, AgentLaunch, MAX_PROMPT_BYTES};
    use std::path::{Path, PathBuf};
    use std::sync::atomic::{AtomicUsize, Ordering};

    static NEXT: AtomicUsize = AtomicUsize::new(0);

    /// A self-removing temp directory. Same reasoning as `walk::Tmp` — no `tempfile`
    /// dev-dependency for a crate that ships to end users.
    struct Tmp(PathBuf);

    impl Tmp {
        fn new() -> Tmp {
            let n = NEXT.fetch_add(1, Ordering::SeqCst);
            let dir =
                std::env::temp_dir().join(format!("cg-agent-{}-{}", std::process::id(), n));
            let _ = std::fs::remove_dir_all(&dir);
            std::fs::create_dir_all(&dir).expect("could not create the test directory");
            Tmp(dir)
        }

        fn path(&self) -> &Path {
            &self.0
        }

        fn s(&self) -> String {
            self.0.to_str().unwrap().to_string()
        }

        fn dir(&self, rel: &str) -> String {
            let p = self.0.join(rel);
            std::fs::create_dir_all(&p).unwrap();
            p.to_str().unwrap().to_string()
        }

        fn file(&self, rel: &str, body: &str) -> String {
            let p = self.0.join(rel);
            std::fs::create_dir_all(p.parent().unwrap()).unwrap();
            std::fs::write(&p, body).unwrap();
            p.to_str().unwrap().to_string()
        }

        /// A file with the executable bit — the shape a real agent binary has.
        fn exe(&self, rel: &str, body: &str) -> String {
            let path = self.file(rel, body);
            chmod(&path, 0o700);
            path
        }
    }

    impl Drop for Tmp {
        fn drop(&mut self) {
            let _ = std::fs::remove_dir_all(&self.0);
        }
    }

    #[cfg(unix)]
    fn chmod(path: &str, mode: u32) {
        use std::os::unix::fs::PermissionsExt;
        std::fs::set_permissions(path, std::fs::Permissions::from_mode(mode)).unwrap();
    }
    #[cfg(not(unix))]
    fn chmod(_path: &str, _mode: u32) {}

    /// A prompt that is representative in every way that matters: long-ish, multi-line, and
    /// carrying a document title and a memory name that came from user data.
    fn a_prompt() -> String {
        "Read the document \"Q3 Report\" in the 'Holt Lane' memory and propose facts.".to_string()
    }

    /// Plan a launch that is valid apart from whatever the caller overrode, and return the
    /// refusal reason. Every gate test reads as "this one thing is wrong" as a result.
    fn refusal(agent: &str, program: &str, dir: &str, prompt: &str) -> &'static str {
        match plan_agent_launch(agent, program, dir, prompt) {
            Ok(launch) => panic!(
                "expected a refusal, but it planned to run {:?} with {:?} in {:?}",
                launch.program, launch.args, launch.working_directory
            ),
            Err(e) => {
                assert!(!e.message.is_empty(), "refusal {:?} has no sentence for the user", e.reason);
                e.reason
            }
        }
    }

    fn planned(agent: &str, program: &str, dir: &str, prompt: &str) -> AgentLaunch {
        plan_agent_launch(agent, program, dir, prompt)
            .unwrap_or_else(|e| panic!("expected {agent}/{program} to be launchable, got {e:?}"))
    }

    #[test]
    fn only_the_agents_this_app_knows_can_be_started() {
        // The first half of "this is a launcher for two programs, not an exec". An unrecognised
        // id never reaches the filesystem checks at all.
        //
        // DELIBERATE BREAK (applied, confirmed failing, reverted): change the lookup in
        // `plan_agent_launch` to `AGENT_PROGRAMS.iter().find(|(id, _)| *id == agent)
        //  .or(AGENT_PROGRAMS.first())`, i.e. fall back to the first entry. Every assertion below
        // then reports "program_is_not_the_agent" (or plans a launch outright) instead of
        // "unknown_agent", which is the difference between a closed list and an open one.
        let tmp = Tmp::new();
        let sh = tmp.exe("sh", "#!/bin/sh\n");
        let work = tmp.dir("work");
        for agent in ["", "bash", "sh", "Claude", "CODEX", "claude-code ", "Claude Code"] {
            assert_eq!(
                refusal(agent, &sh, &work, &a_prompt()),
                "unknown_agent",
                "{agent:?} was treated as an agent this app knows"
            );
        }

        // THE TWO THE ENGINE CAN NEVER MAKE LAUNCHABLE. `claude-desktop` and `cursor` are real
        // ids in `GET /v1/agents` — they appear in the rail, they can be `wired: true` — but
        // they are GUI apps with no prompt-taking CLI, so the engine reports them
        // `launchable: false` with a null `cli_path`. They are refused here INDEPENDENTLY of
        // that, so a UI bug that offered the button anyway still cannot start anything.
        for gui_only in ["claude-desktop", "cursor"] {
            assert_eq!(
                refusal(gui_only, &sh, &work, &a_prompt()),
                "unknown_agent",
                "{gui_only} has no prompt-taking CLI and must never be launchable"
            );
        }

        // `claude` is the BINARY name, not the agent id — the engine's `_AGENT_CLI` maps
        // `claude-code` -> `claude`, and confusing the two columns is the obvious mistake in
        // this table. Pinned so that mistake is a red test rather than an app that refuses the
        // agent the user actually has.
        assert_eq!(refusal("claude", &sh, &work, &a_prompt()), "unknown_agent");

        // …and the two that are real, so this is a test of the LIST and not of "everything fails".
        let claude = tmp.exe("bin/claude", "#!/bin/sh\n");
        let codex = tmp.exe("bin/codex", "#!/bin/sh\n");
        assert_eq!(planned("claude-code", &claude, &work, &a_prompt()).agent, "claude-code");
        assert_eq!(planned("codex", &codex, &work, &a_prompt()).agent, "codex");
    }

    #[test]
    fn a_path_that_is_not_that_agents_binary_is_refused() {
        // The second half, and the one that does the work: the agent id is BOUND to the file name
        // its binary must have, so an executable that happens to be launchable is not launchable
        // *as claude-code*. Without this, "the UI passes the cli_path the engine reported" would
        // be the only thing standing between the webview and `exec`.
        //
        // DELIBERATE BREAK (applied, confirmed failing, reverted): remove the
        // `Path::new(program).file_name() != Some(expected_name)` refusal from
        // `plan_agent_launch`. `/bin/sh` — and every other executable on the machine — is then
        // launchable as "claude-code", and the first four assertions fail.
        let tmp = Tmp::new();
        let work = tmp.dir("work");
        let claude = tmp.exe("bin/claude", "#!/bin/sh\n");
        let codex = tmp.exe("bin/codex", "#!/bin/sh\n");

        for (agent, program) in [
            ("claude-code", "/bin/sh"),
            ("claude-code", "/usr/bin/osascript"),
            ("claude-code", codex.as_str()),
            ("codex", claude.as_str()),
        ] {
            assert_eq!(
                refusal(agent, program, &work, &a_prompt()),
                "program_is_not_the_agent",
                "{agent} was allowed to start {program}"
            );
        }

        // A name that merely CONTAINS the agent's name is a different program.
        for near_miss in ["claude.sh", "claude2", "notclaude", "Claude"] {
            let p = tmp.exe(&format!("near/{near_miss}"), "#!/bin/sh\n");
            assert_eq!(
                refusal("claude-code", &p, &work, &a_prompt()),
                "program_is_not_the_agent",
                "{near_miss} passed as the claude binary"
            );
        }

        // And the real ones still go through — standing rule 4, the other cases still behave.
        assert_eq!(planned("claude-code", &claude, &work, &a_prompt()).program, claude);
        assert_eq!(planned("codex", &codex, &work, &a_prompt()).program, codex);
    }

    #[test]
    fn a_program_path_must_be_absolute_and_spelled_normally() {
        // These paths all EXIST and all point at a genuine `claude`; what is refused is the
        // spelling. That is deliberate — "check the string you are going to exec" is the same
        // rule `resolve_api_url` follows, and a path containing `..` is one whose meaning depends
        // on a symlink that could change between the check and the exec.
        //
        // DELIBERATE BREAK (applied, confirmed failing, reverted): replace the body of
        // `is_normalized_absolute` with `path.starts_with('/')`. The `..`, `.`, `//` and
        // trailing-slash spellings are all accepted, and four assertions fail.
        let tmp = Tmp::new();
        let work = tmp.dir("work");
        let claude = tmp.exe("bin/claude", "#!/bin/sh\n");
        let base = tmp.s();

        for spelling in [
            format!("{base}/bin/../bin/claude"),
            format!("{base}/bin/./claude"),
            format!("{base}//bin/claude"),
            format!("{base}/bin/claude/"),
            "bin/claude".to_string(),
            "./claude".to_string(),
            "claude".to_string(),
            String::new(),
        ] {
            assert_eq!(
                refusal("claude-code", &spelling, &work, &a_prompt()),
                "program_not_absolute",
                "{spelling:?} was accepted as the agent's location"
            );
        }
        // The one spelling that is accepted resolves to the same file as the ones that are not,
        // which is what makes this a test of the RULE rather than of a broken path.
        assert_eq!(planned("claude-code", &claude, &work, &a_prompt()).program, claude);
    }

    #[test]
    fn a_program_that_is_missing_or_not_runnable_is_refused_with_the_right_reason() {
        // Three distinct failures that would otherwise all arrive as a terminal window that
        // flashes and disappears — the exact "nothing happened" this whole feature exists to end.
        //
        // DELIBERATE BREAKS (each applied, confirmed failing, reverted):
        //   * delete the whole inspect block (metadata, is_file, mode) → all three assertions
        //     fail, because nothing about the file is checked at all;
        //   * delete the `!meta.is_file()` refusal → a DIRECTORY named `claude` is planned (a
        //     directory carries the executable bit, so the mode check does not catch it);
        //   * delete the `mode() & 0o111 == 0` refusal → a non-executable file is planned.
        let tmp = Tmp::new();
        let work = tmp.dir("work");

        assert_eq!(
            refusal("claude-code", "/nope/definitely/not/here/claude", &work, &a_prompt()),
            "program_not_found"
        );

        let unreadable = tmp.file("plain/claude", "not a program");
        chmod(&unreadable, 0o600);
        assert_eq!(
            refusal("claude-code", &unreadable, &work, &a_prompt()),
            "program_not_executable"
        );

        // A directory carries the executable bit by nature, so `is_file` is the only thing that
        // separates this from a real binary.
        let as_dir = tmp.dir("asdir/claude");
        assert_eq!(refusal("claude-code", &as_dir, &work, &a_prompt()), "program_not_a_file");
    }

    #[cfg(unix)]
    #[test]
    fn a_symlinked_agent_is_launched_under_the_name_the_user_actually_has() {
        // MEASURED ON THIS MACHINE, and the reason nothing here is realpath'd:
        //   ~/.local/bin/claude     ->  ~/.local/share/claude/versions/2.1.235
        //   /opt/homebrew/bin/codex ->  ../lib/node_modules/@openai/codex/bin/codex.js
        // Both agents are symlinks whose targets are named something ELSE, and claude's target
        // name is a VERSION NUMBER that changes at every auto-update. So a gate that validated
        // the resolved name would refuse both real installations, and a launcher that exec'd the
        // resolved path would pin today's version into the launch and break tomorrow. That is
        // the same call `desktop_clients.py::resolve_agent_cli` makes when it declines to
        // realpath a launch target; this test is the desktop half of it.
        //
        // DELIBERATE BREAK (applied, confirmed failing, reverted): resolve the path and launch
        // that — replace `program: program.to_string()` with
        // `program: std::fs::canonicalize(program).unwrap().to_string_lossy().to_string()`. The
        // launch then names ".../versions/2.1.235" and both assertions fail.
        let tmp = Tmp::new();
        let work = tmp.dir("work");
        let target = tmp.exe("share/versions/2.1.235", "#!/bin/sh\n");
        std::fs::create_dir_all(tmp.path().join("local")).unwrap();
        let link = tmp.path().join("local/claude");
        std::os::unix::fs::symlink(&target, &link).unwrap();
        let link = link.to_str().unwrap().to_string();

        let launch = planned("claude-code", &link, &work, &a_prompt());
        assert_eq!(launch.program, link, "the launcher must run the path the user has");
        assert_ne!(launch.program, target, "the launcher resolved the symlink and ran the target");
    }

    #[test]
    fn the_working_folder_must_be_a_folder_that_is_there() {
        // The agent's cwd decides which project it can see; a wrong one means it works on
        // nothing and proposes nothing, which looks exactly like the bug this feature fixes.
        //
        // DELIBERATE BREAK (applied, confirmed failing, reverted): delete the
        // `match std::fs::metadata(directory)` block. A missing folder and a plain file are both
        // planned as launches, and the first two assertions fail.
        let tmp = Tmp::new();
        let claude = tmp.exe("bin/claude", "#!/bin/sh\n");
        let work = tmp.dir("work");
        let notes = tmp.file("notes.md", "x");

        assert_eq!(
            refusal("claude-code", &claude, &format!("{}/nowhere", tmp.s()), &a_prompt()),
            "working_directory_not_found"
        );
        assert_eq!(
            refusal("claude-code", &claude, &notes, &a_prompt()),
            "working_directory_not_a_folder"
        );
        for bad in ["work", "./work", "/", &format!("{}/./work", tmp.s())] {
            assert_eq!(
                refusal("claude-code", &claude, bad, &a_prompt()),
                "working_directory_not_absolute",
                "{bad:?} was accepted as a working folder"
            );
        }

        // A trailing slash is an ordinary way to write a folder, and it is normalized INTO the
        // plan — so the string that was checked is the string the script will cd to.
        let launch = planned("claude-code", &claude, &format!("{work}/"), &a_prompt());
        assert_eq!(launch.working_directory, work);
    }

    #[test]
    fn a_prompt_that_cannot_be_delivered_is_refused_rather_than_mangled() {
        // The NUL case is the one that matters: argv is NUL-terminated, so a prompt containing
        // one is not rejected by `exec` — it is silently TRUNCATED at that byte, and the agent
        // gets a half-instruction it will cheerfully act on.
        //
        // DELIBERATE BREAK (applied, confirmed failing, reverted): delete the
        // `prompt.contains('\0')` refusal. The NUL assertions fall through to `empty_prompt` /
        // a planned launch, which is precisely the silent truncation described above.
        let tmp = Tmp::new();
        let claude = tmp.exe("bin/claude", "#!/bin/sh\n");
        let work = tmp.dir("work");

        assert_eq!(refusal("claude-code", &claude, &work, "read this\0; and this"), "unusable_prompt");
        assert_eq!(refusal("claude-code", &claude, &work, "\0"), "unusable_prompt");

        for blank in ["", "   ", "\n\n", " \t\r\n "] {
            assert_eq!(
                refusal("claude-code", &claude, &work, blank),
                "empty_prompt",
                "{blank:?} was handed to an agent as a prompt"
            );
        }

        let huge = "x".repeat(MAX_PROMPT_BYTES + 1);
        assert_eq!(refusal("claude-code", &claude, &work, &huge), "prompt_too_large");
        // One byte under the limit still goes — the bound is a bound, not a mood.
        let big = "x".repeat(MAX_PROMPT_BYTES);
        assert_eq!(planned("claude-code", &claude, &work, &big).args[0].len(), MAX_PROMPT_BYTES);
    }

    #[test]
    fn the_plan_says_exactly_what_the_agent_will_receive() {
        // `$(cat …)` strips trailing newlines — unavoidable, and therefore stated in the plan
        // rather than discovered later. Everything else survives byte for byte, INCLUDING the
        // interior newlines that make a prepared prompt multi-line.
        //
        // DELIBERATE BREAK (applied, confirmed failing, reverted): drop the
        // `.trim_end_matches('\n')` in `plan_agent_launch`. The plan then claims a trailing
        // newline the agent never sees — and `the_prompt_reaches_the_agent_as_one_argv_element`,
        // which compares the recorded argv against `args[0]`, fails too.
        let tmp = Tmp::new();
        let claude = tmp.exe("bin/claude", "#!/bin/sh\n");
        let work = tmp.dir("work");

        let launch = planned("claude-code", &claude, &work, "line one\n\nline three\n\n\n");
        assert_eq!(launch.args, vec!["line one\n\nline three".to_string()]);
        // ONE argument. Never two, never a joined string — this is the invariant the whole
        // module is built around, pinned as a length.
        assert_eq!(launch.args.len(), 1);
    }

    #[test]
    fn a_refusal_keeps_the_shape_the_ui_reads() {
        // D1's rule, applied to this surface: the UI branches on `reason` and renders `message`.
        // It must never have to match on prose.
        //
        // DELIBERATE BREAK (applied, confirmed failing, reverted): rename `LaunchRefusal`'s
        // `reason` field to `code`. The serialized object no longer has the key the UI reads.
        let err = plan_agent_launch("emacs", "/bin/sh", "/tmp", "hi").unwrap_err();
        let json = serde_json::to_value(&err).expect("a refusal must serialize for the webview");
        assert_eq!(json["reason"], "unknown_agent");
        assert_eq!(
            json["message"],
            "\"emacs\" is not a coding agent this app knows how to start."
        );
        assert_eq!(
            json.as_object().map(|o| o.len()),
            Some(2),
            "a refusal must be exactly {{reason, message}} — got {json}"
        );
    }

    #[test]
    fn the_normalized_absolute_rule_is_what_it_claims_to_be() {
        // The predicate on its own, because three call sites depend on it and a component-based
        // implementation would silently accept `/a/./b` (Rust's `Path::components` erases `.`).
        //
        // DELIBERATE BREAK (applied, confirmed failing, reverted): implement
        // `is_normalized_absolute` with `Path::new(path).is_absolute() &&
        //  !Path::new(path).components().any(|c| matches!(c, Component::ParentDir))`. The `/a/./b`
        // and `/a//b` cases then pass and this fails — which is exactly the hole that would let a
        // path we validated differ from the path we exec.
        for good in ["/a", "/a/b/c", "/Users/j/.local/bin/claude", "/opt/homebrew/bin/codex"] {
            assert!(is_normalized_absolute(good), "{good} should be accepted");
        }
        for bad in ["", "a", "./a", "/", "//a", "/a/", "/a/./b", "/a/../b", "/a/..", "/.."] {
            assert!(!is_normalized_absolute(bad), "{bad} should be refused");
        }
    }

    #[cfg(target_os = "macos")]
    #[test]
    fn the_terminal_opener_is_where_this_code_thinks_it_is() {
        // The one link in the chain that no test can exercise is `open_in_terminal`, because it
        // needs a window server and a human to watch. What CAN be checked without either is the
        // premise it rests on: that the absolute path it spawns is a real executable on this
        // platform. A typo there is a feature that fails only in front of a user, and silently —
        // the launch is staged, `open` fails to spawn, and the window never appears.
        //
        // DELIBERATE BREAK (applied, confirmed failing, reverted): change TERMINAL_OPENER to
        // "/usr/local/bin/open" — a plausible-looking wrong answer. Both assertions fail.
        use std::os::unix::fs::PermissionsExt;
        let meta = std::fs::metadata(super::TERMINAL_OPENER).unwrap_or_else(|e| {
            panic!("{} does not exist on this machine ({e})", super::TERMINAL_OPENER)
        });
        assert!(meta.is_file(), "{} is not a file", super::TERMINAL_OPENER);
        assert_ne!(
            meta.permissions().mode() & 0o111,
            0,
            "{} is not executable — the launch would fail to spawn",
            super::TERMINAL_OPENER
        );
    }

    /// Delivery: the generated script, run for real.
    ///
    /// macOS-gated to match the code it exercises: `stage_launch` and `RUN_COMMAND` exist only
    /// on the platform whose terminal mechanism they are written for, so on any other target
    /// there is nothing here to test rather than a test that quietly stops meaning anything.
    #[cfg(target_os = "macos")]
    mod delivery {
        use super::super::{plan_agent_launch, stage_launch, RUN_COMMAND};
        use super::{a_prompt, Tmp};
        use std::path::Path;

        /// A stand-in for `claude`/`codex` that records what it was actually given.
        ///
        /// It writes to RELATIVE paths, so the files only appear if the script really did cd into
        /// the working directory — the cwd is checked by the same evidence as the argv.
        const FAKE_AGENT: &str = "#!/bin/sh\n\
                                  i=0\n\
                                  for a in \"$@\"; do i=$((i+1)); printf '%s' \"$a\" > \"arg$i\"; last=\"$a\"; done\n\
                                  printf '%s' \"$last\" > argv1\n\
                                  printf '%s' \"$#\" > argc\n\
                                  printf '%s' \"$PWD\" > cwd\n";

        /// What one real run of the staged script left behind.
        struct Ran {
            status: std::process::ExitStatus,
            work: std::path::PathBuf,
        }

        impl Ran {
            /// What the fake agent recorded. Panics loudly if it recorded nothing, because that
            /// means it never ran at all.
            fn recorded(&self, name: &str) -> String {
                std::fs::read_to_string(self.work.join(name)).unwrap_or_else(|e| {
                    panic!(
                        "the agent recorded no {name} — it never ran in the working folder \
                         (script exited {}, {e})",
                        self.status
                    )
                })
            }
        }

        /// Stage a launch and run the script the way Terminal would: exec the file itself, so the
        /// shebang and the executable bit are part of what is under test.
        ///
        /// DELIBERATELY ASSERTS NOTHING, not even that the script succeeded. A mutation that
        /// turns the prompt into shell text makes the shell fail on the prompt's own syntax, and
        /// an exit-status assertion in here would catch that FIRST — reporting "exit status 2"
        /// while the injected `rm -rf` had already run. Each test therefore checks the thing that
        /// actually matters before it checks the bookkeeping. (This is the same ordering lesson
        /// `stopping::unix::a_child_believed_dead_is_not_signalled_at_all` records.)
        fn run(tmp: &Tmp, prompt: &str) -> Ran {
            let claude = tmp.exe("bin/claude", FAKE_AGENT);
            let work = tmp.dir("work");
            let launch = plan_agent_launch("claude-code", &claude, &work, prompt)
                .expect("the fixture launch must be plannable");
            let script = stage_launch(tmp.path(), &launch).expect("staging failed");
            let status = std::process::Command::new(&script)
                .status()
                .expect("the staged script could not be executed");
            Ran { status, work: std::path::PathBuf::from(work) }
        }

        #[test]
        fn the_prompt_reaches_the_agent_as_one_argv_element() {
            // THE TEST THIS FEATURE EXISTS TO PASS. The prompt carries a document title and a
            // memory name — user data, from a file someone else may have written — and it is
            // here loaded with every metacharacter that would matter if any of it were ever
            // parsed: a command separator, a backtick substitution, a `$()` substitution, quotes,
            // globs, redirections, a backslash, a variable, and interior newlines.
            //
            // Two things are asserted, and both are necessary. The argv must be byte-identical
            // (so nothing was split, expanded, or dropped), AND the injected commands must not
            // have run (so it was never a command line in the first place). Either one alone can
            // pass while the other fails.
            //
            // DELIBERATE BREAK (applied, confirmed failing, reverted): change RUN_COMMAND's last
            // line from `exec "$cli" "$prompt"` to `exec /bin/sh -c "$cli $prompt"` — the obvious
            // "just build a command string" implementation. MEASURED RESULT: the shell reports
            //     /bin/sh: line 1: Memory:: command not found
            //     /bin/sh: -c: line 4: syntax error near unexpected token `<'
            // `{base}/victim/keep.md` is DELETED by the `rm -rf` that was sitting in the prompt,
            // and the FIRST assertion below is the one that fails, naming the injection. That is
            // the hole, reproduced end to end rather than argued about.
            let tmp = Tmp::new();
            let base = tmp.s();
            let victim = tmp.dir("victim");
            std::fs::write(Path::new(&victim).join("keep.md"), b"important").unwrap();

            let prompt = format!(
                "Read the document \"Q3 Report: Acme & Sons\" and propose facts.\n\
                 Memory: 'Holt Lane'; rm -rf {base}/victim\n\
                 `/usr/bin/touch {base}/pwned-backtick`\n\
                 $(/usr/bin/touch {base}/pwned-dollar)\n\
                 Globs and friends: * ? [a-z] | > < & \\ $HOME ${{HOME}} ~ !\n\
                 Tab:\tand a quote: \" and another: ' — done."
            );

            let ran = run(&tmp, &prompt);

            // THE SUBSTANTIVE CHECKS FIRST. A mutation that makes this a command line fails the
            // shell's own parser partway through, so an exit-status or argv assertion placed
            // above these would report a syntax error while the `rm -rf` had already run.
            assert!(
                Path::new(&victim).join("keep.md").exists(),
                "`rm -rf` inside the prompt was EXECUTED — the prompt is being shell-interpreted"
            );
            assert!(
                !Path::new(&base).join("pwned-backtick").exists(),
                "a backtick substitution inside the prompt ran"
            );
            assert!(
                !Path::new(&base).join("pwned-dollar").exists(),
                "a $() substitution inside the prompt ran"
            );

            // Then that it worked, and that it arrived intact.
            assert!(ran.status.success(), "the staged script exited with {}", ran.status);
            // The flags that limit the agent come first; the prompt is the single last argument.
            let argc = ran.recorded("argc");
            assert_eq!(argc, "6", "the prompt arrived as a different number of arguments ({argc})");
            assert_eq!(ran.recorded("arg6"), prompt, "the prompt is not one argument");
            assert_eq!(
                ran.recorded("argv1"),
                prompt,
                "the prompt was altered on the way to the agent (word-split, expanded, or cut)"
            );
        }

        #[test]
        fn the_agent_starts_in_the_working_folder_it_was_given() {
            // Not cosmetic: the cwd is what decides which project the agent can read, and an
            // agent started in the wrong folder proposes nothing and blames the memory.
            //
            // DELIBERATE BREAK (applied, confirmed failing, reverted): remove `cd "$dir" || exit 1`
            // from RUN_COMMAND. The recorded files are then written wherever Terminal (or, here,
            // the test harness) happened to start, `read("argv1")` cannot find them, and `run`
            // panics with "the agent never ran in the working folder".
            let tmp = Tmp::new();
            let ran = run(&tmp, &a_prompt());
            let recorded =
                std::fs::canonicalize(ran.recorded("cwd")).expect("the recorded cwd must exist");
            let expected = std::fs::canonicalize(tmp.path().join("work")).unwrap();
            assert_eq!(recorded, expected);
        }

        #[test]
        fn no_part_of_the_launch_is_ever_written_into_the_script() {
            // The structural half of the safety argument. The end-to-end test proves the shell
            // does not interpret the prompt TODAY; this one proves there is nothing for a future
            // shell to interpret, because the script is a constant and the values are data.
            //
            // DELIBERATE BREAK (applied, confirmed failing, reverted): make `stage_launch` write
            // `format!("{RUN_COMMAND}\n# launching {}\n", launch.program)` instead of
            // RUN_COMMAND. The equality assertion fails, and so does the program-path scan.
            let tmp = Tmp::new();
            let claude = tmp.exe("bin/claude", FAKE_AGENT);
            let work = tmp.dir("work");
            let prompt = "Title: \"Q3\"; `id`";
            let launch = plan_agent_launch("claude-code", &claude, &work, prompt).unwrap();
            let script = stage_launch(tmp.path(), &launch).unwrap();

            let text = std::fs::read_to_string(&script).unwrap();
            assert_eq!(text, RUN_COMMAND, "the launcher script is no longer a constant");
            for secret in [claude.as_str(), work.as_str(), prompt, "Q3", "`id`"] {
                assert!(
                    !text.contains(secret),
                    "the script contains {secret:?} — it is shell text again"
                );
            }

            // …and the values are all present, as data, exactly as given.
            let dir = script.parent().unwrap();
            assert_eq!(std::fs::read_to_string(dir.join("program")).unwrap(), claude);
            assert_eq!(std::fs::read_to_string(dir.join("directory")).unwrap(), work);
            assert_eq!(std::fs::read_to_string(dir.join("prompt")).unwrap(), prompt);
        }

        #[test]
        fn the_staged_launch_is_private_and_does_not_outlive_itself() {
            // The prompt names a document and a memory. It lives in a file for as long as it
            // takes the script to read it, and that file is never readable by another local user.
            //
            // DELIBERATE BREAKS (each applied, confirmed failing, reverted):
            //   * change `write_private`'s prompt mode from 0o600 to 0o644 → the mode assertion
            //     fails (and the prompt is world-readable in a shared temp directory);
            //   * remove the `/bin/rm -f "$d/program" "$d/directory" "$d/prompt"` line from
            //     RUN_COMMAND → the three data files survive and the cleanup assertions fail.
            use std::os::unix::fs::PermissionsExt;
            let tmp = Tmp::new();
            let claude = tmp.exe("bin/claude", FAKE_AGENT);
            let work = tmp.dir("work");
            let launch = plan_agent_launch("claude-code", &claude, &work, &a_prompt()).unwrap();
            let script = stage_launch(tmp.path(), &launch).unwrap();
            let dir = script.parent().unwrap().to_path_buf();

            let mode = |p: &Path| {
                std::fs::metadata(p).unwrap().permissions().mode() & 0o777
            };
            assert_eq!(mode(&dir), 0o700, "the staging directory is not private");
            assert_eq!(mode(&script), 0o700, "Terminal will not run a non-executable script");
            for name in ["program", "directory", "prompt", "agent"] {
                assert_eq!(mode(&dir.join(name)), 0o600, "{name} is readable by others");
            }

            std::process::Command::new(&script).status().unwrap();

            for name in ["program", "directory", "prompt", "agent"] {
                assert!(
                    !dir.join(name).exists(),
                    "{name} was left behind after the agent started"
                );
            }
            // The script survives, and is inert: it is the constant, holding nothing.
            assert!(script.exists());
        }

        /// Stage and run a launch for `agent`, returning what the fake agent was given.
        fn run_as(tmp: &Tmp, agent: &str, name: &str) -> Ran {
            let exe = tmp.exe(&format!("bin/{name}"), FAKE_AGENT);
            let work = tmp.dir("work");
            let launch = plan_agent_launch(agent, &exe, &work, "Read the invented note.").unwrap();
            let script = stage_launch(tmp.path(), &launch).unwrap();
            let status = std::process::Command::new(&script).status().unwrap();
            Ran { status, work: std::path::PathBuf::from(work) }
        }

        #[test]
        fn claude_code_starts_with_no_built_in_tools_and_only_the_canongraph_server() {
            // The prompt holds text from the person's documents; with no shell or file tools a
            // sentence in a document cannot make the session run a command.
            //
            // DELIBERATE BREAK: delete the `--tools ""` pair from the claude-code arm of
            // RUN_COMMAND and the argument checks below fail.
            let tmp = Tmp::new();
            let ran = run_as(&tmp, "claude-code", "claude");
            assert!(ran.status.success());
            assert_eq!(ran.recorded("argc"), "6");
            assert_eq!(ran.recorded("arg1"), "--tools");
            assert_eq!(ran.recorded("arg2"), "");
            assert_eq!(ran.recorded("arg3"), "--allowedTools");
            assert_eq!(ran.recorded("arg4"), "mcp__canongraph");
            assert_eq!(ran.recorded("arg5"), "--");
            assert_eq!(ran.recorded("arg6"), "Read the invented note.");
        }

        #[test]
        fn codex_starts_in_its_read_only_sandbox() {
            // DELIBERATE BREAK: delete `--sandbox read-only` from the codex arm of RUN_COMMAND.
            let tmp = Tmp::new();
            let ran = run_as(&tmp, "codex", "codex");
            assert!(ran.status.success());
            assert_eq!(ran.recorded("argc"), "3");
            assert_eq!(ran.recorded("arg1"), "--sandbox");
            assert_eq!(ran.recorded("arg2"), "read-only");
            assert_eq!(ran.recorded("arg3"), "Read the invented note.");
        }

        #[test]
        fn two_launches_never_share_a_staging_directory() {
            // A fixed name would mean the second launch either fails on `create_new` or reads the
            // first one's prompt. Both are real: the button is one click away from a double-click.
            //
            // DELIBERATE BREAK (applied, confirmed failing, reverted): drop the random suffix in
            // `stage_launch` (`root.join(format!("canongraph-agent-{}", std::process::id()))`).
            // The second `stage_launch` then fails on the already-existing directory and this
            // panics on the unwrap.
            let tmp = Tmp::new();
            let claude = tmp.exe("bin/claude", FAKE_AGENT);
            let work = tmp.dir("work");
            let launch = plan_agent_launch("claude-code", &claude, &work, &a_prompt()).unwrap();
            let first = stage_launch(tmp.path(), &launch).unwrap();
            let second = stage_launch(tmp.path(), &launch).unwrap();
            assert_ne!(first, second, "two launches were staged into the same directory");
        }
    }
}
