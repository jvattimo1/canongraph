//! Open a web address in the person's own browser (cg212). The page shows the source link of a call
//! imported from another platform; the webview itself never navigates away, so the page asks the
//! shell. Narrow on purpose: https only, no credentials in the address, at most 2,000 characters,
//! handed to macOS's `open` as ONE argument (no shell). Anything else is refused with a reason the
//! page can show.

pub const MAX_URL_CHARS: usize = 2_000;

/// The address to open, or why not (pure: tested).
pub fn validate_external_url(raw: &str) -> Result<String, String> {
    let raw = raw.trim();
    if raw.is_empty() {
        return Err("there is no address to open".into());
    }
    if raw.chars().count() > MAX_URL_CHARS {
        return Err(format!("that address is longer than {MAX_URL_CHARS} characters"));
    }
    if raw.chars().any(|c| c.is_control() || c.is_whitespace()) {
        return Err("that address has spaces or hidden characters in it".into());
    }
    let u = url::Url::parse(raw).map_err(|_| "that is not a web address".to_string())?;
    if u.scheme() != "https" {
        return Err("only https addresses are opened".into());
    }
    if !u.username().is_empty() || u.password().is_some() {
        return Err("addresses with a user name or password in them are not opened".into());
    }
    if u.host_str().map(str::is_empty).unwrap_or(true) {
        return Err("that address has no site in it".into());
    }
    Ok(u.to_string())
}

#[cfg(target_os = "macos")]
fn open(url: &str) -> Result<(), String> {
    use std::process::Stdio;
    // `/usr/bin/open <https url>`: the url starts with "https://", so it cannot be read as a flag
    std::process::Command::new("/usr/bin/open")
        .arg(url)
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .spawn()
        .map(|_| ())
        .map_err(|e| format!("could not open the browser: {e}"))
}

#[cfg(not(target_os = "macos"))]
fn open(_url: &str) -> Result<(), String> {
    Err("opening a browser is only built for macOS".into())
}

/// Open `url` in the default browser, if it passes `validate_external_url`.
#[tauri::command]
pub fn cg_open_external(url: String) -> Result<(), String> {
    open(&validate_external_url(&url)?)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn an_https_address_passes() {
        assert_eq!(validate_external_url("https://www.notion.so/Weekly-sync-0a1b2c").unwrap(), "https://www.notion.so/Weekly-sync-0a1b2c");
        assert_eq!(validate_external_url("  https://example.com/a?b=1#c  ").unwrap(), "https://example.com/a?b=1#c");
    }

    #[test]
    fn everything_else_is_refused_with_a_reason() {
        for (bad, why) in [
            ("", "no address"),
            ("http://example.com/", "https"),
            ("file:///etc/passwd", "https"),
            ("javascript:alert(1)", "https"),
            ("ftp://example.com/x", "https"),
            ("canongraph://auth/callback", "https"),
            ("example.com/page", "not a web address"),
            ("https://", "not a web address"),
            ("https://user@example.com/", "user name or password"),
            ("https://user:secret@example.com/", "user name or password"),
            ("https://:secret@example.com/", "user name or password"),
            ("https://example.com/a b", "spaces"),
            ("https://example.com/\u{0}x", "hidden"),
            ("https://example.com/\nx", "hidden"),
        ] {
            let e = validate_external_url(bad).expect_err(bad);
            assert!(e.contains(why), "{bad:?}: {e}");
        }
    }

    #[test]
    fn the_length_limit_is_in_characters() {
        let at = |n: usize| format!("https://example.com/{}", "a".repeat(n - "https://example.com/".len()));
        assert!(validate_external_url(&at(MAX_URL_CHARS)).is_ok());
        let e = validate_external_url(&at(MAX_URL_CHARS + 1)).unwrap_err();
        assert!(e.contains("2000"), "{e}");
    }

    #[test]
    fn a_look_alike_host_is_not_confused_with_credentials() {
        // the part before an `@` in the AUTHORITY is a user name; after a `/` it is just a path
        assert!(validate_external_url("https://example.com/@user").is_ok());
        assert!(validate_external_url("https://example.com@evil.test/").is_err());
    }
}
