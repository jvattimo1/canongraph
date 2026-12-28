"""The `observation` event: one figure, on one subject, for one period, on one basis.

    {subject_id, measure, period, basis, value, unit, scale, currency,
     source: {doc_id, chunk_id|cell, char_start, char_end, quote, document_version_id},
     doc_as_of, extractor, trust, supersedes, measure_label, period_label, basis_label, part}

`measure` / `period` are the text AS GIVEN ("annual recurring revenue", "Q1 FY27", "LTM"): the
projection derives the canonical slot from them under the fiscal-year start in force and the
document's `doc_as_of` (A5, `slot.py`), and re-derives when a setting changes. `basis` is already
one of BASES (reading cue words needs no setting). `measure_label` / `period_label` /
`basis_label` are display labels: a caller's, else the text as given.

`part` (optional) names the LINE ITEM this figure is one part of, when one source lists the same
subject on several lines (a TSA schedule with two lines for one service; rows that collapse to one
node). Parts of one document version are SIBLINGS: none supersedes or conflicts with another, each
keeps its own row citation, and a sum over the live rows counts each line once (store.readings).

Materialized into the `observation` table (store.py), a pure fold of the log: not a marker
(it carries content), not forces_full_replay (it only ever adds a row and retires earlier rows of
its own slot, a function of the log up to this event), so an incremental apply lands exactly what a
rebuild does. Redaction deletes the events of the document from the log
(`sqlite_log_store.redact_document`) and the full replay it forces drops the rows.
"""
from __future__ import annotations

import math

from ..backends.kinds import KindHandler, register

KIND = "observation"
BASES = ("actual", "budget", "forecast", "target", "pro_forma", "run_rate")


def _text(payload, f, required=True):
    v = payload.get(f)
    if v is None and not required:
        return
    if not isinstance(v, str) or not v.strip():
        raise ValueError(f"observation event requires payload.{f} (a non-empty string)")


def _int(d, f, what):
    v = d.get(f)
    if v is not None and (not isinstance(v, int) or isinstance(v, bool) or v < 0):
        raise ValueError(f"observation {what}.{f} must be a non-negative integer")


def validate_payload(payload) -> None:
    if not isinstance(payload, dict):
        raise ValueError("observation payload must be an object")
    for f in ("subject_id", "measure", "period"):
        _text(payload, f)
    if payload.get("basis") not in BASES:
        raise ValueError(f"observation payload.basis must be one of {BASES}")
    v = payload.get("value")
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        raise ValueError("observation payload.value must be a finite number")
    for f in ("unit", "currency", "doc_as_of", "extractor", "measure_label", "period_label",
              "basis_label", "part"):
        _text(payload, f, required=False)
    scale = payload.get("scale")
    if scale is not None and (isinstance(scale, bool) or not isinstance(scale, (int, float, str))):
        raise ValueError("observation payload.scale must be a number or a string")
    trust = payload.get("trust")
    if trust is not None and (isinstance(trust, bool) or not isinstance(trust, (int, float))
                              or not 0 <= trust <= 1):
        raise ValueError("observation payload.trust must be a number between 0 and 1")
    sup = payload.get("supersedes")
    if sup is not None and (not isinstance(sup, list)
                            or not all(isinstance(x, str) and x for x in sup)):
        raise ValueError("observation payload.supersedes must be a list of doc ids")
    src = payload.get("source")
    if not isinstance(src, dict):
        raise ValueError("observation payload.source is required — a figure without a citation "
                         "is not an observation")
    _text(src, "doc_id")
    for f in ("chunk_id", "cell", "quote", "document_version_id"):
        if src.get(f) is not None and not isinstance(src[f], str):
            raise ValueError(f"observation source.{f} must be a string")
    if not (src.get("quote") or src.get("chunk_id") or src.get("cell")):
        raise ValueError("observation source needs a quote, a chunk_id or a cell")
    _int(src, "char_start", "source")
    _int(src, "char_end", "source")
    if (src.get("char_start") is None) != (src.get("char_end") is None):
        raise ValueError("observation source char_start and char_end go together")
    if src.get("char_start") is not None and src["char_end"] < src["char_start"]:
        raise ValueError("observation source char_end precedes char_start")


def _validate(store, entity_type, entity_key, payload) -> None:
    validate_payload(payload)


def _apply(store, cursor, ev, ctx) -> None:
    import sqlite3
    if not isinstance(cursor, sqlite3.Connection):
        return          # the frozen server backend has no observation projection
    from . import store as _obs
    _obs.apply(store, cursor, ev, ctx)


register(KindHandler(KIND, _validate, is_marker=False, forces_full_replay=False,
                     materializes=True, apply=_apply))
