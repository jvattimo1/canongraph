"""The MODEL table mapper (Graph Build 2.0, B2; Design §2.1 step 3): what every column of a table
means, asked of a model ONCE per unseen header signature and remembered in the log.

    profile (tabular/profile.py) -> signature -> cached `table_mapping` event?  yes: that mapping
                                                  no : ask a model, validate, append the event
                                                  no model / bad answer: the deterministic spec (B1)

WHERE THE ANSWER LIVES. A `table_mapping` event: `{signature, source: "model" | "person", spec,
model, prompt_sha, at}`. The cached event IS the truth: replay reads it and never calls a model,
so a rebuild, an offline machine and a re-import all land the same mapping. Nothing is projected —
the mapping of a signature is a FOLD over the log's `table_mapping` events (`mappings`): a
`person` event beats any `model` event whatever their order, and among events of one source the
later wins. A person's edit is therefore just another event of the same kind with
`source: "person"` (`record_person_edit`); the table panel that will offer it comes later.

WHO ANSWERS (in order). Claude Code, headless (`curator/agents.json_call_argv`: no MCP, no tool,
own settings off, nothing persisted) when the person turned the curator on — that setting is the
consent to send passages to their agent — and the agent is signed in; else the local conductor
model (`llm.py`) when one is configured; else nobody, and the deterministic spec stands. A timeout,
a refusal, text that is not JSON, or JSON that fails `mapspec.validate_spec` / the cross-checks
below is "no answer": the deterministic spec stands and the reason is logged (never the profile).

WHAT THE MODEL MAY NOT DO. It cannot invent a column (every label it names must be one of the
table's own header labels), cannot list a period, a placeholder or a derived column in `columns`
(its list is intersected with `profile.mapped_labels`, so the dataset header accuracy of B1 holds),
cannot name an entity type or a relation the memory's topology does not declare, and never touches
a data cell: the spec says what columns MEAN; the rows are expanded deterministically (B3).

PRIVACY. The profile sent to Claude holds real cells from the person's file (header rows and ten
body rows). That is what they ran Claude Code to do; it is never written to a log, to the event
(the event holds the spec, which names header labels, not data), or to a tracked file.

BUDGET AND CONCURRENCY (fix round 1). At most `MAX_CALLS_PER_IMPORT` model calls in one
`ensure_payload_mappings`, and at most `MAX_CALLS_PER_WINDOW` per memory per `WINDOW_SECONDS`
whatever the number of imports; the rest keep the deterministic spec and are asked on a later
import. At most `MAX_CONCURRENT_CALLS` model processes run at once in this process. A signature
being asked by one thread is not asked by another for the same memory: the second waits for the
first and takes its answer, and the cache is re-read from the log just before every call. The
server queues imports through `map_queue` (one worker per memory). A call that gave no answer
(offline, timeout) is not re-asked for `RETRY_AFTER` seconds in this process and this memory; an
answer that was unusable is recorded as a `table_mapping_failed` event and not re-asked with the
same prompt version and model, also after a restart.

DOCUMENTS. A mapping names the documents that produced it (`doc_ids`) and a `table_mapping_used`
marker each further document that used it, so redaction can remove a mapping no live document
needs (backends/sqlite_log_store.py `redact_document`).
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
import atexit
import signal
import threading
import time
from collections import deque
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from .. import osport
from . import mapspec as MS
from . import profile as P

log = logging.getLogger(__name__)

MAX_CALLS_PER_IMPORT = 40
MAX_CALLS_PER_WINDOW = 200         # per memory per hour, across every import (a ~50-file data room)
WINDOW_SECONDS = 3600.0
MAX_CONCURRENT_CALLS = 2           # model processes at once, process-wide (Design §3.3)
RETRY_AFTER = 3600.0
CALL_TIMEOUT = 150.0
PROMPT_VERSION = 2

# bookkeeping a test or the app can read: calls made, answers cached, fallbacks and why
STATS: Dict[str, Any] = {"calls": 0, "cached": 0, "fallbacks": 0, "dropped": 0, "last_reason": None}
_FAILED: Dict[Tuple[str, str], float] = {}           # (memory, signature) -> when a call failed
_INFLIGHT: Dict[Tuple[str, str], threading.Event] = {}
_WINDOW: Dict[str, "deque[float]"] = {}
_LOCK = threading.Lock()
_SLOTS = threading.BoundedSemaphore(MAX_CONCURRENT_CALLS)


def _reset_for_tests() -> None:
    global _SLOTS
    with _LOCK:
        _FAILED.clear()
        _INFLIGHT.clear()
        _WINDOW.clear()
        STATS.update(calls=0, cached=0, fallbacks=0, dropped=0, last_reason=None)
        _SLOTS = threading.BoundedSemaphore(MAX_CONCURRENT_CALLS)


def _bump(key: str, n: int = 1) -> None:
    with _LOCK:
        STATS[key] += n


def memory_key_of(store) -> str:
    """The memory a store belongs to (its log file), for de-dup, budget and failure memory."""
    return str(getattr(store, "db_path", None) or getattr(store, "path", None) or id(store))


def _take_window(key: str) -> bool:
    now = time.monotonic()
    with _LOCK:
        q = _WINDOW.setdefault(key, deque())
        while q and now - q[0] > WINDOW_SECONDS:
            q.popleft()
        if len(q) >= MAX_CALLS_PER_WINDOW:
            return False
        q.append(now)
        return True


# ── the event ────────────────────────────────────────────────────────────────────────────────
# The kind is registered by tabular/mapping_events.py (imported by backends/kinds.py).
from .mapping_events import (FAILED_KIND, KIND, SIG_RE, SOURCES, USED_KIND,  # noqa: E402
                             validate_payload)


def mappings(store) -> Dict[str, Dict[str, Any]]:
    """{signature: {"spec", "source", "model", "event_id"}} — the mapping in force for every
    signature the log holds: the latest `person` event, else the latest `model` event."""
    conn = getattr(store, "_conn", None)
    if conn is None:
        return {}
    lock = getattr(store, "_lock", None)
    try:
        if lock is not None:
            with lock:
                rows = conn.execute("SELECT event_id, payload FROM event_log WHERE kind = ? "
                                    "ORDER BY event_id", (KIND,)).fetchall()
        else:
            rows = conn.execute("SELECT event_id, payload FROM event_log WHERE kind = ? "
                                "ORDER BY event_id", (KIND,)).fetchall()
    except Exception:  # noqa: BLE001 — a store without an event log has no mappings
        return {}
    out: Dict[str, Dict[str, Any]] = {}
    for r in rows:
        try:
            p = json.loads(r[1])
        except (TypeError, ValueError):
            continue
        sig, src = p.get("signature"), p.get("source")
        if not isinstance(sig, str) or src not in SOURCES or not isinstance(p.get("spec"), dict):
            continue
        cur = out.get(sig)
        if cur is not None and cur["source"] == "person" and src != "person":
            continue                                    # a person's edit wins over any model event
        out[sig] = {"spec": p["spec"], "source": src, "model": p.get("model"),
                    "event_id": r[0]}
    return out


def _rows(store, kind: str) -> List[Dict[str, Any]]:
    conn = getattr(store, "_conn", None)
    if conn is None:
        return []
    lock = getattr(store, "_lock", None)
    q = "SELECT payload FROM event_log WHERE kind = ? ORDER BY event_id"
    try:
        if lock is not None:
            with lock:
                rows = conn.execute(q, (kind,)).fetchall()
        else:
            rows = conn.execute(q, (kind,)).fetchall()
    except Exception:  # noqa: BLE001
        return []
    out = []
    for r in rows:
        try:
            p = json.loads(r[0])
        except (TypeError, ValueError):
            continue
        if isinstance(p, dict):
            out.append(p)
    return out


def referents(store) -> Dict[str, Set[str]]:
    """{signature: documents that produced or used its mapping}."""
    out: Dict[str, Set[str]] = {}
    for p in _rows(store, KIND):
        out.setdefault(p.get("signature"), set()).update(
            d for d in p.get("doc_ids") or [] if isinstance(d, str))
    for p in _rows(store, USED_KIND):
        out.setdefault(p.get("signature"), set()).add(p.get("doc_id"))
    return out


class DocumentGone(RuntimeError):
    """The document a mapping event would name was redacted (or replaced) meanwhile."""


def _append_guarded(store, kind: str, payload: Dict[str, Any],
                    alive: Optional[Callable[[], bool]]) -> int:
    """Append, with `alive()` checked under the store's write lock (the lock redaction holds), so
    an event naming a document can never land after that document's redaction."""
    lock = getattr(store, "write_lock", None)
    if alive is None or lock is None:
        return store.append_event(kind, payload)
    with lock():
        if not alive():
            raise DocumentGone(kind)
        return store.append_event(kind, payload)


