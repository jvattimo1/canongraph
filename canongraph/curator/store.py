"""The curator's machine-local state: its settings and its runs (`curator.sqlite` in the memory's
data directory, beside `extraction_jobs.sqlite`).

Machine-local for the reasons extraction_jobs.py gives: which coding agent is installed and signed
in, the owner's usage budget and when this Mac last ran a curation are facts about THIS machine,
not about the memory's world. Nothing the agent DECIDES lives here — every decision is an
`agent_reviewed` event in the log (autonomy/agent_review.py), attributed, undoable as one run,
audited. A lost file costs the budget meter's history and the health trend, nothing else.
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

FILE = "curator.sqlite"

# Defaults: OFF — the person turns the curator on in Settings (it sends the passages it reads to
# the agent's provider through their own subscription). Budgets are per run and per day.
DEFAULTS: Dict[str, Any] = {
    "enabled": False,
    "agent": "claude-code",          # claude-code | codex
    "model": "",                     # "" = the curation default (Claude: sonnet; Codex: its own)
    "max_items": 300,                # per run
    "max_minutes": 30,               # per run
    "daily_items": 1000,
    "daily_minutes": 120,
    "after_import": True,            # start a run when an import settles
    "when_idle": True,               # … or when the Mac has been idle this long
    "idle_minutes": 10,
    "overnight": True,               # … or overnight (local time)
    "night_start": 22,
    "night_end": 7,
    "require_ac": True,              # never on battery
    # Graph 2.0 L2 — the LINKING pass (canongraph/linking.py): Claude proposes typed relations for
    # lone spine nodes from quoted passages, a cheaper verifier checks each quote. Same consent
    # (the curator's switch), same item/minute budgets, plus a dollar cap (Claude Code's own cost
    # report; on a subscription it is the notional API price of the calls).
    "linking": True,
    "verify_model": "",              # "" = the verifier default (Claude: haiku)
    "daily_usd": 10,                 # linking + re-verification, per 24 h
    # Graph 2.0 P1 -- prose -> cited deal EVENT records (canongraph/prose_events.py); same consent,
    # same dollar cap; only for memories whose topology declares an event schema.
    "events": True,
}
INT_KEYS = ("max_items", "max_minutes", "daily_items", "daily_minutes", "idle_minutes",
            "night_start", "night_end", "daily_usd")
BOOL_KEYS = ("enabled", "after_import", "when_idle", "overnight", "require_ac", "linking", "events")
BOUNDS = {"max_items": (10, 5000), "max_minutes": (2, 240), "daily_items": (10, 20000),
          "daily_minutes": (5, 1440), "idle_minutes": (1, 240), "night_start": (0, 23),
          "night_end": (0, 23), "daily_usd": (0, 1000)}

_LOCK = threading.Lock()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def validate(patch: Dict[str, Any]) -> Dict[str, Any]:
    """A settings patch, checked: unknown keys and out-of-range values are refused, never coerced
    silently into something the person did not choose."""
    if not isinstance(patch, dict):
        raise ValueError("settings must be an object")
    out: Dict[str, Any] = {}
    for k, v in patch.items():
        if k in BOOL_KEYS:
            if not isinstance(v, bool):
                raise ValueError(f"{k} must be true or false")
            out[k] = v
        elif k in INT_KEYS:
            if isinstance(v, bool) or not isinstance(v, (int, float)) or int(v) != v:
                raise ValueError(f"{k} must be a whole number")
            lo, hi = BOUNDS[k]
            if not lo <= int(v) <= hi:
                raise ValueError(f"{k} must be between {lo} and {hi}")
            out[k] = int(v)
        elif k == "agent":
            if v not in ("claude-code", "codex"):
                raise ValueError("agent must be claude-code or codex")
            out[k] = v
        elif k in ("model", "verify_model"):
            v = str(v or "").strip()
            if len(v) > 80 or any(c in v for c in "\n\r\0 "):
                raise ValueError("model must be a short model name or alias")
            out[k] = v
        else:
            raise ValueError(f"unknown setting {k!r}")
    return out


class CuratorStore:
    def __init__(self, data_dir: Optional[str]):
        self.path = os.path.join(data_dir, FILE) if data_dir else None

    def _conn(self) -> Optional[sqlite3.Connection]:
        if not self.path:
            return None
        c = sqlite3.connect(self.path, timeout=30)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("CREATE TABLE IF NOT EXISTS setting (key TEXT PRIMARY KEY, value TEXT)")
        c.execute("CREATE TABLE IF NOT EXISTS run (run_id TEXT PRIMARY KEY, started_at TEXT, "
                  "ended_at TEXT, trigger TEXT, agent TEXT, model TEXT, status TEXT, "
                  "budget_items INTEGER, budget_minutes INTEGER, target INTEGER, pid INTEGER, "
                  "reviewed INTEGER DEFAULT 0, summary TEXT, usage TEXT, health_before TEXT, "
                  "health_after TEXT, tier1 TEXT, error TEXT)")
        c.execute("CREATE TABLE IF NOT EXISTS marker (key TEXT PRIMARY KEY, value TEXT, at TEXT)")
        # L2: what the linker / verifier already answered for an input (node + evidence hash +
        # prompt version + model): a re-run asks nothing twice. Machine-local like the budget —
        # every write it led to is an event in the log; losing this file costs only re-asking.
        c.execute("CREATE TABLE IF NOT EXISTS link_cache (key TEXT PRIMARY KEY, kind TEXT, "
                  "subject TEXT, value TEXT, at TEXT)")
        # L2 fix round 1 (I3): the linking pass's dollars, one row per call, written BEFORE the call
        # (a reservation at an estimate) and settled to the reported cost after it. Every process
        # on this memory reads and writes it inside one IMMEDIATE transaction, so the day's cap
        # holds across processes, threads and crashes (a killed call's reservation still counts).
        c.execute("CREATE TABLE IF NOT EXISTS spend (id INTEGER PRIMARY KEY AUTOINCREMENT, "
                  "run_id TEXT, at TEXT, usd REAL, state TEXT)")
        return c

    # ── settings ──
    def settings(self) -> Dict[str, Any]:
        out = dict(DEFAULTS)
        c = self._conn()
        if c is None:
            return out
        with c:
            for r in c.execute("SELECT key, value FROM setting"):
                try:
                    v = json.loads(r["value"])
                except ValueError:
                    continue
                if r["key"] in DEFAULTS:
                    out[r["key"]] = v
        c.close()
        return out

    def set_settings(self, patch: Dict[str, Any]) -> Dict[str, Any]:
        clean = validate(patch)
        c = self._conn()
        if c is None:
            raise ValueError("this memory has no data directory")
        with _LOCK, c:
            for k, v in clean.items():
                c.execute("INSERT INTO setting(key, value) VALUES(?, ?) ON CONFLICT(key) DO "
                          "UPDATE SET value = excluded.value", (k, json.dumps(v)))
        c.close()
        return self.settings()

    # ── markers (an import settled; the last schema review) ──
    def mark(self, key: str, value: Any = None) -> None:
        c = self._conn()
        if c is None:
            return
        with _LOCK, c:
            c.execute("INSERT INTO marker(key, value, at) VALUES(?, ?, ?) ON CONFLICT(key) DO "
                      "UPDATE SET value = excluded.value, at = excluded.at",
                      (key, json.dumps(value), _now().isoformat()))
        c.close()

    def marker(self, key: str) -> Optional[Dict[str, Any]]:
        c = self._conn()
        if c is None:
            return None
        with c:
            r = c.execute("SELECT value, at FROM marker WHERE key = ?", (key,)).fetchone()
        c.close()
        if not r:
            return None
        try:
            return {"value": json.loads(r["value"]), "at": r["at"]}
        except ValueError:
            return {"value": None, "at": r["at"]}

    # ── the linking cache (L2) ──
    def cache_get(self, key: str) -> Optional[Any]:
        c = self._conn()
        if c is None:
            return None
        with c:
            r = c.execute("SELECT value FROM link_cache WHERE key = ?", (key,)).fetchone()
        c.close()
        if not r:
            return None
        try:
            return json.loads(r["value"])
        except ValueError:
            return None

    def cache_put(self, key: str, kind: str, subject: str, value: Any) -> None:
        c = self._conn()
        if c is None:
            return
        with _LOCK, c:
            c.execute("INSERT INTO link_cache(key, kind, subject, value, at) VALUES(?, ?, ?, ?, ?) "
                      "ON CONFLICT(key) DO UPDATE SET value = excluded.value, at = excluded.at",
                      (key, kind, subject, json.dumps(value), _now().isoformat()))
        c.close()

    def cache_subjects(self, kind: str) -> Dict[str, Any]:
        """{subject: latest value} of one kind (the nodes / facts already handled)."""
        c = self._conn()
        if c is None:
            return {}
        with c:
            rows = c.execute("SELECT subject, value FROM link_cache WHERE kind = ? ORDER BY at",
                             (kind,)).fetchall()
        c.close()
        out: Dict[str, Any] = {}
        for r in rows:
            try:
                out[r["subject"]] = json.loads(r["value"])
            except ValueError:
                continue
        return out

    # ── runs ──
    def add_run(self, row: Dict[str, Any]) -> None:
        c = self._conn()
        if c is None:
            return
        cols = ("run_id", "started_at", "trigger", "agent", "model", "status", "budget_items",
                "budget_minutes", "target", "pid", "health_before", "tier1")
        vals = [json.dumps(row[k]) if k in ("health_before", "tier1") and row.get(k) is not None
                else row.get(k) for k in cols]
        with _LOCK, c:
            c.execute(f"INSERT INTO run({', '.join(cols)}) VALUES({', '.join('?' for _ in cols)})",
                      vals)
        c.close()

    def update_run(self, run_id: str, **fields) -> None:
        c = self._conn()
        if c is None or not fields:
            return
        sets, vals = [], []
        for k, v in fields.items():
            if k not in ("ended_at", "status", "pid", "reviewed", "summary", "usage",
                         "health_after", "error", "target", "health_before", "tier1"):
                raise ValueError(k)
            sets.append(f"{k} = ?")
            vals.append(json.dumps(v) if k in ("summary", "usage", "health_after", "health_before", "tier1")
                        and v is not None
                        else v)
        with _LOCK, c:
            c.execute(f"UPDATE run SET {', '.join(sets)} WHERE run_id = ?", vals + [run_id])
        c.close()

    def runs(self, limit: int = 20) -> List[Dict[str, Any]]:
        c = self._conn()
        if c is None:
            return []
        with c:
            rows = c.execute("SELECT * FROM run ORDER BY started_at DESC LIMIT ?",
                             (int(limit),)).fetchall()
        c.close()
        out = []
        for r in rows:
            d = dict(r)
            for k in ("summary", "usage", "health_before", "health_after", "tier1"):
                if d.get(k):
                    try:
                        d[k] = json.loads(d[k])
                    except ValueError:
                        d[k] = None
            out.append(d)
        return out

    def run(self, run_id: str) -> Optional[Dict[str, Any]]:
        return next((r for r in self.runs(500) if r["run_id"] == run_id), None)

    def active(self) -> Optional[Dict[str, Any]]:
        return next((r for r in self.runs(10) if r.get("status") in ("starting", "running")),
                    None)

    # ── the dollar ledger (I3) ──
    def reserve_spend(self, run_id: str, est: float, daily_cap: float) -> Optional[int]:
        """Reserve `est` dollars for one call of `run_id` if the day (every process's runs and
        ledger rows) is still under `daily_cap`; the reservation id, or None when spent."""
        c = self._conn()
        if c is None:
            return None
        try:
            c.commit()
            c.isolation_level = None
            from .. import writegate
            writegate.check()                         # cg290
            c.execute("BEGIN IMMEDIATE")              # the cross-process write lock
            try:
                if self._used(c)["usd"] >= float(daily_cap):
                    c.execute("ROLLBACK")
                    return None
                now = _now()
                c.execute("DELETE FROM spend WHERE at < ?",
                          ((now - timedelta(days=7)).isoformat(),))
                cur = c.execute("INSERT INTO spend(run_id, at, usd, state) VALUES(?, ?, ?, "
                                "'reserved')", (run_id, now.isoformat(), float(est)))
                c.execute("COMMIT")
                return int(cur.lastrowid)
            except Exception:
                c.execute("ROLLBACK")
                raise
        finally:
            c.close()

    def settle_spend(self, sid: int, usd: float) -> None:
        """Replace a reservation with what the call cost (0 for a call that reported nothing)."""
        c = self._conn()
        if c is None:
            return
        with _LOCK, c:
            c.execute("UPDATE spend SET usd = ?, state = 'spent' WHERE id = ?", (float(usd), sid))
        c.close()

    def used_today(self) -> Dict[str, Any]:
        """Items reviewed and minutes spent in the last 24 hours (the budget meter)."""
        c = self._conn()
        if c is None:
            return {"items": 0, "minutes": 0.0, "tokens": 0, "usd": 0.0}
        try:
            return self._used(c)
        finally:
            c.close()

    def _used(self, c: sqlite3.Connection) -> Dict[str, Any]:
        """used_today on an open connection (inside reserve_spend's transaction). A run's dollars
        are the larger of its row's reported total and its ledger rows (the row is written when a
        run ends; the ledger per call — a curation run's total includes its linking ledger), and
        ledger rows of runs with no row count by their own time."""
        since = _now() - timedelta(hours=24)
        items, minutes, tokens, usd = 0, 0.0, 0, 0.0
        ledger: Dict[str, float] = {}
        ledger_recent: Dict[str, float] = {}
        for r in c.execute("SELECT run_id, at, usd FROM spend"):
            ledger[r["run_id"]] = ledger.get(r["run_id"], 0.0) + float(r["usd"] or 0.0)
            try:
                if datetime.fromisoformat(r["at"]) >= since:
                    ledger_recent[r["run_id"]] = ledger_recent.get(r["run_id"], 0.0) + \
                        float(r["usd"] or 0.0)
            except (TypeError, ValueError):
                continue
        rows = []
        for r in c.execute("SELECT * FROM run ORDER BY started_at DESC LIMIT 500").fetchall():
            d = dict(r)
            try:
                d["usage"] = json.loads(d["usage"]) if d.get("usage") else None
            except ValueError:
                d["usage"] = None
            rows.append(d)
        seen = set()
        for r in rows:
            try:
                st = datetime.fromisoformat(r["started_at"])
            except (TypeError, ValueError):
                continue
            if st < since:
                continue
            seen.add(r["run_id"])
            items += int(r.get("reviewed") or 0)
            end = r.get("ended_at")
            try:
                en = datetime.fromisoformat(end) if end else _now()
            except ValueError:
                en = _now()
            minutes += max(0.0, (en - st).total_seconds() / 60.0)
            u = r.get("usage") or {}
            tokens += int(u.get("input_tokens") or 0) + int(u.get("output_tokens") or 0) + \
                int(u.get("cache_read_input_tokens") or 0) + \
                int(u.get("cache_creation_input_tokens") or 0)
            usd += max(float(u.get("total_cost_usd") or 0.0), ledger.get(r["run_id"], 0.0))
        usd += sum(v for k, v in ledger_recent.items() if k not in seen)
        return {"items": items, "minutes": round(minutes, 1), "tokens": tokens,
                "usd": round(usd, 4)}
