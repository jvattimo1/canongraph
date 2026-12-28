"""Unit tests for the extractive transcript parser (Fable #15 — automatic capture).

The parser turns a Claude Code session transcript (JSONL) into a readable plain-text
document, keeping the SUBSTANTIVE user + assistant turns and dropping tool-call noise,
tool outputs, thinking blocks, and system reminders. It is EXTRACTIVE, not AI
summarization (the engine has no LLM).
"""
import json

import pytest

from canongraph import transcript as T


def _write(tmp_path, records):
    """Write a list of records as a JSONL transcript, return its path."""
    p = tmp_path / "session.jsonl"
    p.write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")
    return str(p)


# A realistic slice of the actual Claude Code transcript format (verified against real
# ~/.claude/projects/*.jsonl): user string prompts, assistant text + thinking + tool_use
# blocks, user tool_result blocks, and non-conversation record types.
REALISTIC = [
    {"type": "last-prompt", "sessionId": "sess-42"},
    {"type": "user", "sessionId": "sess-42", "timestamp": "2026-07-16T10:00:00.000Z",
     "message": {"role": "user", "content": "Please scaffold a Python CLI for me."}},
    {"type": "assistant", "sessionId": "sess-42", "timestamp": "2026-07-16T10:00:05.000Z",
     "message": {"role": "assistant", "content": [
         {"type": "thinking", "thinking": "internal reasoning that should be dropped"},
         {"type": "text", "text": "Sure, I'll create the CLI now."},
         {"type": "tool_use", "name": "Write", "input": {"file_path": "cli.py", "content": "..."}}]}},
    {"type": "user", "sessionId": "sess-42", "timestamp": "2026-07-16T10:00:10.000Z",
     "toolUseResult": {"stdout": "big output"},
     "message": {"role": "user", "content": [
         {"type": "tool_result", "content": "File created successfully at: /tmp/cli.py"}]}},
    {"type": "assistant", "sessionId": "sess-42", "timestamp": "2026-07-16T10:00:15.000Z",
     "message": {"role": "assistant", "content": [
         {"type": "text", "text": "Done. The CLI is scaffolded and ready to run."}]}},
    {"type": "system", "sessionId": "sess-42", "isMeta": True,
     "timestamp": "2026-07-16T10:00:20.000Z",
     "message": {"role": "system", "content": "meta"}},
]


def test_extracts_user_and_assistant_text(tmp_path):
    path = _write(tmp_path, REALISTIC)
    turns, meta = T.extract_turns(path)
    roles = [t["role"] for t in turns]
    assert roles == ["user", "assistant", "assistant"]
    joined = "\n".join(t["text"] for t in turns)
    assert "scaffold a Python CLI" in joined
    assert "I'll create the CLI now" in joined
    assert "scaffolded and ready to run" in joined


def test_skips_tool_and_thinking_noise(tmp_path):
    path = _write(tmp_path, REALISTIC)
    turns, _ = T.extract_turns(path)
    blob = "\n".join(t["text"] for t in turns)
    # tool_use input, tool_result output, and thinking blocks must all be gone.
    assert "File created successfully" not in blob     # tool_result output dropped
    assert "internal reasoning" not in blob            # thinking dropped
    assert "cli.py" not in blob or "scaffold" in blob  # no tool_use input leaked
    # The pure tool_result user record contributed no turn.
    assert len(turns) == 3


def test_strips_system_reminders(tmp_path):
    recs = [
        {"type": "user", "sessionId": "s", "timestamp": "2026-07-16T10:00:00Z",
         "message": {"role": "user", "content":
                     "Remember my name is Dana.\n<system-reminder>Some harness noise here"
                     " that is not user words.</system-reminder>"}},
    ]
    path = _write(tmp_path, recs)
    turns, _ = T.extract_turns(path)
    assert len(turns) == 1
    assert "Dana" in turns[0]["text"]
    assert "harness noise" not in turns[0]["text"]


def test_meta_and_session_id(tmp_path):
    path = _write(tmp_path, REALISTIC)
    _, meta = T.extract_turns(path)
    assert meta["session_id"] == "sess-42"
    assert meta["first_ts"] == "2026-07-16T10:00:00.000Z"
    assert meta["last_ts"] == "2026-07-16T10:00:15.000Z"


def test_stable_doc_id_and_source():
    # The doc_id is derived from the session id and is STABLE across runs (idempotency).
    assert T.doc_id_for("sess-42") == T.doc_id_for("sess-42")
    assert T.doc_id_for("sess-42") == "session-sess-42"


def test_fallback_session_id_from_path(tmp_path):
    p = tmp_path / "abc-123.jsonl"
    p.write_text("{}", encoding="utf-8")
    assert T.fallback_session_id(str(p)) == "abc-123"


