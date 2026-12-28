"""Consent and "what was sent" for the features that send a memory's text to Anthropic.

Three features do (through the person's OWN Claude Code on this Mac): Reading, call summaries with
Claude, and (off, no screen) the table mapper and linking pass. Two things were missing: a record of
WHO turned a feature on, WHEN, and under WHICH disclosure wording; and a record of what was sent.

Two event kinds, both in the memory's own log (so they travel with an exported memory):

  consent_changed  {feature, state: on|off, disclosure_version, at, via}
  text_sent        {feature, at, model, calls, documents?, passages?, characters?, transcripts?, notes?,
                    questions?, context?}   (cg299: re-reading names each kind by itself)

Neither carries document text, a name or a title: `validate` accepts only these keys and only values
of these shapes, so text cannot be smuggled in. Neither materializes anything, forces a replay or is
a marker (the shape `reading_recorded` already has), so replay, incremental apply, export/import and
sync treat them as events with no projection. A build that does not know the kinds skips them on
replay (`kinds.dispatch` returns False for an unregistered kind); only a NEW append of an unknown
kind is refused there.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
from datetime import datetime, timezone
from typing import Any, Dict, Optional

_log = logging.getLogger("canongraph")

CONSENT, SENT = "consent_changed", "text_sent"
FEATURES = ("reading", "call_summary", "call_summary_unfiled", "call_summary_app",
            "overview_request")        # cg309/cg313: "Change this page" (request.outline + request.content)
VIAS = ("app", "agent")

# The disclosure shown next to each switch, and its version. Change the wording -> change the
# version (tests/test_consent.py pins a hash of each text and fails until you do).
DISCLOSURE: Dict[str, Dict[str, str]] = {
    "reading": {
        "version": "reading-3",
        "text": ("Turning this on sends the text of this project's documents, including the rows of "
                 "their tables, to Anthropic through your own Claude Code on this Mac. Nothing else "
                 "is sent, and nothing goes anywhere else. Reading then looks again at what changed "
                 "(re-reading) and sends the same kinds of text, with your saved notes, the "
                 "transcripts of calls and the questions you asked AI apps, to the same place."),
    },
    "call_summary": {
        "version": "call-summary-1",
        "text": ("Turning this on sends each call's transcript and your notes for that call to "
                 "Anthropic through your own Claude Code on this Mac. Nothing else is sent. The "
                 "audio never leaves this Mac."),
    },
    # cg313: "Change this page" has its own agreement (Reading's wording and version are untouched)
    "overview_request": {
        # cg314: the wording names everything the prompt can carry (request.outline + request.content)
        "version": "overview-request-2",
        "text": ("Changing the page by asking sends the sentence you type and what this page holds to Anthropic "
                 "through your own Claude Code on this Mac. That is: the titles of its tabs and blocks, including "
                 "ones you typed; its summary, facts and figures, with the names of the documents and calls they "
                 "come from; document names and headings; people's names and roles; next steps from your calls; "
                 "and the dates and notes you put on its timeline. Parts of the page you have hidden are "
                 "included. The text of your own notes and questions is not sent. Nothing changes on the page "
                 "until you approve the drafted change."),
    },
}


# cg221: the Mac-wide switch for calls not yet filed is its own consent record, under the SAME sentence
# the per-project switch shows (what is sent and where it goes is the same)
DISCLOSURE["call_summary_unfiled"] = dict(DISCLOSURE["call_summary"])
# cg279: written summaries are on by default with ONE app-wide choice of who writes them; the person's
# agreement is recorded once per provider in the Mac's own record, under the same sentence
#
# cg312: a call filed in a project that this AI also reads (Reading is on there) sends that project's names
# and key facts with it, so the app-wide wording is a NEW VERSION (`call-summary-2`). A person who agreed to
# call-summary-1 is shown it once; until they continue, summaries are written as before, without the block.
# The per-project switch and the one for calls not yet filed keep call-summary-1 (they never send a block).
DISCLOSURE["call_summary_app"] = {
    "version": "call-summary-2",
    "text": ("Turning this on sends each call's transcript and your notes for that call to Anthropic through "
             "your own Claude Code on this Mac. When this AI also reads a project's documents for you "
             "(Reading is on there), a call filed in that project also sends the names and key facts shown on "
             "that project's Overview: the company's names, key people and their roles, systems, "
             "products, customers and vendors, and a short list of facts (with your corrections), each with "
             "the name of the document it comes from. Nothing else is sent. The audio never leaves this Mac."),
}


def _receiver(provider: str) -> str:
    from . import providers
    return providers.get(provider).receiver


def disclosure_version(feature: str, provider: Optional[str] = None) -> str:
    """Claude Code keeps the version it always had; another provider's wording has its own."""
    base = DISCLOSURE[feature]["version"]
    return base if provider in (None, "claude-code") else f"{base}:{provider}"