def record_uses(store, doc_id: Optional[str], sigs: Iterable[str],
                alive: Optional[Callable[[], bool]] = None) -> int:
    """A `table_mapping_used` marker for each signature in `sigs` whose mapping `doc_id` used but
    did not produce (once per pair). Redaction keeps a mapping a live document still uses.
    `alive()`: the document still exists (checked under the write lock)."""
    sigs = [x for x in dict.fromkeys(sigs) if isinstance(x, str) and SIG_RE.match(x)]
    if not doc_id or not sigs:
        return 0
    refs = referents(store)
    n = 0
    for sig in sigs:
        if sig not in refs or doc_id in refs[sig]:
            continue
        try:
            _append_guarded(store, USED_KIND, {"signature": sig, "doc_id": doc_id}, alive)
            n += 1
        except DocumentGone:
            return n
        except Exception:  # noqa: BLE001 — bookkeeping; never fails an import
            log.warning("table mapper: could not record a mapping use", exc_info=True)
    return n


def failed_keys(store) -> Set[Tuple[str, int, str]]:
    """{(signature, prompt_version, model)} whose answer was unusable."""
    return {(p.get("signature"), p.get("prompt_version"), p.get("model"))
            for p in _rows(store, FAILED_KIND)}


def _rebase(cached: Dict[str, Any], det: Dict[str, Any]) -> Dict[str, Any]:
    """A cached spec applied to THIS table: the meaning (kind, roles, measures, admission) is the
    cache's; where the period run starts and ends follows the table (the same cube exported for
    another month keeps its signature but not its last column)."""
    spec = json.loads(json.dumps(cached))
    per, dper = spec.get("period") or {}, det.get("period") or {}
    if per.get("axis") == "columns" and dper.get("axis") == "columns":
        for k in ("header_row", "first", "last", "count"):
            if k in dper:
                per[k] = dper[k]
        spec["period"] = per
    return spec


def apply_cached(cache: Dict[str, Dict[str, Any]], det: Dict[str, Any]) -> Dict[str, Any]:
    """The spec to use for a table whose deterministic spec is `det`: the cached mapping of its
    signature when there is one, else `det`. Pure; never calls a model."""
    hit = cache.get(det.get("signature"))
    if hit is None:
        return det
    spec = _rebase(hit["spec"], det)
    spec["signature"] = det["signature"]
    spec["source"] = hit["source"]
    return spec


