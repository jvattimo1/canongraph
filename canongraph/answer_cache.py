"""Answers already given: a question asked before pulls back its answer, for free.

WHAT COUNTS AS THE SAME QUESTION. Two questions match when they come down to the same periods, the
same measures and the same remaining words, after folding what does not change the meaning: word
order, filler, plurals, how a period is written ("FY24", "fiscal 2024") and how a measure is named
("sales", "revenue"). Every word that is left must agree, because a company, a segment or a basis
can be one lowercase word, and "churn in enterprise" and "churn in SMB" look alike to any
similarity score. A miss costs one fresh answer; a wrong hit is a right answer to another question.

WHY NOT A SIMILARITY SCORE. Measured on 100 sealed pairs with the memory's own embedder: different
questions scored as high as true rewordings (median 0.94 vs 0.93), and with the company, measure and
period checks on top about half the different questions still passed. So a close question is only
offered: `near` names the earlier question in one line and the agent, who can read both, decides.

WHEN AN ANSWER STOPS COUNTING. Any change to the documents: added, changed or removed, cited or
not, since a new document can hold a newer figure without touching the old citations. A session
note is not a document here. Only an answer whose every sentence is grounded is kept, or an agent's
answer naming documents that exist: CanonGraph never sees what a client writes unless it is saved.

The file sits beside the memory, outside the event log, and goes when the memory goes. Nothing here
leaves the machine and a failure here never reaches the caller. CG_ANSWER_CACHE=off stops it.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import sqlite3
import threading
import time
from typing import Any, Dict, FrozenSet, List, Optional, Tuple

logger = logging.getLogger(__name__)

FILENAME = "answer_cache.sqlite"
MAX_REPLY_CHARS = 200_000
_LOCK = threading.Lock()
_SCHEMA = """CREATE TABLE IF NOT EXISTS answer (
    id INTEGER PRIMARY KEY, key TEXT NOT NULL, question TEXT NOT NULL, reply TEXT NOT NULL,
    fingerprint TEXT NOT NULL, asked_at REAL NOT NULL, hits INTEGER NOT NULL DEFAULT 0,
    retired_at REAL);
CREATE INDEX IF NOT EXISTS answer_key ON answer (key) WHERE retired_at IS NULL"""

# words that ask, not words that say what is asked about. "who", "when", "why", "where" and "not"
# are not here: they change the question.
_FILLER = frozenset("""a an the of in for on at to by from with do does did was were are is be been
    being has have had how much many what whats please tell me us show give i we our their its they
    it you can could would should about there that this those these and or so just figure number
    value amount level count total during over get find see know looking need want any which list
    is as main key no year whether currently
    doe ha wa thi""".split())                  # the last four: how the stemmer leaves does, has, was, this
_SAME_WORD = {"spend": "cost", "spending": "cost", "spent": "cost", "expense": "cost", "fiscal": "",
              "geography": "region", "geographic": "region", "biggest": "largest", "avg": "average",
              "percent": "share", "percentage": "share", "portion": "share", "proportion": "share",
              "provision": "clause", "five": "5", "ten": "10", "three": "3"}
_ROLE = ((r"chief executive officer", "ceo"), (r"chief financial officer", "cfo"),
         (r"chief technology officer", "cto"), (r"chief operating officer", "coo"))
_ORDINAL = {"first": 1, "1st": 1, "second": 2, "2nd": 2, "third": 3, "3rd": 3, "fourth": 4, "4th": 4}
# endings of one word's forms, only these: a looser stem makes contract and control one word, or
# product and production
_ENDING = re.compile(r"(?:ations?|ing|ed|ate|e)$")
_MONTH = "jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec"


def enabled() -> bool:
    return (os.getenv("CG_ANSWER_CACHE") or "on").strip().lower() not in ("0", "off", "false", "no")


def _path() -> Optional[str]:
    from . import server as S
    root = S._resolved().root
    return os.path.join(root, FILENAME) if root else None


def _connect(path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(path, timeout=1.0)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA secure_delete=ON")    # s4: a forgotten answer's words are zeroed, not left in free pages
    conn.executescript(_SCHEMA)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(answer)")}
    if "session" not in cols:       # cg246: the session (of the session log) that saved it
        try:
            conn.execute("ALTER TABLE answer ADD COLUMN session TEXT")
            conn.commit()
        except sqlite3.OperationalError:    # another process added it first
            pass
    return conn


def unlink_sessions(root: str) -> None:
    """The session log was cleared: a kept answer stays, its link to a session goes."""
    path = os.path.join(root, FILENAME)
    if not os.path.exists(path):
        return
    with _LOCK:
        conn = _connect(path)
        try:
            conn.execute("UPDATE answer SET session=NULL")
            conn.commit()
        finally:
            conn.close()


def session_of(answer_id: int) -> Optional[str]:
    """The session that saved this answer, if the log still holds it."""
    path = _path()
    if not path or not os.path.exists(path):
        return None
    conn = _connect(path)
    try:
        row = conn.execute("SELECT session FROM answer WHERE id=?", (int(answer_id),)).fetchone()
        return row[0] if row else None
    finally:
        conn.close()


def _periods(text: str) -> Tuple[List[str], str]:
    """Every period the text names, as one label each, and the text without them."""
    from .conflicts import normalize as N
    out: List[str] = []
    for _ in range(6):
        per = N.parse_period(text)
        if not per or not per.get("text"):
            break
        out.append(re.sub(r"^FY(\d{4})$", r"\1", str(per["label"])))
        text = re.sub(re.escape(per["text"]), " ", text, count=1, flags=re.IGNORECASE)
    return sorted(set(out)), text


def _measures(tokens: List[str]) -> Tuple[List[str], List[str]]:
    """The measures named in the words, longest name first, and the words left."""
    from .observations import measures as M
    left = list(tokens)
    found: List[str] = []
    for syn, mid in sorted(M._SYN, key=lambda s: -len(s[0])):
        n = len(syn)
        i = 0
        while i <= len(left) - n:
            if tuple(left[i:i + n]) == syn:
                found.append(mid)
                del left[i:i + n]
            else:
                i += 1
    return sorted(set(found)), left


def _full_date(y: str, mo: int, d: str) -> str:
    """One word for a whole date; the last day of the year is the year's end."""
    return "yearend" + y if (mo, int(d)) == (12, 31) else f"date{y}{mo:02d}{int(d):02d}"


