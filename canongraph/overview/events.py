"""cg167 — the Overview's one event kind: `overview_fact`. Read off the log by kind (indexed), never
materialized, so it changes no projection and forces no replay.

    answers  {doc_id, version, layout, model, at, asked: [question ids], answers: [...],
              dropped: {reason: n}, doc_ids: [doc_id]}
             what Claude said one key document states, after the quote check, at one evidence
             version (factsheet.evidence_version). Asked once per version.
    summary  {version, model, at, sentences: [{text, facts}], dropped, doc_ids: [...]}
             the "what this is" paragraph, written from the answered facts only
    run      {at, calls, cost, outcome, failed, characters, documents}
             contentless: what one build spent

    layout   {at, ops: [...]}  what the person did to the page: add, rename, hide, move tabs and
             blocks, a note's text, a question's text, "restore the default layout" (no doc_ids)
    answer   {block_id, qhash, doc_id, version, shape, items, dropped, at, doc_ids}
             what Claude said one key document states in answer to a person's own question
    correction / correction_undo  {slot, value, note, original, at, doc_ids: [source document]}
             a person's correction of a fact; goes with its source document
    pin  {doc_id, pinned, at, doc_ids: [doc_id]}   a person's pin or unpin of a key document
    opportunities_keep / opportunities_discard  {at, doc_ids: []}   the person's answer to the draft
    proposal  {pid, by, summary, op, at, doc_ids: []} / proposal_answer {pid, approved, at}
             a change an AI app proposed to the page, and the person's answer
    date_add / date_edit / date_remove / date_accept / date_dismiss / date_source   (cg188, dates.py)
             the person's timeline; only `date_source` names a document, so a redaction removes the
             pointer and the date and its label stay
    subject_set  {name | null, aliases, doc_ids: []}   cg201: the company the project is about
    doc_about    {doc_id, about: subject | other | null, company?, doc_ids: [doc_id] | []}
             the person's word on which company a document is about
    opportunities / opportunities_edit  {at, points, version, doc_ids}
             the app's AI opportunities and risks, written only on request, and the person's edits
    carried  {cid, family, items: {counts by kind}, reason, at, doc_ids: []}   cg373: the one marker of a new project's
             look at "set up like the last one of its kind" (reason: applied | no_source | own | walled | sample;
             it names no project); `carry_undo {cid}` takes an applied one back.
             The events it wrote (layout, measure_hide) carry `carried: cid`; once undone
             they no longer count (personal.without_undone).

A redaction deletes every `overview_fact` whose `doc_ids` name the document
(backends/sqlite_log_store.py; a purge does the same through `forget_docs`, called by
canongraph/forgetting.py), so no stored answer, summary, correction or analysis quoting it survives.
"""
from ..backends.kinds import KindHandler, register

KIND = "overview_fact"
ACTIONS = ("answers", "summary", "run",
           # cg170: what the person did to the page (no document words unless a correction's
           # quote, which names its document in doc_ids), and the answers/analyses built on facts
           "layout", "answer", "correction", "correction_undo", "opportunities", "opportunities_edit",
           # cg174: a pinned (or unpinned) key document, the person's keep / discard of the
           # AI analysis, and a change an AI app proposed with the person's answer to it
           "pin", "opportunities_keep", "opportunities_discard", "proposal", "proposal_answer",
           # cg186b: a table column the person leaves out of the Locations (names its document)
           "sites_exclude",
           # cg185b: the statement the P&L is read from, as the person chose it (names its document)
           "pnl_source",
           # cg188: the person's own timeline (its words are theirs and carry no document), the
           # pointer from a date to its source document (the only one that names it), and what the
           # person did with a date found in the documents
           "date_add", "date_edit", "date_remove", "date_source", "date_accept", "date_dismiss",
           # cg201: the company the project is about (the person's own word, no document), and the
           # person's word on which company one document is about (names its document)
           "subject_set", "doc_about",
           # cg227: a key measure the person says is not one (names the documents it came from)
           "measure_hide",
           # cg318: "Wrong" on a row (names the documents the row rests on) and its undo
           "row_wrong", "row_wrong_undo",
           # cg321: the person's word on one finding (done, dismissed, or open again); names no document
           "finding_mark",
           # cg328: an AI app's addition saved without asking (what it added, its score and checks), and its undo
           "direct_save", "direct_undo",
           # cg373: a new project set up like the last one of its kind (the marker: where from, counts only)
           # and the person's undo of it; neither names a document
           "carried", "carry_undo")