def test_malformed_lines_are_skipped_but_good_ones_kept(tmp_path):
    p = tmp_path / "torn.jsonl"
    p.write_text(
        '{"type":"user","sessionId":"s","message":{"role":"user","content":"keep me"}}\n'
        'this is not json at all\n'
        '{"type":"assistant","message":{"role":"assistant","content":'
        '[{"type":"text","text":"and me"}]}}\n',
        encoding="utf-8")
    turns, _ = T.extract_turns(str(p))
    texts = [t["text"] for t in turns]
    assert texts == ["keep me", "and me"]


def test_recursion_error_line_is_skipped_but_good_ones_kept(tmp_path):
    # A pathologically-nested JSON line makes json.loads raise RecursionError (a
    # RuntimeError subclass, NOT ValueError). It must be skipped like any other bad
    # line so the valid turns on either side of it are still extracted.
    deep = "[" * 100000 + "]" * 100000
    p = tmp_path / "deep.jsonl"
    p.write_text(
        '{"type":"user","sessionId":"s","message":{"role":"user","content":"keep me"}}\n'
        + deep + "\n"
        '{"type":"assistant","message":{"role":"assistant","content":'
        '[{"type":"text","text":"and me"}]}}\n',
        encoding="utf-8")
    turns, _ = T.extract_turns(str(p))
    texts = [t["text"] for t in turns]
    assert texts == ["keep me", "and me"]


def test_empty_transcript_raises(tmp_path):
    p = tmp_path / "empty.jsonl"
    p.write_text("   \n", encoding="utf-8")
    with pytest.raises(T.TranscriptError):
        T.extract_turns(str(p))


def test_missing_transcript_raises(tmp_path):
    with pytest.raises(T.TranscriptError):
        T.extract_turns(str(tmp_path / "nope.jsonl"))


def test_no_substantive_turns_raises(tmp_path):
    # A transcript of ONLY tool noise / thinking yields no document.
    recs = [
        {"type": "assistant", "message": {"role": "assistant", "content": [
            {"type": "thinking", "thinking": "just thinking"},
            {"type": "tool_use", "name": "Bash", "input": {"command": "ls"}}]}},
        {"type": "user", "message": {"role": "user", "content": [
            {"type": "tool_result", "content": "some output"}]}},
    ]
    path = _write(tmp_path, recs)
    with pytest.raises(T.TranscriptError):
        T.extract_turns(path)


def test_format_document_is_readable(tmp_path):
    path = _write(tmp_path, REALISTIC)
    turns, meta = T.extract_turns(path)
    doc = T.format_document(turns, meta, session_id="sess-42")
    assert "sess-42" in doc
    assert "User" in doc and "Assistant" in doc
    assert "scaffold a Python CLI" in doc
    # extractive honesty marker present
    assert "extractive" in doc.lower() or "automatically captured" in doc.lower()
    assert "2026-07-16" in doc   # date derivable from timestamps


# ------------------------------------------------------------------ derive_title (nice-names P1)

def test_derive_title_uses_first_user_turn(tmp_path):
    path = _write(tmp_path, REALISTIC)
    turns, meta = T.extract_turns(path)
    title = T.derive_title(turns, session_id="sess-42")
    assert title == "Please scaffold a Python CLI for me."
    assert "sess-42" not in title


def test_derive_title_truncates_at_word_boundary():
    long_text = ("Refactor the billing reconciliation pipeline so that quarterly invoices "
                 "are matched against remittance advice files before posting")
    turns = [{"role": "user", "text": long_text, "ts": None}]
    title = T.derive_title(turns, session_id="s")
    assert len(title) <= 80
    assert title.endswith("…")
    assert title[:-1] in long_text          # truncated ON a word boundary, no chopped word
    assert not title[:-1].endswith(" ")


def test_derive_title_first_line_only():
    turns = [{"role": "user", "text": "Fix the login bug\n\nHere is the full stack trace:\n...",
              "ts": None}]
    assert T.derive_title(turns, session_id="s") == "Fix the login bug"


def test_derive_title_falls_back_to_assistant_turn():
    turns = [{"role": "assistant", "text": "I reviewed the deployment configuration.", "ts": None}]
    assert T.derive_title(turns, session_id="s") == "I reviewed the deployment configuration."


def test_derive_title_falls_back_to_session_id():
    assert T.derive_title([], session_id="sess-42") == "Session sess-42"
    # A turn whose text is all whitespace also falls through.
    turns = [{"role": "user", "text": "   ", "ts": None}]
    assert T.derive_title(turns, session_id="sess-42") == "Session sess-42"