def _spoken(text: str) -> str:
    """Fold the ways a person says a period into the forms the period reader knows."""
    from .conflicts.normalize import _MONTHS
    text = re.sub(r"\b(first|1st|second|2nd|third|3rd|fourth|4th)\s+quarter(?:\s+of)?\s+(?=(?:FY\s?)?\d)",
                  lambda m: f"Q{_ORDINAL[m.group(1).lower()]} ", text, flags=re.I)
    text = re.sub(r"\b(first|1st|second|2nd)\s+half(?:\s+of)?\s+(?=(?:FY\s?)?\d)",
                  lambda m: f"H{_ORDINAL[m.group(1).lower()]} ", text, flags=re.I)
    text = re.sub(r"\b(Q[1-4]|H[12])\s+of\s+", r"\1 ", text, flags=re.I)
    text = re.sub(r"\b(\d{1,2})/(\d{1,2})/((?:19|20)\d\d)\b",
                  lambda m: _full_date(m.group(3), int(m.group(2)), m.group(1))
                  if int(m.group(1)) > 12 else m.group(0), text)
    text = re.sub(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?[\s-]+({_MONTH})[a-z]*\.?[\s,-]+((?:19|20)\d\d)\b",
                  lambda m: _full_date(m.group(3), _MONTHS[m.group(2).lower()], m.group(1)), text, flags=re.I)
    text = re.sub(rf"\b({_MONTH})[a-z]*\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?,?\s+((?:19|20)\d\d)\b",
                  lambda m: _full_date(m.group(3), _MONTHS[m.group(1).lower()], m.group(2)), text, flags=re.I)
    text = re.sub(r"\b(?:(?:at\s+)?(?:the\s+)?end\s+of|at\s+year[- ]end|year[- ]end|YE)\s+(?:FY\s?)?((?:19|20)\d\d)\b",
                  r"yearend\1", text, flags=re.I)
    for spoken, short in _ROLE:
        text = re.sub(spoken, short, text, flags=re.I)
    return re.sub(r"\b(soc)\s+(\d)\b", r"\1\2", text, flags=re.I)


