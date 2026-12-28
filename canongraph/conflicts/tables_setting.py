"""cg168c: whether the conflicts base compares spreadsheet cells (table matching) is a setting of
the PROJECT, stored in its log like the source-authority order and read by every process (the
app, the worker, an AI app's own server). Before this it was an environment variable each process
read for itself, so a process started without it saved a base with tables and the app then read
that file.

What makes a saved base valid includes this value: a base records the value it was built with
(`base["tables"]`) and `service` refuses a base whose value differs from the one in force now (the
desktop asks for the rebuild behind the request; elsewhere the next read builds).

With tables off, a person's decisions on table findings stay in the log, inert: a finding's id is
stable, so they attach again when tables are switched back on.
"""
from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import Any, Dict, Optional

KIND = "conflict_tables_set"

# THE DEFAULT, in one place. False since 2 Dec 2026 (the owner's decision): table matching is OFF
# for a project that has never set it. On the real 1,493-document project about 209 of 232
# candidates came from tables and 1 of 86 judged was confirmed; off builds in about 70% of the
# time and holds a fifth of the findings. A project can switch it on (`apply`); a person's earlier
# decisions on table findings stay in the log and attach again when it is on.
DEFAULT_TABLES_ON = False

_OFF = ("0", "off", "false", "no")


def validate(store, entity_type, entity_key, payload) -> None:
    if not isinstance(payload, dict):
        raise ValueError(f"{KIND} payload must be an object")
    a = payload.get("actor")
    if not isinstance(a, str) or not a.strip():
        raise ValueError(f"{KIND} requires payload.actor (a non-empty string)")
    if not isinstance(payload.get("tables"), bool):
        raise ValueError(f"{KIND} payload.tables must be true or false")


def set_event(on: bool, actor: str) -> Dict[str, Any]:
    p = {"actor": actor, "at": datetime.now(timezone.utc).isoformat(), "tables": bool(on)}
    validate(None, None, None, p)
    return {"kind": KIND, "actor": actor, "payload": p}


def stored(store) -> Optional[bool]:
    """The project's own choice (the latest event), or None when it never made one."""
    import json
    try:
        rows = store.query("SELECT payload FROM event_log WHERE kind = %s "
                           "ORDER BY event_id DESC LIMIT 1", (KIND,))
        p = rows[0]["payload"] if rows else None
        if isinstance(p, (str, bytes, bytearray)):
            p = json.loads(p)
    except Exception:  # noqa: BLE001 - a store without the SQL surface
        ev = [e for e in store.read_events() if e["kind"] == KIND]
        p = ev[-1]["payload"] if ev else None
    if not isinstance(p, dict) or not isinstance(p.get("tables"), bool):
        return None
    return p["tables"]


def default_on() -> bool:
    """The default in force. `CG_CONFLICTS_TABLES_DEFAULT` exists for the test suite and the
    sealed gates only (they were written with table matching on and still exercise it); the
    product default is `DEFAULT_TABLES_ON`."""
    v = (os.getenv("CG_CONFLICTS_TABLES_DEFAULT") or "").strip().lower()
    if not v:
        return DEFAULT_TABLES_ON
    return v not in _OFF


def env_override() -> Optional[bool]:
    """`CG_CONFLICTS_TABLES`, only for tests and gates: it wins over the project's setting."""
    v = (os.getenv("CG_CONFLICTS_TABLES") or "").strip().lower()
    if not v:
        return None
    return v not in _OFF


def effective(store=None) -> bool:
    """Table matching as it stands: the environment override, else the project's setting, else
    the default."""
    e = env_override()
    if e is not None:
        return e
    if store is not None:
        try:
            s = stored(store)
        except Exception:  # noqa: BLE001 - no setting is readable: the default
            s = None
        if s is not None:
            return s
    return default_on()


def describe(store) -> Dict[str, Any]:
    e, s = env_override(), None
    try:
        s = stored(store)
    except Exception:  # noqa: BLE001
        pass
    return {"tables": effective(store), "default": default_on(),
            "source": "environment" if e is not None else "project" if s is not None else "default"}


def apply(S, on: bool, actor: str) -> Dict[str, Any]:
    """A person's change: one event in the log (none when the project already chose that value,
    so no saved base is refused for nothing)."""
    s = S._store()
    if stored(s) is not on:
        from ..autonomy.engine import append_log_only
        append_log_only(S, [set_event(on, actor)])
    return describe(s)


async def rest_settings(request):
    """GET /api/v1/conflicts/settings -> {tables, default, source}. POST {tables: true|false}.
    ADMIN, like the source authority: it changes which findings exist."""
    import asyncio
    from starlette.responses import JSONResponse
    from .. import server as S
    if request.method == "POST":
        S._memory_admin_gate("change what Conflicts compares")
        body = await S._rest_body(request)
        if not isinstance(body.get("tables"), bool):
            raise S._RestError(400, "'tables' (true or false) is required")
        out = await asyncio.to_thread(apply, S, body["tables"], S._actor() or "user")
        return JSONResponse(out)
    return JSONResponse(await asyncio.to_thread(lambda: describe(S._store())))
