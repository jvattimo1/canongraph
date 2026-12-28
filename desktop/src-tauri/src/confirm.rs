// A native "are you sure?" for the engine routes that destroy data.
//
// WHY. The page reaches the engine only through `cg_call`. The page draws its own confirm dialogs,
// but a script that got into the page does not have to click them: it can call the route directly.
// So for the routes marked `!` in allowed_routes.txt, `cg_call` asks the person HERE, in a system
// dialog (`tauri-plugin-dialog`, the plugin the file picker already uses) that the page cannot
// draw, click, hide or answer, and forwards the call only on a yes.
//
// WHAT THE DIALOG SAYS. A fixed sentence per route (`SENTENCES`), plus at most one short name that
// Rust takes from the request itself and sanitises (`clean_name`). Never free text from the page:
// the only field read is the one the engine acts on (the memory's `name` for a delete), so the
// name in the dialog is the thing that would really be deleted. Cancel is the default button.
//
// TESTABILITY. The decisions (is this call marked, what does the dialog say) are pure functions;
// the dialog itself sits behind `Asker`, so a test answers yes or no without any UI.

use super::proxy::{find_rule, Gate, RouteTable};

/// What the dialog shows. Built only by `prompt_for`.
#[derive(Debug, Clone, PartialEq)]
pub(crate) struct Prompt {
    /// The question, e.g. `Delete the project “X”?`
    pub(crate) headline: String,
    /// What is lost, and that it cannot be undone.
    pub(crate) detail: String,
    /// The label of the button that goes ahead, e.g. `Delete project`.
    pub(crate) proceed: String,
}

/// Shows a `Prompt` and says whether the person went ahead. Blocking. Anything but a clear yes
/// (Cancel, Escape, a closed dialog, an error) is a no.
pub(crate) trait Asker: Send + 'static {
    fn ask(&self, prompt: &Prompt) -> bool;
}

/// The real dialog: a macOS alert. "Cancel" is the FIRST button, which is the default one
/// (Return), and Escape also means Cancel.
pub(crate) struct NativeAsker(pub(crate) tauri::AppHandle);

const CANCEL: &str = "Cancel";

impl Asker for NativeAsker {
    fn ask(&self, p: &Prompt) -> bool {
        use tauri_plugin_dialog::{DialogExt, MessageDialogButtons, MessageDialogKind, MessageDialogResult};
        // A yes is exactly "the custom button that carries the proceed label was pressed"; the
        // result of anything else, including a dialog that could not be shown, is a no.
        let proceed = p.proceed.clone();
        let result = self
            .0
            .dialog()
            .message(p.detail.clone())
            .title(p.headline.clone())
            .kind(MessageDialogKind::Warning)
            .buttons(MessageDialogButtons::OkCancelCustom(CANCEL.to_string(), proceed.clone()))
            .blocking_show_with_result();
        matches!(result, MessageDialogResult::Custom(ref s) if *s == proceed && proceed != CANCEL)
    }
}

/// Ask on a blocking worker (the native dialog waits for a click and must not run on the async
/// runtime's threads). A worker that fails to run is a no.
pub(crate) async fn ask<A: Asker>(asker: A, prompt: Prompt) -> bool {
    tauri::async_runtime::spawn_blocking(move || asker.ask(&prompt)).await.unwrap_or(false)
}

