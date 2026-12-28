// Handing a prompt to a DESKTOP agent app (`cg_open_desktop_agent`): Claude Desktop and Codex
// Desktop, through the URL schemes they register. The terminal agents live in agents.rs.
//
// WHAT IS KNOWN AND WHAT IS NOT. From the installed apps' own strings (never exercised): Claude
// Desktop handles `claude://claude.ai/new?q=<prompt>` (only `q`; prompt capped at 14,336
// characters; a prompt starting with "/" is rejected) and Codex Desktop (`/Applications/
// ChatGPT.app`, bundle id com.openai.codex) handles `codex://threads/new?prompt=<text>`. NOT
// known: whether either app SENDS the prompt or only PRE-FILLS the composer. So this command is
// correct either way: it ALSO puts the prompt on the clipboard first, and the page tells the
// person to paste if the chat comes up empty.
//
// THE SAME THREE PROPERTIES AS agents.rs:
//   1. NOTHING IS A SHELL STRING. `/usr/bin/open` is spawned with an argv vector; the only
//      caller-derived argument is one URL this module built itself. `pbcopy` gets the prompt on
//      stdin, never on a command line.
//   2. THE CALLER NAMES AN AGENT AND A PROMPT, NEVER A URL. `plan_desktop_open` is the single
//      gate: the URL comes from a fixed per-agent template, and the prompt is percent-encoded
//      with everything but unreserved characters escaped, so it cannot add a parameter (`&`),
//      end the query (`#`) or change the scheme/host.
//   3. THE WEBVIEW GAINS NOTHING. An app command like `cg_launch_agent`: not ACL-checked, no
//      capability added; the page can ask for ONE of two known apps to be opened with a prompt.

use super::*;

/// `(agent id, URL up to and including the prompt parameter name, the URL with no prompt)`.
/// The ONLY places a URL comes from.
pub(crate) const DESKTOP_APPS: &[(&str, &str, &str)] = &[
    ("claude-desktop", "claude://claude.ai/new?q=", "claude://claude.ai/new"),
    ("codex-desktop", "codex://threads/new?prompt=", "codex://threads/new"),
];

/// Longest prompt, in characters, we put in a link. Claude Desktop's own cap is 14,336 characters
/// of the DECODED prompt; 12,000 leaves margin for any difference in how it counts. Codex has no
/// documented limit, so it gets the same number. A longer prompt is NOT truncated and NOT
/// refused: it goes to the clipboard and the app is opened without it.
pub(crate) const MAX_LINK_PROMPT_CHARS: usize = 12_000;

/// Beyond this we do not even copy (same ceiling as the terminal hand-off).
pub(crate) const MAX_DESKTOP_PROMPT_BYTES: usize = 128 * 1024;

#[cfg(target_os = "macos")]
pub(crate) const URL_OPENER: &str = "/usr/bin/open";
#[cfg(target_os = "macos")]
pub(crate) const CLIPBOARD_WRITER: &str = "/usr/bin/pbcopy";

/// Exactly what will be done, once proved acceptable.
#[derive(Debug, Clone, PartialEq, serde::Serialize)]
pub(crate) struct DesktopOpenPlan {
    pub(crate) agent: &'static str,
    /// The one URL that will be opened.
    pub(crate) url: String,
    /// False when the prompt was too long for a link and the URL carries none.
    pub(crate) prompt_in_link: bool,
    /// The prompt exactly as it will be copied.
    #[serde(skip)]
    pub(crate) clipboard_text: String,
}

/// What the page is told.
#[derive(Debug, Clone, PartialEq, serde::Serialize)]
pub(crate) struct DesktopOpenResult {
    pub(crate) agent: &'static str,
    pub(crate) opened: bool,
    pub(crate) copied: bool,
    pub(crate) prompt_in_link: bool,
}

