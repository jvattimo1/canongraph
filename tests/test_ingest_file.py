"""Task 4 — `ingest_file`: extract the text, store the bytes, ingest the document.

THE ORDER IS THE POINT, and it is EXTRACT FIRST. A file we cannot read is NOT ADDED and NOTHING IS
KEPT — `{"stored": False, "extracted": False}` plus a reason the user can act on. An earlier design
stored the bytes first "so it is re-parsable later", and that promise was false in practice: with
no document event those bytes were invisible (absent from `list_documents`, from search and from
every citation) and the orphan sweep deleted them at the next redaction of any document anyway. It
was also DANGEROUS, which is why it went — a user told their file was kept can delete their only
copy. Extraction failure is still reported, never fatal, and it distinguishes "no extractor for
this format" from "the extractor is not installed" (which also returns `install: True`).

The file is read ONCE, and the bytes stored are the bytes extracted. Re-opening the path for the
extraction was a TOCTOU on content: a file changing between the two reads would store one revision
and ingest another, so "open the original" would show something other than what the citation quotes.

Bytes ARE stored for a file we CAN read, and the second half of this file is the FRICTION that
guards them. This task is the first
caller of `put_bytes`, which is what makes `prune commit` partly irreversible for documents: its
recovery archive holds EVENTS, and a stored file is bytes on disk. So the CLI confirms — but ONLY
when asset bytes are actually in the blast radius. A blanket "are you sure?" on every action
trains people to dismiss prompts on autopilot, which is how the one prompt that mattered gets
clicked through too; the prompt keeps its meaning by being rare.

Runs on the EMBEDDED backend through the real server write path, like tests/test_vault_redaction.py.
"""
import os
from pathlib import Path

import pytest

from canongraph.extract import from_bytes  # noqa: F401  (public surface this task composes)


@pytest.fixture()
def S(tmp_path, monkeypatch):
    """An isolated embedded profile driving the real server write path."""
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE",
              "CG_READ_ONLY", "CG_STRICT_PROPERTIES"):
        monkeypatch.delenv(v, raising=False)
    import canongraph.server as srv
    from canongraph import profile as P
    P.create_profile("files")
    P.set_active_profile("files")
    srv._reset_backend()
    yield srv
    srv._reset_backend()


# ── the composition itself ────────────────────────────────────────────────────────────────────


def test_an_unreadable_file_is_not_added_and_leaves_nothing_behind(S, tmp_path):
    """A file we cannot read is NOT added, and its bytes are not kept.

    An earlier design stored them "so it is re-parsable later". That was ceremony: with no
    document event the bytes were invisible — absent from list_documents, from search and from
    every citation — AND the orphan sweep deleted them at the next redaction of any document
    anyway. Protecting them would have cost an event kind, a table and a GC exemption, to keep a
    copy the user can simply drag in again. So: report clearly, store nothing."""
    p = tmp_path / "mystery.xyz"
    p.write_bytes(b"\x00binary payload\x01")
    before = set(S._asset_store().iter_asset_ids())
    res = S.ingest_file(str(p))
    assert res["stored"] is False and res["extracted"] is False
    assert "xyz" in res["reason"], "the reason must name the format the user has to deal with"
    assert set(S._asset_store().iter_asset_ids()) == before, "unreadable file left bytes behind"


def test_a_supported_file_is_extracted_ingested_and_searchable(S, tmp_path):
    p = tmp_path / "arch.md"
    p.write_text("# Architecture\n\nThe datastore is PostgreSQL.\n")
    res = S.ingest_file(str(p))
    assert res["extracted"] is True and res["chunks_indexed"] >= 1
    passages = S.search("datastore", top_k=1)["passages"]
    assert "PostgreSQL" in passages[0]["text"]