def disclosure_text_for(feature: str, provider: Optional[str] = None) -> str:
    if provider in (None, "claude-code"):
        return DISCLOSURE[feature]["text"]
    from . import providers
    return providers.disclosure_text(providers.get(provider), feature)


def disclosure_hash(feature: str) -> str:
    return hashlib.sha256(DISCLOSURE[feature]["text"].encode("utf-8")).hexdigest()[:16]


def disclosure_for(feature: str) -> Dict[str, str]:
    return dict(DISCLOSURE[feature])


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ── validation (registered in backends/kinds.py) ─────────────────────────────────────────────

_CONSENT_KEYS = {"feature", "state", "disclosure_version", "at", "via", "provider", "receiver"}
_SENT_KEYS = {"feature", "at", "model", "calls", "documents", "passages", "characters", "provider",
              "transcripts", "notes", "questions", "context",       # cg299: re-reading names each kind
              "project_context"}      # cg312: characters of the project's names-and-facts block inside `characters`
_KINDS = ("documents", "transcripts", "notes", "questions", "context")
_PROVIDERS = ("claude-code", "codex", "local", "command")


def _short(v: Any, n: int = 60) -> bool:
    return isinstance(v, str) and 0 < len(v) <= n and "\n" not in v


def _count(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= 10**9


def _validate_consent(store, entity_type, entity_key, payload) -> None:
    extra = set(payload) - _CONSENT_KEYS
    if extra:
        raise ValueError(f"{CONSENT} takes only {sorted(_CONSENT_KEYS)}, not {sorted(extra)}")
    if payload.get("feature") not in FEATURES:
        raise ValueError(f"{CONSENT} feature must be one of {FEATURES}")
    if payload.get("state") not in ("on", "off"):
        raise ValueError(f"{CONSENT} state must be 'on' or 'off'")
    if not _short(payload.get("disclosure_version")) or not _short(payload.get("at"), 40):
        raise ValueError(f"{CONSENT} requires disclosure_version and at")
    if payload.get("via") not in VIAS:
        raise ValueError(f"{CONSENT} via must be one of {VIAS}")
    if "provider" in payload and payload["provider"] not in _PROVIDERS:
        raise ValueError(f"{CONSENT} provider must be one of {_PROVIDERS}")
    if "receiver" in payload and not _short(payload["receiver"], 120):
        raise ValueError(f"{CONSENT} receiver must be a short phrase")


def _validate_sent(store, entity_type, entity_key, payload) -> None:
    extra = set(payload) - _SENT_KEYS
    if extra:
        raise ValueError(f"{SENT} takes only {sorted(_SENT_KEYS)}, not {sorted(extra)}")
    if payload.get("feature") not in FEATURES:
        raise ValueError(f"{SENT} feature must be one of {FEATURES}")
    if not _short(payload.get("at"), 40) or not _short(payload.get("model"), 40) \
            or not re.fullmatch(r"[a-z0-9.+\-]{2,40}", payload["model"]):
        raise ValueError(f"{SENT} requires at and a model name")
    if not _count(payload.get("calls")):
        raise ValueError(f"{SENT} requires a count of calls")
    if "provider" in payload and payload["provider"] not in _PROVIDERS:
        raise ValueError(f"{SENT} provider must be one of {_PROVIDERS}")
    for k in ("documents", "passages", "characters", "transcripts", "notes", "questions", "context",
              "project_context"):
        if k in payload and not _count(payload[k]):
            raise ValueError(f"{SENT} {k} must be a count")


def register_kinds() -> None:
    from .backends.kinds import KindHandler, register
    register(KindHandler(CONSENT, _validate_consent, is_marker=False, forces_full_replay=False,
                         materializes=False))
    register(KindHandler(SENT, _validate_sent, is_marker=False, forces_full_replay=False,
                         materializes=False))


# ── writing ──────────────────────────────────────────────────────────────────────────────────

def _append(S, kind: str, payload: Dict[str, Any]) -> None:
    from .autonomy.engine import append_log_only
    append_log_only(S, [{"kind": kind, "actor": "consent", "payload": payload}])


def _change_payload(feature: str, now: bool, via: str, provider: Optional[str]) -> Dict[str, Any]:
    pl: Dict[str, Any] = {"feature": feature, "state": "on" if now else "off",
                          "disclosure_version": disclosure_version(feature, provider), "at": _now(),
                          "via": via if via in VIAS else "app"}
    if provider:
        pl["provider"] = provider
        pl["receiver"] = _receiver(provider)
    return pl


def record_change(S, feature: str, was: bool, now: bool, via: str = "app",
                  provider: Optional[str] = None) -> bool:
    """Append a `consent_changed` event if (and only if) the state really changed. Returns whether
    one was written. Raises if the append fails, so a caller turning a feature ON can refuse.
    `provider` (cg244) names who receives the text and is recorded with its receiver."""
    if bool(was) == bool(now):
        return False
    _append(S, CONSENT, _change_payload(feature, now, via, provider))
    return True


def record_provider_switch(S, feature: str, provider: str, via: str = "app") -> None:
    """Choosing a DIFFERENT provider while a feature is on is a new consent: one `state: on` event
    naming the new provider and its receiver. Raises if it cannot be written, so nothing is sent."""
    _append(S, CONSENT, _change_payload(feature, True, via, provider))


def record_sent(S, feature: str, model: str, calls: int = 1, *, documents: Optional[int] = None,
                passages: Optional[int] = None, characters: Optional[int] = None,
                provider: Optional[str] = None, transcripts: Optional[int] = None,
                notes: Optional[int] = None, questions: Optional[int] = None,
                context: Optional[int] = None, project_context: Optional[int] = None) -> None:
    """Append a `text_sent` event: counts only, and the provider that received them. Never raises
    (a failed note must not stop the feature, and the send has happened or is about to).
    cg312: `project_context` = the characters of the project's names-and-facts block that are part of
    `characters` (omitted when no block was sent)."""
    payload: Dict[str, Any] = {"feature": feature, "at": _now(), "model": model, "calls": int(calls),
                               "provider": provider or "claude-code"}
    for k, v in (("documents", documents), ("passages", passages), ("characters", characters),
                 ("transcripts", transcripts), ("notes", notes), ("questions", questions), ("context", context),
                 ("project_context", project_context)):
        if v is not None:
            payload[k] = int(v)
    try:
        _append(S, SENT, payload)
    except Exception:  # noqa: BLE001
        _log.warning("could not record what was sent", exc_info=True)


# ── reading back ─────────────────────────────────────────────────────────────────────────────

def _rows(S, kind: str):
    out = []
    try:
        for r in S._store().query("SELECT payload FROM event_log WHERE kind=? ORDER BY event_id",
                                  (kind,)):
            try:
                p = json.loads(r["payload"]) if isinstance(r["payload"], str) else r["payload"]
            except ValueError:
                continue
            if isinstance(p, dict):
                out.append(p)
    except Exception:  # noqa: BLE001
        _log.debug("could not read %s events", kind, exc_info=True)
    return out


def last_sent(S, feature: str) -> Optional[Dict[str, Any]]:
    """The most recent `text_sent` of a feature, with how many times it has been sent in all, or
    None when nothing was ever sent from this memory."""
    rows = [p for p in _rows(S, SENT) if p.get("feature") == feature]
    if not rows:
        return None
    last = dict(rows[-1])
    last["times"] = len(rows)
    return last


def consent_state(S, feature: str, provider: Optional[str] = None) -> Dict[str, Any]:
    """The disclosure now in force (for `provider`, Claude Code when none) and the latest
    recorded change, for the page."""
    rows = [p for p in _rows(S, CONSENT) if p.get("feature") == feature]
    return {"version": disclosure_version(feature, provider),
            "text": disclosure_text_for(feature, provider),
            "last_change": rows[-1] if rows else None}


def agreed_provider(S, feature: str) -> Optional[str]:
    """The provider the LAST recorded consent for `feature` turned on (a record without a provider
    is Claude Code's, as before cg244), or None when the last record turned it off or there is none."""
    rows = [p for p in _rows(S, CONSENT) if p.get("feature") == feature]
    if not rows or rows[-1].get("state") != "on":
        return None
    return rows[-1].get("provider") or "claude-code"


def summary_line(feature: str, last: Optional[Dict[str, Any]]) -> str:
    """The one line shown beside a switch (the page formats the same way)."""
    if not last:
        return "Nothing has been sent from this project."
    try:
        day = datetime.fromisoformat(str(last["at"])).strftime("%-d %b")
    except (ValueError, KeyError):
        day = "an earlier day"
    n = last.get("documents")
    if any(last.get(k) is not None for k in _KINDS[1:]):         # cg299: each kind with its own count
        words = (("documents", "document", "documents"), ("transcripts", "call", "calls"),
                 ("notes", "note", "notes"), ("questions", "question asked in AI apps", "questions asked in AI apps"),
                 ("context", "older document shown as context", "older documents shown as context"))
        parts = [f"{int(last[k])} {one if int(last[k]) == 1 else many}" for k, one, many in words
                 if int(last.get(k) or 0)]
        what = ", ".join(parts) if parts else f"{int(last.get('characters') or 0):,} characters"
    else:
        what = (f"{n} document{'s' if n != 1 else ''}" if n is not None
                else f"{int(last.get('characters') or 0):,} characters")
    return f"Last sent: {what} on {day}."


# ── cg222: the Mac-wide record, for a switch that concerns no project ─────────────────────────
# The switch for calls not yet filed is about this Mac, not a project: its consent and what it sends
# are recorded HERE (a file beside the Mac's call settings), with the same validated shapes, so they
# are not attributed to whichever project happens to be open and do not go when that project is
# redacted, deleted or exported.

MAC_LOG = "consent-log.jsonl"


def _mac_path():
    from .calls import sttmodels as M
    return M.support_dir() / MAC_LOG


def _mac_append(kind: str, payload: Dict[str, Any]) -> None:
    import os
    (_validate_consent if kind == CONSENT else _validate_sent)(None, None, None, payload)
    p = _mac_path()
    from .private_fs import private_dir
    private_dir(p.parent)
    fd = os.open(str(p), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    with os.fdopen(fd, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"kind": kind, "payload": payload}) + "\n")