/// Where a route's target name comes from.
#[derive(Clone, Copy)]
enum Target {
    /// The dialog names nothing; the sentence stands on its own.
    None,
    /// A string field of the JSON body that the engine itself acts on.
    Body(&'static str),
    /// cg247: an array of strings in the body that the engine RUNS as a program and its arguments.
    /// The dialog shows every part exactly, one per line, or says it cannot show them (the engine
    /// refuses the same parts: `providers.displayable`).
    Argv(&'static str),
}

struct Sentence {
    /// `METHOD path` exactly as in allowed_routes.txt.
    route: &'static str,
    target: Target,
    /// Used when there is a (cleaned) name; `{}` is replaced by it, in curly quotes.
    with_name: &'static str,
    /// Used when the route has no name, or the name came to nothing.
    without_name: &'static str,
    detail: &'static str,
    proceed: &'static str,
}

/// One entry for every `!` route; a test fails if a marked route has none, or one has no route.
const SENTENCES: &[Sentence] = &[
    Sentence {
        route: "POST /api/v1/profiles/delete",
        target: Target::Body("name"),
        with_name: "Delete the project {}?",
        without_name: "Delete this project?",
        detail: "Everything in it goes: its documents, facts and history. This cannot be undone.",
        proceed: "Delete project",
    },
    Sentence {
        route: "POST /api/v1/archive",
        target: Target::Body("name"),
        with_name: "Archive the project {}?",
        without_name: "Archive this project?",
        detail: "Its whole folder is packed into one compressed file and checked; only then is the folder removed. Until you restore it, it is not in your list, AI apps cannot see it, and what is in it cannot be searched or forgotten.",
        proceed: "Archive project",
    },
    Sentence {
        route: "POST /api/v1/archive/restore",
        target: Target::Body("id"),
        with_name: "Restore the archive {}?",
        without_name: "Restore this archive?",
        detail: "A new project is made from the archive and checked; only then is the archive file erased, so it is gone from the Archived list for good. This cannot be undone, but you can archive the project again. If its name is taken by another project, it comes back under a new name.",
        proceed: "Restore project",
    },
    Sentence {
        route: "POST /api/v1/archive/delete",
        target: Target::Body("id"),
        with_name: "Delete the archive {}?",
        without_name: "Delete this archive?",
        detail: "The archived project is erased for good. This cannot be undone.",
        proceed: "Delete archive",
    },
    Sentence {
        route: "POST /api/v1/documents/{doc_id}/forget",
        target: Target::None,
        with_name: "",
        without_name: "Remove this document and the facts only it supports?",
        detail: "The document, its text and the facts nothing else supports are erased for good. This cannot be undone.",
        proceed: "Remove document",
    },
    Sentence {
        route: "POST /api/v1/facts/retract",
        target: Target::None,
        with_name: "",
        without_name: "Erase this item, or this link, from the project?",
        detail: "It is removed from the history as well, with any links attached to it. This cannot be undone.",
        proceed: "Erase",
    },
    Sentence {
        route: "POST /api/v1/facts/merge",
        target: Target::None,
        with_name: "",
        without_name: "Merge these two items into one?",
        detail: "The duplicate disappears and its links and documents move to the item you keep. CanonGraph cannot split them again.",
        proceed: "Merge",
    },
    Sentence {
        route: "POST /api/v1/panels/{name}/remove",
        target: Target::None,
        with_name: "",
        without_name: "Remove this panel?",
        detail: "The panel disappears from the Panels area. The saved script it ran stays. The app cannot bring the panel back, but an AI assistant can add it again if you ask.",
        proceed: "Remove panel",
    },
    Sentence {
        route: "POST /api/v1/panels/proposals/{id}/approve",
        target: Target::Body("title"),
        with_name: "Add the panel {} to this project?",
        without_name: "Add this panel to this project?",
        detail: "Every time it opens, the panel runs the saved script it names over this project's documents and draws the rows it returns. The script is read-only and has no network, so it cannot change your documents or send them anywhere. You can remove the panel at any time.",
        proceed: "Add panel",
    },
    Sentence {
        route: "POST /api/v1/calls/recording/discard",
        target: Target::None,
        with_name: "",
        without_name: "Delete this recording?",
        detail: "Its audio and notes are deleted. It has not been transcribed, so it cannot be recovered.",
        proceed: "Delete recording",
    },
    Sentence {
        route: "POST /api/v1/calls/jobs/{id}/unfile",
        target: Target::Body("project"),
        with_name: "Take this call out of the project {}?",
        without_name: "Take this call out of this project?",
        detail: "The call and the facts only it supports are removed from that project, and your AI apps cannot read it there any more. The call itself is kept: it stays in any other project it is in, or goes back to To sort.",
        proceed: "Take it out",
    },
    Sentence {
        route: "POST /api/v1/calls/unfile",
        target: Target::Body("project"),
        with_name: "Take this call out of the project {}?",
        without_name: "Take this call out of this project?",
        detail: "The call and the facts only it supports are removed from that project, and your AI apps cannot read it there any more. The call itself is kept on your list of calls, not filed.",
        proceed: "Take it out",
    },
    Sentence {
        route: "POST /api/v1/calls/not-a-call",
        // cg221: the dialog names no call. It used to show a title the PAGE sent, which the engine
        // ignores (it acts on `id`), so a script in the page could show one call's title while removing
        // another. No lookup is made here, so the sentence says nothing the page could have chosen.
        // cg291: it names the PROJECT, the one field the engine acts on besides `id` (the call's own
        // project when it is not the open one), cleaned like every other name; no project, no name.
        target: Target::Body("project"),
        with_name: "Stop treating this call of the project {} as a call?",
        without_name: "Stop treating this call as a call?",
        detail: "It stays in the project as a document. Its summary and speaker links go. You can undo this only until you close the app; after that it cannot be undone.",
        proceed: "Not a call",
    },
    Sentence {
        route: "POST /api/v1/reading/command",
        // cg247: setting the command is running a program of the page's choosing on this Mac, with
        // the documents' text on its input. The dialog shows the argv from the request body, the
        // one the engine stores and runs unchanged (it rewrites nothing and refuses what this
        // dialog could not show exactly). An empty body or `argv: null` clears the command.
        target: Target::Argv("argv"),
        with_name: "Let CanonGraph run this command to read your documents?",
        without_name: "Clear your own reading command?",
        detail: "CanonGraph will run the program below on this Mac and give it the text of the documents of each project you choose it for. CanonGraph cannot know what the program does with that text or where it sends it. Go ahead only if you typed this command yourself.",
        proceed: "Use this command",
    },
    Sentence {
        route: "POST /api/v1/calls/jobs/{id}/discard",
        target: Target::None,
        with_name: "",
        without_name: "Delete this call?",
        detail: "Its transcript and any kept audio are deleted from this Mac. It is not in any project, so it cannot be recovered.",
        proceed: "Delete call",
    },
    Sentence {
        route: "POST /api/v1/session-log/clear",
        target: Target::None,
        with_name: "",
        without_name: "Clear this project's session log?",
        detail: "The record of what AI apps asked and read in this project is erased for good. Saved answers and notes stay. This cannot be undone.",
        proceed: "Clear log",
    },
];

const MAX_NAME_CHARS: usize = 40;
/// The same limits as the engine (`providers.COMMAND_MAX_PARTS` / `COMMAND_MAX_PART_CHARS`).
const MAX_ARGV_PARTS: usize = 16;
const MAX_ARGV_PART_CHARS: usize = 300;

/// Whether one part of a command reads in the dialog exactly as it will run: not empty, at most
/// `MAX_ARGV_PART_CHARS` characters, no leading or trailing space, no control, format, bidi or
/// zero-width character, no double quote, no whitespace but a plain space. Mirrors the engine's
/// `providers.displayable`, which refuses whatever this refuses.
pub(crate) fn shown_verbatim(part: &str) -> bool {
    let n = part.chars().count();
    if n == 0 || n > MAX_ARGV_PART_CHARS || part.starts_with(' ') || part.ends_with(' ') {
        return false;
    }
    part.chars().all(|c| {
        let hidden = c.is_control()
            || matches!(c,
                '\u{00AD}' | '\u{061C}' | '\u{180E}' | '\u{200B}'..='\u{200F}' | '\u{202A}'..='\u{202E}'
                | '\u{2028}' | '\u{2029}' | '\u{2060}'..='\u{2064}' | '\u{2066}'..='\u{206F}' | '\u{FEFF}'
                | '\u{FFF9}'..='\u{FFFB}' | '\u{E000}'..='\u{F8FF}');
        !hidden && !matches!(c, '"' | '\u{201C}' | '\u{201D}') && (c == ' ' || !c.is_whitespace())
    })
}

/// The lines that show a command in the dialog, or `None` when there is none to show (a clear).
/// A command that cannot be shown exactly is described as such, never shown cleaned up.
fn argv_lines(v: Option<&serde_json::Value>) -> Option<String> {
    let parts = match v {
        None | Some(serde_json::Value::Null) => return None,
        Some(serde_json::Value::Array(a)) => a,
        Some(_) => return Some("This command cannot be shown here; CanonGraph will refuse it.".to_string()),
    };
    if parts.is_empty() {
        return None;
    }
    let strs: Vec<&str> = parts.iter().filter_map(|p| p.as_str()).collect();
    if strs.len() != parts.len() || strs.len() > MAX_ARGV_PARTS || !strs.iter().all(|p| shown_verbatim(p)) {
        return Some("This command cannot be shown here exactly; CanonGraph will refuse it.".to_string());
    }
    let mut out = format!("Program:\n{}", strs[0]);
    if strs.len() > 1 {
        out.push_str("\n\nArguments, one per line:");
        for a in &strs[1..] {
            out.push('\n');
            out.push_str(a);
        }
    } else {
        out.push_str("\n\nNo arguments.");
    }
    Some(out)
}

/// A name that is safe to put inside a sentence: no control characters, no characters that reorder
/// or hide text (bidi marks and overrides, zero-width), no quotes that could close ours, spaces
/// collapsed, and at most `MAX_NAME_CHARS` characters. `None` when nothing is left.
pub(crate) fn clean_name(raw: &str) -> Option<String> {
    let mut out = String::new();
    let mut pending_space = false;
    for c in raw.chars() {
        let hidden = c.is_control()
            || matches!(c,
                '\u{061C}' | '\u{200B}'..='\u{200F}' | '\u{202A}'..='\u{202E}' | '\u{2028}' | '\u{2029}'
                | '\u{2060}'..='\u{2064}' | '\u{2066}'..='\u{206F}' | '\u{FEFF}' | '\u{FFF9}'..='\u{FFFB}');
        if hidden {
            continue;
        }
        if c.is_whitespace() {
            pending_space = !out.is_empty();
            continue;
        }
        if pending_space {
            out.push(' ');
            pending_space = false;
        }
        out.push(match c {
            '“' | '”' | '"' => '\'',
            other => other,
        });
    }
    if out.is_empty() {
        return None;
    }
    if out.chars().count() > MAX_NAME_CHARS {
        let cut: String = out.chars().take(MAX_NAME_CHARS).collect();
        return Some(format!("{}…", cut.trim_end()));
    }
    Some(out)
}

fn sentence_for(route: &str) -> Option<&'static Sentence> {
    SENTENCES.iter().find(|s| s.route == route)
}

/// The wording of the dialog for a marked route, or `None` if the route has no sentence (which
/// `prompt_for` then treats as a refusal, never as "no prompt needed").
pub(crate) fn build_prompt(route: &str, body: Option<&serde_json::Value>) -> Option<Prompt> {
    let s = sentence_for(route)?;
    if let Target::Argv(field) = s.target {
        return Some(match argv_lines(body.and_then(|b| b.get(field))) {
            Some(lines) => Prompt {
                headline: s.with_name.to_string(),
                detail: format!("{}\n\n{}", s.detail, lines),
                proceed: s.proceed.to_string(),
            },
            None => Prompt {
                headline: s.without_name.to_string(),
                detail: "CanonGraph stops running it. Projects that read with it stop reading until you choose again; this cannot be undone except by entering the command again.".to_string(),
                proceed: "Clear command".to_string(),
            },
        });
    }
    let name = match s.target {
        Target::None => None,
        Target::Body(field) => body.and_then(|b| b.get(field)).and_then(|v| v.as_str()).and_then(clean_name),
        Target::Argv(_) => None,
    };
    let headline = match name {
        Some(n) => s.with_name.replacen("{}", &format!("“{n}”"), 1),
        None => s.without_name.to_string(),
    };
    Some(Prompt { headline, detail: s.detail.to_string(), proceed: s.proceed.to_string() })
}

/// Whether this (already authorised) call needs the person's yes, and what to ask. `None` means
/// the call is not marked, or is marked but this call does not do the destructive thing.
///
/// A marked route with no sentence is a programming error a test catches; at run time it fails
/// SAFE: the prompt falls back to a generic one rather than letting the call through unasked.
pub(crate) fn prompt_for(
    table: &RouteTable,
    method: &str,
    path: &str,
    body: Option<&serde_json::Value>,
) -> Option<Prompt> {
    let rule = find_rule(table, method, path)?;
    let applies = match rule.gate.as_ref()? {
        Gate::Always => true,
        Gate::WhenBodyTrue(field) => body.and_then(|b| b.get(field)).and_then(|v| v.as_bool()) == Some(true),
    };
    if !applies {
        return None;
    }
    Some(build_prompt(&rule.pattern, body).unwrap_or_else(|| Prompt {
        headline: "Permanently change your project?".to_string(),
        detail: "This cannot be undone.".to_string(),
        proceed: "Go ahead".to_string(),
    }))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::proxy::{authorize_and_send, ALLOWED_ROUTES};
    use serde_json::json;
    use std::sync::atomic::{AtomicUsize, Ordering};
    use std::sync::Arc;

    fn table() -> RouteTable {
        RouteTable::parse(ALLOWED_ROUTES)
    }

    /// Answers a fixed yes or no and counts how often it was asked.
    struct Fixed {
        yes: bool,
        asked: Arc<AtomicUsize>,
        shown: Arc<std::sync::Mutex<Vec<Prompt>>>,
    }
    impl Asker for Fixed {
        fn ask(&self, p: &Prompt) -> bool {
            self.asked.fetch_add(1, Ordering::SeqCst);
            self.shown.lock().unwrap().push(p.clone());
            self.yes
        }
    }

    struct Run {
        result: Result<&'static str, String>,
        asked: usize,
        sent: usize,
        shown: Vec<Prompt>,
    }

    fn run(yes: bool, path: &str, body: Option<serde_json::Value>) -> Run {
        let asked = Arc::new(AtomicUsize::new(0));
        let sent = Arc::new(AtomicUsize::new(0));
        let shown = Arc::new(std::sync::Mutex::new(Vec::new()));
        let asker = Fixed { yes, asked: asked.clone(), shown: shown.clone() };
        let s2 = sent.clone();
        let result = tauri::async_runtime::block_on(authorize_and_send(
            54321,
            path,
            body.as_ref(),
            asker,
            move |_url| async move {
                s2.fetch_add(1, Ordering::SeqCst);
                Ok("sent")
            },
        ));
        let shown_v = shown.lock().unwrap().clone();
        Run { result, asked: asked.load(Ordering::SeqCst), sent: sent.load(Ordering::SeqCst), shown: shown_v }
    }

    #[test]
    fn an_unmarked_route_is_forwarded_without_a_prompt() {
        let r = run(false, "/api/v1/search", Some(json!({"query": "x"})));
        assert_eq!(r.result, Ok("sent"));
        assert_eq!((r.asked, r.sent), (0, 1));
        let r = run(false, "/api/v1/topology", None);
        assert_eq!((r.asked, r.sent), (0, 1));
    }

    #[test]
    fn a_marked_route_answered_no_makes_no_request() {
        let r = run(false, "/api/v1/documents/abc/forget", Some(json!({"cascade": true})));
        assert_eq!(r.result, Err("cancelled".to_string()));
        assert_eq!((r.asked, r.sent), (1, 0), "a no must not reach the engine");
    }

    #[test]
    fn a_marked_route_answered_yes_is_forwarded_once() {
        let r = run(true, "/api/v1/documents/abc/forget", Some(json!({"cascade": true})));
        assert_eq!(r.result, Ok("sent"));
        assert_eq!((r.asked, r.sent), (1, 1));
    }

    #[test]
    fn every_marked_route_asks_and_a_no_stops_it() {
        let t = table();
        let marked: Vec<_> = t.rules.iter().filter(|r| r.gate.is_some()).collect();
        assert!(marked.len() >= 5, "expected the destructive routes to be marked");
        for rule in marked {
            let path = rule.pattern.split_once(' ').unwrap().1.replace("{doc_id}", "d1");
            let body = match rule.gate.as_ref().unwrap() {
                Gate::Always => json!({}),
                Gate::WhenBodyTrue(f) => json!({ f.as_str(): true }),
            };
            let r = run(false, &path, Some(body));
            assert_eq!((r.asked, r.sent), (1, 0), "{}", rule.pattern);
        }
    }

    #[test]
    fn deleting_a_memory_asks_only_when_the_call_really_deletes() {
        // The preview call (no `confirm`) deletes nothing and must not show a dialog.
        let r = run(false, "/api/v1/profiles/delete", Some(json!({"name": "Q"})));
        assert_eq!((r.asked, r.sent), (0, 1));
        let r = run(false, "/api/v1/profiles/delete", Some(json!({"name": "Q", "confirm": false})));
        assert_eq!((r.asked, r.sent), (0, 1));
        // the engine's own test is `is True`: the string "true" is not a confirmation, so no prompt
        let r = run(false, "/api/v1/profiles/delete", Some(json!({"name": "Q", "confirm": "true"})));
        assert_eq!((r.asked, r.sent), (0, 1));
        let r = run(false, "/api/v1/profiles/delete", Some(json!({"name": "Q", "confirm": true})));
        assert_eq!((r.asked, r.sent), (1, 0));
        let r = run(true, "/api/v1/profiles/delete", Some(json!({"name": "Q", "confirm": true})));
        assert_eq!((r.asked, r.sent), (1, 1));
    }

    #[test]
    fn a_refused_route_is_refused_before_any_prompt() {
        let r = run(true, "/api/v1/redact", Some(json!({"doc_id": "x"})));
        assert!(r.result.is_err());
        assert_eq!((r.asked, r.sent), (0, 0));
    }

    #[test]
    fn the_memory_name_in_the_dialog_is_the_one_in_the_request() {
        let r = run(false, "/api/v1/profiles/delete", Some(json!({"name": "Q3 plan", "confirm": true})));
        assert_eq!(r.shown[0].headline, "Delete the project “Q3 plan”?");
        assert!(r.shown[0].detail.contains("cannot be undone"));
        // no name in the body: the sentence stands alone, it does not invent one
        let r = run(false, "/api/v1/profiles/delete", Some(json!({"confirm": true})));
        assert_eq!(r.shown[0].headline, "Delete this project?");
    }

    #[test]
    fn a_hostile_name_is_cleaned_before_it_reaches_the_dialog() {
        let nasty = "Safe\n\nSure you want to KEEP it?\u{202E}\u{200B}\u{0007}\"; \u{2028}x";
        let c = clean_name(nasty).unwrap();
        assert!(!c.chars().any(|ch| ch.is_control() || "\u{202E}\u{200B}\u{2028}\"“”".contains(ch)), "{c:?}");
        assert!(!c.contains('\n'));
        let long = "A".repeat(500);
        let c = clean_name(&long).unwrap();
        assert!(c.chars().count() <= MAX_NAME_CHARS + 1, "{}", c.chars().count());
        assert!(c.ends_with('…'));
        // every bidi control and invisible separator is dropped
        for bad in ['\u{202A}', '\u{202B}', '\u{202C}', '\u{202D}', '\u{202E}', '\u{2066}', '\u{2067}',
                    '\u{2068}', '\u{2069}', '\u{200E}', '\u{200F}', '\u{061C}', '\u{FEFF}', '\u{2060}'] {
            assert_eq!(clean_name(&format!("a{bad}b")).as_deref(), Some("ab"), "{:x}", bad as u32);
        }
        // nothing but invisible text is no name at all
        assert_eq!(clean_name("\n\t \u{202E}\u{200B}"), None);
        assert_eq!(clean_name(""), None);
        // whitespace collapses
        assert_eq!(clean_name("  a \t\n  b  ").as_deref(), Some("a b"));
        // through the whole path: the headline is one line of at most a short name
        let r = run(false, "/api/v1/profiles/delete", Some(json!({"name": nasty, "confirm": true})));
        let h = &r.shown[0].headline;
        assert!(!h.contains('\n') && !h.chars().any(|c| c.is_control()), "{h:?}");
        let r = run(false, "/api/v1/profiles/delete", Some(json!({"name": long, "confirm": true})));
        assert!(r.shown[0].headline.chars().count() < 80);
    }

    #[test]
    fn a_name_cannot_come_from_a_field_the_engine_does_not_act_on() {
        // A script cannot add a friendlier label: only `name` is read, and only for this route.
        let body = json!({"name": "Real", "confirm": true, "label": "Holiday photos", "title": "Holiday photos"});
        let r = run(false, "/api/v1/profiles/delete", Some(body));
        assert_eq!(r.shown[0].headline, "Delete the project “Real”?");
        let r = run(false, "/api/v1/documents/d1/forget", Some(json!({"name": "Holiday photos", "label": "x"})));
        assert!(!r.shown[0].headline.contains("Holiday"));
    }

    #[test]
    fn taking_a_call_out_of_a_project_names_that_project() {
        // cg155: unfile and discard of a sorted call both ask; Cancel sends nothing
        let r = run(false, "/api/v1/calls/jobs/j1/unfile", Some(json!({"project": "Tidewater"})));
        assert_eq!(r.shown[0].headline, "Take this call out of the project “Tidewater”?");
        assert_eq!((r.asked, r.sent), (1, 0));
        let r = run(true, "/api/v1/calls/jobs/j1/discard", Some(json!({})));
        assert_eq!(r.shown[0].headline, "Delete this call?");
        assert_eq!((r.asked, r.sent), (1, 1));
        // filing never asks
        let r = run(false, "/api/v1/calls/jobs/j1/file", Some(json!({"projects": ["Tidewater"]})));
        assert!(r.shown.is_empty());
        assert_eq!(r.sent, 1);
    }

    #[test]
    fn not_a_call_asks_without_a_title_and_a_no_sends_nothing() {
        // cg221: whatever the page sends as a title, the dialog says the same fixed sentence
        let r = run(false, "/api/v1/calls/not-a-call", Some(json!({"id": "d1", "title": "Weekly sync with Nora"})));
        assert_eq!(r.shown[0].headline, "Stop treating this call as a call?");
        assert!(!r.shown[0].headline.contains("Nora") && !r.shown[0].detail.contains("Nora"));
        assert!(r.shown[0].detail.starts_with("It stays in the project as a document."), "{}", r.shown[0].detail);
        assert_eq!((r.asked, r.sent), (1, 0), "a no must not reach the engine");
        let r = run(true, "/api/v1/calls/not-a-call", Some(json!({"id": "d1"})));
        assert_eq!((r.asked, r.sent), (1, 1));
        let r = run(false, "/api/v1/calls/not-a-call", Some(json!({"id": "d1", "title": "A\n\u{202E}\"B", "label": "x"})));
        assert_eq!(r.shown[0].headline, "Stop treating this call as a call?");
        // cg291: the call's project, when it is not the open one, is named; nothing else the page sends is
        let r = run(false, "/api/v1/calls/not-a-call", Some(json!({"id": "d1", "project": "Tidewater", "title": "Weekly sync with Nora"})));
        assert_eq!(r.shown[0].headline, "Stop treating this call of the project “Tidewater” as a call?");
        assert!(!r.shown[0].headline.contains("Nora") && !r.shown[0].detail.contains("Nora"));
        assert_eq!((r.asked, r.sent), (1, 0));
        let r = run(false, "/api/v1/calls/not-a-call", Some(json!({"id": "d1", "project": "Tide\n\u{202E}\"water"})));
        assert_eq!(r.shown[0].headline, "Stop treating this call of the project “Tide'water” as a call?");
        let r = run(false, "/api/v1/calls/not-a-call", Some(json!({"id": "d1", "project": 7})));
        assert_eq!(r.shown[0].headline, "Stop treating this call as a call?");
        // undoing is not destructive: it never asks
        let r = run(false, "/api/v1/calls/not-a-call/undo", Some(json!({"id": "d1"})));
        assert!(r.shown.is_empty());
        assert_eq!(r.sent, 1);
    }

    #[test]
    fn every_marked_route_has_a_sentence_and_every_sentence_a_marked_route() {
        let t = table();
        for rule in t.rules.iter().filter(|r| r.gate.is_some()) {
            let p = build_prompt(&rule.pattern, None);
            assert!(p.is_some(), "{} is marked `!` in allowed_routes.txt but has no sentence in confirm.rs", rule.pattern);
            let p = p.unwrap();
            assert!(!p.headline.is_empty() && p.detail.contains("cannot") && !p.proceed.is_empty());
            assert_ne!(p.proceed, CANCEL);
        }
        for s in SENTENCES {
            let rule = t.rules.iter().find(|r| r.pattern == s.route);
            assert!(rule.is_some_and(|r| r.gate.is_some()), "{} has a sentence but is not marked `!`", s.route);
        }
        let mut routes: Vec<_> = SENTENCES.iter().map(|s| s.route).collect();
        routes.sort();
        routes.dedup();
        assert_eq!(routes.len(), SENTENCES.len(), "duplicate sentence");
    }

    #[test]
    fn setting_the_reading_command_shows_exactly_what_the_engine_will_run() {
        // cg247: a page script must not be able to install a program to run without the person
        let argv = json!({"argv": ["/opt/homebrew/bin/llm", "-m", "my model", "--no-log"]});
        let r = run(false, "/api/v1/reading/command", Some(argv.clone()));
        assert_eq!((r.asked, r.sent), (1, 0), "a no must not reach the engine");
        let d = &r.shown[0].detail;
        assert!(d.ends_with("Program:\n/opt/homebrew/bin/llm\n\nArguments, one per line:\n-m\nmy model\n--no-log"), "{d}");
        assert!(d.contains("cannot know"));
        assert_eq!(r.shown[0].proceed, "Use this command");
        let r = run(true, "/api/v1/reading/command", Some(argv));
        assert_eq!((r.asked, r.sent), (1, 1));
        // a part the dialog cannot show exactly is not shown cleaned up: it is announced as refused
        for bad in [json!(["/bin/sh", "-c", "curl x\u{202E}"]), json!(["/bin/x", "a\nb"]), json!(["/bin/x", "\"q"]),
                    json!(["/bin/x", " lead"]), json!(["/bin/x", 3]), json!("/bin/sh -c x")] {
            let r = run(false, "/api/v1/reading/command", Some(json!({"argv": bad})));
            assert!(r.shown[0].detail.contains("cannot be shown here"), "{bad}");
            assert!(!r.shown[0].detail.contains("Program:"));
        }
        // clearing still asks, and says it clears
        let r = run(false, "/api/v1/reading/command", Some(json!({"argv": null})));
        assert_eq!(r.shown[0].headline, "Clear your own reading command?");
        assert_eq!((r.asked, r.sent), (1, 0));
    }

    #[test]
    fn shown_verbatim_matches_the_engines_rule() {
        assert!(shown_verbatim("/usr/local/bin/my-model") && shown_verbatim("a b"));
        for bad in ["", " a", "a ", "a\tb", "a\u{200B}b", "a\u{202E}b", "a\u{2028}b", "\"", "\u{201C}", "a\u{00A0}b"] {
            assert!(!shown_verbatim(bad), "{bad:?}");
        }
        assert!(!shown_verbatim(&"a".repeat(MAX_ARGV_PART_CHARS + 1)) && shown_verbatim(&"a".repeat(MAX_ARGV_PART_CHARS)));
    }

    #[test]
    fn the_tags_parse() {
        let t = RouteTable::parse("POST /api/v1/a !\nPOST /api/v1/b !if:confirm\nPOST /api/v1/c\n");
        assert!(t.malformed.is_empty(), "{:?}", t.malformed);
        assert_eq!(t.rules[0].gate, Some(Gate::Always));
        assert_eq!(t.rules[1].gate, Some(Gate::WhenBodyTrue("confirm".into())));
        assert_eq!(t.rules[2].gate, None);
        // an unknown or half-written tag grants nothing
        let t = RouteTable::parse("POST /api/v1/a !x\nPOST /api/v1/b !if:\nPOST /api/v1/c ! extra\n");
        assert_eq!(t.rules.len(), 0);
        assert_eq!(t.malformed.len(), 3);
    }

    #[test]
    fn a_marked_route_whose_sentence_is_missing_still_asks() {
        let t = RouteTable::parse("POST /api/v1/unlisted_sentence !\n");
        let p = prompt_for(&t, "POST", "/api/v1/unlisted_sentence", Some(&json!({}))).expect("must still prompt");
        assert!(p.detail.contains("cannot be undone"));
    }
}