/// Percent-encode every byte of `s` (as UTF-8) except unreserved characters (RFC 3986).
pub(crate) fn percent_encode(s: &str) -> String {
    let mut out = String::with_capacity(s.len() * 3);
    for b in s.bytes() {
        match b {
            b'A'..=b'Z' | b'a'..=b'z' | b'0'..=b'9' | b'-' | b'.' | b'_' | b'~' => out.push(b as char),
            _ => out.push_str(&format!("%{b:02X}")),
        }
    }
    out
}

/// THE GATE.
pub(crate) fn plan_desktop_open(agent: &str, prompt: &str) -> Result<DesktopOpenPlan, LaunchRefusal> {
    let Some(&(agent_id, with_prompt, bare)) = DESKTOP_APPS.iter().find(|(id, _, _)| *id == agent)
    else {
        return Err(LaunchRefusal::new(
            "unknown_agent",
            format!("{agent:?} is not a desktop app this app knows how to open."),
        ));
    };
    if prompt.trim().is_empty() {
        return Err(LaunchRefusal::new("empty_prompt", "There is no prompt to hand over."));
    }
    // Control characters other than newline and tab (this includes NUL and carriage return).
    if prompt.chars().any(|c| c.is_control() && c != '\n' && c != '\t') {
        return Err(LaunchRefusal::new(
            "unusable_prompt",
            "The prompt contains a control character, which cannot be passed in a link.",
        ));
    }
    // A leading "/" is a slash command to Claude Desktop, which rejects it; refused for both.
    if prompt.trim_start().starts_with('/') {
        return Err(LaunchRefusal::new(
            "prompt_starts_with_slash",
            "A prompt starting with \"/\" would be read as a command, so it will not be handed over.",
        ));
    }
    if prompt.len() > MAX_DESKTOP_PROMPT_BYTES {
        return Err(LaunchRefusal::new(
            "prompt_too_large",
            format!("The prompt is {} bytes; the limit is {MAX_DESKTOP_PROMPT_BYTES}.", prompt.len()),
        ));
    }
    let in_link = prompt.chars().count() <= MAX_LINK_PROMPT_CHARS;
    let url = if in_link { format!("{with_prompt}{}", percent_encode(prompt)) } else { bare.to_string() };
    Ok(DesktopOpenPlan { agent: agent_id, url, prompt_in_link: in_link, clipboard_text: prompt.to_string() })
}

/// The argv `open` is run with: a vector, URL as ONE element.
#[cfg(target_os = "macos")]
pub(crate) fn opener_argv(plan: &DesktopOpenPlan) -> Vec<String> {
    vec![URL_OPENER.to_string(), plan.url.clone()]
}

/// Copy, then open, through the given effects (real ones below, fakes in tests). A failed copy is
/// not fatal (`copied: false`); a failed open is a refusal, because nothing happened.
pub(crate) fn deliver<C, O>(plan: &DesktopOpenPlan, copy: C, open: O) -> Result<DesktopOpenResult, LaunchRefusal>
where
    C: FnOnce(&str) -> bool,
    O: FnOnce(&str) -> Result<(), String>,
{
    let copied = copy(&plan.clipboard_text);
    open(&plan.url).map_err(|e| {
        LaunchRefusal::new(
            "app_unavailable",
            if copied {
                format!("Could not open the app ({e}). The request is on your clipboard.")
            } else {
                format!("Could not open the app ({e}).")
            },
        )
    })?;
    Ok(DesktopOpenResult { agent: plan.agent, opened: true, copied, prompt_in_link: plan.prompt_in_link })
}

#[cfg(target_os = "macos")]
fn copy_to_clipboard(text: &str) -> bool {
    use std::io::Write;
    use std::process::Stdio;
    let Ok(mut child) = std::process::Command::new(CLIPBOARD_WRITER)
        .stdin(Stdio::piped())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .spawn()
    else {
        return false;
    };
    let wrote = child.stdin.take().map(|mut s| s.write_all(text.as_bytes()).is_ok()).unwrap_or(false);
    matches!(child.wait(), Ok(st) if st.success()) && wrote
}

