"""Gate 4 I4 (+ M9) — the memories rail was decorative, and the stub copy still shipped.

I4. `renderMemoryList` built an `<li>` per memory, set `dataset.memory` on it, marked one active —
and attached no click handler anywhere in the file. It could not have worked in any case: the REST
route table had `GET /v1/profiles` and `POST /v1/profiles` (create) and no `use_profile` at all, so
the desktop app was permanently bound to whatever memory the sidecar happened to start on. A user
with three memories could see all three, create a fourth, and use exactly one.

Two halves existed; only the engine one is pinned here.

  * THE ROUTE. `POST /v1/use_profile` reuses the existing `use_profile` verb and carries the same
    gate its MCP twin does — CG_READ_ONLY, the writer role, CANONGRAPH_LOCK_MEMORIES, and the
    `admin` role — asserted AT THE CALL, because a REST request never passes through the MCP
    registration layer where two of those four live. (canongraph/authz.py counts seven prior
    instances of exactly that gap.) And because `use_profile` moves a PERSISTENT pointer without
    ever opening the graph, a target held by another CanonGraph process would otherwise switch
    "successfully" into a memory this process cannot read: the route probes the backend and rolls
    the pointer back, so the switch is all-or-nothing.

  * THE RAIL (switching from the UI). It lived in the retired desktop/ui/app.js; the Svelte app's memory store
(desktop/app/src/lib/stores/memory.svelte.ts) replaces it and is covered by the app's vitest
suite. Only the engine route is pinned here.
"""

import pytest
from starlette.testclient import TestClient

import canongraph.server as S


# The verbatim text a real Kùzu lock collision produces (same constant tests/test_memory_in_use.py
# captured from an actual two-process collision). `_is_graph_lock_error` matches on this phrasing.
REAL_KUZU_LOCK_MESSAGE = (
    "IO exception: Could not set lock on file : /tmp/x/graph.kuzu\n"
    "See the docs: https://docs.kuzudb.com/concurrency for more information.")


# ══ the REST route ═════════════════════════════════════════════════════════════════════════════

@pytest.fixture()
def client(tmp_path, monkeypatch):
    """Two memories, `alpha` active. Mirrors tests/test_rest_desktop_routes.py's fixture — a
    switch needs somewhere to switch TO, which is the one thing that fixture does not provide."""
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE",
              "CG_READ_ONLY", "CG_AUTH_TOKEN", "CG_TOKENS", "CANONGRAPH_LOCK_MEMORIES"):
        monkeypatch.delenv(v, raising=False)
    from canongraph import profile as P
    P.create_profile("alpha", topology_src="topologies/buyout-pe.yaml")
    P.create_profile("beta", topology_src="topologies/buyout-pe.yaml")
    P.set_active_profile("alpha")
    S._reset_backend()
    S._seed_process_target("alpha")
    yield TestClient(S.build_rest_app(), raise_server_exceptions=False)
    S._reset_backend()


def _on_disk_active():
    from canongraph.profile import read_active_profile
    return read_active_profile()


