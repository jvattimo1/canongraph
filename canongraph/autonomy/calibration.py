"""Pooled calibration: spot-check answers are about the EXTRACTOR, not the memory.

A person who checked 40 of GLiNER2's `person` findings in one memory has measured GLiNER2 on
people; a fresh memory should not start from zero. But a memory is also its own corpus (a CIM is
not a call transcript), so the pooled evidence is a PRIOR that local answers update, never a
verdict that overrides them.

THE STORE. `<CANONGRAPH_HOME>/calibration.sqlite` — beside the profiles, machine-local, NOT in any
memory's log: it must not replicate over team sync (another machine's person, another corpus) and
must not be re-derived by a rebuild. PRIVACY: it holds only COUNTS' raw material — per answer a
salted memory key, a salted answer key (for idempotence), the extractor, kind, type, verdict and
time. No entity names, no quotes, no proposal ids, no document ids. The memory's own
`spotcheck_answered` events stay the truth for that memory; this is a machine-wide index of them,
re-synced (idempotently) whenever a memory's statistics are read.

THE MODEL (a beta prior with a capped weight). For stratum (extractor, kind, type):

    pooled   R_p, W_p   answers from OTHER memories on this machine
    weight   w = min(1, PRIOR_STRENGTH / (R_p + W_p))      the prior counts as at most
                                                             PRIOR_STRENGTH (default 30) answers
    local    R_l, W_l   this memory's own answers
    posterior  Beta(1 + w·R_p + R_l,  1 + w·W_p + W_l)
    lower      its 5% quantile (one-sided 95%, the same confidence as the Wilson bound)

Promotion needs that lower bound >= the bar AND at least LOCAL_MIN (default 5) local answers — so
every memory still shows the extractor works on ITS documents before writing unseen — and demotion
is on the same posterior. The pooled counts in force are recorded in the transition's `stats`, so
the event log explains every promotion even though the pool itself is not in it.
"""
from __future__ import annotations

import hashlib
import math
import os
import sqlite3
import threading
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, Optional, Tuple

_LOCK = threading.Lock()
FILENAME = "calibration.sqlite"


def prior_strength() -> float:
    try:
        return float(os.getenv("CG_AUTONOMY_PRIOR_STRENGTH", "30"))
    except ValueError:
        return 30.0


def local_min() -> int:
    try:
        return int(os.getenv("CG_AUTONOMY_LOCAL_MIN", "5"))
    except ValueError:
        return 5


def pooling_enabled() -> bool:
    return (os.getenv("CG_AUTONOMY_POOL") or "on").strip().lower() not in ("0", "off", "false")


def _path() -> str:
    from ..profile import canongraph_home
    home = canongraph_home()
    os.makedirs(home, exist_ok=True)
    return os.path.join(home, FILENAME)


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(_path(), timeout=30, isolation_level=None)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("CREATE TABLE IF NOT EXISTS answer (answer_key TEXT PRIMARY KEY, memory_key TEXT "
                 "NOT NULL, extractor TEXT NOT NULL, kind TEXT NOT NULL, type TEXT NOT NULL, "
                 "verdict TEXT NOT NULL, at TEXT)")
    conn.execute("CREATE TABLE IF NOT EXISTS salt (id INTEGER PRIMARY KEY CHECK (id = 1), "
                 "value TEXT NOT NULL)")
    return conn


def _salt(conn) -> str:
    row = conn.execute("SELECT value FROM salt WHERE id = 1").fetchone()
    if row:
        return row[0]
    value = os.urandom(16).hex()
    conn.execute("INSERT OR IGNORE INTO salt (id, value) VALUES (1, ?)", (value,))
    return conn.execute("SELECT value FROM salt WHERE id = 1").fetchone()[0]


def _h(salt: str, *parts: str) -> str:
    return hashlib.sha256("|".join((salt,) + parts).encode("utf-8")).hexdigest()[:24]


def memory_identity(resolved) -> str:
    """A stable identity for a memory on this machine (its data directory, else its name)."""
    return os.path.realpath(resolved.data_dir) if getattr(resolved, "data_dir", None) \
        else f"mem:{getattr(resolved, 'name', '')}"


