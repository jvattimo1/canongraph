"""cg92 — a keyword index over the ROWS of every table, so search can find a value that sits in a
spreadsheet row.

A workbook's text holds only the head of each table (the table itself lives in SQL), so most rows
were in no search index at all: on real data rooms 95-99% of table rows could not be found, and a
row's own id ("TSA.SALE.03") did not surface its sheet. This index is one FTS5 row per table row:

    text   the row's cells, joined                       (weight 1.0)
    ctx    the table's title, sheet and column labels    (weight 0.25 — every row of a table shares
                                                          it, so it must not decide the ranking)

It is a projection of the `xt_*` tables and nothing else: `ensure` compares it with the table
catalog and (re)indexes what changed, so it needs no event, no migration and no hook in the
projector, and losing it costs one rebuild. Keyword only — no embeddings, so indexing 25,000 rows
takes a second or two. Rows are returned as cited lines (`Sheet!A49:L49`), beside the passages,
never instead of them.
"""
from __future__ import annotations

import logging
import re
import sqlite3
import threading
import time
from contextlib import contextmanager
from typing import Any, Dict, Iterator, List, Optional, Sequence, Tuple

from .. import bgpriority as _bgp
from . import project
from .project import KIND_COLUMN

_log = logging.getLogger("canongraph.tabular")

FTS = "table_row_index"
META = "table_row_index_meta"
VOCAB = "table_row_index_vocab"
SPANS = "table_row_index_span"     # sql_name -> the index rows it owns, lo..hi
# The index of versions before 24 Dec 2026 could hold a row twice and cannot tell which. It is left to
# those versions (an AI app's connector started before an update keeps writing to it, which is why the
# new one has names of its own) and dropped in the background once the new one is whole.
OLD = ("table_row_fts_vocab", "table_row_fts", "table_row_fts_meta", "table_row_fts_span")
RARE_SHARE = 0.02                 # a word in at most this share of all rows (or 3 rows) is rare
MAX_CELL = 400                    # characters of one cell that are indexed
MAX_ROW = 4000                    # characters of one row that are indexed
ROW_HITS = 3                      # row lines a search reply carries
ROW_CHARS = 320
DROP_ROWS = 4000                  # rows of the earlier index removed in one saved step
SLICE_ROWS = 5000                 # table rows indexed in one saved step
SEARCH_ROWS = 20000               # a search brings the index up to date itself only for this many rows
SEARCH_BUDGET_S = 1.5             # seconds one search may spend bringing the index up to date
BACKGROUND_SLICE_S = 20.0         # seconds of background indexing before the tables are listed again

_WORD = re.compile(r"[A-Za-z0-9]+")
_STOP = frozenset("""a an and are as at be by did do does for from had has have how in is it its of
on or that the their there this to was were what when where which who whose why will with would
per each any all many much total sum count list show give tell me our we they them than then also
into over under about between after before during not no yes if so""".split())