def test_switching_moves_the_process_target_and_the_on_disk_pointer(client):
    """The route exists at all, and the switch is REAL on all three surfaces the app depends on:
    the answer it gets back, this process's write target, and the pointer the CLI/viewer/capture
    read on their next run. Asserting only the JSON would pass on a handler that returned a
    plausible body and switched nothing.

    DELIBERATE-BREAK (applied, failed, restored): dropping the
    `Route("/v1/use_profile", _rest_use_profile, methods=["POST"])` line from build_rest_app's
    route table — i.e. the exact state this defect was found in — fails here with
    `AssertionError: Not Found / assert 404 == 200`.
    """
    resp = client.post("/v1/use_profile", json={"name": "beta"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["active"] == "beta"
    assert body["previous"] == "alpha"

    assert S._resolved().name == "beta", "the process's own write target did not move"
    assert _on_disk_active() == "beta", "the persistent pointer the CLI reads did not move"
    assert client.get("/v1/profiles").json()["active"] == "beta"


def test_switching_reports_the_target_counts_so_the_rail_can_repaint(client):
    """The rail's job after a switch is to show the NEW memory's numbers. The verb already
    computes them; the route must not drop them on the floor and force a second round trip that
    the app would race against.

    DELIBERATE-BREAK (applied, failed, restored): returning
    `JSONResponse({"active": result["active"], "previous": result["previous"]})` — a plausible,
    "just the essentials" body — fails with `KeyError: 'counts'`.
    """
    body = client.post("/v1/use_profile", json={"name": "beta"}).json()
    assert body["counts"] == {"entities": 0, "relationships": 0, "documents": 0}
    assert body["topology"]


def test_an_unknown_memory_is_a_400_and_nothing_switches(client):
    """`use_profile` validates the target with resolve_profile BEFORE moving the pointer, so an
    unknown name must fail closed. A 500 here would send the app down the "engine is broken"
    path for a typo.

    DELIBERATE-BREAK (applied, failed, restored): removing the
    `if "error" in result: raise _RestError(400, ...)` block returns 200 with an `error` key —
    `assert 200 == 400` — and the app would mark a nonexistent memory active.
    """
    resp = client.post("/v1/use_profile", json={"name": "no-such-memory"})
    assert resp.status_code == 400
    assert "no-such-memory" in resp.json()["error"]
    assert S._resolved().name == "alpha"
    assert _on_disk_active() == "alpha"


def test_a_missing_name_is_a_400_not_a_crash(client):
    """`_require_str` is load-bearing, not decoration.

    DELIBERATE-BREAK (applied, failed, restored): relaxing it to `name = body.get("name")` gives
    `assert 200 == 400` — `use_profile(None)` resolves to the ACTIVE profile and then writes that
    resolution back through `set_active_profile(None)`. A body-less POST would quietly rewrite the
    pointer. That is a sharper outcome than "a 500 leaks out", and it is why this test asserts the
    exact message rather than merely a 4xx.
    """
    resp = client.post("/v1/use_profile", json={})
    assert resp.status_code == 400
    assert resp.json()["error"] == "'name' (non-empty string) is required"
    assert _on_disk_active() == "alpha"


# ── the gate ──────────────────────────────────────────────────────────────────────────────────
#
# `use_profile` decides WHERE WRITES LAND, persistently, for this process and for every later CLI
# and capture run. All four conditions below are enforced on the MCP side; two of them (the
# registration-time role wrap and the LOCK_MEMORIES unregistration) fire only for an MCP tool call
# and are structurally invisible to a REST request. Each one is asserted here separately, and each
# asserts that NOTHING MOVED — a 403 that switched anyway would be the worst of both.

def test_a_reader_token_cannot_switch_memories(client):
    """Below `writer` is below everything. Pinned separately from the admin check because they
    are different lines with different messages, and a single test would pass with either.

    The message is pinned EXACTLY, not by substring. Every refusal on this route is a 403 and
    most of them contain the word "admin", so a substring check would be satisfied by whichever
    gate happened to fire — which is how a test ends up guarding nothing (gate 6, rule 3).

    DELIBERATE-BREAK (applied, failed, restored): deleting `_require_write_role()` from
    `_rest_use_profile` — the reader is still refused, but by the ADMIN line one below it, so the
    pinned message fails: `assert "forbidden: switching the active memory requires the 'admin'
    role" == "forbidden: this token's role is read-only"`.
    """
    token = S._REQUEST_ROLE.set("reader")
    try:
        resp = client.post("/v1/use_profile", json={"name": "beta"})
        assert resp.status_code == 403
        assert resp.json()["error"] == "forbidden: this token's role is read-only"
    finally:
        S._REQUEST_ROLE.reset(token)
    assert _on_disk_active() == "alpha"


def test_a_writer_token_cannot_switch_memories(client):
    """THE ONE THAT MATTERS. `use_profile` is in `_MEMORY_ADMIN_TOOLS`, so at the MCP layer it is
    registered behind `admin`, not merely `writer` (`_register_write_tools` → `_role_guarded`).
    A REST request never passes through registration, so the check has to be re-asserted at the
    call — the exact shape of the seven-times-repeated defect canongraph/authz.py documents.

    DEFENCE IN DEPTH IS REAL HERE, so the message is pinned exactly. Removing the route's
    `if not _role_allows("admin")` block alone does NOT let a writer through — `use_profile`'s own
    `_require_memory_admin` still refuses, and the route renders that as a 403 too. A test that
    asserted only `403` or only `"admin" in ...` would therefore pass with the route-level check
    deleted, which is precisely the non-guarding guard this repo has 31 of. Pinning the message
    makes it guard the line it is about.

    DELIBERATE-BREAK #1 (applied, failed, restored): removing the `if not _role_allows("admin")`
    block from `_rest_use_profile` — the writer is refused by the callee instead, so
    `assert "forbidden: switching the active memory requires the 'admin' role" ==
    "forbidden: `use_profile` requires the 'admin' role; your access token is 'writer'. Ask an
    admin for a higher-privilege token."`.

    DELIBERATE-BREAK #2 (applied, failed, restored): removing BOTH that block and the
    `_require_memory_admin("use_profile")` line from `use_profile` itself — i.e. relying on MCP
    registration the way create_profile's comment says the verbs used to — returns
    `assert 200 == 403` and then `assert 'beta' == 'alpha'`: a writer token relocates the memory
    every later write lands in.
    """
    token = S._REQUEST_ROLE.set("writer")
    try:
        resp = client.post("/v1/use_profile", json={"name": "beta"})
        assert resp.status_code == 403
        assert resp.json()["error"] == (
            "forbidden: switching the active memory requires the 'admin' role")
    finally:
        S._REQUEST_ROLE.reset(token)
    assert S._resolved().name == "alpha"
    assert _on_disk_active() == "alpha", "a writer token moved the persistent write target"


def test_lock_memories_refuses_the_switch(client, monkeypatch):
    """CANONGRAPH_LOCK_MEMORIES=1 is the "capture as you work, but do not restructure my memories"
    control. At the MCP layer it UNREGISTERS `use_profile` outright; REST bypasses registration.

    DELIBERATE-BREAK (applied, failed, restored): removing the CANONGRAPH_LOCK_MEMORIES block
    from `_rest_use_profile` leaves the callee's own `_require_memory_admin` to refuse it, so the
    status stays 403 but the message becomes the verb's own wording and
    `assert "refusing to switch the active memory" in "CANONGRAPH_LOCK_MEMORIES=1: refusing
    `use_profile`. Creating, switching, renaming, deleting a memory, ..."` fails. Same finding as
    the writer test: the route-level check is the FIRST line, not the only one.
    """
    monkeypatch.setenv("CANONGRAPH_LOCK_MEMORIES", "1")
    resp = client.post("/v1/use_profile", json={"name": "beta"})
    assert resp.status_code == 403
    assert "refusing to switch the active memory" in resp.json()["error"]
    assert _on_disk_active() == "alpha"


def test_read_only_mode_refuses_the_switch(client, monkeypatch):
    """CG_READ_ONLY=1 is the universal blast-radius control for untrusted retrieved content, and
    a memory switch is the write that redirects every other write.

    DELIBERATE-BREAK (applied, failed, restored): removing the `if _read_only()` block leaves the
    callee to refuse it, so the message assertion fails:
    `assert "read-only mode (CG_READ_ONLY=1)" in "CG_READ_ONLY=1: refusing `use_profile`. ..."`.
    """
    monkeypatch.setenv("CG_READ_ONLY", "1")
    resp = client.post("/v1/use_profile", json={"name": "beta"})
    assert resp.status_code == 403
    assert "read-only mode (CG_READ_ONLY=1)" in resp.json()["error"]
    assert _on_disk_active() == "alpha"


def test_the_callees_own_refusal_becomes_a_403_not_a_scrubbed_500(client, monkeypatch):
    """The defence-in-depth seam. `MemoryAdminDenied` subclasses ValueError, so if the route's
    checks and `require_memory_admin`'s ever disagree — a new condition added in authz.py, a role
    bound after the route checked — the callee's refusal must still reach the user as a refusal.
    Without the `except MemoryAdminDenied` it lands in the catch-all scrubber and a deliberate
    denial is reported as "internal error".

    DELIBERATE-BREAK (applied, failed, restored): removing the `except MemoryAdminDenied` clause
    gives `assert 500 == 403`, body `{"error": "internal error"}`.
    """
    def denied(name):
        raise S.MemoryAdminDenied("CANONGRAPH_LOCK_MEMORIES=1: refusing `use_profile`.")

    monkeypatch.setattr(S, "use_profile", denied)
    resp = client.post("/v1/use_profile", json={"name": "beta"})
    assert resp.status_code == 403
    assert "refusing `use_profile`" in resp.json()["error"]


# ── the held target ───────────────────────────────────────────────────────────────────────────

def test_switching_into_a_held_memory_rolls_the_pointer_back(client, monkeypatch):
    """`use_profile` resolves the profile and moves the pointer; it never opens the graph. Kùzu's
    lock is only discovered when something builds the backend — which, without the probe, is some
    later tab call. The user would then be left with a PERSISTENT pointer on a memory this
    process cannot read: the rail says beta, every tab 409s, and the CLI and the next session
    follow the same broken pointer. All-or-nothing instead.

    DELIBERATE-BREAK (applied, failed, restored): removing the `await asyncio.to_thread(_backend)`
    probe and its rollback returns 200 and leaves the pointer on the held memory —
    `assert 200 == 409`, then `assert 'beta' == 'alpha'`. Removing ONLY the rollback (keeping the
    probe) still answers 409 but strands the pointer: `assert 'beta' == 'alpha'` on the last two
    assertions. Both were run.
    """
    from canongraph.profile import resolve_profile
    held_dir = resolve_profile(explicit="beta").data_dir
    real_make_backend = S.make_backend

    def locked(topo, backend=None, data_dir=None, **kw):
        if data_dir == held_dir:
            raise RuntimeError(REAL_KUZU_LOCK_MESSAGE)
        return real_make_backend(topo, backend=backend, data_dir=data_dir, **kw)

    monkeypatch.setattr(S, "make_backend", locked)

    resp = client.post("/v1/use_profile", json={"name": "beta"})
    assert resp.status_code == 409, resp.text
    body = resp.json()
    # STRUCTURAL, so the UI never pattern-matches prose: same contract as every other 409.
    assert body["reason"] == "memory_in_use"
    assert body["profile"] == "beta"

    assert S._resolved().name == "alpha", "the process target was left on the memory it can't open"
    assert _on_disk_active() == "alpha", "the persistent pointer was left on the held memory"
    assert client.get("/v1/profiles").json()["active"] == "alpha"


def test_a_non_lock_failure_while_probing_is_still_a_scrubbed_500(client, monkeypatch):
    """Do not widen the fix. The rollback is for the ONE case the user can act on; a genuine fault
    opening the target must still be scrubbed, exactly as it is everywhere else, and must not have
    its filesystem detail echoed back through this new route.

    DELIBERATE-BREAK (applied, failed, restored): broadening the probe's `except MemoryInUse` to
    `except Exception` and re-raising it as `MemoryInUse(profile=name)` gives `assert 409 == 500`
    — a corrupt store would be reported to the user as "quit your other CanonGraph process", and
    the retry that advice implies can never work.
    """
    from canongraph.profile import resolve_profile
    held_dir = resolve_profile(explicit="beta").data_dir
    real_make_backend = S.make_backend

    def boom(topo, backend=None, data_dir=None, **kw):
        if data_dir == held_dir:
            raise RuntimeError("IO exception: some other catastrophe at /etc/shadow")
        return real_make_backend(topo, backend=backend, data_dir=data_dir, **kw)

    monkeypatch.setattr(S, "make_backend", boom)
    resp = client.post("/v1/use_profile", json={"name": "beta"})
    assert resp.status_code == 500
    assert resp.json() == {"error": "internal error"}
    assert "/etc/shadow" not in resp.text


def test_switching_away_from_a_held_memory_still_works(client, monkeypatch):
    """The other direction, and the one that makes switching an ESCAPE HATCH rather than another
    trap: the memory you are ON is held, and the one you are going TO is fine. A probe that failed
    open on the source, or a rollback that fired on any backend error, would strand the user.

    DELIBERATE-BREAK (applied, failed, restored): moving the `await asyncio.to_thread(_backend)`
    probe to BEFORE the `use_profile` call — i.e. probing the memory being left instead of the one
    being entered — fails with
    `AssertionError: {"error":"the memory 'alpha' is open in another CanonGraph process",
    "reason":"memory_in_use","profile":"alpha"} / assert 409 == 200`: the user is locked out of
    the only door out of a held memory.
    """
    from canongraph.profile import resolve_profile
    held_dir = resolve_profile(explicit="alpha").data_dir
    real_make_backend = S.make_backend

    def locked(topo, backend=None, data_dir=None, **kw):
        if data_dir == held_dir:
            raise RuntimeError(REAL_KUZU_LOCK_MESSAGE)
        return real_make_backend(topo, backend=backend, data_dir=data_dir, **kw)

    monkeypatch.setattr(S, "make_backend", locked)
    assert client.get("/v1/documents").status_code == 409          # alpha really is unusable
    resp = client.post("/v1/use_profile", json={"name": "beta"})
    assert resp.status_code == 200, resp.text
    assert _on_disk_active() == "beta"
    assert client.get("/v1/documents").status_code == 200
