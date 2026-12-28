"""cg108: consent recorded as events, "what was sent" counts, private files. Invented names only;
every Claude call is a stub."""
import json
import os
import stat

import pytest

from canongraph import consent as C, reading as RD
from canongraph.backends import kinds
from canongraph.private_fs import private_dir, write_private
from tests import slim_fixture
from tests.test_reading import ANSWER, CONTRACT, NOISE, PLAYBOOK, fake


@pytest.fixture()
def S(tmp_path, monkeypatch):
    S = slim_fixture.build(tmp_path, monkeypatch)
    for name, text in (("supply.txt", CONTRACT), ("playbook.txt", PLAYBOOK), ("office.txt", NOISE)):
        p = tmp_path / name
        p.write_text(text)
        S.ingest_file(str(p))
    yield S
    monkeypatch.setenv("CG_MCP_TOOLS", "lean")
    S._register_read_tools()
    S._reset_backend()


def _mk(p):
    p.mkdir(parents=True, exist_ok=True)
    return p


def _events(S, kind):
    return [e for e in S._store().read_events() if e["kind"] == kind]


def test_reading_consent_is_one_event_per_real_change(S):
    RD.change_settings(S, engine="off")                      # no change: nothing written
    assert _events(S, C.CONSENT) == []
    RD.change_settings(S, engine="claude")
    RD.change_settings(S, engine="claude", auto=False)       # still on: nothing new
    RD.change_settings(S, engine="off")
    evs = _events(S, C.CONSENT)
    assert [e["payload"]["state"] for e in evs] == ["on", "off"]
    p = evs[0]["payload"]
    assert set(p) - {"_prov"} == {"feature", "state", "disclosure_version", "at", "via"}
    assert p["feature"] == "reading" and p["via"] == "app"
    assert p["disclosure_version"] == C.DISCLOSURE["reading"]["version"]
    blob = json.dumps(evs)
    for doc_text in (CONTRACT[:30], PLAYBOOK[:30], "supply.txt"):
        assert doc_text not in blob                          # no document text, no file name


def test_a_bad_value_turns_nothing_on_and_writes_nothing(S):
    with pytest.raises(ValueError):
        RD.change_settings(S, engine="claude", budget_usd=-1)
    assert RD.settings(S)["engine"] == "off" and _events(S, C.CONSENT) == []


def test_the_kinds_refuse_anything_that_could_carry_text(S):
    st = S._store()
    ok = {"feature": "reading", "state": "on", "disclosure_version": "v", "at": "2026-01-01T00:00:00+00:00",
          "via": "app"}
    with pytest.raises(ValueError):
        st.append_events([{"kind": C.CONSENT, "payload": dict(ok, note="the contract says")}])
    with pytest.raises(ValueError):
        st.append_events([{"kind": C.CONSENT, "payload": dict(ok, state="maybe")}])
    with pytest.raises(ValueError):
        st.append_events([{"kind": C.SENT, "payload": {"feature": "reading", "at": "x", "model": "haiku",
                                                       "calls": 1, "text": "secret"}}])
    with pytest.raises(ValueError):
        st.append_events([{"kind": C.SENT, "payload": {"feature": "reading", "at": "x", "model": "haiku",
                                                       "calls": 1, "documents": "twelve"}}])


def test_a_reading_run_records_counts_only_and_the_line_reads_plainly(S, monkeypatch):
    assert C.summary_line("reading", C.last_sent(S, "reading")) == "Nothing has been sent from this project."
    assert RD.status(S)["sent"] is None
    RD.change_settings(S, engine="claude")
    caller, calls = fake([ANSWER, ANSWER])
    monkeypatch.setattr(RD, "CALLER", caller)
    assert RD.run(S)["ran"]
    sent = _events(S, C.SENT)
    assert len(sent) == 1
    p = sent[0]["payload"]
    assert p["feature"] == "reading" and p["calls"] == len(calls) and p["documents"] == len(RD.documents(S))
    assert p["characters"] == sum(len(c["prompt"]) for c in calls)
    assert set(p) - {"_prov"} <= {"feature", "at", "model", "calls", "documents", "passages", "characters", "provider"}
    st = RD.status(S)
    assert st["sent"]["documents"] == p["documents"] and st["sent_line"].startswith(f"Last sent: {p['documents']} documents on ")
    assert st["consent"]["last_change"]["state"] == "on"


def test_a_failed_call_was_still_sent_and_is_recorded(S, monkeypatch):
    RD.change_settings(S, engine="claude")

    def boom(prompt, model, budget):
        raise RuntimeError("no answer")
    monkeypatch.setattr(RD, "CALLER", boom)
    assert RD.run(S)["ran"] is False
    assert len(_events(S, C.SENT)) == 1 and _events(S, C.SENT)[0]["payload"]["calls"] == 1


