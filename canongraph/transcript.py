"""Extractive parsing of a Claude Code session transcript (JSONL) — Fable #15.

HONESTY: this is EXTRACTIVE, not AI summarization. CanonGraph's engine has no LLM, so
"automatic capture" preserves the SESSION ITSELF as searchable memory: it pulls the
substantive human + assistant turns out of the transcript and drops tool-call noise,
tool outputs, thinking blocks, and system reminders, then formats what's left as a
plain-text document that ``ingest_document`` chunks + embeds + makes searchable. The
proactive ``capture`` skill remains the thing that extracts STRUCTURED facts during a
session; this parser is the safety-net that records the session so nothing is lost.

The transcript record format is INTERNAL to Claude Code and can change between versions
(per the official docs), so this parser is deliberately defensive: unknown record types
and malformed lines are skipped, and no field is assumed present. Only stdlib is used.
"""
import hashlib
import json
import os
import re


class TranscriptError(Exception):
    """Raised when a transcript can't be read, is empty, or yields no substantive turns."""


class BelowSubstanceFloor(TranscriptError):
    """Raised by ``build_session_document`` (Fable P5 — F5) when a session's extracted turns
    don't clear the minimum-substance gate: too few turns AND too little text to be worth
    permanent memory (a 2-line "hi/thanks" session). This is NOT a malformed-transcript error —
    callers must catch it SEPARATELY (before the generic ``TranscriptError`` handler) and treat it
    as a clean, ok=true "skip", not a failure: nothing is written, exit 0, ledger a `skip` step.

    Carries the counts so a caller can report/ledger exactly why (turns/chars vs. the thresholds
    that were in effect)."""

    def __init__(self, turns: int, chars: int, min_turns: int, min_chars: int):
        self.turns = turns
        self.chars = chars
        self.min_turns = min_turns
        self.min_chars = min_chars
        super().__init__(
            f"below substance floor: {turns} turn(s) (need >= {min_turns}), "
            f"{chars} char(s) (need >= {min_chars})")


# ── substance gate (Fable P5 / F5) ──────────────────────────────────────────────────────────────
# A trivial session (a 2-line "hi/thanks") shouldn't become a permanent, trusted document. The gate
# skips a session whose extracted turns fall below EITHER floor: too few turns OR too little text.
# Thresholds are env-or-default today (mirrors prune._demote_floor's CG_PRUNE_MIN_CONFIDENCE
# pattern); P6 will move them into profile.json config alongside the other capture settings.
DEFAULT_MIN_TURNS = 3
DEFAULT_MIN_CHARS = 400
SESSION_DOC_CONFIDENCE = 0.5   # honest stamp for an unreviewed session archive (Fable F5/P5)


def _env_int(env, name, default):
    v = env.get(name)
    if v is None or str(v).strip() == "":
        return default
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def substance_thresholds(env=None):
    """``(min_turns, min_chars)`` — the effective substance-gate thresholds, read from
    ``CAPTURE_MIN_TURNS`` / ``CAPTURE_MIN_CHARS`` (env is injectable for tests; defaults to
    ``os.environ``), falling back to ``DEFAULT_MIN_TURNS`` / ``DEFAULT_MIN_CHARS`` when unset or
    unparseable."""
    env = os.environ if env is None else env
    return (_env_int(env, "CAPTURE_MIN_TURNS", DEFAULT_MIN_TURNS),
            _env_int(env, "CAPTURE_MIN_CHARS", DEFAULT_MIN_CHARS))


def capture_force(env=None) -> bool:
    """True when ``CAPTURE_FORCE=1`` is set — the env-var bypass for the substance gate (mirrors
    the ``--force`` CLI flag), for explicit manual capture of a session that's below the floor."""
    env = os.environ if env is None else env
    return str(env.get("CAPTURE_FORCE") or "").strip() == "1"


# Paired noise blocks embedded inside a user text string that are harness scaffolding, not
# the user's own words: injected system reminders and slash-command stdout wrappers.
_NOISE_BLOCK_RE = re.compile(
    r"<(system-reminder|local-command-stdout|command-stdout|command-output)>.*?</\1>",
    re.DOTALL | re.IGNORECASE)