def record_change_mac(feature: str, was: bool, now: bool, via: str = "app",
                      provider: Optional[str] = None) -> bool:
    """`record_change` for a Mac-wide switch. Raises if the append fails, so turning ON can refuse."""
    if bool(was) == bool(now):
        return False
    _mac_append(CONSENT, _change_payload(feature, now, via, provider))
    return True


def record_provider_switch_mac(feature: str, provider: str, via: str = "app") -> None:
    """`record_provider_switch` for the Mac-wide switch."""
    _mac_append(CONSENT, _change_payload(feature, True, via, provider))


def record_sent_mac(feature: str, model: str, calls: int = 1, *, documents: Optional[int] = None,
                    passages: Optional[int] = None, characters: Optional[int] = None,
                    provider: Optional[str] = None) -> None:
    """`record_sent` for a Mac-wide switch: counts only; never raises."""
    payload: Dict[str, Any] = {"feature": feature, "at": _now(), "model": model, "calls": int(calls),
                               "provider": provider or "claude-code"}
    for k, v in (("documents", documents), ("passages", passages), ("characters", characters)):
        if v is not None:
            payload[k] = int(v)
    try:
        _mac_append(SENT, payload)
    except Exception:  # noqa: BLE001
        _log.warning("could not record what was sent", exc_info=True)