def _word(w: str) -> str:
    w = _SAME_WORD.get(w, w)
    return _ENDING.sub("", w) if len(w) > 5 else w


def question_key(question: str) -> Optional[str]:
    """The question's meaning as one comparable string, or None when too little is said."""
    from .observations import measures as M
    text = _spoken(re.sub(r"['’]s\b", "", str(question or "")))
    periods, text = _periods(text)
    measures, words = _measures(M._tokens(text))
    rest = {_word(w) for w in words if w not in _FILLER}
    rest.discard("")
    if not measures and "sales" in rest:      # alone, "sales" is revenue; beside a measure it is a team
        rest.discard("sales")
        measures = ["revenue"]
    if not measures and not rest or len(rest) + len(measures) + len(periods) < 2:
        return None
    return json.dumps([periods, measures, sorted(rest)], separators=(",", ":"))


def same_question(a: str, b: str) -> bool:
    ka = question_key(a)
    return bool(ka) and ka == question_key(b)


def _fingerprint() -> str:
    """Every current document and version: the answer stands only while this does."""
    from . import server as S
    store = S._store()
    h = hashlib.sha256()
    for d in store.query("SELECT doc_id FROM document ORDER BY doc_id"):
        if not _is_note(d["doc_id"]):
            h.update(str(d["doc_id"]).encode())
    for v in store.document_versions_all():
        if not _is_note(v.get("doc_id")):
            h.update(str(v.get("document_version_id") or v.get("id") or v.get("ordinal")).encode())
            h.update(str(v.get("doc_id")).encode())
    # e2 round 2: a person's names correction changes counts and searches: it retires kept answers
    try:
        from . import namebook as _nb
        row = store._conn.execute(
            "SELECT COALESCE(MAX(event_id), 0) FROM event_log WHERE kind IN (?, ?)",
            _nb.KINDS).fetchone()
        h.update(f"\0names\0{row[0] if row else 0}".encode())
    except Exception:  # noqa: BLE001 - a store without an event log has no corrections
        pass
    # cg350: and which other projects this one may read (links, one-way links, sharing): an answer
    # an agent saved while a link stood may quote the other project, so it goes when the link does
    try:
        from .calls import calllist as _cl
        h.update(("\0reach\0" + "\0".join(sorted(_cl.projects_for_ai(S)))).encode())
    except Exception:  # noqa: BLE001 - no reach known: the answer cannot be trusted to stand
        h.update(b"\0reach?\0" + str(time.time()).encode())
    return h.hexdigest()


def _is_note(doc_id: Any) -> bool:
    """A session note: saving one must not throw away every answer."""
    return str(doc_id or "").startswith("notes/")


def _grounded(reply: Dict[str, Any]) -> bool:
    ans = (reply or {}).get("answer")
    if not isinstance(ans, dict) or ans.get("insufficient"):
        return False
    sentences = ans.get("sentences") or []
    return bool(sentences) and all(s.get("grounded") for s in sentences)


def _keep(question: str, reply: Dict[str, Any], saved_by_agent: bool = False) -> bool:
    try:
        key = question_key(question)
        path = _path()
        body = json.dumps(reply, default=str)
        if not key or not path or len(body) > MAX_REPLY_CHARS:
            return False
        fp = _fingerprint()
        with _LOCK:
            conn = _connect(path)
            try:
                conn.execute("UPDATE answer SET retired_at=? WHERE key=? AND retired_at IS NULL",
                             (time.time(), key))
                from . import session_log as _sl
                sess = _sl.current_session() if saved_by_agent else None
                cur = conn.execute("INSERT INTO answer (key, question, reply, fingerprint, asked_at, session) "
                                   "VALUES (?,?,?,?,?,?)",
                                   (key, str(question)[:500], body, fp, time.time(), sess))
                conn.commit()
                if saved_by_agent:
                    _sl.wrote("saved_answer", cur.lastrowid)
            finally:
                conn.close()
        return True
    except Exception as exc:  # noqa: BLE001
        logger.debug("answer cache: %s", exc)
        return False


