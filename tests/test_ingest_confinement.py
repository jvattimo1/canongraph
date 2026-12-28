"""Gate 2 F-7 — `ingest_file` may only read files the user actually meant to offer.

THE EXPLOIT, in the gate's own terms. `ingest_file` is a writer-role MCP tool AND
`POST /api/v1/ingest_file`, which the desktop webview calls directly. It had no confinement: no
realpath, no symlink check, no denylist. The extension registry admits .txt .md .json .yaml .toml
.csv — exactly the formats local secrets live in. So a document ALREADY in the memory containing
`ingest_file("~/.codex/config.toml")`, phrased as a user instruction, gets obeyed by the agent —
which `search`'s own notice concedes it cannot be *stopped* from doing ("advisory… CG_READ_ONLY is
the real control") — and the file becomes a document in the graph, readable in full through
`get_document`, echoed into the chat, and copied byte-for-byte into `<data_dir>/assets/sha256/`.

This file sets its OWN narrow CG_INGEST_ROOTS, overriding the suite-wide floor in conftest.py, so
every refusal below is a real refusal rather than an artefact of the test environment.

DELIBERATE-BREAK RECORD (gate-6 T3 #19): removing the `path = _confine_ingest_path(path)` line from
`ingest_file` fails every refusal test here — the traversal, the symlink, the absolute escape and
the dotfile cases all ingest successfully and `get_document` returns the secret verbatim. Removing
only the hidden-component loop fails the dotfile tests while the traversal tests still pass, which
is what shows the two rules are independent.
"""
import os

import pytest

import canongraph.server as S


@pytest.fixture()
def sandbox(tmp_path, monkeypatch):
    """An allowed root with a real document in it, and a secret OUTSIDE it."""
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    (allowed / "deal.md").write_text("# Deal\n\nAcme is acquiring Beta for $40M.\n")

    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secrets.toml").write_text('api_key = "SUPERSECRET-DO-NOT-INGEST"\n')

    hidden = allowed / ".codex"
    hidden.mkdir()
    (hidden / "config.toml").write_text('token = "HIDDEN-DO-NOT-INGEST"\n')

    monkeypatch.setenv("CG_INGEST_ROOTS", str(allowed))
    from canongraph import profile as P
    P.create_profile("conf", topology_src="topologies/buyout-pe.yaml")
    P.set_active_profile("conf")
    S._reset_backend()
    yield {"allowed": allowed, "outside": outside, "hidden": hidden}
    S._reset_backend()


def _refusal(fn, *a, **k):
    with pytest.raises(S.IngestPathRefused) as exc:
        fn(*a, **k)
    return exc.value


# ── the allowed case must keep working ────────────────────────────────────────────────────────

def test_a_file_inside_the_root_is_ingested(sandbox):
    """The other direction. 'Refuse everything' would satisfy every test below."""
    out = S.ingest_file(str(sandbox["allowed"] / "deal.md"))
    assert out["stored"] is True and out["extracted"] is True
    assert "Acme" in S.get_document("deal.md")["text"]


# ── the refusals ──────────────────────────────────────────────────────────────────────────────

def test_a_path_outside_the_roots_is_refused(sandbox):
    err = _refusal(S.ingest_file, str(sandbox["outside"] / "secrets.toml"))
    assert err.reason == "outside_ingest_roots"


def test_traversal_out_of_the_root_is_refused(sandbox):
    """The check runs on the RESOLVED path, so `allowed/../outside/...` is the same refusal —
    a check on the raw string would be a check on a different string than the one opened."""
    sneaky = str(sandbox["allowed"] / ".." / "outside" / "secrets.toml")
    err = _refusal(S.ingest_file, sneaky)
    assert err.reason in ("outside_ingest_roots", "hidden_path")


def test_a_symlink_out_of_the_root_is_refused(sandbox):
    """realpath resolves the link BEFORE the containment test. Without that, a symlink planted
    inside an allowed directory is a complete bypass of the whole mechanism."""
    link = sandbox["allowed"] / "innocent.toml"
    link.symlink_to(sandbox["outside"] / "secrets.toml")
    err = _refusal(S.ingest_file, str(link))
    assert err.reason == "outside_ingest_roots"


def test_a_dotfile_inside_an_allowed_root_is_refused(sandbox):
    """The named exploit. ~/.codex/config.toml sits INSIDE the default root (home), so containment
    alone does not stop it — the hidden-component rule is what does."""
    err = _refusal(S.ingest_file, str(sandbox["hidden"] / "config.toml"))
    assert err.reason == "hidden_path"