def _has(conn, table: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE name = ?", (table,)).fetchone() is not None


def drop_all(conn) -> None:
    """Drop the whole index, of this version and before. For a PERMANENT removal: taking one
    document's rows out leaves their words in the index's own pages until they happen to be rewritten,
    and rewriting them at once held the project for minutes. It is made again by the next searches."""
    with _step(conn):                     # all of it or none: half an index would pass for a whole one
        for t in (VOCAB, FTS, META, SPANS) + OLD:
            conn.execute(f"DROP TABLE IF EXISTS {t}")


def _drop_old(store) -> None:
    """The index of an earlier version, once this one is whole. Never raises."""
    try:
        with store._lock:
            conn = store._conn
            if conn is not None and conn.in_transaction:
                _OLD_SEEN.discard(id(store))      # not now: asked again by the next search
                return
            if conn is None or not _has(conn, OLD[1]):
                return
        # Emptied a little at a time first: dropping millions of rows in one step held the project, and the
        # next search, for a minute.
        for t in (OLD[1] + "_content", OLD[1] + "_data", OLD[1] + "_docsize"):
            while True:
                with store._lock:
                    conn = store._conn
                    if conn is None or conn.in_transaction:
                        _OLD_SEEN.discard(id(store))
                        return
                    if not _has(conn, t):
                        break
                    with _step(conn):
                        n = conn.execute(f"DELETE FROM {t} WHERE rowid IN (SELECT rowid FROM {t} LIMIT {DROP_ROWS})").rowcount
                if n < DROP_ROWS:
                    break
                time.sleep(0.02)                  # a waiting search goes first
        with store._lock:
            conn = store._conn
            if conn is None or conn.in_transaction:
                _OLD_SEEN.discard(id(store))
                return
            with _step(conn):
                for t in OLD:
                    conn.execute(f"DROP TABLE IF EXISTS {t}")
    except Exception:  # noqa: BLE001 - another program is using it: a later run drops it
        _OLD_SEEN.discard(id(store))      # asked again by the next search
        _log.debug("the earlier table row index could not be dropped", exc_info=True)


def _schema(conn) -> None:
    """Create the index. The caller holds the store's lock and is outside a transaction."""
    def there() -> bool:
        return all(_has(conn, t) for t in (FTS, META, SPANS, VOCAB))
    if there():
        return
    with _step(conn):
        if there():                       # another process made it while this one waited
            return
        for t in (VOCAB, FTS, META, SPANS):
            conn.execute(f"DROP TABLE IF EXISTS {t}")
        conn.execute(f"CREATE VIRTUAL TABLE {FTS} USING fts5("
                     f"text, ctx, sql_name UNINDEXED, row UNINDEXED, tokenize='unicode61')")
        conn.execute(f"CREATE VIRTUAL TABLE {VOCAB} USING fts5vocab({FTS}, 'col')")
        conn.execute(f"CREATE TABLE {META} (sql_name TEXT PRIMARY KEY, table_id TEXT, "
                     f"row_count INTEGER, columns TEXT, last_row INTEGER)")
        conn.execute(f"CREATE TABLE {SPANS} (lo INTEGER PRIMARY KEY, hi INTEGER, sql_name TEXT)")
        conn.execute(f"CREATE INDEX {SPANS}_name ON {SPANS} (sql_name)")


@contextmanager
def _step(conn) -> Iterator[None]:
    """One saved step: all of it or none, and no other process writes in between. (The store's
    connection saves every statement by itself unless a transaction is opened.)"""
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")


def _remove(conn, name: str) -> None:
    """Take one table's rows out, by the index rows it owns: finding them by name would read the
    whole index (seconds on a project with millions of table rows)."""
    for lo, hi in conn.execute(f"SELECT lo, hi FROM {SPANS} WHERE sql_name = ?", (name,)).fetchall():
        conn.execute(f"DELETE FROM {FTS} WHERE rowid BETWEEN ? AND ?", (lo, hi))
    conn.execute(f"DELETE FROM {SPANS} WHERE sql_name = ?", (name,))
    conn.execute(f"DELETE FROM {META} WHERE sql_name = ?", (name,))


def forget_tables(conn, names: Sequence[str]) -> None:
    """The rows of tables that are being dropped leave the index in the same step (`conn` may be
    inside a transaction). They used to stay, whole, until the next search came by."""
    if not names or not _has(conn, SPANS):
        return
    for name in names:
        _remove(conn, name)


def _cell(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v == int(v) and abs(v) < 1e15:
        v = int(v)
    return " ".join(str(v).split())[:MAX_CELL]


def _row_text(values: Sequence[Any]) -> str:
    return " | ".join(x for x in (_cell(v) for v in values) if x)[:MAX_ROW]


def _ctx(t: Dict[str, Any]) -> str:
    labels = [str(c.get("label") or c.get("name") or "") for c in t.get("columns") or []]
    return " ".join(x for x in [str(t.get("title") or ""), str(t.get("sheet") or ""),
                                str(t.get("caption") or "")] + labels if x)[:2000]


def _fingerprint(t: Dict[str, Any]) -> Tuple[str, int, str]:
    import json
    return (str(t.get("table_id") or ""), int(t.get("row_count") or 0),
            json.dumps([c.get("name") for c in t.get("columns") or []]))


DONE = -1                         # META.last_row of a table that is indexed to its end


def _index_slice(conn, name: str, t: Dict[str, Any]) -> bool:
    """Index the next `SLICE_ROWS` rows of one table; True when the table is done. Runs inside
    `_step`: what is already there is read again here, so a table another process is indexing
    is carried on from where it stands, never indexed twice."""
    fp = _fingerprint(t)
    got = conn.execute(f"SELECT table_id, row_count, columns, last_row FROM {META} WHERE sql_name = ?",
                       (name,)).fetchone()
    after, n_before = None, 0
    if got is not None:
        if (str(got[0] or ""), str(got[2] or "")) == (fp[0], fp[2]):
            if int(got[3]) == DONE and int(got[1] or 0) == fp[1]:
                return True
            if int(got[3]) != DONE:
                after, n_before = int(got[3]), int(got[1] or 0)
        if after is None:
            _remove(conn, name)
    cols = [c["name"] for c in t.get("columns") or []]
    rows: List[Any] = []
    if cols and _has(conn, name):
        sel = ", ".join(['"_row"'] + [f'"{c}"' for c in cols])
        frm = f'SELECT {sel} FROM "{name}" WHERE "_row" > ?'
        lim = f' ORDER BY "_row" LIMIT {int(SLICE_ROWS)}'
        args = (after if after is not None else -(1 << 62),)
        try:
            rows = conn.execute(f'{frm} AND ("{KIND_COLUMN}" IS NULL OR "{KIND_COLUMN}" != '
                                f"'section'){lim}", args).fetchall()
        except sqlite3.OperationalError:
            rows = conn.execute(frm + lim, args).fetchall()
    if rows:
        lo = int(conn.execute(f"SELECT COALESCE(MAX(hi), 0) FROM {SPANS} "
                              f"WHERE lo = (SELECT MAX(lo) FROM {SPANS})").fetchone()[0]) + 1
        ctx = _ctx(t)
        conn.executemany(f"INSERT INTO {FTS} (rowid, text, ctx, sql_name, row) VALUES (?,?,?,?,?)",
                         [(lo + i, _row_text(r[1:]), ctx, name, int(r[0])) for i, r in enumerate(rows)])
        conn.execute(f"INSERT INTO {SPANS} VALUES (?,?,?)", (lo, lo + len(rows) - 1, name))
    done = len(rows) < SLICE_ROWS
    # a table with no columns is recorded too, or it would be looked at again on every search
    conn.execute(f"INSERT OR REPLACE INTO {META} VALUES (?,?,?,?,?)",
                 (name, fp[0], fp[1] if done else n_before + len(rows), fp[2],
                  DONE if done else int(rows[-1][0])))
    return done


def ensure(store, budget_s: Optional[float] = None, at_most: Optional[int] = None) -> Dict[str, int]:
    """Bring the index in line with the tables: index new and changed tables, drop the rows of
    tables that are gone. Cheap when nothing changed (two small reads). Never raises: a memory
    that cannot be written right now (another process holds it) is simply searched as it is.

    The work is saved in steps of `SLICE_ROWS` rows, the lock let go between them, so a process
    that ends half way keeps what it did and one very large table neither holds up other searches
    nor outlasts the time limit. With `budget_s` the call stops after about that many seconds,
    smallest tables first, and reports how many tables are still `left`. With `at_most` (a search) a
    larger job than that many rows is not begun here at all: it is `left` to the background."""
    out = {"indexed": 0, "removed": 0}
    if getattr(store, "_conn", None) is None or not hasattr(store, "_lock"):
        return out
    deadline = None if budget_s is None else time.monotonic() + max(0.0, budget_s)
    try:
        with store._lock:
            conn = store._conn
            if conn.in_transaction:       # inside someone's write: the next search does it
                return {**out, "failed": 1}
            project.ensure_schema(conn)
            _schema(conn)
            want = {t["sql_name"]: t for t in project.catalog(conn)}
            have = {r[0]: (str(r[1] or ""), int(r[2] or 0), str(r[3] or "")) if int(r[4]) == DONE else None
                    for r in conn.execute(f"SELECT sql_name, table_id, row_count, columns, last_row FROM {META}")}
            gone = [n for n in have if n not in want]
            todo = [n for n, t in want.items() if have.get(n) != _fingerprint(t)]
            if not gone and not todo:
                return out
            if gone:
                with _step(conn):
                    for name in gone:
                        _remove(conn, name)
            out["removed"] = len(gone)
        todo.sort(key=lambda n: int(want[n].get("row_count") or 0))
        if at_most is not None and sum(int(want[n].get("row_count") or 0) for n in todo) > at_most:
            return {**out, "left": len(todo)}
        i = 0
        while i < len(todo):
            if deadline is not None and time.monotonic() >= deadline:
                break
            _bgp.stand_aside_for_tool()   # the background finisher only: a search never waits here
            if threading.current_thread().name == _FINISHER:
                time.sleep(0.002)         # let a waiting call take the lock
            with store._lock:
                conn, rows = store._conn, 0
                if conn.in_transaction:
                    break
                with _step(conn):         # many small tables share a step; a large one takes several
                    while i < len(todo) and rows < SLICE_ROWS:
                        name = todo[i]
                        rows += min(int(want[name].get("row_count") or 0), SLICE_ROWS) + 1
                        if _index_slice(conn, name, want[name]):
                            out["indexed"] += 1
                            i += 1
                        if deadline is not None and time.monotonic() >= deadline:
                            break
        if i < len(todo):
            out["left"] = len(todo) - i
    except sqlite3.OperationalError:      # another program holds the project, or it is read-only
        out["failed"] = 1
        _log.debug("the table row index could not be updated now", exc_info=True)
    except sqlite3.Error:
        out["failed"] = 1
        _log.warning("the table row index could not be updated: some table rows will not be found by search",
                     exc_info=True)
    return out


_OLD_SEEN: "set[int]" = set()       # open memories already looked at for an earlier index


def _old_left(store) -> bool:
    """Is an earlier version's index still in the file? Asked once per open memory."""
    if id(store) in _OLD_SEEN:
        return False
    _OLD_SEEN.add(id(store))
    try:
        with _reading(store) as conn:
            return _has(conn, OLD[1])
    except sqlite3.Error:
        return False


_FINISHER = "table-row-index"
_FINISHING: "set[int]" = set()
_FINISHING_LOCK = threading.Lock()


def _finish_later(store) -> None:
    """Index what a search had no time for, in the background, once per open memory."""
    key = id(store)
    with _FINISHING_LOCK:
        if key in _FINISHING:
            return
        _FINISHING.add(key)

    def run() -> None:
        try:
            got = ensure(store, budget_s=BACKGROUND_SLICE_S)
            while got.get("left"):
                time.sleep(0.05)          # let a waiting search take the lock
                got = ensure(store, budget_s=BACKGROUND_SLICE_S)
            if not got.get("failed"):
                _drop_old(store)
        finally:
            with _FINISHING_LOCK:
                _FINISHING.discard(key)

    threading.Thread(target=run, name=_FINISHER, daemon=True).start()


# capitals and a number with a space between: a code written without its hyphen, unless the capitals
# are a unit, a currency or a period, or the number is a year
_SPACED = re.compile(r"(?<![\w-])([A-Z]{1,5}) (?!(?:19|20)\d\d\b)(\d{3,8})(?![\w.,%-]*\d|%)\b")
_NOT_CODES = frozenset("FY CY Q H P PP NO USD EUR GBP CHF NOK SEK DKK CAD AUD JPY INR SGD AED PLN CZK ZAR "
                       "TOP AND OR THE IN OF TO BY AT ON FOR VS KM KG MB GB TB KPI A I US UK EU UAE HR IT ARR MRR NRR GRR "
                       "ACV TCV MW GW KW MWH KWH BRL MXN HKD NZD TRY KRW CNY RMB RUB THB MYR IDR EBIT EBITDA FTE FTES "
                       "SQM SQFT SKU SKUS PCT BPS DAY WEEK PAGE ALL ANY ID".split())


def _terms(query: str) -> Tuple[List[str], List[str]]:
    """(phrases, words): an id-like term (letters or digits joined by punctuation, "TSA.SALE.03",
    "INV-2291") is a phrase of its parts; the rest are single content words."""
    phrases, words = [], []
    for m in _SPACED.finditer(str(query or "")):      # "asset HM 4417" is asset HM-4417
        if m.group(1) not in _NOT_CODES:
            phrases.append(f"{m.group(1)} {m.group(2)}".lower())
    for raw in str(query or "").split():
        parts = _WORD.findall(raw)
        if not parts:
            continue
        inner = raw.strip(".,;:!?()[]{}\"'")
        if len(parts) >= 2 and re.search(r"[A-Za-z0-9][._\-/#][A-Za-z0-9]", inner):
            phrases.append(" ".join(p.lower() for p in parts))
            continue
        for p in parts:
            w = p.lower()
            if (len(w) >= 3 or w.isdigit()) and w not in _STOP:
                words.append(w)
    return list(dict.fromkeys(phrases)), list(dict.fromkeys(words))


def _col_letters(rng: Optional[str]) -> Tuple[Optional[str], Optional[str]]:
    m = re.match(r"^([A-Z]+)\d+:([A-Z]+)\d+$", str(rng or ""))
    return (m.group(1), m.group(2)) if m else (None, None)


@contextmanager
def _reading(store) -> Iterator[Any]:
    """A connection to read the index on: this thread's own read connection when the store has
    them, so a search does not queue behind whatever holds the store's lock (a background build
    of the project's pages held it for minutes on a large project); else the shared connection
    under the lock."""
    sess = getattr(store, "read_session", None)
    if sess is not None:
        try:
            cm = sess()
            conn = cm.__enter__()
        except Exception:  # noqa: BLE001 - no reader: the shared connection below
            conn = cm = None
        if conn is not None:
            try:
                yield conn
            finally:
                cm.__exit__(None, None, None)
            return
        if cm is not None:
            cm.__exit__(None, None, None)
    with store._lock:
        yield store._conn


def _tables_state(store) -> Optional[Tuple]:
    """The log and the tables made from it (`_state` without the index's own list)."""
    try:
        sig = store.log_signature()
        with _reading(store) as conn:
            return (sig, *conn.execute("SELECT COUNT(*), MAX(rowid), SUM(row_count) FROM table_catalog").fetchone())
    except Exception:  # noqa: BLE001
        return None


def _state(store) -> Optional[Tuple]:
    """What the index was last seen whole for: the log, the tables made from it and the index's own
    list. While none has moved, a search need not compare every table with it. None: not known."""
    try:
        sig = store.log_signature()
        with _reading(store) as conn:
            return (sig,
                    *conn.execute("SELECT COUNT(*), MAX(rowid), SUM(row_count) FROM table_catalog").fetchone(),
                    *conn.execute(f"SELECT COUNT(*), MAX(rowid) FROM {META} WHERE last_row = {DONE}").fetchone())
    except Exception:  # noqa: BLE001 - no index yet, or a store without a signature
        return None


def words_absent(store, words: Sequence[str]) -> Optional[List[str]]:
    """Those of `words` no indexed row holds in any form ("lorry", "lorries"). None: the index is not whole yet
    (a search brings it up to date), so nothing can be said."""
    state = _state(store)
    if state is None or store.__dict__.get("_row_index_whole") != state:
        return None
    out = []
    try:
        with _reading(store) as conn:
            for w in words:
                parts = _WORD.findall(w)
                if not parts:                       # a script the row index does not split into words
                    return None
                tail = parts[-1]
                stem = f'"{tail[:max(4, len(tail) - 2)]}"*' if tail.isalpha() and len(tail) > 4 else f'"{tail}"'
                match = " AND ".join([f'"{p}"' for p in parts[:-1]] + [stem])
                if not conn.execute(f"SELECT 1 FROM {FTS} WHERE {FTS} MATCH ? LIMIT 1", (match,)).fetchone():
                    out.append(w)
    except sqlite3.Error:
        return None
    return out


def search(store, query: str, k: int = ROW_HITS) -> List[Dict[str, Any]]:
    """The table rows that answer to `query`, best first: [{doc_id, sheet, page, table, row,
    locator, text}]. A row is returned only on real evidence — it holds an id-like term of the
    question whole, or, in its own cells, at least two of the question's RARE words and half of
    all its content words. Common words ("cost", "service", the project's name) are in hundreds
    of rows and name none of them; a table's title and headings are shared by all its rows."""
    phrases, words = _terms(query)
    if not phrases and len(words) < 2:
        return []
    try:
        state = _state(store)
        before = state[:-2] if state else _tables_state(store)      # before the tables are listed
        if state is None or store.__dict__.get("_row_index_whole") != state:
            got = ensure(store, budget_s=SEARCH_BUDGET_S, at_most=SEARCH_ROWS)
            old = _old_left(store)
            if got.get("left") or old:
                _finish_later(store)      # the rows not yet indexed are found by a later search
            elif not got.get("failed"):
                after = _state(store)             # a table added meanwhile was not in the list: not whole
                if after is not None and after[:-2] == before:
                    store._row_index_whole = after
        match = " OR ".join([f'"{p}"' for p in phrases] + [f'"{w}"' for w in words])
        with _reading(store) as conn:
            rows = conn.execute(
                f"SELECT sql_name, row, text, bm25({FTS}, 1.0, 0.25) AS s FROM {FTS} "
                f"WHERE {FTS} MATCH ? ORDER BY s LIMIT 60", (match,)).fetchall()
            if not rows:
                return []
            # only the tables the hits are in: reading all of them (7,000) took longer than the search
            cat = {t["sql_name"]: t for n in dict.fromkeys(r[0] for r in rows)
                   for t in project.catalog_rows(conn, sql_name=n)}
            # the tables' own row counts, kept beside the index: counting the index itself reads
            # all of it (half a second on three million rows, in every search)
            total = conn.execute(f"SELECT SUM(row_count) FROM {META}").fetchone()[0] or 1
            rare_max = max(3, int(total * RARE_SHARE))
            df = {w: 0 for w in words}
            if words:
                marks = ",".join("?" * len(words))
                for term, n in conn.execute(
                        f"SELECT term, doc FROM {VOCAB} WHERE col = 'text' AND term IN ({marks})",
                        words):
                    df[term] = int(n)
            rare = {w for w in words if 0 < df.get(w, 0) <= rare_max}
            picked = []
            lows = [" " + " ".join(w.lower() for w in _WORD.findall(r[2] or "")) + " " for r in rows]
            head_words: Dict[str, set] = {}
            for name, row, text, score in rows:
                # cg103: a question's words that the TABLE's own title, sheet and column labels
                # explain ("monthly cost", "service name") are not expected in the row's cells:
                # the half the row must hold is counted on the rest. Counting them demanded half of ALL the words of
                # a long question from one row, so a row named by two of its own words never came
                # back and only the table's header passage did.
                if name not in head_words:
                    t0 = cat.get(name) or {}
                    head_words[name] = {w.lower() for w in _WORD.findall(_ctx(t0))}
                own = [w for w in words if w not in head_words[name]]
                need = max(2, len(own) // 2)
                low = " " + " ".join(w.lower() for w in _WORD.findall(text or "")) + " "
                got_phrase = [p for p in phrases if f" {p} " in low]
                got_words = [w for w in words if f" {w} " in low]
                got_rare = [w for w in got_words if w in rare]
                enough = len(got_words) >= need and (
                    len(got_rare) >= 2 or (len(rare) == 1 and got_rare and len(got_words) >= 3)
                    # ... or the words it holds are common one by one but name few rows TOGETHER
                    # (cg103: "freight" and "invoices" are each in dozens of rows, in one row
                    # side by side): three or more of them, and at most two rows hold them all
                    or (len(got_words) >= 3 and
                        sum(1 for lo in lows if all(f" {w} " in lo for w in got_words)) <= 2))
                if not got_phrase and not enough:
                    continue
                picked.append((-(3 * len(got_phrase) + len(got_rare)), score, name, int(row), text))
            picked.sort()
            out, src_cache = [], {}
            for _rank, _score, name, row, _text in picked:
                t = cat.get(name)
                if t is None:
                    continue
                if name not in src_cache:
                    try:
                        src_cache[name] = project.source_rows(conn, name)
                    except Exception:  # noqa: BLE001
                        src_cache[name] = {}
                cols = [c for c in t.get("columns") or []]
                vals = conn.execute(f'SELECT * FROM "{name}" WHERE "_row" = ?', (row,)).fetchone()
                if vals is None:
                    continue
                cells = []
                for c, v in zip(cols, vals[1:]):
                    s = _cell(v)
                    if s:
                        cells.append(f"{c.get('label') or c['name']}: {s}")
                a, b = _col_letters(t.get("range"))
                src = src_cache[name].get(row)
                if t.get("sheet") and a and src:
                    loc = f"{t['sheet']}!{a}{src}:{b}{src}"
                elif t.get("sheet"):
                    loc = f"{t['sheet']} row {src or row}"
                else:
                    loc = (f"p.{t['page']} · " if t.get("page") else "") + \
                          f"table \"{str(t.get('title') or name)[:60]}\" row {row}"
                out.append({"doc_id": t["doc_id"], "sheet": t.get("sheet"), "page": t.get("page"),
                            "table": name, "row": row, "locator": loc,
                            "text": " | ".join(cells)})
                # an id from the question found whole may bring k rows; words alone, two
                if len(out) >= (k if _rank <= -3 else min(k, 2)):
                    break
            return out
    except sqlite3.Error:
        _log.debug("table row search failed", exc_info=True)
        return []
