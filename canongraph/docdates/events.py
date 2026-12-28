"""The `document_dated` event: a document's "as of" date, as the resolver found it at ingest or
as a person corrected it.

    {doc_id, actor: "resolver" | <person>, document_version_id?,
     date: {label, display, from_month, to_month, precision, day?, fiscal?, basis, evidence?,
            corroborated_by?, note?, candidates?, resolver?} | null,
     meta?: {created?, modified?},          # the file's own stamps, as read at ingest
     fiscal_year?: {start_month: 1..12, evidence} | null,   # the resolver: the fiscal year the
                                            # text states ("fiscal year ending 31 March"), cg27
     revert?: true,                         # a person: go back to the resolver's date
     at?: iso timestamp}                    # a person's correction: when

WHY AN EVENT (and not extraction_meta): the file's metadata is only readable at ingest, from the
bytes, so what the resolver saw has to be RECORDED for replay to reproduce it — and a person's
correction must be a first-class, attributed, replayable fact. `document` payloads stay
byte-identical (their idem_key hashes the payload, which team-sync dedup depends on).

materializes=False / apply=None, like `verification` and the conflicts kinds: nothing is written
row by row; `fold` reads these straight off the log, so replay and incremental apply agree by
construction. Not a marker (it carries content). No full replay: it folds no prior state.

`fiscal_year_set` (cg27) — a person sets the memory's fiscal-year start month, or clears it back
to automatic (`start_month: null`):

    {start_month: 1..12 | null, actor, basis: "user", at?}

Read off the log by `docdates.fiscal` (the latest one wins; materializes=False, like
`autonomy_setting`). An INFERRED start is not a separate event: it rides the `document_dated`
event of the version that states it (`fiscal_year`), so it is recorded in the same batch, replays
without re-reading the text, ends with a new version and is purged with the document on
redaction.
"""
from __future__ import annotations

from ..backends.kinds import KindHandler, register
from .parse import PRECISIONS

KIND = "document_dated"
FISCAL_KIND = "fiscal_year_set"


def _valid_month(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and 1 <= v <= 12


def _validate(store, entity_type, entity_key, payload) -> None:
    if not isinstance(payload, dict):
        raise ValueError("document_dated payload must be an object")
    for f in ("doc_id", "actor"):
        v = payload.get(f)
        if not isinstance(v, str) or not v.strip():
            raise ValueError(f"document_dated event requires payload.{f} (a non-empty string)")
    if "fiscal_year" in payload and payload["fiscal_year"] is not None:
        fy = payload["fiscal_year"]
        if not isinstance(fy, dict) or not _valid_month(fy.get("start_month")):
            raise ValueError("document_dated payload.fiscal_year must be null or "
                             "{start_month: 1..12, evidence}")
    if payload.get("revert"):
        return
    d = payload.get("date")
    if d is None:
        return                                  # the resolver found nothing: "undated" is a fact
    if not isinstance(d, dict):
        raise ValueError("document_dated payload.date must be an object or null")
    for f in ("from_month", "to_month"):
        v = d.get(f)
        if not isinstance(v, int) or isinstance(v, bool) or v < 0:
            raise ValueError(f"document_dated payload.date.{f} must be a non-negative integer")
    if d["to_month"] < d["from_month"]:
        raise ValueError("document_dated payload.date.to_month precedes from_month")
    if d.get("precision") not in PRECISIONS:
        raise ValueError(f"document_dated payload.date.precision must be one of {PRECISIONS}")
    if not isinstance(d.get("basis"), str) or not d["basis"]:
        raise ValueError("document_dated payload.date.basis must name where the date came from")


register(KindHandler(KIND, _validate, is_marker=False, forces_full_replay=False,
                     materializes=False))


def _validate_fiscal(store, entity_type, entity_key, payload) -> None:
    if not isinstance(payload, dict):
        raise ValueError("fiscal_year_set payload must be an object")
    v = payload.get("actor")
    if not isinstance(v, str) or not v.strip():
        raise ValueError("fiscal_year_set event requires payload.actor (a non-empty string)")
    if payload.get("basis") != "user":
        raise ValueError("fiscal_year_set payload.basis must be 'user' (an inferred start rides "
                         "the document_dated event)")
    sm = payload.get("start_month")
    if sm is not None and not _valid_month(sm):
        raise ValueError("fiscal_year_set payload.start_month must be 1..12 or null (automatic)")


register(KindHandler(FISCAL_KIND, _validate_fiscal, is_marker=False, forces_full_replay=False,
                     materializes=False))