def validate(store, entity_type, entity_key, payload) -> None:
    if not isinstance(payload, dict):
        raise ValueError(f"{KIND} payload must be an object")
    a = payload.get("action")
    if a not in ACTIONS:
        raise ValueError(f"{KIND} action must be one of {ACTIONS}")
    if not isinstance(payload.get("at"), str) or not payload["at"]:
        raise ValueError(f"{KIND} requires payload.at")
    if a == "answers":
        for f in ("doc_id", "version", "layout"):
            if not isinstance(payload.get(f), str) or not payload[f]:
                raise ValueError(f"{KIND} answers requires payload.{f}")
        if not isinstance(payload.get("answers"), list) or not isinstance(payload.get("asked"), list):
            raise ValueError(f"{KIND} answers must list answers and asked")
    if a in ("answers", "summary", "answer", "correction", "opportunities", "opportunities_edit") \
            and not isinstance(payload.get("doc_ids"), list):
        raise ValueError(f"{KIND} {a} must list doc_ids")
    if a == "layout" and not isinstance(payload.get("ops"), list):
        raise ValueError(f"{KIND} layout must list ops")
    if a == "answer":
        for f in ("block_id", "qhash", "doc_id", "version"):
            if not isinstance(payload.get(f), str) or not payload[f]:
                raise ValueError(f"{KIND} answer requires payload.{f}")
    if a in ("correction", "correction_undo") and not isinstance(payload.get("slot"), str):
        raise ValueError(f"{KIND} {a} requires payload.slot")
    if a == "pin" and (not isinstance(payload.get("doc_id"), str) or not payload["doc_id"]
                       or not isinstance(payload.get("doc_ids"), list)):
        raise ValueError(f"{KIND} pin requires payload.doc_id and doc_ids")
    if a == "pnl_source" and (not isinstance(payload.get("doc_ids"), list)
                              or (payload.get("doc_id") is not None and not isinstance(payload.get("doc_id"), str))):
        raise ValueError(f"{KIND} pnl_source requires doc_ids and a doc_id (or null)")
    if a in ("date_add", "date_edit", "date_remove", "date_source", "date_accept") \
            and (not isinstance(payload.get("id"), str) or not payload["id"]):
        raise ValueError(f"{KIND} {a} requires payload.id")
    if a in ("date_accept", "date_dismiss") and (not isinstance(payload.get("sid"), str) or not payload["sid"]):
        raise ValueError(f"{KIND} {a} requires payload.sid")
    if a == "date_source" and (not isinstance(payload.get("doc_ids"), list)
                               or (payload.get("source") is not None and not isinstance(payload.get("source"), dict))):
        raise ValueError(f"{KIND} date_source requires doc_ids and a source (or null)")
    if a == "subject_set" and (payload.get("name") is not None and not isinstance(payload.get("name"), str)
                               or not isinstance(payload.get("aliases", []), list)):
        raise ValueError(f"{KIND} subject_set requires a name (or null) and a list of aliases")
    if a == "doc_about" and (not isinstance(payload.get("doc_id"), str) or not payload["doc_id"]
                             or payload.get("about") not in (None, "subject", "other")
                             or not isinstance(payload.get("doc_ids"), list)):
        raise ValueError(f"{KIND} doc_about requires doc_id, about (subject, other or null) and doc_ids")
    if a == "measure_hide" and (not isinstance(payload.get("id"), str) or not payload["id"]
                                or not isinstance(payload.get("doc_ids"), list)):
        raise ValueError(f"{KIND} measure_hide requires id and doc_ids")
    if a == "row_wrong" and (not isinstance(payload.get("rid"), str) or not payload["rid"]
                             or not isinstance(payload.get("table"), str) or not isinstance(payload.get("name"), str)
                             or not isinstance(payload.get("doc_ids"), list)):
        raise ValueError(f"{KIND} row_wrong requires rid, table, name and doc_ids")
    if a == "row_wrong_undo" and not isinstance(payload.get("rid"), str):
        raise ValueError(f"{KIND} row_wrong_undo requires rid")
    if a == "finding_mark" and (not isinstance(payload.get("fid"), str) or not payload["fid"]
                                or payload.get("state") not in ("done", "dismissed", "open")
                                or not isinstance(payload.get("doc_ids"), list)):
        raise ValueError(f"{KIND} finding_mark requires fid, state (done, dismissed or open) and doc_ids")
    if a == "direct_save" and (not isinstance(payload.get("pid"), str) or not payload["pid"]
                               or not isinstance(payload.get("by"), str) or not isinstance(payload.get("doc_ids"), list)):
        raise ValueError(f"{KIND} direct_save requires pid, by and doc_ids")
    if a == "direct_undo" and not isinstance(payload.get("pid"), str):
        raise ValueError(f"{KIND} direct_undo requires pid")
    if a == "carried" and (not isinstance(payload.get("cid"), str) or not payload["cid"]
                           or not isinstance(payload.get("items"), dict) or not isinstance(payload.get("doc_ids"), list)
                           or not isinstance(payload.get("reason"), str) or "from" in payload):
        raise ValueError(f"{KIND} carried requires cid, items, doc_ids and a reason code, and names no project")
    if a == "carry_undo" and (not isinstance(payload.get("cid"), str) or not payload["cid"]):
        raise ValueError(f"{KIND} carry_undo requires cid")
    if a == "proposal" and (not isinstance(payload.get("pid"), str) or not isinstance(payload.get("op"), dict)):
        raise ValueError(f"{KIND} proposal requires payload.pid and payload.op")
    if a == "proposal_answer" and not isinstance(payload.get("pid"), str):
        raise ValueError(f"{KIND} proposal_answer requires payload.pid")
    if a == "run" and not isinstance(payload.get("calls"), int):
        raise ValueError(f"{KIND} run must count calls")


register(KindHandler(KIND, validate, is_marker=False, forces_full_replay=False,
                     materializes=False))


def forget_docs(store, doc_ids) -> int:
    """Delete every `overview_fact` event that names any of `doc_ids` (a purge; a redaction does the
    same inside its own transaction). Process-independent: straight on the log. Returns how many."""
    ids = {str(d) for d in doc_ids or [] if d}
    if not ids or not hasattr(store, "forget_overview_docs"):
        return 0
    return store.forget_overview_docs(ids)
