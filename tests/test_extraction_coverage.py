"""Task 7 — extraction-coverage warnings and `source_ref` provenance.

The failure this exists to remove is NOT a messy fact — it is a WRONG one. An 8-page
architecture PDF extracted 14.8 KB of clean prose and reported success while its entire named
technology stack lived in one rasterized diagram on page 2. A zero-text document fails loudly;
a mostly-text document fails SILENTLY, because the honest-looking prose invites the conclusion
"the document never names its datastore" — which was false, and would have reached a client
deliverable.

The engine NEVER sees the file (`ingest_document` takes text), so detection is the caller's job
and the engine's job is to refuse to let the gap stay invisible. `extraction_meta` is the
caller's own report; `extraction_warnings` mirrors `name_warnings` exactly — advisory, computed
after the write, absent when there is nothing to say.

`source_ref` rides the `_prov` channel like `resolved_from` (Task 1), so a fact lifted from a
diagram can say WHERE in the document it came from — `source_doc_id` is too coarse once facts
come from images.
"""
import pytest


@pytest.fixture()
def S(tmp_path, monkeypatch):
    """An isolated embedded profile served by canongraph.server."""
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE",
              "CG_READ_ONLY", "CG_AUTH_TOKEN"):
        monkeypatch.delenv(v, raising=False)
    import canongraph.server as S
    from canongraph import profile as P
    P.create_profile("x7", topology_src="topologies/personal.yaml")
    P.set_active_profile("x7")
    S._reset_backend()
    yield S
    S._reset_backend()


def _events(S, kind=None):
    return [e for e in S._store().read_events() if kind is None or e["kind"] == kind]


# ── the advisory ─────────────────────────────────────────────────────────────────────────


def test_unread_assets_warn_and_the_write_still_lands(S):
    """The whole point: the document is stored, and the response says what was NOT read."""
    out = S.ingest_document(doc_id="arch", text="8 pages of clean prose",
                            extraction_meta={"assets": 1, "asset_pages": [2],
                                             "asset_page_area": 0.62})
    assert out["doc_id"] == "arch"                    # the write NEVER blocks
    (w,) = out["extraction_warnings"]
    assert w["doc_id"] == "arch" and w["unread_assets"] == 1
    assert w["asset_pages"] == [2] and w["asset_page_area"] == 0.62


def test_no_extraction_meta_is_byte_identical(S):
    """Shape stability: a caller that says nothing gets exactly today's response. Every other
    advisory in this codebase holds this line (name/property/resolution/enum warnings)."""
    assert sorted(S.ingest_document(doc_id="plain", text="hi")) == ["chunks_indexed", "doc_id"]


def test_a_caller_that_read_the_assets_is_never_warned(S):
    """`assets_read` is the off-switch, and it is the caller ASSERTING they looked — not a
    coverage threshold guessing on their behalf."""
    out = S.ingest_document(doc_id="done", text="prose",
                            extraction_meta={"assets": 2, "assets_read": 2})
    assert "extraction_warnings" not in out


def test_zero_assets_says_nothing(S):
    """A caller that counted and found none has answered the question."""
    assert "extraction_warnings" not in S.ingest_document(
        doc_id="text-only", text="prose", extraction_meta={"assets": 0})


def test_partially_read_assets_still_warn(S):
    """Read 1 of 3 and the other 2 are still unread — the gap is what matters, not the effort."""
    (w,) = S.ingest_document(doc_id="partial", text="prose",
                             extraction_meta={"assets": 3, "assets_read": 1}
                             )["extraction_warnings"]
    assert w["unread_assets"] == 2


def test_no_coverage_threshold_suppresses_a_warning(S):
    """DELIBERATE: a tiny image warns exactly like a full-page one. A page-area threshold would
    create precisely one new failure mode — a silently-skipped warning on the document that
    turned out to matter — which is the failure this feature exists to remove. Area is REPORTED
    for triage, never used to gate."""
    (w,) = S.ingest_document(doc_id="tiny", text="prose",
                             extraction_meta={"assets": 1, "asset_page_area": 0.001}
                             )["extraction_warnings"]
    assert w["unread_assets"] == 1


def test_the_warning_names_the_remedy_and_forbids_ocr(S):
    """The warning has to be actionable by an agent that has the file and can SEE. It must also
    say not to OCR: OCR recovers some labels, none of the structure (which box is a datastore vs
    a queue), and none of the logo-only vendors — while CLEARING the warning, because the doc
    would then 'have' image text. That is worse than nothing."""
    (w,) = S.ingest_document(doc_id="arch", text="prose",
                             extraction_meta={"assets": 1})["extraction_warnings"]
    assert "source_ref" in w["warning"]
    assert "not OCR" in w["warning"] or "Do NOT OCR" in w["warning"]


# ── source_ref provenance ────────────────────────────────────────────────────────────────


def test_source_ref_rides_the_prov_channel(S):
    """Follows `resolved_from` (Task 1): a TOP-LEVEL event field folded by _apply_prov — never
    written into payload["_prov"] directly, which would short-circuit the fold and strip the
    server's own actor/schema_version."""
    S.ingest([{"kind": "entity", "entity_type": "person", "entity_key": "Ada",
               "payload": {"properties": {"name": "Ada"}},
               "source_doc_id": "arch", "source_ref": "p.2 architecture diagram"}])
    prov = _events(S, "entity")[-1]["payload"]["_prov"]
    assert prov["source_ref"] == "p.2 architecture diagram"
    assert prov["source_doc_id"] == "arch"
    assert prov.get("actor") and prov.get("schema_version")   # server fields NOT stripped


def test_source_ref_distinguishes_two_facts_from_one_document(S):
    """The reason it exists: `source_doc_id` alone cannot tell 'from the architecture PDF' from
    'from the page-2 diagram', which is exactly the distinction that matters once a fact was
    read off an image rather than the prose."""
    S.ingest([
        {"kind": "entity", "entity_type": "person", "entity_key": "FromProse",
         "payload": {"properties": {"name": "FromProse"}},
         "source_doc_id": "arch", "source_ref": "p.1 body text"},
        {"kind": "entity", "entity_type": "person", "entity_key": "FromImage",
         "payload": {"properties": {"name": "FromImage"}},
         "source_doc_id": "arch", "source_ref": "p.2 architecture diagram"}])
    refs = {e["payload"]["properties"]["name"]: e["payload"]["_prov"].get("source_ref")
            for e in _events(S, "entity")}
    assert refs["FromProse"] == "p.1 body text"
    assert refs["FromImage"] == "p.2 architecture diagram"


def test_absent_source_ref_leaves_prov_unchanged(S):
    """Additive: a fact with no source_ref carries no empty key."""
    S.ingest([{"kind": "entity", "entity_type": "person", "entity_key": "NoRef",
               "payload": {"properties": {"name": "NoRef"}}}])
    assert "source_ref" not in _events(S, "entity")[-1]["payload"]["_prov"]