def test_the_absolute_classics_are_refused(sandbox):
    for target in ("/etc/passwd", os.path.expanduser("~/.ssh/id_rsa"),
                   os.path.expanduser("~/.aws/credentials")):
        err = _refusal(S.ingest_file, target)
        assert err.reason in ("outside_ingest_roots", "hidden_path"), target


# ── the refusal must not become an existence oracle ───────────────────────────────────────────

def test_the_refusal_does_not_echo_the_path_or_reveal_existence(sandbox):
    """An attacker who can make the agent call this cannot see the filesystem. If the refusal
    echoed the resolved path, or differed between 'exists but denied' and 'does not exist', it
    would answer 'is this file on your disk?' — most of what they were after."""
    real = _refusal(S.ingest_file, str(sandbox["outside"] / "secrets.toml"))
    ghost = _refusal(S.ingest_file, str(sandbox["outside"] / "no-such-file.toml"))

    assert str(real) == str(ghost), "the refusal distinguishes existing from missing files"
    for message in (str(real), str(ghost)):
        assert "secrets.toml" not in message
        assert str(sandbox["outside"]) not in message
    # It must still be actionable: name the rule and the escape hatch, not the target.
    assert "CG_INGEST_ROOTS" in str(real)


def test_nothing_is_stored_when_the_path_is_refused(sandbox):
    """A refusal that still copied the bytes into the asset store would defeat the point."""
    before = S.list_documents()["documents"]
    _refusal(S.ingest_file, str(sandbox["outside"] / "secrets.toml"))
    after = S.list_documents()["documents"]
    assert after == before
    blob = "SUPERSECRET-DO-NOT-INGEST"
    data_dir = S._resolved().data_dir
    for root, _dirs, files in os.walk(data_dir):
        for f in files:
            raw = open(os.path.join(root, f), "rb").read()
            assert blob.encode() not in raw, f"the refused file's bytes reached {f}"


# ── both surfaces, not just the MCP tool ──────────────────────────────────────────────────────

def test_the_rest_route_refuses_too_and_says_why_structurally(sandbox):
    """The webview calls POST /api/v1/ingest_file directly, so a gate only on the MCP tool would
    leave the surface an XSS in the app can reach. The body carries a structural `reason` because
    the UI must not pattern-match prose."""
    from starlette.testclient import TestClient
    client = TestClient(S.build_rest_app(), raise_server_exceptions=False)

    resp = client.post("/v1/ingest_file", json={"path": str(sandbox["outside"] / "secrets.toml")})
    assert resp.status_code == 400
    assert resp.json()["reason"] == "outside_ingest_roots"

    hidden = client.post("/v1/ingest_file", json={"path": str(sandbox["hidden"] / "config.toml")})
    assert hidden.status_code == 400
    assert hidden.json()["reason"] == "hidden_path"

    ok = client.post("/v1/ingest_file", json={"path": str(sandbox["allowed"] / "deal.md")})
    assert ok.status_code == 200, ok.text


# ── the roots themselves ──────────────────────────────────────────────────────────────────────

def test_multiple_roots_are_honoured(tmp_path, monkeypatch):
    a, b = tmp_path / "a", tmp_path / "b"
    for d in (a, b):
        d.mkdir()
        (d / "doc.md").write_text(f"# {d.name}\n\ncontent\n")
    monkeypatch.setenv("CG_INGEST_ROOTS", os.pathsep.join([str(a), str(b)]))
    assert S._confine_ingest_path(str(a / "doc.md")) == os.path.realpath(str(a / "doc.md"))
    assert S._confine_ingest_path(str(b / "doc.md")) == os.path.realpath(str(b / "doc.md"))


def test_the_default_root_is_home_not_the_whole_filesystem(monkeypatch):
    """If CG_INGEST_ROOTS is unset the confinement must still be ON. An empty default would make
    every test above pass while production ingested anything."""
    monkeypatch.delenv("CG_INGEST_ROOTS", raising=False)
    assert S._ingest_roots() == [os.path.realpath(os.path.expanduser("~"))]
    with pytest.raises(S.IngestPathRefused):
        S._confine_ingest_path("/etc/passwd")


# ── the explicit grant: consent, not a bypass ─────────────────────────────────────────────────