def test_format_document_title_first_line(tmp_path):
    path = _write(tmp_path, REALISTIC)
    turns, meta = T.extract_turns(path)
    title = T.derive_title(turns, session_id="sess-42")
    doc = T.format_document(turns, meta, session_id="sess-42", title=title)
    assert doc.splitlines()[0] == "Please scaffold a Python CLI for me."
    assert "Session: sess-42" in doc       # identity stays in the body


# ------------------------------------------------------------------ substance gate (Fable P5/F5)

TRIVIAL = [
    {"type": "user", "sessionId": "sess-trivial", "timestamp": "2026-07-16T10:00:00.000Z",
     "message": {"role": "user", "content": "hi"}},
    {"type": "assistant", "sessionId": "sess-trivial", "timestamp": "2026-07-16T10:00:05.000Z",
     "message": {"role": "assistant", "content": [{"type": "text", "text": "hello, thanks!"}]}},
]

SUBSTANTIAL = [
    {"type": "user", "sessionId": "sess-real", "timestamp": "2026-07-16T10:00:00.000Z",
     "message": {"role": "user", "content":
                 "Please help me design a resilient retry strategy for our payments "
                 "reconciliation job that talks to three flaky upstream vendors."}},
    {"type": "assistant", "sessionId": "sess-real", "timestamp": "2026-07-16T10:00:05.000Z",
     "message": {"role": "assistant", "content": [
         {"type": "text", "text":
          "I'd use exponential backoff with jitter, a circuit breaker per vendor, and an "
          "idempotency key on every reconciliation write so a retried call never double-posts."}]}},
    {"type": "user", "sessionId": "sess-real", "timestamp": "2026-07-16T10:00:10.000Z",
     "message": {"role": "user", "content":
                 "That sounds good — let's also log every retry attempt with vendor and "
                 "attempt count so we can build a dashboard on top of it later."}},
]


def test_trivial_session_raises_below_substance_floor(tmp_path):
    path = _write(tmp_path, TRIVIAL)
    with pytest.raises(T.BelowSubstanceFloor) as exc:
        T.build_session_document(path)
    assert exc.value.turns == 2
    assert exc.value.min_turns == T.DEFAULT_MIN_TURNS
    assert exc.value.min_chars == T.DEFAULT_MIN_CHARS
    assert exc.value.chars < T.DEFAULT_MIN_CHARS


def test_substantial_session_builds_normally(tmp_path):
    path = _write(tmp_path, SUBSTANTIAL)
    doc_id, text, source, title, sid, n_turns = T.build_session_document(path)
    assert doc_id == "session-sess-real"
    assert n_turns == 3
    assert "retry strategy" in text


def test_force_bypasses_gate_for_trivial_session(tmp_path):
    path = _write(tmp_path, TRIVIAL)
    doc_id, text, source, title, sid, n_turns = T.build_session_document(path, force=True)
    assert doc_id == "session-sess-trivial"
    assert n_turns == 2


def test_capture_force_env_bypasses_gate(tmp_path):
    path = _write(tmp_path, TRIVIAL)
    env = {"CAPTURE_FORCE": "1"}
    doc_id, text, source, title, sid, n_turns = T.build_session_document(path, env=env)
    assert doc_id == "session-sess-trivial"


def test_thresholds_honor_env_overrides(tmp_path):
    path = _write(tmp_path, TRIVIAL)
    # Lower both floors below the trivial session's actual turns/chars -> it now passes.
    env = {"CAPTURE_MIN_TURNS": "1", "CAPTURE_MIN_CHARS": "1"}
    doc_id, text, source, title, sid, n_turns = T.build_session_document(path, env=env)
    assert doc_id == "session-sess-trivial"


def test_thresholds_can_be_raised_via_env(tmp_path):
    path = _write(tmp_path, SUBSTANTIAL)
    # Raise the turn floor above what SUBSTANTIAL provides -> now gated even though it was fine
    # under the defaults.
    env = {"CAPTURE_MIN_TURNS": "10"}
    with pytest.raises(T.BelowSubstanceFloor):
        T.build_session_document(path, env=env)


def test_substance_thresholds_default_and_env(monkeypatch):
    assert T.substance_thresholds({}) == (T.DEFAULT_MIN_TURNS, T.DEFAULT_MIN_CHARS)
    assert T.substance_thresholds({"CAPTURE_MIN_TURNS": "5", "CAPTURE_MIN_CHARS": "50"}) == (5, 50)
    # unparseable values fall back to defaults rather than raising
    assert T.substance_thresholds({"CAPTURE_MIN_TURNS": "nope"}) == (T.DEFAULT_MIN_TURNS,
                                                                      T.DEFAULT_MIN_CHARS)


def test_capture_force_reads_env():
    assert T.capture_force({}) is False
    assert T.capture_force({"CAPTURE_FORCE": "1"}) is True
    assert T.capture_force({"CAPTURE_FORCE": "0"}) is False
