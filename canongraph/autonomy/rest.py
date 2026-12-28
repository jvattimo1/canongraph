"""REST routes for earned autonomy — thin: parse, gate, hand to the modules.

    GET  /api/v1/autonomy                    per-(kind, type) mode, override, spot-check counts,
                                             precision + Wilson lower bound, bar          read
    POST /api/v1/autonomy/override           {kind, type, mode: review|trust|null}       ADMIN
    GET  /api/v1/spotcheck/next?n=5          the engine's next cards                       read
    POST /api/v1/spotcheck/answer            {id, verdict: right|wrong|unsure}            writer
    GET  /api/v1/activity?since=&limit=      the activity feed, newest first               read
    POST /api/v1/activity/undo               {group_id, merge_event_id?}                  writer

`spotcheck/next` is a GET that writes nothing: the sample is a deterministic function of the log,
so serving it needs no "issued" record, and a reader token can look without being able to answer.
An override is ADMIN (like the memory's capture thresholds): `trust` lets a type write unseen.
None of these is an MCP tool — calibration is a person's act, not an agent's.
"""
from __future__ import annotations

import asyncio
from typing import Any, Dict


def _write_guard():
    from ..server import _RestError, _read_only, _require_write_role
    if _read_only():
        raise _RestError(403, "read-only mode (CG_READ_ONLY=1): writes are disabled")
    _require_write_role()


def _bad(exc: Exception):
    from ..server import _RestError
    return _RestError(400, str(exc))


def status(S) -> Dict[str, Any]:
    from . import policy
    from .features import Context
    from .spotcheck import population
    from .trust import resolution_trust
    ctx = Context(S)
    mode_rows = policy.modes(ctx.fold.policy_events)
    from .engine import stat_rows as _stat_rows
    stat_rows = _stat_rows(S, ctx.fold)
    keys = set(mode_rows) | set(stat_rows)
    for e in getattr(S._topo(), "entities", []) or []:
        keys.add(("entity", e.key))
    for r in getattr(S._topo(), "relationships", []) or []:
        keys.add(("relationship", r.key))
    counts: Dict[Any, Dict[str, int]] = {}
    for pid, p in ctx.fold.proposals.items():
        from .features import extractor_of
        key = policy.stratum_of(p.get("change") or {}, extractor_of(p))
        if key is None:
            continue
        keys.add(key)
        c = counts.setdefault(key, {"pending": 0, "tentative": 0, "auto": 0, "agent": 0,
                                    "confirmed": 0, "rejected": 0})
        res = ctx.fold.resolutions.get(pid) or {}
        if res.get("status") == "rejected":
            c["rejected"] += 1
        elif res.get("status") == "accepted":
            c[resolution_trust(ctx.fold, pid) or "confirmed"] += 1
        else:
            c["pending"] += 1
    pop = population(ctx)
    strata = []
    for key in sorted(keys):
        st = policy.state_for(key, mode_rows, stat_rows)
        st["findings"] = counts.get(key, {"pending": 0, "tentative": 0, "auto": 0, "agent": 0,
                                          "confirmed": 0, "rejected": 0})
        st["spotcheck_eligible"] = len(pop.get(key, []))
        st["answers_to_promotion"] = _answers_needed(st)
        strata.append(st)
    from . import calibration
    from .engine import tentative_mode as _tmode
    from . import agent_review as _ar, volume as _vol
    return {"enabled": policy.enabled(), "tentative": _tmode(S, ctx.fold),
            # cg32: the review-volume switches and what they have done
            "volume": {"set_aside": {**_vol.set_aside_mode(ctx.fold),
                                     "count": len(ctx.fold.set_aside)},
                       "known": _vol.known_mode(ctx.fold),
                       "agent_review": _ar.mode(ctx.fold)},
            "bar": policy.bar(), "min_n": policy.min_n(),
            "z": policy.z(), "local_min": calibration.local_min(),
            "prior_strength": calibration.prior_strength(),
            "pooling": calibration.pooling_enabled(), "on_threshold": policy.on_threshold(),
            "default_mode": policy.DEFAULT_MODE, "strata": strata,
            "transitions": [{k: e.get(k) for k in ("kind", "type", "cause", "mode", "previous",
                                                   "override", "stats", "actor", "at",
                                                   "event_id")}
                            for e in ctx.fold.policy_events]}