# Bare command wrapper tags around a slash-command invocation — strip the tags, keep any text.
_TAG_RE = re.compile(
    r"</?(command-name|command-message|command-args)>", re.IGNORECASE)


def _clean_text(s):
    """Strip harness noise blocks/tags from a user text string; return the trimmed remainder."""
    if not s:
        return ""
    s = _NOISE_BLOCK_RE.sub("", s)
    s = _TAG_RE.sub("", s)
    return s.strip()


def _text_from_content(content):
    """The substantive text of a message's ``content``, dropping tool/thinking noise.

    - a plain string is user prose (cleaned of reminder/command noise);
    - a list keeps ONLY ``text`` blocks (assistant prose or user text blocks); ``thinking``,
      ``tool_use``, and ``tool_result`` blocks are dropped entirely.
    Anything else yields "" (skipped by the caller)."""
    if isinstance(content, str):
        return _clean_text(content)
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, dict) and block.get("type") == "text":
                cleaned = _clean_text(block.get("text", ""))
                if cleaned:
                    parts.append(cleaned)
        return "\n".join(parts).strip()
    return ""


def _asked_canongraph(content):
    """True when a message calls one of CanonGraph's tools (named by the server it is registered as)."""
    return isinstance(content, list) and any(
        isinstance(b, dict) and b.get("type") == "tool_use"
        and "canongraph" in str(b.get("name") or "").rpartition("__")[0].lower() for b in content)


def extract_turns(path):
    """Parse the transcript at ``path`` into ``(turns, meta)``.

    ``turns``: ``[{"role": "user"|"assistant", "text": str, "ts": str|None}]`` in file
    order, substantive only — tool-call/tool-result/thinking/system-reminder noise removed
    and turns that reduce to nothing dropped. An assistant turn carries ``"asked": True`` when
    CanonGraph's tools were used since the person last spoke.
    ``meta``: ``{"session_id": str|None, "first_ts": str|None, "last_ts": str|None}``.

    Raises ``TranscriptError`` if the file is missing/unreadable, empty, or contains no
    substantive user/assistant text. Individual malformed JSON lines are skipped so a torn
    tail (a session killed mid-write) still yields the turns that came before it."""
    try:
        with open(path, "r", encoding="utf-8") as f:
            raw = f.read()
    except OSError as e:
        raise TranscriptError(f"cannot read transcript {path!r}: {e}")
    if not raw.strip():
        raise TranscriptError(f"empty transcript {path!r}")

    turns = []
    session_id = None
    first_ts = last_ts = None
    asked = False
    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except (json.JSONDecodeError, ValueError, RecursionError):
            # defensive: skip a garbled line, keep going. RecursionError (a RuntimeError
            # subclass, NOT a ValueError) comes from a pathologically-nested JSON line —
            # skip that one line rather than aborting the whole parse and losing valid turns.
            continue
        if not isinstance(rec, dict):
            continue
        if session_id is None and rec.get("sessionId"):
            session_id = rec.get("sessionId")
        if rec.get("type") not in ("user", "assistant"):
            continue                      # non-conversation record (mode, snapshot, system…)
        if rec.get("isSidechain") or rec.get("isMeta"):
            continue                      # subagent sidechain / meta — not the main thread
        msg = rec.get("message")
        if not isinstance(msg, dict):
            continue
        role = msg.get("role") or rec.get("type")
        if role not in ("user", "assistant"):
            continue
        text = _text_from_content(msg.get("content"))
        if role == "assistant":
            asked = asked or _asked_canongraph(msg.get("content"))
        elif text:
            asked = False                 # the person spoke: a new question
        if not text:
            continue                      # a pure tool_result/tool_use/thinking record
        ts = rec.get("timestamp")
        if ts:
            if first_ts is None:
                first_ts = ts
            last_ts = ts
        turn = {"role": role, "text": text, "ts": ts}
        if asked and role == "assistant":
            turn["asked"] = True
        turns.append(turn)

    if not turns:
        raise TranscriptError(
            f"no substantive conversation found in transcript {path!r}")
    return turns, {"session_id": session_id, "first_ts": first_ts, "last_ts": last_ts}