def sync(memory_id: str, spotcheck_events: Iterable[Dict], extractor: str) -> int:
    """Copy this memory's answers into the machine store (idempotent: one row per answer).
    Returns the number of new rows. Stores no content — see the module docstring."""
    rows = []
    with _LOCK:
        conn = _connect()
        try:
            salt = _salt(conn)
            mkey = _h(salt, "memory", memory_id)
            for ev in spotcheck_events:
                if ev.get("verdict") not in ("right", "wrong", "unsure"):
                    continue
                akey = _h(salt, "answer", memory_id, str(ev.get("proposal_id")))
                rows.append((akey, mkey, ev.get("extractor") or extractor, ev.get("kind") or "",
                             ev.get("type") or "", ev["verdict"],
                             ev.get("answered_at") or datetime.now(timezone.utc).isoformat()))
            before = conn.total_changes
            conn.executemany("INSERT OR IGNORE INTO answer VALUES (?,?,?,?,?,?,?)", rows)
            return conn.total_changes - before
        finally:
            conn.close()


def pooled(memory_id: str, extractor: str) -> Dict[Tuple[str, str], Dict[str, int]]:
    """{(kind, type): {right, wrong, unsure, memories}} from every OTHER memory on the machine."""
    with _LOCK:
        conn = _connect()
        try:
            mkey = _h(_salt(conn), "memory", memory_id)
            out: Dict[Tuple[str, str], Dict[str, Any]] = {}
            for kind, typ, verdict, n, mems in conn.execute(
                    "SELECT kind, type, verdict, COUNT(*), COUNT(DISTINCT memory_key) FROM answer "
                    "WHERE memory_key != ? AND extractor = ? GROUP BY kind, type, verdict",
                    (mkey, extractor)):
                row = out.setdefault((kind, typ), {"right": 0, "wrong": 0, "unsure": 0,
                                                   "memories": 0})
                row[verdict] = row.get(verdict, 0) + int(n)
                row["memories"] = max(row["memories"], int(mems))
            return out
        finally:
            conn.close()


# ── the beta posterior's lower bound ───────────────────────────────────────────────────────

def _betacf(a: float, b: float, x: float) -> float:
    """Continued fraction for the regularized incomplete beta (Numerical Recipes, betacf)."""
    qab, qap, qam = a + b, a + 1.0, a - 1.0
    c, d = 1.0, 1.0 - qab * x / qap
    d = 1.0 / (d if abs(d) > 1e-300 else 1e-300)
    h = d
    for m in range(1, 300):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        d = 1.0 / (d if abs(d) > 1e-300 else 1e-300)
        c = 1.0 + aa / c
        c = c if abs(c) > 1e-300 else 1e-300
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        d = 1.0 / (d if abs(d) > 1e-300 else 1e-300)
        c = 1.0 + aa / c
        c = c if abs(c) > 1e-300 else 1e-300
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < 1e-12:
            break
    return h


def beta_cdf(x: float, a: float, b: float) -> float:
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    lbt = (math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b)
           + a * math.log(x) + b * math.log(1.0 - x))
    bt = math.exp(lbt)
    if x < (a + 1.0) / (a + b + 2.0):
        return bt * _betacf(a, b, x) / a
    return 1.0 - bt * _betacf(b, a, 1.0 - x) / b


def beta_lower(a: float, b: float, q: float = 0.05) -> float:
    """The q-quantile of Beta(a, b), by bisection (60 steps: exact to ~1e-18)."""
    lo, hi = 0.0, 1.0
    for _ in range(60):
        mid = (lo + hi) / 2
        if beta_cdf(mid, a, b) < q:
            lo = mid
        else:
            hi = mid
    return lo


def posterior(local: Dict[str, int], pool: Optional[Dict[str, int]]) -> Dict[str, Any]:
    """The pooled+local posterior for one stratum. `local`/`pool` are {right, wrong} counts."""
    rl, wl = int(local.get("right", 0)), int(local.get("wrong", 0))
    rp, wp = (int((pool or {}).get("right", 0)), int((pool or {}).get("wrong", 0)))
    n_pool = rp + wp
    w = min(1.0, prior_strength() / n_pool) if n_pool else 0.0
    a, b = 1.0 + w * rp + rl, 1.0 + w * wp + wl
    return {"alpha": round(a, 4), "beta": round(b, 4), "pool_weight": round(w, 4),
            "pooled_right": rp, "pooled_wrong": wp, "pooled_memories": (pool or {}).get(
                "memories", 0),
            "effective_n": round(w * n_pool + rl + wl, 2), "mean": round(a / (a + b), 4),
            "lower": beta_lower(a, b)}