#[cfg(target_os = "macos")]
fn open_url(url: &str) -> Result<(), String> {
    use std::process::Stdio;
    let argv = opener_argv(&DesktopOpenPlan { agent: "", url: url.to_string(), prompt_in_link: false, clipboard_text: String::new() });
    let status = std::process::Command::new(&argv[0])
        .args(&argv[1..])
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .status()
        .map_err(|e| e.to_string())?;
    if status.success() { Ok(()) } else { Err(format!("{status}")) }
}

/// Open Claude Desktop or Codex Desktop on a new chat, and copy the prompt.
#[cfg(target_os = "macos")]
#[tauri::command]
pub(crate) async fn cg_open_desktop_agent(agent: String, prompt: String) -> Result<DesktopOpenResult, LaunchRefusal> {
    let plan = plan_desktop_open(&agent, &prompt)?;
    tauri::async_runtime::spawn_blocking(move || deliver(&plan, copy_to_clipboard, open_url))
        .await
        .map_err(|e| LaunchRefusal::new("app_unavailable", format!("Could not open the app: {e}")))?
}

#[cfg(not(target_os = "macos"))]
#[tauri::command]
pub(crate) async fn cg_open_desktop_agent(agent: String, prompt: String) -> Result<DesktopOpenResult, LaunchRefusal> {
    let _ = plan_desktop_open(&agent, &prompt)?;
    Err(LaunchRefusal::new("unsupported_platform", "Opening a desktop app with a prompt is only supported on macOS today."))
}

#[cfg(test)]
mod desktop_open_tests {
    use super::*;
    use std::cell::RefCell;