def test_unread_images_surface_the_coverage_warning(S, tmp_path, monkeypatch):
    """The extractor's claim must reach the engine's advisory check — not be dropped between
    them, which would make every figure-heavy document look fully read."""
    import canongraph.extract as X
    from canongraph.extract.base import ExtractedDoc
    monkeypatch.setattr(X, "from_bytes", lambda data, name: ExtractedDoc(
        text="Body text only.", meta={"assets": 3, "assets_read": 0},
        parser="fake", parser_version="1"))
    p = tmp_path / "figures.docx"; p.write_bytes(b"stub")
    res = S.ingest_file(str(p))
    assert res.get("extraction_warnings"), "unread figures produced no warning"
    assert res["extraction_warnings"][0]["unread_assets"] == 3


def test_the_same_file_ingested_twice_dedupes_to_one_asset(S, tmp_path):
    a = tmp_path / "one.md"; a.write_text("# T\n\nSame bytes.\n")
    b = tmp_path / "two.md"; b.write_text("# T\n\nSame bytes.\n")
    r1, r2 = S.ingest_file(str(a)), S.ingest_file(str(b))
    assert r1["asset_id"] == r2["asset_id"]
    assert r2["deduped"] is True


def test_the_version_row_names_the_asset_the_text_came_out_of(S, tmp_path):
    """The link WITHOUT which the stored bytes are indistinguishable from garbage.

    Asset GC (`_collect_asset_garbage`) deletes every blob no surviving `document_version` row
    references, so bytes stored without being named on the version row are collected by the next
    redaction of ANY document — the file would be silently gone. It is also the only thing that
    makes "forget this document" reach the file it came from, and the only reason `prune commit`
    can tell a user how many stored files it is about to destroy."""
    p = tmp_path / "linked.md"; p.write_text("# L\n\nLinked to its bytes.\n")
    res = S.ingest_file(str(p))
    versions = S._store().document_versions(res["doc_id"])
    assert versions[-1]["asset_id"] == res["asset_id"]


def test_the_file_is_read_exactly_once_so_the_bytes_stored_are_the_bytes_extracted(S, tmp_path):
    """A TOCTOU on CONTENT, not on permissions. `ingest_file` used to read the path for the asset
    and then hand the PATH to the extractor, which re-opened it. A file that changed in between —
    a download still landing, an editor autosave — would store one revision and ingest another, so
    `document_version.asset_id` named bytes that do not produce the text `content_sha256` covers,
    and "open the original" showed something other than what the citation quotes. One read is the
    only way that cannot happen."""
    import builtins
    p = tmp_path / "landing.md"
    p.write_text("# Landing\n\nThe body of the first revision.\n")
    real_open, opened = builtins.open, []

    def counting_open(file, *a, **kw):
        try:
            if os.path.abspath(str(file)) == str(p):
                opened.append(str(file))
        except (TypeError, ValueError):
            pass
        return real_open(file, *a, **kw)

    builtins.open = counting_open
    try:
        res = S.ingest_file(str(p))
    finally:
        builtins.open = real_open
    assert res["extracted"] is True
    assert len(opened) == 1, f"the file was read {len(opened)} times, not once"
    stored = Path(S._asset_store().path_for(res["asset_id"])).read_bytes()
    assert stored == p.read_bytes(), "the stored bytes are not the bytes that were extracted"


def test_the_version_row_records_which_parser_produced_the_text(S, tmp_path):
    """Migration v12: a version IS one parse, so the parser that produced it belongs on the
    version row. Without it, a re-parse with a better extractor cannot tell which documents are
    still holding the OLD parser's text."""
    p = tmp_path / "prov.md"; p.write_text("# P\n\nProvenance of the parse.\n")
    res = S.ingest_file(str(p))
    row = S._store().document_versions(res["doc_id"])[-1]
    assert row["parser"] == res["parser"] and row["parser"]
    assert row["parser_version"] == res["parser_version"]
    # Direct-text ingest leaves it NULL: no parser name is TRUE of text that arrived as text.
    S.ingest_document(doc_id="typed", text="Typed straight in, no file behind it.")
    assert S._store().document_versions("typed")[-1]["parser"] is None