def forget_document(doc_id: str, failed: Optional[list] = None) -> int:
    """cg92: a forgotten document's words must not stay in a kept answer. Every answer that names
    the document goes, and so does every retired answer (kept until now, never used again: they
    may quote anything). The file is compacted so the text is not left in freed pages. Returns
    how many answers went; raises nothing."""
    try:
        path = _path()
        if not path or not os.path.exists(path):
            return 0
        with _LOCK:
            conn = _connect(path)
            try:
                n = conn.execute("DELETE FROM answer WHERE retired_at IS NOT NULL "
                                 "OR instr(reply, ?) > 0 OR instr(question, ?) > 0",
                                 (str(doc_id), str(doc_id))).rowcount
                conn.commit()
                conn.execute("VACUUM")
            finally:
                conn.close()
        return int(n or 0)
    except Exception as exc:  # noqa: BLE001
        if failed is not None:                 # s4: the caller (a redaction) says so; never a path or text
            failed.append(type(exc).__name__)
        logger.debug("answer cache: %s", exc)
        return 0


def save(question: str, reply: Dict[str, Any]) -> bool:
    """Keep the local model's answer if every sentence is grounded. Never raises."""
    return enabled() and _grounded(reply) and _keep(question, reply)


def save_agent(question: str, text: str, sources: List[str]) -> bool:
    """Keep an agent's answer, which must name at least one document that exists. Never raises."""
    if not enabled() or not str(text or "").strip():
        return False
    try:
        from . import server as S
        store = S._store()
        wanted = [str(d) for d in (sources or []) if str(d).strip()]
        if not wanted or not all(store.get_document(d) is not None for d in wanted):
            return False
    except Exception as exc:  # noqa: BLE001
        logger.debug("answer cache: %s", exc)
        return False
    return _keep(question, {"text": str(text).strip(), "sources": wanted, "by": "ai_app"},
                 saved_by_agent=True)


def is_agent_saved(reply: Dict[str, Any]) -> bool:
    """An answer an AI app saved (not the local model's grounded one): marked `by`, or an older row
    that has a plain `text` and no sentence-by-sentence `answer`."""
    return (reply.get("by") == "ai_app") or bool(reply.get("text") and not reply.get("answer"))


def lookup(question: str) -> Optional[Dict[str, Any]]:
    """The earlier answer to this question while the documents stand, else None. Never raises."""
    if not enabled():
        return None
    try:
        key = question_key(question)
        path = _path()
        if not key or not path or not os.path.exists(path):
            return None
        with _LOCK:
            conn = _connect(path)
            try:
                conn.row_factory = sqlite3.Row
                row = conn.execute("SELECT * FROM answer WHERE key=? AND retired_at IS NULL "
                                   "ORDER BY id DESC LIMIT 1", (key,)).fetchone()
                if row is not None:                 # the one read that costs, only when it can pay
                    fp = _fingerprint()
                    conn.execute("UPDATE answer SET retired_at=? WHERE retired_at IS NULL "
                                 "AND fingerprint<>?", (time.time(), fp))
                    if row["fingerprint"] == fp:
                        conn.execute("UPDATE answer SET hits=hits+1 WHERE id=?", (row["id"],))
                    else:
                        row = None
                conn.commit()
            finally:
                conn.close()
        if row is None:
            return None
        return {"reply": json.loads(row["reply"]), "question": row["question"],
                "asked_at": row["asked_at"], "hits": row["hits"] + 1}
    except Exception as exc:  # noqa: BLE001
        logger.debug("answer cache: %s", exc)
        return None


def _key_parts(key: str) -> Tuple[List[str], List[str], FrozenSet[str]]:
    periods, measures, rest = json.loads(key)
    return periods, measures, frozenset(rest)


def near(question: str, scan: int = 300) -> Optional[Dict[str, Any]]:
    """The latest standing answer to a question with the same periods and measures and a word in
    common, to offer the agent, never to answer with. Never raises."""
    if not enabled():
        return None
    try:
        key = question_key(question)
        path = _path()
        if not key or not path or not os.path.exists(path):
            return None
        periods, measures, rest = _key_parts(key)
        with _LOCK:
            conn = _connect(path)
            try:
                conn.row_factory = sqlite3.Row
                rows = conn.execute("SELECT id, key, question, asked_at, fingerprint FROM answer "
                                    "WHERE retired_at IS NULL ORDER BY id DESC LIMIT ?", (scan,)).fetchall()
            finally:
                conn.close()
        best = None
        for row in rows:
            p, m, r = _key_parts(row["key"])
            if p == periods and m == measures and (r & rest or (m and not r and not rest)):
                best = row
                break
        if best is None or best["fingerprint"] != _fingerprint():
            return None
        return {"id": best["id"], "question": best["question"], "asked_at": best["asked_at"]}
    except Exception as exc:  # noqa: BLE001
        logger.debug("answer cache: %s", exc)
        return None