def _mac_rows(kind: str, feature: str):
    out = []
    try:
        with open(_mac_path(), encoding="utf-8") as fh:
            for line in fh:
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                if isinstance(r, dict) and r.get("kind") == kind and isinstance(r.get("payload"), dict) \
                        and r["payload"].get("feature") == feature:
                    out.append(r["payload"])
    except OSError:
        pass
    return out


def consent_state_mac(feature: str, provider: Optional[str] = None) -> Dict[str, Any]:
    rows = _mac_rows(CONSENT, feature)
    return {"version": disclosure_version(feature, provider),
            "text": disclosure_text_for(feature, provider),
            "last_change": rows[-1] if rows else None}


def agreed_provider_mac(feature: str) -> Optional[str]:
    rows = _mac_rows(CONSENT, feature)
    if not rows or rows[-1].get("state") != "on":
        return None
    return rows[-1].get("provider") or "claude-code"


def last_sent_mac(feature: str) -> Optional[Dict[str, Any]]:
    rows = _mac_rows(SENT, feature)
    if not rows:
        return None
    last = dict(rows[-1])
    last["times"] = len(rows)
    return last


def agreed_providers_mac(feature: str = "call_summary_app") -> set:
    """cg279: every provider the person has agreed to under `feature` in the Mac's own record: the
    last record of each provider says on (a later `off` of that provider takes it away). cg284: only
    this feature counts. An agreement given before there was one choice (the switch for calls not yet
    filed, a project's own switch) was given for that one scope and is not read as agreement for every
    project: the person sees the one disclosure once and clicks Continue."""
    state: Dict[str, bool] = {}
    for r in _mac_rows(CONSENT, feature):
        state[r.get("provider") or "claude-code"] = r.get("state") == "on"
    return {p for p, on in state.items() if on}


