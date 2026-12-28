"""C1: `canongraph init --from-manifest` — create several memories (topologies) in one command."""
import pytest


@pytest.fixture()
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE"):
        monkeypatch.delenv(v, raising=False)
    return tmp_path


def _manifest(tmp_path, body):
    p = tmp_path / "workspaces.yaml"
    p.write_text(body)
    return str(p)


def test_creates_several_profiles_from_one_manifest(home, capsys):
    import canongraph.cli as C
    from canongraph import profile as P
    m = _manifest(home, "profiles:\n"
                        "  - name: work\n    template: buyout-pe\n"
                        "  - name: life\n    template: personal\n"
                        "  - name: plain\n")     # no template => generic starter
    rc = C._init_from_manifest(m)
    assert rc == 0
    names = P.list_profiles()
    assert {"work", "life", "plain"} <= set(names)


def test_routes_through_cmd_init(home):
    import canongraph.cli as C
    from canongraph import profile as P
    m = _manifest(home, "profiles:\n  - name: alpha\n    template: personal\n")
    args = type("A", (), {"from_manifest": m, "name": "default"})()
    assert C.cmd_init(args) == 0
    assert "alpha" in P.list_profiles()


def test_bad_entry_is_skipped_others_created(home):
    import canongraph.cli as C
    from canongraph import profile as P
    m = _manifest(home, "profiles:\n"
                        "  - name: good\n    template: personal\n"
                        "  - template: personal\n"              # missing name
                        "  - name: badtpl\n    template: nope\n")  # unknown template
    rc = C._init_from_manifest(m)
    assert rc == 1                                   # some failed
    assert "good" in P.list_profiles()               # the valid one still landed
    assert "badtpl" not in P.list_profiles()         # unknown template => not created


def test_malformed_manifest_fails_closed(home):
    import canongraph.cli as C
    assert C._init_from_manifest(_manifest(home, "not: a profiles list")) == 2
    assert C._init_from_manifest(_manifest(home, "profiles: []")) == 2