def fallback_session_id(path):
    """A stable session id derived from the transcript PATH when the transcript carries none:
    the file basename (usually the session uuid), else a short hash of the absolute path. Keeps
    the derived ``doc_id`` stable across re-runs on the same file (idempotency).

    Basename collisions (two different sessionId-less transcripts sharing a basename) are only
    reachable with hand-crafted files — real Claude Code transcripts are uuid-named — so the
    basename fallback is preferred over the path hash for its stable, human-readable doc_id."""
    base = os.path.splitext(os.path.basename(path))[0]
    if base:
        return base
    return hashlib.sha256(os.path.abspath(path).encode("utf-8")).hexdigest()[:16]


def doc_id_for(session_id):
    """The STABLE ``doc_id`` for a session. Re-ingesting the same session UPDATES its one
    document instead of duplicating (``ingest_document`` dedupes searchable state on doc_id)."""
    return f"session-{session_id}"


# Longest derived title before word-boundary truncation kicks in (nice-names P1).
_TITLE_MAX = 72


def derive_title(turns, session_id=None):
    """An extractive plain-language session title (nice-names P1): the first substantive USER
    turn's first line — what the session was actually about, in the user's own words — with
    the first assistant turn as fallback, whitespace-squashed and truncated at a word boundary.
    ``Session <id>`` only when no turn yields text. EXTRACTIVE, not AI summarization: the
    engine has no LLM, so the title is the session's own opening words, never a paraphrase."""
    for role in ("user", "assistant"):
        for t in turns or []:
            if t.get("role") != role:
                continue
            line = next(
                (ln.strip() for ln in (t.get("text") or "").splitlines() if ln.strip()), "")
            if not line:
                continue
            line = " ".join(line.split())
            if len(line) <= _TITLE_MAX:
                return line
            return line[:_TITLE_MAX].rsplit(" ", 1)[0].rstrip() + "…"
    return f"Session {session_id}"


def build_session_document(path, session_id=None, source=None, force=False, env=None,
                           min_turns=None, min_chars=None):
    """Extract + format ONE transcript into ingest-ready fields — the single source of truth
    behind BOTH `canongraph ingest-transcript` (CLI) and the `ingest_transcript` MCP tool, so
    "how a transcript becomes a document" is defined exactly once.

    Pure aside from reading `path`: no backend is opened, nothing is written. Raises
    ``TranscriptError`` (see ``extract_turns``) if the transcript is missing/unreadable/empty/has
    no substantive turns — callers must catch this BEFORE opening any backend, so a malformed
    transcript writes nothing.

    ``session_id`` / ``source`` override the derived defaults (the transcript's own ``sessionId``,
    else the file's basename; source defaults to ``session:<id>``).

    SUBSTANCE GATE (Fable P5/F5, P6): unless ``force`` (or ``CAPTURE_FORCE=1``, checked via
    ``capture_force(env)``) bypasses it, a session whose extracted turns fall below EITHER
    threshold raises :class:`BelowSubstanceFloor` — a distinct, ok=true "skip" (not a malformed-
    transcript failure) that callers must catch SEPARATELY. Stops a 2-line "hi/thanks" session from
    becoming permanent, trusted memory.

    ``min_turns``/``min_chars`` (Fable P6, optional): when given, these are the EFFECTIVE
    thresholds to use OUTRIGHT, overriding ``substance_thresholds(env)`` entirely — the caller has
    already resolved them (profile.json ``capture`` block < env, via
    ``profile.effective_capture_config``) and is threading the merged value in, so this function
    doesn't need to re-read env itself for these two fields. Omitted (the default), this falls back
    to ``substance_thresholds(env)`` exactly as before P6 — ``CAPTURE_MIN_TURNS``/
    ``CAPTURE_MIN_CHARS`` env-or-default, unchanged.

    Returns ``(doc_id, text, source, title, session_id, turn_count)`` — the STABLE doc_id (so a
    re-ingest of the same session updates its one document instead of duplicating), the formatted
    document text, the resolved source string, the extractive title, the session id actually used,
    and the number of substantive turns captured (for caller-side reporting)."""
    turns, meta = extract_turns(path)
    if not (force or capture_force(env)):
        eff_min_turns, eff_min_chars = substance_thresholds(env)
        if min_turns is not None:
            eff_min_turns = min_turns
        if min_chars is not None:
            eff_min_chars = min_chars
        total_chars = sum(len(t.get("text") or "") for t in turns)
        if len(turns) < eff_min_turns or total_chars < eff_min_chars:
            raise BelowSubstanceFloor(len(turns), total_chars, eff_min_turns, eff_min_chars)
    sid = session_id or meta.get("session_id") or fallback_session_id(path)
    doc_id = doc_id_for(sid)
    src = source or f"session:{sid}"
    title = derive_title(turns, session_id=sid)
    text = format_document(turns, meta, session_id=sid, title=title)
    return doc_id, text, src, title, sid, len(turns)