def record_person_edit(store, signature: str, spec: Dict[str, Any], actor: str = "person",
                       doc_ids: Optional[Sequence[str]] = None) -> int:
    """A person's mapping for `signature`: an event that wins over every model event, now and on
    replay. `spec` must be a complete valid spec (the table panel starts from the current one).
    `doc_ids`: the documents whose tables the edit is about — by default every document that
    produced or used the signature's mapping, so redaction treats the edit like the model's."""
    spec = dict(spec)
    spec.update(signature=signature, source="person")
    if doc_ids is None:
        doc_ids = sorted(referents(store).get(signature) or ())
    payload = {"signature": signature, "source": "person", "spec": spec, "actor": actor,
               "doc_ids": [d for d in dict.fromkeys(doc_ids) if isinstance(d, str) and d],
               "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    validate_payload(payload)
    return store.append_event(KIND, payload)


# ── the prompt ───────────────────────────────────────────────────────────────────────────────

_SCHEMA_TEXT = """\
Answer with ONE JSON object and nothing else (no prose, no code fence):
{"kind": "record_list" | "wide_time_series" | "pivot" | "key_value" | "glossary" | "layout" | "ignore",
 "headerless": false,
 "basis": "actual" | "budget" | "forecast" | "target" | "pro_forma" | "run_rate" | null,
 "header_rows": [<source row numbers of the heading rows>],
 "body_starts": <source row number of the first data row>,
 "columns": [<header labels worth listing, labels only, exactly as written>],
 "skip_rows": [<patterns of body rows that are not records, e.g. "Total*", "% of Total">],
 "record_column": <the header label that names each row's record, or null>,
 "entity_columns": {<header label>: {"type": <entity type>, "role": <customer|vendor|competitor|partner|investor|owner|contact|officer|...>,
                                     "rel": <relation key>, "to": "SUBJECT"}},
 "group_columns": {<header label>: <what the groups are, e.g. "business_unit", "category">},
 "measures": [{"column": <header label>, "measure": <measure id>, "unit": <"USD"|"GBP"|"EUR"|"%"|"count"|null>, "scale": <1|1000|1000000>}],
 "period": {"axis": "column", "column": <header label>} | {"axis": "columns", "header_row": <source row>}
           | {"axis": "sheet", "period": <text>} | {"axis": "document"},
 "admission": {"all": true} | {"top_n_by": <header label>, "n": <int>} | {"only_existing": true},
 "reasons": [<one short reason for the kind>]}"""

_RULES = """\
Kinds: record_list = one record per row (an opportunity, a contract, a person, a supplier, a \
dataset, a shareholder); wide_time_series = row labels down the side and a run of PERIOD columns \
(months, quarters, years) across; pivot = a label column over a matrix of numbers that are not \
periods; key_value = two columns, a label and its value; glossary = two columns, a term and its \
definition; layout = a drawn chart, diagram or form laid out in cells (an org chart, a banner, a \
cover sheet), not a table; ignore = only an empty or boilerplate block.
Rules:
- Use header labels exactly as written in the table. Never invent a column.
- entity_columns: only columns whose cells are NAMES of things that deserve a node of their own, \
of one of the entity types listed below: organisations, people, funds, products, datasets, \
contracts, places, and the company's own segments / divisions / business units. Decide from the \
VALUES, not only the heading. Never a stage, status, category, date, amount, flag or free-text \
column, and never a column that only DESCRIBES the row (city, site, country, department, team, \
job title, risk level): those go in group_columns. `rel` is a relation key from the list below, \
run from that column's entity TO the data room's subject company; omit rel and to when no listed \
relation fits.
- What the ROWS are decides the entity column. Rows of a register, matrix or schedule that name the \
things it is about (datasets in a rights or lineage matrix, suppliers or licensors in a contract \
schedule, companies in a scorecard, shareholders in a cap table, people in a roster, accounts and \
owners in a pipeline) make that column an entity column, whatever the other columns say.
- Financial statements and forecasts (P&L, balance sheet, management accounts, ARR / MRR cubes): the \
rows are LINE ITEMS (revenue, cost of sales, EBITDA, headcount) and the periods run across, so use \
kind wide_time_series with one measure {"columns": "periods"}. A line item is a measure, never an \
entity: do not make the label column an entity column unless its cells are the names of the \
company's segments, divisions, customers or legal entities rather than accounting lines. A column of \
codes, YES/NO flags or ledger mappings is not a name. A table of customers (or products) with one \
row per name and the months across is entity-per-row: the name column IS the entity column.
- Contract and licence schedules: the counterparty column (supplier, licensor, customer, party, \
lender) is an organisation entity column and its `rel` follows the role (a supplier's relation \
runs supplier -> subject); the contract's own reference is the record_column. Term, price, renewal, \
termination, change-of-control, governing law, exclusivity, minimum commitment and risk columns \
describe the contract: leave them out of entity_columns (list them in columns). Line items of a \
schedule (a CLIN, a deliverable, a fee line) are rows, not entities.
- Rosters and census lists (one row per person): the person column is the entity column (type person); \
job title / role, department, team, site and manager-by-name columns describe the person, so they \
go in group_columns. A manager column holding person names is a second person entity column.
- Pivot tables: a corner cell like "Row Labels" over names makes that column the entity column when \
the names are organisations or products (not account lines or month labels). Columns headed with \
month numbers (1..12) are a time axis even though no year is written: kind wide_time_series, \
period {"axis": "columns"}.
- A heading row that is really the first row of data, or a title / caption cell above the heading, \
is not a header: say so with header_rows.
- columns: list EVERY column label the table has, in order. Leave out only a cell that is clearly \
not a heading (a stray number, a title, a note) or a period label.
- record_column: the column holding each row's own name, if there is one.
- measures: numeric columns that hold figures; `measure` is an id from the dictionary when one fits, \
else a short snake_case name. For a wide_time_series use {"columns": "periods", "measure": ..., \
"unit": ..., "scale": ...}. Read the scale from a units cell or caption ("000s", "$m"). A matrix of \
scores or ratings has one measure per scored column.
- skip_rows: total, subtotal and share-of-total rows and any row that is not a record.
- header_rows / body_starts are SOURCE row numbers; the heading rows are shown with theirs.
- admission: {"all": true} for a short list, {"top_n_by": <measure column>, "n": 25} for a long \
list, {"only_existing": true} when the rows are not worth turning into new things."""


def _fmt_row(cells: Sequence[Any]) -> str:
    return " | ".join(str(c).replace("\n", " ") if c not in (None, "") else "" for c in cells)


def build_prompt(profile: Dict[str, Any], subject: Optional[str], topo=None) -> str:
    """The text sent to the model: the table's profile (up to 6 heading rows and 10 body rows,
    each cell cut at 80 characters), the subject, the measure dictionary and the memory's types and
    relations. Deterministic for a given input (its hash goes on the event)."""
    from ..observations.measures import seeded
    lines: List[str] = []
    lines.append("You map one spreadsheet table so a program can read it. Say what each column "
                 "MEANS. You are shown the table's heading rows and its first rows.")
    lines.append("")
    lines.append(f"Data room subject (the company the files are about): {subject or 'unknown'}")
    lines.append(f"Sheet: {profile.get('sheet') or '(none)'}   Caption: "
                 f"{profile.get('caption') or '(none)'}")
    shape = profile.get("shape") or {}
    lines.append(f"Shape: {shape.get('rows')} rows x {shape.get('cols')} columns   "
                 f"Column kinds (T text, N number, D date, . empty, M mixed): "
                 f"{profile.get('col_kinds')}")
    if profile.get("headerless"):
        lines.append("The first row of the table looks like DATA, not a header "
                     f"({profile.get('headerless_reason')}). Columns have no names.")
    hsrc = profile.get("header_src_rows") or []
    lines.append("")
    lines.append("Heading rows (source row number: cells):")
    for k, r in enumerate(profile.get("header_rows") or []):
        n = hsrc[k] if k < len(hsrc) else "?"
        lines.append(f"  row {n}: {_fmt_row(r)}")
    names = [c["label"] for c in profile.get("cols") or []
             if c["label"].strip() and not c["period"] and not c["derived"]]
    if names and len(profile.get("header_rows") or []) > 1:
        lines.append("Column labels as the program reads them (a stacked heading is joined "
                     "top to bottom). Use THESE when you name a column:")
        lines.append("  " + " || ".join(n[:70] for n in names[:60]))
    lines.append(f"First body rows (the first is source row {profile.get('body_start')}):")
    for r in profile.get("body") or []:
        lines.append(f"  {_fmt_row(r)}")
    if profile.get("periods"):
        pr = profile["periods"]
        lines.append(f"The program found {pr['count']} period columns, {pr['first']} to "
                     f"{pr['last']}, headed on source row {pr.get('header_src_row')}.")
    if profile.get("month_numbers"):
        mn = profile["month_numbers"]
        lines.append(f"The program found {mn['count']} columns headed with MONTH NUMBERS "
                     f"({mn['first']} .. {mn['last']}), headed on source row "
                     f"{mn.get('header_src_row')}; the heading states no year (the figures per "
                     "month are a time axis).")
    if topo is not None:
        ents = [e.key for e in topo.entities if not getattr(e, "retired", False)]
        rels = [f"{r.key}({r.from_}->{r.to})" for r in topo.relationships
                if not r.key.startswith("mentions")]
        lines.append("")
        lines.append("Entity types this memory holds: " + ", ".join(ents))
        lines.append("Relations it declares: " + ", ".join(rels))
    lines.append("Measure dictionary ids: " + ", ".join(seeded()))
    lines.append("")
    lines.append(_RULES)
    lines.append("")
    lines.append(_SCHEMA_TEXT)
    return "\n".join(lines)


def prompt_sha(prompt: str) -> str:
    return hashlib.sha256(f"v{PROMPT_VERSION}\n{prompt}".encode("utf-8")).hexdigest()[:16]


# ── the callers ──────────────────────────────────────────────────────────────────────────────

class ModelFailed(RuntimeError):
    """A call that gave no usable text (offline, timeout, refusal, not signed in)."""


def _claude_program() -> Optional[str]:
    from ..curator import agents
    row = agents.detect().get("claude-code") or {}
    return row.get("path") if row.get("ready") else None


_CHILDREN: Set[int] = set()            # process groups of running `claude` children


KILL_GROUP_PASSES = 200                 # a bound, not a target: a group is normally empty in 2-3 passes


def _kill_group(pid: int) -> None:
    """Kill every process in group `pid`. cg252: ONE killpg(SIGKILL) is not enough on macOS. The
    signal reaches the members one after another, and a member that dies makes its parent carry on:
    `( sleep 3; touch f ) &` has its `sleep` killed first, the subshell then forks `touch` (born into
    the group after the kernel listed it, and done within a millisecond) and only afterwards gets its
    own SIGKILL. So the group is first FROZEN (SIGSTOP twice, the second pass catching what the first
    one let be born; a stopped process cannot fork, and its parent's wake-up on a child's death waits
    too), then killed, and killed again until killpg says the group is empty (ESRCH).
    Guaranteed: every descendant that stays in the group, however it was born. Not guaranteed: one
    that left it with setsid/setpgid (no group signal reaches it); one born during the last freeze
    pass by a process that escaped it (the kill passes then catch it unless it finishes first)."""
    if os.name == "nt":
        osport.kill_tree(pid)
        return
    try:
        os.killpg(pid, signal.SIGSTOP)
        os.killpg(pid, signal.SIGSTOP)
    except OSError:
        pass                                             # empty/gone (ESRCH) or not ours (EPERM)
    for i in range(KILL_GROUP_PASSES):
        try:
            os.killpg(pid, signal.SIGKILL)
        except OSError:
            return                                       # empty (or gone): nothing left to kill
        time.sleep(0.001 if i < 20 else 0.01)


@atexit.register
def _kill_children() -> None:
    """At exit, a `claude` child still thinking for a daemon worker is killed (with anything it
    started), not orphaned until its own timeout."""
    with _LOCK:
        pids = list(_CHILDREN)
    for pid in pids:
        _kill_group(pid)


_PREV_SIGTERM: List[Any] = []


def _on_sigterm(signum, frame) -> None:
    _kill_children()
    prev = _PREV_SIGTERM[0] if _PREV_SIGTERM else signal.SIG_DFL
    if callable(prev):
        prev(signum, frame)
        return
    if prev == signal.SIG_IGN:
        return
    signal.signal(signum, signal.SIG_DFL)
    os.kill(os.getpid(), signum)


def install_sigterm_handler() -> bool:
    """Kill running `claude` children (their whole process groups) when this process is told to
    terminate, then do what SIGTERM did before. `atexit` alone is not enough: the desktop app stops
    the engine with SIGTERM (default handler: no atexit) and each child runs in its own session, so
    no group signal reaches it. Main thread only; False when it could not be installed."""
    if threading.current_thread() is not threading.main_thread():
        return False
    if _PREV_SIGTERM:
        return True
    try:
        _PREV_SIGTERM.append(signal.signal(signal.SIGTERM, _on_sigterm))
    except (ValueError, OSError):
        return False
    return True


def claude_text(prompt: str, model: Optional[str] = None, timeout: float = CALL_TIMEOUT) -> str:
    """One headless Claude Code call; the reply text. Raises ModelFailed. The child runs in its own
    process group, killed as a group on timeout and at exit."""
    return claude_result(prompt, model, timeout)[0]


USAGE_KEYS = ("input_tokens", "output_tokens", "cache_read_input_tokens",
              "cache_creation_input_tokens")


def claude_result(prompt: str, model: Optional[str] = None, timeout: float = CALL_TIMEOUT,
                  prefix: str = "cg-tablemap-",
                  max_budget_usd: Optional[float] = None) -> Tuple[str, Dict[str, Any]]:
    """`claude_text` plus what the call cost: (reply text, {cost_usd, <token counts>, model}).
    The usage numbers are Claude Code's own report; no prompt or reply text is kept in them."""
    from ..curator import agents
    program = _claude_program()
    if not program:
        raise ModelFailed("Claude Code is not installed or not signed in")
    try:
        argv = agents.json_call_argv(program, prompt, model, max_budget_usd)
    except ValueError as exc:
        raise ModelFailed(str(exc)) from exc
    tmp = tempfile.mkdtemp(prefix=prefix)
    proc = None
    try:
        os.chmod(tmp, 0o700)
        proc = subprocess.Popen(argv, cwd=tmp, env=agents.child_env("claude-code"),
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                stdin=subprocess.DEVNULL, start_new_session=True)
        with _LOCK:
            _CHILDREN.add(proc.pid)
        try:
            out, _err = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired as exc:
            _kill_group(proc.pid)
            proc.communicate()
            raise ModelFailed(f"Claude did not answer in {int(timeout)}s") from exc
    except (OSError, subprocess.SubprocessError) as exc:
        raise ModelFailed(f"Claude could not be started: {type(exc).__name__}") from exc
    finally:
        if proc is not None:
            _kill_group(proc.pid)                        # cg252: nothing it started outlives the call
            with _LOCK:
                _CHILDREN.discard(proc.pid)
        shutil.rmtree(tmp, ignore_errors=True)
    try:
        body = json.loads(out or "{}")
    except ValueError:
        raise ModelFailed("Claude's reply was not JSON") from None
    if not isinstance(body, dict) or body.get("is_error") or not isinstance(body.get("result"), str):
        raise ModelFailed("Claude returned an error"
                          + (f" ({str(body.get('subtype'))[:40]})" if isinstance(body, dict) else ""))
    u = body.get("usage") if isinstance(body.get("usage"), dict) else {}
    usage: Dict[str, Any] = {k: int(u.get(k) or 0) for k in USAGE_KEYS}
    cost = body.get("total_cost_usd")
    usage["cost_usd"] = float(cost) if isinstance(cost, (int, float)) else 0.0
    if body.get("modelUsage"):
        usage["models"] = sorted(body["modelUsage"])[:4]
    return body["result"], usage


def local_text(prompt: str, timeout: float = 120.0) -> str:
    """The local conductor model's reply text. Raises ModelFailed when there is none."""
    from .. import llm
    if not llm.configured():
        raise ModelFailed("no local model is configured")
    r = llm.chat([{"role": "system", "content": "You answer with one JSON object only."},
                  {"role": "user", "content": prompt}], max_tokens=2500, timeout=timeout)
    if not r or not r.get("content"):
        raise ModelFailed("the local model did not answer")
    return r["content"]


class _Caller:
    """`prompt -> reply text` that also says which model answers (`model_name`, recorded on the
    event and on a failure marker, so a new model retries what an older one failed)."""

    def __init__(self, fn: Callable[[str], str], model_name: str):
        self.fn, self.model_name = fn, model_name

    def __call__(self, prompt: str) -> str:
        return self.fn(prompt)


def _local_model_name() -> str:
    try:
        from .. import llm
        return "local:" + str(llm.status().get("model_id") or "model")
    except Exception:  # noqa: BLE001
        return "local:model"


def default_caller(settings: Optional[Dict[str, Any]]) -> Optional[Callable[[str], str]]:
    """`prompt -> reply text`, or None when no model may be asked. `settings` are the curator's
    (`enabled`, `agent`, `model`): Claude is used when the person enabled the curator with Claude
    Code as the agent and it is signed in; the local model otherwise when configured."""
    s = settings or {}
    if s.get("enabled") and s.get("agent", "claude-code") == "claude-code" and _claude_program():
        model = s.get("model") or None
        from ..curator import agents
        name = agents.effective_model("claude-code", model) or "default"
        from .. import providers

        def ask(prompt: str) -> str:
            with providers.using("claude-code"):
                return providers.complete(prompt, model, None, CALL_TIMEOUT, "cg-tablemap-")[0]
        return _Caller(ask, f"claude-code:{name}")
    from .. import llm
    if llm.configured():
        return local_text
    return None


# ── the answer ───────────────────────────────────────────────────────────────────────────────

def extract_json(text: str) -> Dict[str, Any]:
    """The JSON object in a reply (tolerating a code fence or a sentence around it)."""
    from .. import providers
    got = providers.extract_json_object(text)
    if got is not None:
        return got
    t = (text or "").strip()
    fence = re.search(r"```(?:json)?\s*(\{.*\})\s*```", t, re.DOTALL)
    if fence:
        t = fence.group(1)
    try:
        v = json.loads(t)
    except ValueError:
        a, b = t.find("{"), t.rfind("}")
        if a < 0 or b <= a:
            raise ValueError("no JSON object in the reply") from None
        v = json.loads(t[a:b + 1])
    if not isinstance(v, dict):
        raise ValueError("the reply is not a JSON object")
    return v


def _canon(s: Any) -> str:
    return " ".join(str(s or "").split()).casefold()


def normalise_answer(raw: Dict[str, Any], profile: Dict[str, Any], det: Dict[str, Any],
                     topo=None) -> Tuple[Optional[Dict[str, Any]], List[str]]:
    """`(spec, problems)`: the model's answer as a spec checked against THIS table. `spec` is None
    when there are problems — one wrong reference makes the whole answer unusable (the
    deterministic spec stands) rather than half-trusted."""
    problems: List[str] = []
    labels = {_canon(c["label"]): c["label"] for c in profile["cols"] if c["label"].strip()
              and not c["derived"]}
    # a stacked heading composes a column's label from several rows ("SHARE CAPITAL Initial A
    # Preferred Shares"); a model reads the rows, so it may name the column by its bottom-most
    # cell. That is accepted when exactly ONE column has that cell, or that tail, as its name.
    tails: Dict[str, List[str]] = {}
    for c in profile["cols"]:
        if not c["label"].strip() or c["derived"]:
            continue
        j = c["i"]
        # the FULL heading cells: `header_rows` is trimmed for the prompt (head + tail past
        # PROMPT_COLS), so indexing it by the table's column number reads the wrong cell there
        full = profile.get("header_cells") or profile.get("header_rows") or []
        cells = [_canon(r[j]) for r in full if j < len(r) and r[j]]
        for t in {cells[-1]} if cells else set():
            tails.setdefault(t, []).append(c["label"])
        lab_c = _canon(c["label"])
        for cell in cells:
            if cell and lab_c.endswith(" " + cell):
                tails.setdefault(cell, []).append(c["label"])

    dropped: List[str] = []

    def lab(x: Any, what: str, soft: bool = False) -> Optional[str]:
        if x is None:
            return None
        hit = labels.get(_canon(x))
        if hit is None:
            cand = sorted(set(tails.get(_canon(x), [])))
            hit = cand[0] if len(cand) == 1 else None
        if hit is None:
            if soft:
                # a group / measure / admission item that names no column of this table is
                # dropped and the rest of the answer kept (B2b): the item is a refinement, where
                # a wrong record or entity column would change which things the rows become
                dropped.append(what)
            else:
                problems.append(f"{what} names a column the table does not have")
        return hit

    headerless = bool(raw.get("headerless", False))
    spec: Dict[str, Any] = {
        "version": MS.SPEC_VERSION, "source": "model", "signature": det["signature"],
        "kind": raw.get("kind"), "headerless": headerless,
        "basis": raw.get("basis") if raw.get("basis") in MS.BASES else None,
        "header_rows": [] if headerless else raw.get("header_rows", det.get("header_rows") or []),
        "body_starts": raw.get("body_starts", det.get("body_starts")),
        "columns": [], "skip_rows": [str(x)[:60] for x in (raw.get("skip_rows") or [])
                                     if isinstance(x, str)][:10],
        "record_column": None, "entity_columns": {}, "group_columns": {}, "measures": [],
        "period": {"axis": "document"}, "admission": {"only_existing": True},
        "reasons": ["model: " + str(r)[:160] for r in (raw.get("reasons") or [])[:3]
                    if isinstance(r, str)]}
    if spec["kind"] not in MS.KINDS:
        problems.append("kind is not one of the known kinds")
    for k in ("header_rows",):
        v = spec[k]
        if not isinstance(v, list) or not all(isinstance(x, int) and not isinstance(x, bool)
                                              for x in v):
            problems.append("header_rows must be a list of row numbers")
            spec[k] = []
    if not isinstance(spec["body_starts"], int) or isinstance(spec["body_starts"], bool):
        spec["body_starts"] = det.get("body_starts")

    ok_cols = {_canon(c) for c in P.mapped_labels(profile, MS.MAX_COLUMNS)}
    if not headerless:
        seen = set()
        for c in raw.get("columns") or []:
            k = _canon(c)
            if k in ok_cols and k not in seen:
                seen.add(k)
                spec["columns"].append(labels[k])
        if not spec["columns"]:
            spec["columns"] = list(det.get("columns") or [])

    rc = raw.get("record_column")
    if rc not in (None, ""):
        spec["record_column"] = lab(rc, "record_column")

    ents = raw.get("entity_columns") or {}
    if not isinstance(ents, dict):
        problems.append("entity_columns must be an object")
        ents = {}
    rel_pairs = ({(r.key, r.from_) for r in topo.relationships} if topo is not None else None)
    type_keys = ({e.key for e in topo.entities if not getattr(e, "retired", False)}
                 if topo is not None else None)
    for col, d in ents.items():
        name = lab(col, "an entity column")
        if name is None or not isinstance(d, dict):
            if name is not None:
                problems.append("an entity column must be an object")
            continue
        etype = d.get("type")
        if not isinstance(etype, str) or not etype or (type_keys is not None
                                                      and etype not in type_keys):
            problems.append("an entity column names a type the memory does not declare")
            continue
        ent: Dict[str, Any] = {"type": etype}
        if isinstance(d.get("role"), str) and d["role"]:
            ent["role"] = d["role"][:40]
        rel = d.get("rel")
        # a relation runs FROM this column's entity type: one declared from another type is
        # dropped like an unknown one (the column stays an entity column)
        if isinstance(rel, str) and rel and (rel_pairs is None or (rel, etype) in rel_pairs):
            ent["rel"] = rel
            ent["to"] = "SUBJECT"
        if isinstance(d.get("when"), dict):
            ent["when"] = {str(k)[:60]: str(v)[:60] for k, v in list(d["when"].items())[:3]}
        spec["entity_columns"][name] = ent

    groups = raw.get("group_columns") or {}
    if isinstance(groups, dict):
        for col, what in groups.items():
            name = lab(col, "a group column", soft=True)
            if name is not None:
                spec["group_columns"][name] = str(what)[:40] if what else "category"
    else:
        problems.append("group_columns must be an object")

    measures_missed = 0
    for m in raw.get("measures") or []:
        if not isinstance(m, dict):
            problems.append("a measure must be an object")
            continue
        out: Dict[str, Any] = {}
        if m.get("columns") == "periods":
            out["columns"] = "periods"
        else:
            name = lab(m.get("column"), "a measure column", soft=True)
            if name is None:
                measures_missed += 1
                continue
            out["column"] = name
        meas = m.get("measure")
        out["measure"] = re.sub(r"[^a-z0-9_]+", "_", str(meas).strip().lower()).strip("_") \
            if isinstance(meas, str) and meas.strip() else None
        out["unit"] = str(m["unit"])[:12] if isinstance(m.get("unit"), str) and m["unit"] else None
        sc = m.get("scale", 1)
        out["scale"] = sc if isinstance(sc, (int, float)) and not isinstance(sc, bool) and sc > 0 else 1
        spec["measures"].append(out)
    spec["measures"] = spec["measures"][:40]

    per = raw.get("period") or {"axis": "document"}
    if not isinstance(per, dict) or per.get("axis") not in MS.AXES:
        problems.append("period.axis is not one of the known axes")
    elif per["axis"] == "column":
        name = lab(per.get("column"), "the period column")
        spec["period"] = {"axis": "column", "column": name} if name else spec["period"]
    elif per["axis"] == "columns":
        dper = det.get("period") or {}
        mn = profile.get("month_numbers")
        if dper.get("axis") == "columns":
            spec["period"] = dict(dper)
        elif mn:
            # month NUMBERS across (a fiscal-year pivot): a time axis with no year in the heading
            spec["period"] = {"axis": "columns", "header_row": mn.get("header_src_row"),
                              "months": mn["count"], "year": "not stated"}
        else:
            problems.append("the model sees period columns the program does not")
    elif per["axis"] == "sheet":
        spec["period"] = {"axis": "sheet", "period": str(per.get("period") or "")[:40]}
    if spec["kind"] == "wide_time_series" and not profile.get("periods") \
            and not profile.get("month_numbers"):
        problems.append("wide_time_series without period columns")

    adm = raw.get("admission") or {}
    if isinstance(adm, dict) and adm.get("top_n_by") is not None:
        name = lab(adm.get("top_n_by"), "the admission column", soft=True)
        n = adm.get("n")
        if name and isinstance(n, int) and not isinstance(n, bool) and n > 0:
            spec["admission"] = {"top_n_by": name, "n": min(n, 500)}
    elif isinstance(adm, dict) and adm.get("all"):
        spec["admission"] = {"all": True}

    if measures_missed and not spec["measures"]:
        # the floor: a spec with NO measure where the model named some is worse than the
        # deterministic one, which keeps its own measures
        problems.append("every measure names a column the table does not have")
    if problems:
        return None, problems
    if dropped:
        _bump("dropped", len(dropped))
        # the note goes FIRST so a full reasons list cannot truncate it away
        spec["reasons"] = ([f"dropped {len(dropped)} item(s) naming no column"] + spec["reasons"])[:4]
    errs = MS.validate_spec(spec)
    if errs:
        return None, errs
    return spec, []


# ── resolve ──────────────────────────────────────────────────────────────────────────────────

def _fallback(det: Dict[str, Any], reason: str, called: bool = False
              ) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    with _LOCK:
        STATS["fallbacks"] += 1
        STATS["last_reason"] = reason
    log.info("table mapper: deterministic spec kept for %s (%s)", det.get("signature"), reason)
    return det, {"source": "deterministic", "called": called, "reason": reason}


def model_name_of(caller: Optional[Callable[[str], str]]) -> str:
    """Which model a caller asks (`claude-code:sonnet`, `local:<id>`), or "model" when unknown."""
    if caller is local_text:
        return _local_model_name()
    return str(getattr(caller, "model_name", None) or "model")


def _hit(cache: Dict[str, Dict[str, Any]], det: Dict[str, Any]
         ) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    _bump("cached")
    hit = cache[det["signature"]]
    return apply_cached(cache, det), {"source": hit["source"], "called": False,
                                      "event_id": hit.get("event_id")}


def _remember_failure(store, key: str, sig: str, model: str, doc_id: Optional[str],
                      reason: str, persist: bool,
                      alive: Optional[Callable[[], bool]] = None) -> None:
    with _LOCK:
        _FAILED[(key, sig)] = time.time()
    if not persist:
        return
    p = {"signature": sig, "prompt_version": PROMPT_VERSION, "model": model,
         "reason": reason[:120], "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    if doc_id:
        p["doc_id"] = doc_id
    try:
        _append_guarded(store, FAILED_KIND, p, alive)
    except DocumentGone:
        pass
    except Exception:  # noqa: BLE001 — the in-process memory still holds it
        log.warning("table mapper: could not record a failed attempt", exc_info=True)


def map_table(store, profile: Dict[str, Any], det: Dict[str, Any],
              caller: Optional[Callable[[str], str]], subject: Optional[str] = None, topo=None,
              cache: Optional[Dict[str, Dict[str, Any]]] = None, force: bool = False,
              memory_key: Optional[str] = None, doc_id: Optional[str] = None,
              may_call: Optional[Callable[[], bool]] = None,
              failed: Optional[Set[Tuple[str, int, str]]] = None,
              alive: Optional[Callable[[], bool]] = None,
              should_continue: Optional[Callable[[], bool]] = None
              ) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """`(spec, info)` for one profiled table whose deterministic spec is `det`.

    A cached mapping (a person's or the model's) is returned with NO call. Otherwise, with a
    `caller`, ONE call is made, its answer validated and appended as a `table_mapping` event
    naming `doc_id`; with no caller or a bad answer the deterministic spec stands. A layout being
    asked by another thread of the same memory is waited for, not asked twice; the cache is re-read
    from the log just before the call. `may_call()` (the budgets) is asked right before a call;
    `alive()` (the document still exists) is checked under the write lock before an event naming
    `doc_id` is appended. `should_continue()` is asked once a model slot is held, right before
    the prompt is sent: False means nothing is sent (the document was redacted or replaced).
    `info`: {source, called, reason?, event_id?}."""
    sig = det["signature"]
    key = memory_key or memory_key_of(store)
    cache = mappings(store) if cache is None else cache
    if sig in cache and not (force and cache[sig]["source"] != "person"):
        return _hit(cache, det)
    if caller is None:
        return _fallback(det, "no model is available")
    if det.get("kind") == "ignore" and profile.get("headerless") and not profile.get("body"):
        return _fallback(det, "nothing to map")
    model = model_name_of(caller)
    with _LOCK:
        t = _FAILED.get((key, sig))
    if t is not None and time.time() - t < RETRY_AFTER:
        return _fallback(det, "a recent call for this layout failed")
    if failed is None:
        failed = failed_keys(store)
    if (sig, PROMPT_VERSION, model) in failed:
        return _fallback(det, "an earlier answer for this layout was unusable (same prompt, "
                              "same model)")

    # ── one asker per (memory, layout) ──
    while True:
        with _LOCK:
            ev = _INFLIGHT.get((key, sig))
            if ev is None:
                mine = _INFLIGHT[(key, sig)] = threading.Event()
                break
        ev.wait(CALL_TIMEOUT + 30)
        fresh = mappings(store)
        cache.update(fresh)
        if sig in fresh:
            return _hit(cache, det)
        return _fallback(det, "another request for this layout gave no answer")
    try:
        fresh = mappings(store)                        # another worker may have answered by now
        cache.update(fresh)
        if sig in fresh and not (force and fresh[sig]["source"] != "person"):
            return _hit(cache, det)
        if may_call is not None and not may_call():
            return _fallback(det, "the model call budget is used up for now")
        prompt = build_prompt(profile, subject, topo)
        _bump("calls")
        try:
            with _SLOTS:
                if should_continue is not None and not should_continue():
                    return _fallback(det, "the document was removed or replaced before the call")
                text = caller(prompt)
            raw = extract_json(text)
        except ModelFailed as exc:
            reason = f"no usable answer: ModelFailed: {str(exc)[:120]}"
            _remember_failure(store, key, sig, model, doc_id, reason, persist=False)
            return _fallback(det, reason, True)
        except ValueError as exc:                      # it answered, and the answer is not JSON
            reason = f"no usable answer: {type(exc).__name__}: {str(exc)[:120]}"
            _remember_failure(store, key, sig, model, doc_id, reason, persist=True,
                              alive=alive)
            return _fallback(det, reason, True)
        except Exception as exc:  # noqa: BLE001 — a caller bug is "no answer", never a failed import
            reason = f"the model call failed: {type(exc).__name__}"
            _remember_failure(store, key, sig, model, doc_id, reason, persist=False)
            return _fallback(det, reason, True)
        spec, problems = normalise_answer(raw, profile, det, topo)
        if spec is None:
            reason = "the answer did not validate: " + "; ".join(problems)[:200]
            _remember_failure(store, key, sig, model, doc_id, reason, persist=True,
                              alive=alive)
            return _fallback(det, reason, True)
        payload = {"signature": sig, "source": "model", "spec": spec, "model": model,
                   "prompt_version": PROMPT_VERSION, "prompt_sha": prompt_sha(prompt),
                   "doc_ids": [doc_id] if doc_id else [],
                   "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
        try:
            eid = _append_guarded(store, KIND, payload, alive)
        except DocumentGone:
            return _fallback(det, "the document was removed while the model answered", True)
        except Exception as exc:  # noqa: BLE001
            return _fallback(det, f"the mapping could not be recorded: {type(exc).__name__}", True)
        cache[sig] = {"spec": spec, "source": "model", "model": model, "event_id": eid}
        return apply_cached(cache, det), {"source": "model", "called": True, "event_id": eid}
    finally:
        with _LOCK:
            _INFLIGHT.pop((key, sig), None)
        mine.set()


def ensure_payload_mappings(store, payload: Dict[str, Any], topo=None, subject: Optional[str] = None,
                            settings: Optional[Dict[str, Any]] = None,
                            caller: Optional[Callable[[str], str]] = None,
                            max_calls: int = MAX_CALLS_PER_IMPORT,
                            memory_key: Optional[str] = None,
                            should_continue: Optional[Callable[[], bool]] = None,
                            alive: Optional[Callable[[], bool]] = None
                            ) -> Dict[str, Any]:
    """Map every unseen signature among a document's stored tables (one call each, at most
    `max_calls` for this document and `MAX_CALLS_PER_WINDOW` for the memory). `{"tables",
    "signatures", "sigs", "calls", "cached", "mapped", "fallbacks": [reason...], "aborted"}`.
    `should_continue()` is asked before every table (a job whose memory went away stops). Never
    raises; with no model it only reports. `caller` overrides the settings (tests, the harness)."""
    report: Dict[str, Any] = {"tables": 0, "signatures": 0, "sigs": [], "calls": 0, "cached": 0,
                              "mapped": [], "fallbacks": [], "aborted": False}
    caller = caller or default_caller(settings)
    key = memory_key or memory_key_of(store)
    doc_id = payload.get("doc_id")
    try:
        cache = mappings(store)
    except Exception:  # noqa: BLE001
        cache = {}
    failed = failed_keys(store) if caller is not None else set()
    import_calls = [0]

    def may_call() -> bool:
        with _LOCK:
            if import_calls[0] >= max_calls:
                return False
            import_calls[0] += 1
        return _take_window(key)

    seen: Dict[str, Dict[str, Any]] = {}
    used: List[str] = []
    for t in payload.get("tables") or []:
        report["tables"] += 1
        if should_continue is not None and not should_continue():
            report["aborted"] = True
            break
        try:
            tab = MS.spec_for_table(t, topo)
        except Exception:  # noqa: BLE001 — a profile bug skips the table, not the import
            report["fallbacks"].append("the table could not be profiled")
            continue
        sig = tab["spec"]["signature"]
        if sig in seen:
            continue
        spec, info = map_table(store, tab["profile"], tab["spec"], caller, subject, topo, cache,
                               memory_key=key, doc_id=doc_id, may_call=may_call, failed=failed,
                               alive=alive, should_continue=should_continue)
        seen[sig] = info
        report["signatures"] += 1
        report["sigs"].append(sig)
        if info.get("called"):
            report["calls"] += 1
        elif info["source"] != "deterministic":
            report["cached"] += 1
            used.append(sig)
        if info["source"] == "model":
            report["mapped"].append(sig)
        elif info.get("reason"):
            report["fallbacks"].append(info["reason"])
    if used and doc_id:
        record_uses(store, doc_id, used, alive)
    return report