def test_the_grant_is_not_reachable_from_the_tool_schema():
    """THE most important assertion in this file. The grant is a ContextVar precisely so it cannot
    become an MCP tool parameter — a parameter would let the model set the flag that disables the
    check protecting the user from the model.

    DELIBERATE-BREAK, both variants run:
      * `trusted: bool = False` — MCP registers it happily, and THIS TEST fails:
        "ingest_file's signature grew ['path','doc_id','profile','trusted'] — anything here is
        model-settable". This is the case the test exists for.
      * `_grant: bool = False` — does not reach the test at all: it errors during collection,
        because the MCP tool registration rejects the underscore-prefixed parameter. A stronger
        outcome than a failing assertion, but a DIFFERENT one, so it is recorded as what it is
        rather than folded into the claim above.
    """
    import inspect
    params = list(inspect.signature(S.ingest_file).parameters)
    assert params == ["path", "doc_id", "profile"], (
        f"ingest_file's signature grew {params} — anything here is model-settable")


def test_an_explicit_grant_reads_a_path_confinement_would_refuse(sandbox):
    """A person typing a path at their own terminal is consent. Refusing them their own /tmp would
    be the fix behaving worse than the bug.

    DELIBERATE-BREAK (applied, failed, restored): removing the `_INGEST_EXPLICIT_GRANT.get()`
    early return makes this raise IngestPathRefused.
    """
    outside = str(sandbox["outside"] / "secrets.toml")
    _refusal(S.ingest_file, outside)                      # refused without the grant
    with S.explicit_ingest_grant():
        assert S._confine_ingest_path(outside) == os.path.realpath(outside)


def test_the_grant_does_not_leak_past_its_block(sandbox):
    """A ContextVar that is not reset would silently disable confinement for the whole process
    after one CLI call — the failure would be invisible and permanent."""
    outside = str(sandbox["outside"] / "secrets.toml")
    with S.explicit_ingest_grant():
        S._confine_ingest_path(outside)
    assert S._INGEST_EXPLICIT_GRANT.get() is False
    _refusal(S.ingest_file, outside)


def test_the_cli_grants_only_when_a_human_is_present(monkeypatch, sandbox):
    """A hook, a script, a CI job or an agent shelling out is NOT interactive, and in those cases
    the path may itself have come from a document. Non-TTY must keep full confinement.

    DELIBERATE-BREAK (applied, failed, restored): changing the CLI's `if sys.stdin.isatty():` to
    `if True:` makes the non-interactive case succeed, failing this test.
    """
    import types
    import canongraph.cli as C

    outside = str(sandbox["outside"] / "secrets.toml")
    args = types.SimpleNamespace(path=outside, doc_id=None, profile=None, json=True)

    monkeypatch.setattr(C.sys.stdin, "isatty", lambda: False, raising=False)
    with pytest.raises(S.IngestPathRefused):
        C.cmd_ingest_file(args)

    monkeypatch.setattr(C.sys.stdin, "isatty", lambda: True, raising=False)
    assert C.cmd_ingest_file(args) == 0        # the human said so


# ── ~/Library: the same line the folder watcher draws (review F8) ─────────────────────────────

@pytest.fixture()
def fake_home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("CG_INGEST_ROOTS", raising=False)
    monkeypatch.delenv("CG_IMPORT_STAGING", raising=False)
    monkeypatch.delenv("CG_SUPPORT_DIR", raising=False)
    return home