def _answers_needed(st: Dict) -> int:
    """How many more consecutive `right` answers IN THIS MEMORY would promote this type under the
    pooled+local posterior (0 when it is already `on`)."""
    from . import calibration, policy
    if st["effective"] != policy.EARNING:
        return 0
    right, wrong, n = st.get("right", 0), st.get("wrong", 0), st.get("n", 0)
    pool = {"right": st.get("pooled_right", 0), "wrong": st.get("pooled_wrong", 0)}
    q = policy.quantile()
    for extra in range(0, 1000):
        post = calibration.posterior({"right": right + extra, "wrong": wrong}, pool)
        if n + extra >= calibration.local_min() and post["effective_n"] >= policy.min_n() and \
                calibration.beta_lower(post["alpha"], post["beta"], q) >= policy.bar():
            return extra
    return -1


async def rest_status(request):
    """GET: the policy state. POST {tentative: on|off|auto}: the memory's tentative-tier setting
    (ADMIN, like an override — it decides whether findings enter the graph unseen)."""
    from starlette.responses import JSONResponse
    from .. import server as S
    if request.method == "POST":
        from .engine import set_tentative
        from .engine import set_switch
        S._memory_admin_gate("change the autonomy settings")
        body = await S._rest_body(request)
        switches = {k: body[k] for k in ("set_aside", "known", "agent_review") if k in body}
        if "tentative" not in body and not switches:
            raise S._RestError(400, "name a setting: tentative, set_aside, known or agent_review")
        for k, v in switches.items():
            if v not in ("on", "off"):
                raise S._RestError(400, f"'{k}' must be 'on' or 'off'")
        if "tentative" in body:
            value = body.get("tentative")
            if value not in ("on", "off", "auto"):
                raise S._RestError(400, "'tentative' must be 'on', 'off' or 'auto'")
            await asyncio.to_thread(set_tentative, S, value, S._actor())
        for k, v in switches.items():
            await asyncio.to_thread(set_switch, S, k, v, S._actor())
    return JSONResponse(await asyncio.to_thread(status, S))


async def rest_override(request):
    from starlette.responses import JSONResponse
    from .. import server as S
    from .engine import set_override
    S._memory_admin_gate("change an autonomy override")
    body = await S._rest_body(request)
    kind, typ, mode = body.get("kind"), body.get("type"), body.get("mode")
    if kind not in ("entity", "relationship") or not isinstance(typ, str) or not typ:
        raise S._RestError(400, "'kind' must be entity|relationship and 'type' a type key")
    if mode not in ("review", "trust", None):
        raise S._RestError(400, "'mode' must be 'review', 'trust' or null (clear the override)")
    return JSONResponse(await asyncio.to_thread(set_override, S, kind, typ, mode, S._actor()))


async def rest_spotcheck_next(request):
    from starlette.responses import JSONResponse
    from .. import server as S
    from .spotcheck import next_cards
    n = S._qp_int(request, "n", 5)
    n = max(1, min(int(n), 50))
    cards = await asyncio.to_thread(next_cards, S, n)
    return JSONResponse({"cards": cards, "count": len(cards)})


async def rest_spotcheck_answer(request):
    from starlette.responses import JSONResponse
    from .. import server as S
    from .spotcheck import answer
    _write_guard()
    body = await S._rest_body(request)
    cid, verdict = body.get("id"), body.get("verdict")
    if not isinstance(cid, str) or not cid:
        raise S._RestError(400, "'id' (a card id from /spotcheck/next) is required")
    try:
        out = await asyncio.to_thread(answer, S, cid, verdict, S._actor())
    except ValueError as exc:
        raise _bad(exc)
    return JSONResponse(out)


async def rest_activity(request):
    from starlette.responses import JSONResponse
    from .. import server as S
    from .activity import feed
    q = request.query_params
    since = q.get("since")
    try:
        since = int(since) if since not in (None, "") else None
    except ValueError:
        raise S._RestError(400, "'since' must be an event id (integer)")
    limit = max(1, min(S._qp_int(request, "limit", 50), 500))
    from .. import lastgood
    return JSONResponse(await asyncio.to_thread(
        lastgood.route, S, "activity", (since, limit), lambda: feed(S, since, limit),
        persist=True, building={"entries": [], "head": 0, "count": 0}))