def test_a_known_format_with_a_missing_dependency_says_what_to_install(S, tmp_path, monkeypatch):
    """UNAVAILABLE is not UNSUPPORTED. A fixable local condition must tell the user what to
    install rather than look like a format nothing can ever read."""
    import canongraph.extract as X
    from canongraph.extract import ExtractorUnavailable

    def _boom(data, name):
        raise ExtractorUnavailable(".pdf needs `pip install pypdf`")
    monkeypatch.setattr(X, "from_bytes", _boom)
    p = tmp_path / "scan.pdf"; p.write_bytes(b"%PDF-1.4 stub")
    before = set(S._asset_store().iter_asset_ids())
    res = S.ingest_file(str(p))
    assert res["stored"] is False and res["extracted"] is False
    assert res["install"] is True and "pypdf" in res["reason"]
    # Nothing is kept for this one either: the user still has the file, and re-running after the
    # install is one command. Storing speculatively would only create bytes the sweep collects.
    assert set(S._asset_store().iter_asset_ids()) == before


def test_no_user_facing_surface_promises_to_keep_a_file_it_cannot_read():
    """The stale promise has now survived TWO deletions. Commit 943923a removed the behaviour and
    fixed the runtime print and the MCP docstring, but missed `ingest-file --help` — which is what
    a user reads BEFORE running the command — and the registry's own ValueError, which is the very
    string the CLI prints after "not added:". A user who believes "we kept your file" can delete
    their only copy, so pin every surface that says anything about it at once."""
    import canongraph.cli as C
    from canongraph.extract import from_bytes as _fb

    parser = C._build_parser()
    sub = parser._subparsers._group_actions[0]
    # Both the top-level listing (one line per command) and the subcommand's own --help.
    ingest_help = parser.format_help() + sub.choices["ingest-file"].format_help()
    surfaces = {"ingest-file --help": ingest_help,
                "ingest_file docstring": S_docstring(),
                "unsupported-format reason": _unsupported_reason(_fb)}
    for name, txt in surfaces.items():
        low = txt.lower()
        assert "stored anyway" not in low, f"{name} still promises the deleted behaviour"
        assert "becomes readable later" not in low, f"{name} still promises the deleted behaviour"
        assert "can still be stored" not in low, f"{name} still promises the deleted behaviour"
    assert "not added" in ingest_help.lower() or "nothing is kept" in ingest_help.lower()
    assert "no copy was kept" in surfaces["unsupported-format reason"]


def S_docstring():
    import canongraph.server as srv
    return srv.ingest_file.__doc__ or ""


def _unsupported_reason(from_bytes):
    try:
        from_bytes(b"\x00opaque", "mystery.xyz")
    except ValueError as e:
        return str(e)
    raise AssertionError("an unsupported format no longer raises ValueError")


def test_the_cli_says_plainly_that_an_unreadable_file_was_not_added(S, tmp_path, capsys):
    import canongraph.cli as C
    p = tmp_path / "mystery.xyz"; p.write_bytes(b"\x00opaque\x01")
    profile = S._resolved().name
    log, graph = S._backend()
    log.close(); graph.close(); S._reset_backend()
    assert C.main(["--profile", profile, "ingest-file", str(p)]) == 0
    out = capsys.readouterr().out
    assert "not added" in out.lower(), f"the CLI must not imply the file was kept: {out!r}"
    assert "xyz" in out, "the user needs to know WHICH file and format"


# ── the friction that guards the bytes: `prune commit` ────────────────────────────────────────
#
# `prune commit` archives the EVENTS it purges, so `prune restore` can bring facts back. It cannot
# bring back a stored file — those bytes were never in the archive. That one irreversible edge is
# what earns a confirmation, and only that edge: when no assets are in the blast radius there is
# nothing the archive cannot undo, and the prompt would be pure noise.

OLD_TS = "2019-01-01T00:00:00+00:00"