# The line that says where a session's last answer from CanonGraph stands in its document, so the next
# session can open the answer instead of doing the work again. Extractive like the rest: the AI
# app's own words, at a line number.
ANSWER_LEAST = 200                    # characters: a "done" or a "you're welcome" is not an answer
_ANSWER_LINE = "Last answer from CanonGraph: line "
_NOTICE_END = "with tool activity omitted. Not an AI summary."
_ANSWER_RE = re.compile(r"Last answer from CanonGraph: line (\d+) \((\S*)\), to: (.+)")
_HEAD_CHARS = 1500


def _last_answer(turns):
    """(index of the answer, the question it follows), or None."""
    for i in range(len(turns) - 1, -1, -1):
        t = turns[i]
        if t.get("asked") and len(t.get("text") or "") >= ANSWER_LEAST:
            q = next((u["text"] for u in reversed(turns[:i]) if u.get("role") == "user"), "")
            return i, " ".join(q.split())[:100].replace('"', "'")
    return None


def last_answers(heads, limit=3):
    """``[(doc_id, line, question)]``, newest first, from ``(doc_id, source, first characters of the
    text)`` of the captured sessions. A session with no answer from CanonGraph is not listed. The line
    counts only where `format_document` writes it (two lines under its own notice, in the first eight)
    and only in a document this capture made: an imported file that copies it is passed over, since
    what is returned goes into the start of a session."""
    found = []
    for doc_id, source, head in heads:
        if not re.fullmatch(r"session-[\w-]+", str(doc_id)) or source != f"session:{str(doc_id)[8:]}":
            continue
        lines = str(head or "")[:_HEAD_CHARS].split("\n")[:8]
        at = next((i for i, ln in enumerate(lines) if ln.endswith(_NOTICE_END)), None)
        m = _ANSWER_RE.fullmatch(lines[at + 2]) if at is not None and at + 2 < len(lines) else None
        if m:
            found.append((m.group(2), doc_id, int(m.group(1)),
                          re.sub(r"[\"\x00-\x1f]", "'", m.group(3))[:100]))
    return [(d, n, q) for _ts, d, n, q in sorted(found, reverse=True)[:limit]]


def format_document(turns, meta, session_id, title=None):
    """Render extracted turns as a readable plain-text document for ``ingest_document``.

    Honest framing up front: this is an EXTRACTIVE record of the session (the substantive
    turns, tool activity omitted), not an AI summary."""
    date = (meta.get("first_ts") or "")[:10]
    lines = [title or f"Session {session_id}"]
    if date:
        lines.append(f"Date: {date}")
    lines.append(f"Session: {session_id}")
    lines.append("")
    lines.append(
        "Automatically captured record of a Claude Code session — extractive: the "
        "substantive user and assistant turns, with tool activity omitted. Not an AI summary.")
    lines.append("")
    last = _last_answer(turns)
    if last and last[1]:
        # its line: what stands above it, this line and the blank after it, and its own heading
        above = sum(x.count("\n") + 1 for x in lines) + 2
        above += sum(2 + (t.get("text") or "").count("\n") + 1 for t in turns[:last[0]]) + 1
        lines.append(f"{_ANSWER_LINE}{above + 1} ({turns[last[0]].get('ts') or ''}), to: {last[1]}")
        lines.append("")
    for t in turns:
        who = "User" if t.get("role") == "user" else "Assistant"
        lines.append(f"## {who}")
        lines.append(t.get("text", ""))
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"