def test_a_run_that_sends_nothing_records_nothing(S, monkeypatch):
    RD.change_settings(S, engine="claude")
    monkeypatch.setattr(RD, "CALLER", lambda *a: pytest.fail("called"))
    monkeypatch.setattr(RD, "documents", lambda S: [])
    RD.run(S)
    assert _events(S, C.SENT) == []


def test_the_new_kinds_never_materialize_or_force_a_replay(S, monkeypatch):
    for k in (C.CONSENT, C.SENT):
        h = kinds.KIND_REGISTRY[k]
        assert (h.materializes, h.forces_full_replay, h.is_marker, h.apply) == (False, False, False, None)


def test_replay_and_an_older_build_cope(S, monkeypatch):
    RD.change_settings(S, engine="claude")
    caller, _ = fake([ANSWER, ANSWER])
    monkeypatch.setattr(RD, "CALLER", caller)
    RD.run(S)
    st = S._store()
    before = {k: len(v) for k, v in {C.CONSENT: _events(S, C.CONSENT), C.SENT: _events(S, C.SENT)}.items()}
    st.replay()                                              # a full rebuild from the log
    assert {k: len(_events(S, k)) for k in before} == before
    # an older build: the kinds are not registered; replay skips them (kinds.dispatch -> False)
    saved = {k: kinds.KIND_REGISTRY.pop(k) for k in (C.CONSENT, C.SENT)}
    try:
        st.replay()
    finally:
        kinds.KIND_REGISTRY.update(saved)
    assert C.CONSENT in kinds.KIND_REGISTRY


def test_exported_archive_carries_the_events(tmp_path, monkeypatch):
    from canongraph import portable, profile as P
    import canongraph.server as Srv
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("CG_INGEST_ROOTS", str(tmp_path))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY", "CG_TOKENS",
              "CG_AUTH_TOKEN"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("CG_SPOTTER", "off")
    P.create_profile("src", topology_src="canongraph/topologies/universal.yaml")
    P.set_active_profile("src")
    Srv._reset_backend()
    (tmp_path / "a.txt").write_text("Plain note about the Ashby plant. " * 5)
    Srv.ingest_file(str(tmp_path / "a.txt"))
    RD.change_settings(Srv, engine="claude")
    C.record_sent(Srv, "reading", "haiku", 2, documents=1, characters=500)
    out = portable.export_archive("src", str(_mk(tmp_path / "out")))
    imp = portable.import_archive(out["path"], "copy")
    P.set_active_profile(imp.get("name") or "copy")
    Srv._reset_backend()
    kinds_now = {e["kind"] for e in Srv._store().read_events()}
    assert {C.CONSENT, C.SENT} <= kinds_now
    assert C.last_sent(Srv, "reading")["characters"] == 500
    Srv._reset_backend()


def test_disclosure_wording_is_pinned_to_its_version():
    """Change a disclosure text and this fails until its version is bumped here AND in consent.py."""
    pinned = {"reading": ("reading-3", "dd92a7fd9bdf62b1"), "call_summary": ("call-summary-1", "5ec4dfe11683b993")}
    for f, (version, h) in pinned.items():
        assert C.DISCLOSURE[f]["version"] == version
        assert C.disclosure_hash(f) == h, f"{f} wording changed: bump its version, then update the pin"


def test_private_fs_modes(tmp_path):
    old = tmp_path / "old"
    old.mkdir(mode=0o755)
    os.chmod(old, 0o755)
    private_dir(old)
    assert stat.S_IMODE(old.stat().st_mode) == 0o700
    deep = tmp_path / "a" / "b" / "c"
    private_dir(deep)
    for d in (tmp_path / "a", tmp_path / "a" / "b", deep):
        assert stat.S_IMODE(d.stat().st_mode) == 0o700
    f = deep / "x.json"
    f.write_text("old")
    os.chmod(f, 0o644)
    write_private(f, "new")
    assert f.read_text() == "new" and stat.S_IMODE(f.stat().st_mode) == 0o600
    write_private(deep / "y" / "z.bin", b"\x00")
    assert stat.S_IMODE((deep / "y").stat().st_mode) == 0o700
    assert not list(deep.glob("*.tmp"))


def test_an_event_recorded_under_the_old_reading_disclosure_still_validates(S):
    """cg113 reworded the reading disclosure (reading-1 -> reading-2); events already in a log keep
    their old version string and must keep validating and replaying."""
    st = S._store()
    old = {"feature": "reading", "state": "on", "disclosure_version": "reading-1",
           "at": "2026-01-01T00:00:00+00:00", "via": "app"}
    st.append_events([{"kind": C.CONSENT, "payload": old}])
    last = C.consent_state(S, "reading")["last_change"]
    assert last["disclosure_version"] == "reading-1"          # kept as recorded
    assert C.consent_state(S, "reading")["version"] == "reading-3"
