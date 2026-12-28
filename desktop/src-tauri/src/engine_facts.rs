// Two facts about a CanonGraph engine that can be read from its SOURCE TEXT without importing or
// running it: the log-schema version (the last entry of `_MIGRATIONS` in
// `canongraph/backends/log_base.py`) and the engine compatibility level (`COMPAT_LEVEL` in
// `canongraph/engine_compat.py`).
//
// Used twice, which is why this file has no dependencies at all:
//   * by build.rs (`#[path]`-included), on THIS tree, to bake the app's own values into the binary
//     (`CG_ENGINE_SCHEMA_VERSION`, `CG_ENGINE_COMPAT_LEVEL`) — the shipped app carries two
//     integers, never the engine's source;
//   * by plugin_check.rs, on a DIFFERENT engine installed on the machine (a `uv tool` / pipx
//     venv), to tell whether that engine may safely open the memories this app has written.
#![allow(dead_code)]

/// `COMPAT_LEVEL = <n>` at the start of a line. None when the file does not declare one.
pub(crate) fn parse_compat_level(text: &str) -> Option<u32> {
    for line in text.lines() {
        let Some(rest) = line.strip_prefix("COMPAT_LEVEL") else { continue };
        let rest = rest.trim_start();
        let Some(rest) = rest.strip_prefix('=') else { continue };
        let digits: String = rest.trim().chars().take_while(|c| c.is_ascii_digit()).collect();
        if let Ok(n) = digits.parse() {
            return Some(n);
        }
    }
    None
}

/// The highest `(N, ...)` entry of the `_MIGRATIONS = [` list — the engine's SCHEMA_VERSION
/// (`SCHEMA_VERSION = _MIGRATIONS[-1][0]`). Entries sit at exactly four spaces of indent; the DDL
/// inside them never does (it lives in triple-quoted strings at column 0 or deeper). None when the
/// list is not found.
pub(crate) fn parse_schema_version(text: &str) -> Option<u32> {
    let start = text.find("\n_MIGRATIONS = [")?;
    let body = &text[start..];
    let end = body.find("\nSCHEMA_VERSION").unwrap_or(body.len());
    let mut best: Option<u32> = None;
    for line in body[..end].lines() {
        let Some(rest) = line.strip_prefix("    (") else { continue };
        let digits: String = rest.chars().take_while(|c| c.is_ascii_digit()).collect();
        if digits.is_empty() || !rest[digits.len()..].starts_with(',') {
            continue;
        }
        if let Ok(n) = digits.parse::<u32>() {
            best = Some(best.map_or(n, |b| b.max(n)));
        }
    }
    best
}