def _demote_document_hard(S, doc_id):
    """A hard-tier demotion whose undo window has already elapsed — the third of the three gates
    `prune commit` checks, appended directly so the test needs no TTL-shaped topology."""
    s = S._store()
    with s.write_lock():
        s.append_events([{"kind": "demotion", "payload": {
            "target": {"type": "document", "doc_id": doc_id},
            "actor": "pruner", "tier": "hard", "undo_deadline": OLD_TS}}])
        s.apply_incremental()


def _handover(S):
    """Release the server-held embedded handles so the CLI can open the same store."""
    log, graph = S._backend()
    log.close(); graph.close(); S._reset_backend()
    return S._resolved().name


@pytest.fixture()
def tty(monkeypatch):
    """Pretend stdin is a terminal. Under pytest it never is, and the CLI deliberately skips the
    prompt on a non-TTY so a piped invocation cannot hang."""
    class _TTY:
        def isatty(self):
            return True
    monkeypatch.setattr("sys.stdin", _TTY())


def _refuse_input(monkeypatch):
    def _no(prompt=""):
        raise AssertionError(f"prompted when it should not have: {prompt!r}")
    monkeypatch.setattr("builtins.input", _no)


def test_prune_commit_confirms_before_deleting_stored_file_bytes(S, tmp_path, monkeypatch, tty,
                                                                 capsys):
    """It must NAME the count. "This deletes some files" is not a decision a user can make."""
    import canongraph.cli as C
    monkeypatch.setenv("CG_PRUNE_HARD_TIER_ENABLED", "1")
    p = tmp_path / "doomed.md"; p.write_text("# D\n\nDoomed document.\n")
    res = S.ingest_file(str(p))
    path = Path(S._asset_store().path_for(res["asset_id"]))
    _demote_document_hard(S, res["doc_id"])
    profile = _handover(S)

    asked = []
    monkeypatch.setattr("builtins.input", lambda prompt="": asked.append(prompt) or "n")
    code = C.main(["--profile", profile, "prune", "commit", "--confirm-hard"])

    assert asked, "no confirmation before an irreversible byte delete"
    assert "1 stored file" in asked[0]
    assert code == 0
    assert path.exists(), "answering no still deleted the bytes"
    assert "aborted" in capsys.readouterr().out


def test_prune_commit_does_not_prompt_when_no_bytes_are_at_risk(S, monkeypatch, tty, capsys):
    """The rarity IS the mechanism. A prompt on every purge would be dismissed reflexively, and
    the one that guards unrecoverable bytes would go with it."""
    import canongraph.cli as C
    monkeypatch.setenv("CG_PRUNE_HARD_TIER_ENABLED", "1")
    S.ingest_document(doc_id="text_only", text="Typed straight in; no file behind it.")
    _demote_document_hard(S, "text_only")
    profile = _handover(S)

    _refuse_input(monkeypatch)
    assert C.main(["--profile", profile, "prune", "commit", "--confirm-hard"]) == 0
    assert "text_only" not in {d["doc_id"] for d in _docs(profile)}


def test_prune_commit_yes_skips_the_prompt(S, tmp_path, monkeypatch, tty, capsys):
    """Scripted use must not hang on a question nobody is there to answer."""
    import canongraph.cli as C
    monkeypatch.setenv("CG_PRUNE_HARD_TIER_ENABLED", "1")
    p = tmp_path / "scripted.md"; p.write_text("# S\n\nScripted purge.\n")
    res = S.ingest_file(str(p))
    path = Path(S._asset_store().path_for(res["asset_id"]))
    _demote_document_hard(S, res["doc_id"])
    profile = _handover(S)

    _refuse_input(monkeypatch)
    assert C.main(["--profile", profile, "prune", "commit", "--confirm-hard", "--yes"]) == 0
    assert not path.exists(), "--yes did not actually purge"


def _docs(profile):
    """The surviving documents of `profile`, read through a fresh log-store handle."""
    from canongraph.cli import _open_log_read
    import argparse
    log, _r = _open_log_read(argparse.Namespace(profile=profile))
    try:
        return log.current_documents()
    finally:
        log.close()
