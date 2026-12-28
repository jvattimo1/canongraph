"""cg161 — the one event kind the briefing adds: `briefing_action`, a person's action on the
Briefing screen. Read off the log by kind (indexed), never materialized, so it changes no
projection and forces no replay.

    caught_up        {as_of, token, at, batch: {arrived: [ids], disagrees: [ids]}}
    caught_up_undo   {token, at}
    later            {line_id, back_at, at, evidence?}   (cg161c: the line's evidence key)
    client_question  {line_id, at}
"""
from ..backends.kinds import KindHandler, register

KIND = "briefing_action"
ACTIONS = ("caught_up", "caught_up_undo", "later", "client_question")


def _str(payload, f):
    v = payload.get(f)
    if not isinstance(v, str) or not v.strip():
        raise ValueError(f"{KIND} event ({payload.get('action')}) requires payload.{f}")


def validate(store, entity_type, entity_key, payload) -> None:
    if not isinstance(payload, dict):
        raise ValueError(f"{KIND} payload must be an object")
    a = payload.get("action")
    if a not in ACTIONS:
        raise ValueError(f"{KIND} action must be one of {ACTIONS}")
    _str(payload, "at")
    if a == "caught_up":
        _str(payload, "as_of")
        _str(payload, "token")
        b = payload.get("batch")
        if not isinstance(b, dict) or not all(isinstance(b.get(k, []), list)
                                              for k in ("arrived", "disagrees")):
            raise ValueError(f"{KIND} caught_up payload.batch must list arrived and disagrees")
    elif a == "caught_up_undo":
        _str(payload, "token")
    elif a == "later":
        _str(payload, "line_id")
        _str(payload, "back_at")
    else:
        _str(payload, "line_id")


register(KindHandler(KIND, validate, is_marker=False, forces_full_replay=False,
                     materializes=False))


# ── cg162 — the judge's record (canongraph/briefing/judge.py) ─────────────────────────────────
# briefing_verdict, read off the log by kind, never materialized:
#   verdict  {key, version, verdict, reason_kind, material, same_thing, same_period_and_basis,
#             question, quote_a, quote_b, doc_ids, conflict_ids, model, at}
#   run      {at, calls, cost, outcome, failed: [[key, version]], judged, reading}
# A redaction deletes every verdict that names the document (backends/sqlite_log_store.py).
VERDICT = "briefing_verdict"
VERDICTS = ("real", "not_a_disagreement", "cant_tell")
REASONS = ("period", "basis", "rounding", "unit", "entity", "newer_version", "other")


def validate_verdict(store, entity_type, entity_key, payload) -> None:
    if not isinstance(payload, dict):
        raise ValueError(f"{VERDICT} payload must be an object")
    a = payload.get("action")
    if a not in ("verdict", "run"):
        raise ValueError(f"{VERDICT} action must be verdict or run")
    _str(payload, "at")
    if a == "verdict":
        _str(payload, "key")
        _str(payload, "version")
        if payload.get("verdict") not in VERDICTS:
            raise ValueError(f"{VERDICT} verdict must be one of {VERDICTS}")
        if payload.get("reason_kind") not in (None,) + REASONS:
            raise ValueError(f"{VERDICT} reason_kind must be one of {REASONS}")
        if not isinstance(payload.get("doc_ids"), list):
            raise ValueError(f"{VERDICT} verdict must list doc_ids")
    else:
        if not isinstance(payload.get("calls"), int) or not isinstance(payload.get("failed"), list):
            raise ValueError(f"{VERDICT} run must count calls and list failures")


register(KindHandler(VERDICT, validate_verdict, is_marker=False, forces_full_replay=False,
                     materializes=False))