async def rest_activity_undo(request):
    from starlette.responses import JSONResponse
    from .. import server as S
    from .activity import undo
    _write_guard()
    body = await S._rest_body(request)
    gid = body.get("group_id")
    if not isinstance(gid, str) or not gid:
        raise S._RestError(400, "'group_id' is required")
    mid = body.get("merge_event_id")
    if mid is not None and (isinstance(mid, bool) or not isinstance(mid, int)):
        raise S._RestError(400, "'merge_event_id' must be an integer")
    try:
        if mid is not None:
            from .activity import undo_merge   # cg80 review I5: one automatic merge only
            out = await asyncio.to_thread(undo_merge, S, gid, mid, S._actor())
        else:
            out = await asyncio.to_thread(undo, S, gid, S._actor())
    except ValueError as exc:
        raise _bad(exc)
    return JSONResponse(out)


# ── cg32: review volume, groups, agent review ──────────────────────────────────────────────

async def rest_review_volume(request):
    """POST /v1/review/volume — run the review-volume passes now (writer): already-known findings
    become corroboration, zero-value findings are set aside (autonomy/volume.py)."""
    from starlette.responses import JSONResponse
    from .. import server as S
    from .volume import review_volume_pass
    _write_guard()
    return JSONResponse(await asyncio.to_thread(review_volume_pass, S))


async def rest_restore(request):
    """POST /v1/proposals/restore {ids} — a person brings set-aside findings back to Needs you
    (pinned: never set aside again). Writer; an explicit, capped list like every bulk verb."""
    from starlette.responses import JSONResponse
    from .. import server as S
    from .volume import restore
    _write_guard()
    body = await S._rest_body(request)
    ids = S._bulk_ids(body)
    if not ids:
        raise S._RestError(400, "'ids' is required")
    return JSONResponse(await asyncio.to_thread(restore, S, ids, S._actor()))


async def rest_review_groups(request):
    """GET /v1/review/groups?sample=3&kind= — Needs you grouped by (kind, type, document)."""
    from starlette.responses import JSONResponse
    from .. import server as S
    from .groups import groups
    n = max(0, min(S._qp_int(request, "sample", 3), 10))
    limit = max(1, min(S._qp_int(request, "limit", 200), 1000))
    kind = request.query_params.get("kind") or None
    return JSONResponse(await asyncio.to_thread(groups, S, n, 1, limit, kind))


async def rest_agent_review(request):
    """GET /v1/agent-review — the agent reviewer's switch, decisions and audited accuracy."""
    from starlette.responses import JSONResponse
    from .. import server as S
    from .agent_review import status as _st
    return JSONResponse(await asyncio.to_thread(_st, S))


async def rest_agent_audit_next(request):
    """GET /v1/agent-review/audit/next?n=10 — the engine's sample of agent decisions to audit."""
    from starlette.responses import JSONResponse
    from .. import server as S
    from .agent_review import audit_cards
    n = max(1, min(S._qp_int(request, "n", 10), 50))
    cards = await asyncio.to_thread(audit_cards, S, n)
    return JSONResponse({"cards": cards, "count": len(cards)})


async def rest_agent_audit_answer(request):
    """POST /v1/agent-review/audit/answer {id, verdict: right|wrong|unsure} — a person's audit."""
    from starlette.responses import JSONResponse
    from .. import server as S
    from .agent_review import audit_answer
    _write_guard()
    body = await S._rest_body(request)
    iid, verdict = body.get("id"), body.get("verdict")
    if not isinstance(iid, str) or not iid:
        raise S._RestError(400, "'id' (a card id from /agent-review/audit/next) is required")
    try:
        out = await asyncio.to_thread(audit_answer, S, iid, verdict, S._actor())
    except ValueError as exc:
        raise _bad(exc)
    return JSONResponse(out)


def routes():
    from starlette.routing import Route
    return [
        Route("/v1/review/volume", rest_review_volume, methods=["POST"]),
        Route("/v1/proposals/restore", rest_restore, methods=["POST"]),
        Route("/v1/review/groups", rest_review_groups, methods=["GET"]),
        Route("/v1/agent-review", rest_agent_review, methods=["GET"]),
        Route("/v1/agent-review/audit/next", rest_agent_audit_next, methods=["GET"]),
        Route("/v1/agent-review/audit/answer", rest_agent_audit_answer, methods=["POST"]),
        Route("/v1/autonomy", rest_status, methods=["GET", "POST"]),
        Route("/v1/autonomy/override", rest_override, methods=["POST"]),
        Route("/v1/spotcheck/next", rest_spotcheck_next, methods=["GET"]),
        Route("/v1/spotcheck/answer", rest_spotcheck_answer, methods=["POST"]),
        Route("/v1/activity", rest_activity, methods=["GET"]),
        Route("/v1/activity/undo", rest_activity_undo, methods=["POST"]),
    ]
