"""The event kinds the conflicts track adds. All are read off the log (materializes=False) except
the undo marker, which purges at append time like `activity_undone` and forces a full replay."""
from ..backends.kinds import KindHandler, register

# K1: `reopen` sends a disagreement the classification resolved by itself back to the person
RESOLUTIONS = ("pick", "history", "both_valid", "source_outdated", "not_a_conflict", "reopen")


def _str(payload, f, kind):
    v = payload.get(f)
    if not isinstance(v, str) or not v.strip():
        raise ValueError(f"{kind} event requires payload.{f} (a non-empty string)")


def _validate_resolved(store, entity_type, entity_key, payload) -> None:
    """A person's resolution of one conflict. `sides` snapshots which documents stood on which
    side (so reliability folds from this event alone); `pick` names the side kept, `outdated`
    the side declared outdated, `scopes` the scope each side is valid in (both_valid)."""
    if not isinstance(payload, dict):
        raise ValueError("conflict_resolved payload must be an object")
    _str(payload, "conflict_id", "conflict_resolved")
    _str(payload, "actor", "conflict_resolved")
    if payload.get("resolution") not in RESOLUTIONS:
        raise ValueError(f"conflict_resolved resolution must be one of {RESOLUTIONS}")
    sides = payload.get("sides")
    if not isinstance(sides, list) or len(sides) != 2:
        raise ValueError("conflict_resolved payload.sides must list the two sides")
    for k in ("pick", "outdated"):
        if payload.get(k) is not None and payload[k] not in (0, 1):
            raise ValueError(f"conflict_resolved payload.{k} must be 0 or 1")
    if payload["resolution"] == "pick" and payload.get("pick") is None:
        raise ValueError("a 'pick' resolution names the side kept (pick: 0 or 1)")
    if payload["resolution"] == "source_outdated" and payload.get("outdated") is None:
        raise ValueError("a 'source_outdated' resolution names the outdated side (outdated: 0|1)")


def _validate_undone(store, entity_type, entity_key, payload) -> None:
    if not isinstance(payload, dict):
        raise ValueError("conflict_resolution_undone payload must be an object")
    _str(payload, "conflict_id", "conflict_resolution_undone")
    _str(payload, "actor", "conflict_resolution_undone")


def _validate_consistency(store, entity_type, entity_key, payload) -> None:
    if not isinstance(payload, dict):
        raise ValueError("consistency_reported payload must be an object")
    _str(payload, "doc_id", "consistency_reported")
    if not isinstance(payload.get("counts"), dict):
        raise ValueError("consistency_reported payload.counts must be an object")


def _validate_text_scored(store, entity_type, entity_key, payload) -> None:
    """The local model's judgement of one PASSAGE pair (A contradicts / B consistent /
    C unrelated). The answer IS the event: replay never re-asks the model."""
    if not isinstance(payload, dict):
        raise ValueError("text_conflict_scored payload must be an object")
    for f in ("pair_id", "entity_id"):
        _str(payload, f, "text_conflict_scored")
    if not isinstance(payload.get("probs"), dict):
        raise ValueError("text_conflict_scored payload.probs must be an object")
    for side in ("a", "b"):
        s = payload.get(side)
        if not isinstance(s, dict) or not s.get("doc_id"):
            raise ValueError(f"text_conflict_scored payload.{side} must name its doc_id")
    if not isinstance(payload.get("model"), dict) or not payload["model"].get("model_id"):
        raise ValueError("text_conflict_scored requires payload.model.model_id")


def _apply_nothing(store, cursor, ev, ctx) -> None:
    return None


register(KindHandler("conflict_resolved", _validate_resolved, is_marker=False,
                     forces_full_replay=False, materializes=False))
register(KindHandler("conflict_resolution_undone", _validate_undone, is_marker=True,
                     forces_full_replay=True, materializes=True, apply=_apply_nothing))
register(KindHandler("consistency_reported", _validate_consistency, is_marker=False,
                     forces_full_replay=False, materializes=False))
register(KindHandler("text_conflict_scored", _validate_text_scored, is_marker=False,
                     forces_full_replay=False, materializes=False))


# Graph 2.0 K1 / G2: a person's source-authority order for this memory (conflicts/authority.py)
from . import authority as _authority  # noqa: E402

register(KindHandler(_authority.KIND, _authority.validate, is_marker=False,
                     forces_full_replay=False, materializes=False))

# cg168c: whether the conflicts base compares spreadsheet cells, a setting of the project
from . import tables_setting as _tables_setting  # noqa: E402

register(KindHandler(_tables_setting.KIND, _tables_setting.validate, is_marker=False,
                     forces_full_replay=False, materializes=False))