def agreed_mac_at_version(feature: str, provider: Optional[str]) -> bool:
    """cg313: did the person agree, on this Mac, to the CURRENT wording of `feature` for `provider`? The last
    record of that provider must say on AND carry today's version of the wording: a change of the wording's
    version asks once again."""
    pid = provider or "claude-code"
    last = None
    for r in _mac_rows(CONSENT, feature):
        if (r.get("provider") or "claude-code") == pid:
            last = r
    return bool(last) and last.get("state") == "on" and last.get("disclosure_version") == disclosure_version(feature, pid)


def agreed_version_mac(feature: str, provider: str) -> Optional[str]:
    """cg312: the disclosure version the person last agreed to for `provider` under `feature` in the Mac's
    own record (None when the last record of that provider is not an agreement)."""
    last: Optional[Dict[str, Any]] = None
    for r in _mac_rows(CONSENT, feature):
        if (r.get("provider") or "claude-code") == provider:
            last = r
    return last.get("disclosure_version") if last and last.get("state") == "on" else None


def mac_turned_off(feature: str) -> bool:
    """Did the person ever turn `feature` OFF in the Mac's own record (a real change: it was on)?"""
    return any(r.get("state") == "off" for r in _mac_rows(CONSENT, feature))


def turned_off(S, feature: str) -> bool:
    """Did the person ever turn `feature` OFF in this project's record?"""
    return any(p.get("feature") == feature and p.get("state") == "off" for p in _rows(S, CONSENT))