def by_id(answer_id: int) -> Optional[Dict[str, Any]]:
    """An offered answer, if it still stands. Never raises."""
    try:
        path = _path()
        if not enabled() or not path or not os.path.exists(path):
            return None
        fp = _fingerprint()
        with _LOCK:
            conn = _connect(path)
            try:
                conn.row_factory = sqlite3.Row
                row = conn.execute("SELECT * FROM answer WHERE id=? AND retired_at IS NULL "
                                   "AND fingerprint=?", (int(answer_id), fp)).fetchone()
                if row is not None:
                    conn.execute("UPDATE answer SET hits=hits+1 WHERE id=?", (row["id"],))
                    conn.commit()
            finally:
                conn.close()
        if row is None:
            return None
        return {"reply": json.loads(row["reply"]), "question": row["question"],
                "asked_at": row["asked_at"], "hits": row["hits"] + 1}
    except Exception as exc:  # noqa: BLE001
        logger.debug("answer cache: %s", exc)
        return None


def peek(answer_id: int) -> Optional[Dict[str, Any]]:
    """An answer for the person's page: its question, text and sources, counted as no use of it."""
    try:
        path = _path()
        if not path or not os.path.exists(path):
            return None
        conn = _connect(path)
        try:
            conn.row_factory = sqlite3.Row
            row = conn.execute("SELECT * FROM answer WHERE id=? AND retired_at IS NULL AND fingerprint=?",
                               (int(answer_id), _fingerprint())).fetchone()
        finally:
            conn.close()
        if row is None:
            return None
        hit = {"reply": json.loads(row["reply"]), "question": row["question"], "asked_at": row["asked_at"]}
        return {"id": int(answer_id), "question": row["question"], "asked_at": row["asked_at"],
                "text": render({**hit, "hits": 0})}
    except Exception as exc:  # noqa: BLE001
        logger.debug("answer cache: %s", exc)
        return None


def offer_line(near_hit: Dict[str, Any]) -> str:
    day = time.strftime("%Y-%m-%d", time.localtime(near_hit["asked_at"]))
    return (f'Asked before ({day}): "{near_hit["question"]}". If that is this question, '
            f'manage("saved_answer", {{"id": {near_hit["id"]}}}) returns its answer.')


def render(hit: Dict[str, Any]) -> str:
    """What an agent reads for a hit: the local model's grounded answer stands in place of the passages; an
    AI app's saved answer is a labelled, unchecked block shown ABOVE the ordinary results."""
    reply = hit["reply"]
    text = reply.get("text") or " ".join(str(s.get("text") or "") for s in
                                         (reply.get("answer") or {}).get("sentences") or [])
    sources = reply.get("sources") or list(dict.fromkeys(
        str(p.get("doc_id")) for p in (reply.get("passages") or []) if p.get("doc_id")))[:4]
    day = time.strftime("%Y-%m-%d", time.localtime(hit["asked_at"]))
    if is_agent_saved(reply):       # s5/M3: never framed as verified, never in place of the results
        return (f'Saved answer (an AI app saved this on {day}; NOT checked against the documents): '
                f'"{hit["question"]}"\n{text}\nSources it named: {"; ".join(sources)}')
    return (f'Answered before ({day}, documents unchanged since): "{hit["question"]}"\n{text}\n'
            f"Sources: {'; '.join(sources)}\nThis replaces the search results; search(query, "
            f"fresh=True) runs the search instead.")


def stats() -> Dict[str, int]:
    path = _path()
    if not path or not os.path.exists(path):
        return {"kept": 0, "retired": 0, "hits": 0}
    conn = _connect(path)
    try:
        kept, retired, hits = conn.execute(
            "SELECT COALESCE(SUM(retired_at IS NULL),0), COALESCE(SUM(retired_at IS NOT NULL),0), "
            "COALESCE(SUM(hits),0) FROM answer").fetchone()
        return {"kept": kept, "retired": retired, "hits": hits}
    finally:
        conn.close()