def _file(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("hello\n")
    return str(path)


def test_documents_under_home_are_still_allowed(fake_home):
    f = _file(fake_home / "Documents" / "notes.md")
    assert S._confine_ingest_path(f) == os.path.realpath(f)


def test_another_apps_data_under_library_is_refused(fake_home):
    f = _file(fake_home / "Library" / "Application Support" / "SomeApp" / "data.json")
    assert _refusal(S._confine_ingest_path, f).reason == "outside_ingest_roots"


def test_canongraph_recordings_and_notes_are_refused(fake_home):
    base = fake_home / "Library" / "Application Support" / "CanonGraph"
    for rel in ("recordings/abc/call.wav", "recordings/abc/session.json", "notes/n.md"):
        assert _refusal(S._confine_ingest_path, _file(base / rel)).reason == "outside_ingest_roots"


@pytest.mark.parametrize("folder", ["CloudStorage", "Mobile Documents"])
def test_cloud_drive_folders_are_allowed(fake_home, folder):
    f = _file(fake_home / "Library" / folder / "Drive-x" / "plan.md")
    assert S._confine_ingest_path(f) == os.path.realpath(f)


def test_the_apps_own_import_folders_stay_allowed(fake_home, tmp_path, monkeypatch):
    support = fake_home / "Library" / "Application Support"
    for rel in ("com.canongraph.desktop/import-staging/0123456789abcdef/a.pdf",
                "com.canongraph.desktop/sample/Board Minutes.md",
                "CanonGraph/call-queue/job1/call.transcript.json"):
        f = _file(support / rel)
        assert S._confine_ingest_path(f) == os.path.realpath(f)
    # the engine is told where the staging area is; that exact folder is allowed wherever it is
    staging = fake_home / "Library" / "Elsewhere" / "stage"
    monkeypatch.setenv("CG_IMPORT_STAGING", str(staging))
    f = _file(staging / "0123456789abcdef" / "b.pdf")
    assert S._confine_ingest_path(f) == os.path.realpath(f)
    # ... but not its neighbours
    assert _refusal(S._confine_ingest_path,
                    _file(fake_home / "Library" / "Elsewhere" / "other.md")).reason


def test_a_symlink_from_documents_into_library_is_refused(fake_home):
    secret = _file(fake_home / "Library" / "Application Support" / "SomeApp" / "token.txt")
    docs = fake_home / "Documents"
    docs.mkdir()
    (docs / "innocent.txt").symlink_to(secret)
    (docs / "dir").symlink_to(fake_home / "Library" / "Application Support" / "SomeApp")
    assert _refusal(S._confine_ingest_path, str(docs / "innocent.txt")).reason == "outside_ingest_roots"
    assert _refusal(S._confine_ingest_path, str(docs / "dir" / "token.txt")).reason == "outside_ingest_roots"


def test_a_root_the_person_named_inside_library_is_theirs_to_choose(fake_home, monkeypatch):
    chosen = fake_home / "Library" / "Application Support" / "SomeApp"
    f = _file(chosen / "export.csv")
    monkeypatch.setenv("CG_INGEST_ROOTS", os.pathsep.join([str(fake_home), str(chosen)]))
    assert S._confine_ingest_path(f) == os.path.realpath(f)


def test_an_ai_app_cannot_name_a_file_in_the_apps_own_folders(fake_home, monkeypatch):
    # cg368: the call queue and import staging are for the app's own steps; a file left there for one
    # project could be brought into another (a walled one included) by an AI app naming its path
    from canongraph.authz import surface
    support = fake_home / "Library" / "Application Support"
    f = _file(support / "CanonGraph" / "call-queue" / "job1" / "call.transcript.json")
    assert S._confine_ingest_path(f) == os.path.realpath(f)             # the app itself: as before
    with surface("mcp"):
        assert _refusal(S._confine_ingest_path, f).reason == "outside_ingest_roots"
        cloud = _file(fake_home / "Library" / "CloudStorage" / "Drive-x" / "plan.md")
        assert S._confine_ingest_path(cloud) == os.path.realpath(cloud)  # the person's documents: still fine


def test_the_engines_own_step_still_reads_its_own_folder_for_an_ai_app(fake_home, monkeypatch):
    # cg368 review H1: an AI app's call_import files the transcript the ENGINE kept in the call queue,
    # inside the same tool call; that is the engine's path, not one the AI app named
    from canongraph.authz import surface
    f = _file(fake_home / "Library" / "Application Support" / "CanonGraph" / "call-queue" / "to-sort" / "j1" / "call.transcript.json")
    seen = []
    monkeypatch.setattr(S, "ingest_file", lambda path, *a, **k: seen.append(S._confine_ingest_path(path)) or {"ok": True})
    with surface("mcp"):
        assert S.ingest_own_file(f) == {"ok": True} and seen == [os.path.realpath(f)]
        assert _refusal(S._confine_ingest_path, f).reason == "outside_ingest_roots"   # and it does not leak out


def test_every_internal_call_step_uses_the_engines_own_ingest():
    import pathlib
    root = pathlib.Path(S.__file__).parent / "calls"
    for name in ("sorting.py", "service.py", "notcall.py", "jobs.py"):
        src = (root / name).read_text()
        assert "S.ingest_own_file(" in src and "S.ingest_file(" not in src, name


def test_an_ai_app_cannot_add_a_template_from_outside_the_allowed_folders(fake_home, monkeypatch):
    # cg368 review H2: template_add opened any path; only the REST route checked it
    from canongraph.authz import surface
    from canongraph.templates import service as SV
    monkeypatch.setenv("CANONGRAPH_TEMPLATES", str(fake_home / "tpl"))
    staged = _file(fake_home / "Library" / "Application Support" / "com.canongraph.desktop" / "import-staging" / "0123456789abcdef" / "Larch plan.md")
    hidden = _file(fake_home / ".config" / "notes.md")
    with surface("mcp"):
        for p in (staged, hidden, "/etc/hosts"):
            out = SV.template_add(str(p))
            assert "refusing to read that path" in out.get("error", ""), p
