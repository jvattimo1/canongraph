"""cg290 item 2: `.going-away` and its like can never be a project's name. Invented data only."""
import json
import os

import pytest

BAD = [".going-away", ".Going-Away", ".GOING-AWAY", "_archive", "_Archive", "_ARCHIVE", ".hidden", ".", "..x",
       ".a"]
BAD = [b for b in BAD if b != "."]            # "." has its own older refusal
TOKEN = "cg290-token"


def _one_plain_sentence(msg):
    assert isinstance(msg, str) and msg.strip()
    assert "\n" not in msg and msg.rstrip().endswith(".") and msg.count(". ") == 0, msg
    assert "Traceback" not in msg and "/" not in msg.replace("and/or", ""), msg


@pytest.fixture()
def home(tmp_path, monkeypatch):
    h = tmp_path / "cg"
    monkeypatch.setenv("CANONGRAPH_HOME", str(h))
    monkeypatch.setenv("CG_SPOTTER", "off")
    monkeypatch.setenv("CG_AUTH_TOKEN", TOKEN)
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_TOKENS", "CANONGRAPH_LOCK_MEMORIES"):
        monkeypatch.delenv(v, raising=False)
    import canongraph.server as S
    S._reset_backend()
    yield h
    S._reset_backend()


def _exportable(tmp_path):
    """A small invented memory with one document in it, exported; returns (archive path)."""
    from canongraph import portable, profile as P
    import canongraph.server as S
    P.create_profile("Larch")
    P.set_active_profile("Larch")
    S._reset_backend()
    f = tmp_path / "needles.txt"
    f.write_text("Larch needles turn gold in autumn. The Alder Nursery supplies larch saplings. " * 5)
    S.ingest_file(str(f))
    out = tmp_path / "out"
    out.mkdir()
    return portable.export_archive("Larch", str(out))["path"]


def _names_on_disk(h):
    return sorted(os.listdir(h)) if h.exists() else []


@pytest.mark.parametrize("name", BAD)
def test_the_name_rule_refuses_them_with_one_plain_sentence(home, name):
    from canongraph import profile as P
    with pytest.raises(P.ProfileError) as e:
        P.create_profile(name)
    _one_plain_sentence(str(e.value))
    assert not any(n.casefold() == name.casefold() for n in _names_on_disk(home))


@pytest.mark.parametrize("name", BAD)
def test_the_ai_app_tool_refuses_create_and_rename(home, name):
    import canongraph.server as S
    from canongraph import profile as P
    P.create_profile("Larch")
    r = S.create_profile(name)
    assert "error" in r and "created" not in r
    _one_plain_sentence(r["error"])
    r = S.rename_profile("Larch", name)
    assert "error" in r and "renamed" not in r
    _one_plain_sentence(r["error"])
    assert P.list_profiles() == ["Larch"]
    assert not any(n.casefold() == name.casefold() for n in _names_on_disk(home))


@pytest.mark.parametrize("name", BAD)
def test_rest_create_and_rename_refuse(home, name):
    from starlette.testclient import TestClient
    import canongraph.server as S
    from canongraph import profile as P
    P.create_profile("Larch")
    c = TestClient(S.build_http_app())
    c.headers.update({"Authorization": f"Bearer {TOKEN}"})
    r = c.post("/api/v1/profiles", json={"name": name})
    assert r.status_code == 400, r.text
    _one_plain_sentence(r.json().get("error") or r.json().get("detail") or r.text.strip('"'))
    r = c.post("/api/v1/profiles/rename", json={"old": "Larch", "new": name})
    assert r.status_code >= 400 or "error" in r.json(), r.text
    assert P.list_profiles() == ["Larch"]
    assert not any(n.casefold() == name.casefold() for n in _names_on_disk(home))


@pytest.mark.parametrize("name", BAD)
def test_the_cli_refuses_new_and_rename(home, name, capsys):
    import canongraph.cli as C
    from canongraph import profile as P
    P.create_profile("Larch")
    assert C.main(["profile", "new", name]) == 2
    assert C.main(["profile", "rename", "Larch", name]) == 2
    err = capsys.readouterr().err
    assert "reserved" in err or "cannot" in err or "may not" in err
    assert P.list_profiles() == ["Larch"]
    assert not any(n.casefold() == name.casefold() for n in _names_on_disk(home))


@pytest.mark.parametrize("name", BAD)
def test_importing_a_memory_under_such_a_name_is_refused(home, tmp_path, name):
    from canongraph import portable, profile as P
    import canongraph.server as S
    arc = {"path": _exportable(tmp_path)}
    with pytest.raises(P.ProfileError) as e:
        portable.import_archive(arc["path"], name)
    _one_plain_sentence(str(e.value))
    assert P.list_profiles() == ["Larch"]
    assert not any(n.casefold() == name.casefold() for n in _names_on_disk(home))
    assert not [n for n in _names_on_disk(home) if n.startswith(".import-")]


def test_an_archive_that_carries_such_a_name_never_becomes_one_with_no_name_given(home, tmp_path, monkeypatch):
    """No name given: the import takes the archive's own. `_archive` in any case is refused; a leading dot
    is cleaned away by the import's own naming (`.going-away` becomes `going-away`, an ordinary project)."""
    from canongraph import portable, profile as P
    arc = {"path": _exportable(tmp_path)}
    real = portable.read_manifest
    for carried in ("_Archive", "_ARCHIVE"):
        monkeypatch.setattr(portable, "read_manifest", lambda path, c=carried: {**real(path), "memory": c})
        with pytest.raises(P.ProfileError) as e:
            portable.import_archive(arc["path"], None)
        _one_plain_sentence(str(e.value))
    assert P.list_profiles() == ["Larch"]
    monkeypatch.setattr(portable, "read_manifest", lambda path: {**real(path), "memory": ".going-away"})
    out = portable.import_archive(arc["path"], None)
    assert "going-away" in P.list_profiles() and ".going-away" not in _names_on_disk(home)


@pytest.mark.parametrize("name", ["_Archive", "_ARCHIVE", "_archive"])   # cg296: a dot name comes back without the dot
def test_a_restore_of_an_archive_that_carries_such_a_name_is_refused(tmp_path, monkeypatch, name):
    from canongraph import project_archive as A
    from tests.test_cg259_archive import StubS, make_project, wait
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg2"))
    monkeypatch.setattr(A, "_fault", lambda p: None)
    monkeypatch.setattr(A, "_JOB", None)
    from canongraph import profile as P
    P.create_profile("Open")
    P.set_active_profile("Open")
    make_project("Acme")
    A.start_archive(StubS(), "Acme")
    wait()
    aid = A.list_archived()[0]["id"]
    side = A._read_sidecar(aid)
    side["name"] = name                                   # a sidecar (or an archive) that carries it
    with open(A._side_path(aid), "w", encoding="utf-8") as f:
        json.dump(side, f)
    with pytest.raises(A.ArchiveError) as e:
        A.start_restore(StubS(), aid)
    _one_plain_sentence(str(e.value))
    assert P.list_profiles() == ["Open"]
    assert not any(n.casefold() == name.casefold() for n in os.listdir(tmp_path / "cg2")
                   if n != "_archive")


def test_ordinary_names_still_work_and_old_projects_with_a_dot_inside_are_untouched(home):
    from canongraph import profile as P
    for n in ("Larch", "Larch-2", "larch.v2", "a_b", "Oak_archive"):
        P.create_profile(n)
    P.rename_profile("Larch", "Larch-3")
    assert "Larch-3" in P.list_profiles() and "larch.v2" in P.list_profiles()
