"""Multi-graph write targeting (Phase A1/A2): an LLM can write to a NON-active profile in a
single tool call via `profile=`, without switching the active profile or restarting the server.
The active-profile path is unchanged (isolation is the default). Backed by the profile-keyed
backend registry + a ContextVar target override.
"""
import pytest


@pytest.fixture()
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE"):
        monkeypatch.delenv(v, raising=False)
    import canongraph.server as S
    S._reset_backend()
    yield tmp_path / "cg"
    S._reset_backend()


def _entity_event(entity_type, name, **props):
    return {"kind": "entity", "entity_type": entity_type, "entity_key": name,
            "payload": {"properties": {"name": name, **props}}}


def _make_two(S, P):
    """Two embedded memories; leave `personal` active with one person in it."""
    P.create_profile("work"); P.create_profile("personal")
    P.set_active_profile("personal")
    S._reset_backend()
    S.ingest([_entity_event("person", "Bob Q", role="friend")])   # active-profile write
    return


def test_ingest_targets_a_nonactive_profile(home):
    import canongraph.server as S
    from canongraph import profile as P
    _make_two(S, P)

    # personal is active with 1 entity; write to `work` WITHOUT switching or resetting.
    before_personal = S.ingest([])["entities"]           # active (personal) count, no-op append
    res = S.ingest([_entity_event("organization", "Acme Robotics", kind="startup")],
                   profile="work")
    assert res["appended"] == 1

    # work now has the org; personal is untouched; the active profile is still personal.
    assert S.describe_entity("Acme Robotics", profile="work")["found"] is True
    assert S.describe_entity("Acme Robotics")["found"] is False          # not in active
    assert S.ingest([])["entities"] == before_personal                   # personal unchanged
    assert P.read_active_profile() == "personal"


def test_ingest_unknown_profile_fails_closed(home):
    import canongraph.server as S
    from canongraph import profile as P
    from canongraph.profile import ProfileError
    _make_two(S, P)
    with pytest.raises(ProfileError):
        S.ingest([_entity_event("person", "X")], profile="does-not-exist")


def test_prune_targets_a_nonactive_profile(home):
    import canongraph.server as S
    from canongraph import profile as P
    _make_two(S, P)      # personal active (has Bob), work empty
    # prune the (empty) work profile in one call — runs against work, not personal, no error.
    res = S.prune(profile="work")
    assert res.get("demoted") == 0 and "candidate" in res.get("message", "").lower()
    # undo + commit also accept the target without touching the active profile.
    assert S.prune_undo(profile="work").get("promoted") == 0
    assert "purged" in S.prune_commit(profile="work")
    assert S.describe_entity("Bob Q")["found"] is True     # personal (active) untouched


def test_active_path_unchanged_when_profile_omitted(home):
    import canongraph.server as S
    from canongraph import profile as P
    _make_two(S, P)
    r = S.ingest([_entity_event("person", "Carol")])   # no profile => active (personal)
    assert r["appended"] == 1
    assert S.describe_entity("Carol")["found"] is True