    fn reason(agent: &str, prompt: &str) -> &'static str {
        match plan_desktop_open(agent, prompt) {
            Ok(p) => panic!("expected refusal, planned {:?}", p.url),
            Err(e) => {
                assert!(!e.message.is_empty());
                e.reason
            }
        }
    }

    fn url(agent: &str, prompt: &str) -> String {
        plan_desktop_open(agent, prompt).unwrap().url
    }

    #[test]
    fn only_the_two_known_apps_are_accepted() {
        for bad in ["claude-code", "codex", "cursor", "", "CLAUDE-DESKTOP", "https://evil.example/", "claude://x"] {
            assert_eq!(reason(bad, "hello"), "unknown_agent", "{bad}");
        }
    }

    #[test]
    fn each_bad_prompt_is_refused_by_reason() {
        assert_eq!(reason("claude-desktop", ""), "empty_prompt");
        assert_eq!(reason("codex-desktop", " \n\t "), "empty_prompt");
        assert_eq!(reason("claude-desktop", "/clear"), "prompt_starts_with_slash");
        assert_eq!(reason("codex-desktop", "  \n/model"), "prompt_starts_with_slash");
        assert_eq!(reason("claude-desktop", "a\0b"), "unusable_prompt");
        assert_eq!(reason("claude-desktop", "a\rb"), "unusable_prompt");
        assert_eq!(reason("claude-desktop", "a\u{1b}[31mb"), "unusable_prompt");
        assert_eq!(reason("claude-desktop", &"x".repeat(MAX_DESKTOP_PROMPT_BYTES + 1)), "prompt_too_large");
        // a slash that is not first is fine
        assert!(plan_desktop_open("claude-desktop", "see a/b").is_ok());
        // newline and tab are allowed
        assert!(plan_desktop_open("claude-desktop", "a\n\tb").is_ok());
    }

    #[test]
    fn url_shape_per_agent() {
        assert_eq!(url("claude-desktop", "hi"), "claude://claude.ai/new?q=hi");
        assert_eq!(url("codex-desktop", "hi"), "codex://threads/new?prompt=hi");
    }

    #[test]
    fn encoding_escapes_everything_but_unreserved() {
        assert_eq!(percent_encode("a b"), "a%20b");
        assert_eq!(percent_encode("say \"hi\" & 'bye'"), "say%20%22hi%22%20%26%20%27bye%27");
        assert_eq!(percent_encode("#frag?x=1&y=2"), "%23frag%3Fx%3D1%26y%3D2");
        assert_eq!(percent_encode("l1\nl2\tz"), "l1%0Al2%09z");
        assert_eq!(percent_encode("café ✓"), "caf%C3%A9%20%E2%9C%93");
        assert_eq!(percent_encode("%41"), "%2541");
        assert_eq!(percent_encode("A-Za-z0-9._~"), "A-Za-z0-9._~");
        // a hostile prompt cannot add a parameter or change the host
        let u = url("claude-desktop", "x&q=evil#@evil.example/");
        assert_eq!(u.matches('&').count(), 0);
        assert_eq!(u.matches('#').count(), 0);
        assert_eq!(u.matches('?').count(), 1);
        assert!(u.starts_with("claude://claude.ai/new?q="));
    }

    #[test]
    fn cap_is_in_characters_and_a_long_prompt_is_not_truncated() {
        let at_cap = "é".repeat(MAX_LINK_PROMPT_CHARS); // 2 bytes each: chars, not bytes
        let p = plan_desktop_open("claude-desktop", &at_cap).unwrap();
        assert!(p.prompt_in_link);
        let over = "é".repeat(MAX_LINK_PROMPT_CHARS + 1);
        let p = plan_desktop_open("claude-desktop", &over).unwrap();
        assert!(!p.prompt_in_link);
        assert_eq!(p.url, "claude://claude.ai/new");
        assert_eq!(p.clipboard_text, over, "the clipboard gets the WHOLE prompt");
        assert_eq!(plan_desktop_open("codex-desktop", &over).unwrap().url, "codex://threads/new");
        assert!(MAX_LINK_PROMPT_CHARS < 14_336);
    }

    #[test]
    fn copy_happens_before_open_and_open_failure_is_reported() {
        let order = RefCell::new(Vec::new());
        let plan = plan_desktop_open("claude-desktop", "hello there").unwrap();
        let r = deliver(&plan, |t| { order.borrow_mut().push(format!("copy:{t}")); true },
            |u| { order.borrow_mut().push(format!("open:{u}")); Ok(()) }).unwrap();
        assert_eq!(*order.borrow(), vec!["copy:hello there", "open:claude://claude.ai/new?q=hello%20there"]);
        assert_eq!(r, DesktopOpenResult { agent: "claude-desktop", opened: true, copied: true, prompt_in_link: true });

        let r = deliver(&plan, |_| false, |_| Ok(())).unwrap();
        assert!(r.opened && !r.copied);

        let e = deliver(&plan, |_| true, |_| Err("exit 1".into())).unwrap_err();
        assert_eq!(e.reason, "app_unavailable");
        assert!(e.message.contains("clipboard"));
    }

    #[cfg(target_os = "macos")]
    #[test]
    fn the_opener_is_argv_with_the_url_as_one_element_and_no_shell() {
        let plan = plan_desktop_open("codex-desktop", "a b; rm -rf $HOME `x` \"q\"").unwrap();
        let argv = opener_argv(&plan);
        assert_eq!(argv.len(), 2);
        assert_eq!(argv[0], "/usr/bin/open");
        assert_eq!(argv[1], plan.url);
        assert!(!plan.url.contains(' ') && !plan.url.contains(';') && !plan.url.contains('$') && !plan.url.contains('`'));
        for shell in ["/bin/sh", "/bin/bash", "/bin/zsh"] {
            assert!(!argv.iter().any(|a| a == shell || a == "-c"));
        }
        // the binaries this module spawns are where it thinks they are
        assert!(std::path::Path::new(URL_OPENER).is_file());
        assert!(std::path::Path::new(CLIPBOARD_WRITER).is_file());
    }
}
