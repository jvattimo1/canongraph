"""cg352 - an independent review of cg351 (the wall gate keyed on the MCP surface). Real stores with the
invented passages of test_cg350_review (Larch, Alder, Sorrel, Birch). Pins: what the surface change does
to every other reader of `authz.REQUEST_SURFACE`; that the surface is set for the call and reset after
it, follows a worker thread the call waits on and does NOT follow a background thread; what an AI app
learns of a walled project from list_profiles / memory_status; that an AI app can follow the person's
own switch into or out of a walled project; and that an unreadable card fails closed."""
from __future__ import annotations

import asyncio
import json
import threading

import pytest

from canongraph import authz
from canongraph import cards as C
from canongraph import profile as P
from canongraph import proposals
from canongraph.authz import surface
from tests.test_cg350_review import MARK, NAMES, Q, TEXT, be, home, named_search  # noqa: F401

WALL = "Not used by other projects"


# ── item 1: the other readers of REQUEST_SURFACE ────────────────────────────────────────────────────

def test_attribution_is_the_same_for_an_mcp_call_and_a_call_with_no_surface(home):
    """server._actor: only "rest" is the person; "mcp" and None (stdio reads before cg351) are both `assistant`."""
    S = be("Larch")
    with surface(None):
        none = S._actor()
    with surface("mcp"):
        mcp = S._actor()
    with surface("rest"):
        rest = S._actor()
    assert none == mcp == "assistant" and rest == authz.DESKTOP_PERSON


def test_only_an_mcp_resolution_carries_via_mcp(home):
    """proposals.build_resolution: `via: "mcp"` (re-verifiable) under "mcp" only; every resolution writer is
    a write tool, which already ran under "mcp" through _role_guarded before cg351."""
    with surface("mcp"):
        assert proposals.build_resolution("p1", "accepted", "assistant", "t").get("via") == "mcp"
    for s in (None, "rest"):
        with surface(s):
            assert "via" not in proposals.build_resolution("p1", "accepted", "assistant", "t")


def _tool_probe(S, name, fn):
    S._register_read_tools()
    S._register_write_tools()
    if name in S.mcp._tool_manager._tools:
        S.mcp.remove_tool(name)
    S.mcp.add_tool(fn, name=name, description="probe")


def test_the_mcp_door_sets_the_surface_for_the_call_and_resets_it_after(home):
    S = be("Larch")
    seen = {}

    def probe() -> str:
        seen["call"] = authz.REQUEST_SURFACE.get()
        return "ok"
    _tool_probe(S, "cg352_probe", probe)
    try:
        async def go():
            await S.mcp._tool_manager.call_tool("cg352_probe", {}, convert_result=False)
            seen["after"] = authz.REQUEST_SURFACE.get()
        asyncio.run(go())
    finally:
        S.mcp.remove_tool("cg352_probe")
    assert seen == {"call": "mcp", "after": None}


def test_the_surface_follows_a_worker_thread_but_not_a_background_thread(home):
    """asyncio.to_thread / anyio copy the context (the call waits on them: gated); a background job a call
    starts with threading.Thread runs with no surface (the engine's own work: not refused)."""
    S = be("Larch")
    seen = {}

    async def probe() -> str:
        seen["to_thread"] = await asyncio.to_thread(authz.REQUEST_SURFACE.get)
        t = threading.Thread(target=lambda: seen.__setitem__("thread", authz.REQUEST_SURFACE.get()))
        t.start()
        t.join()
        return "ok"
    _tool_probe(S, "cg352_probe2", probe)
    try:
        asyncio.run(S.mcp._tool_manager.call_tool("cg352_probe2", {}, convert_result=False))
    finally:
        S.mcp.remove_tool("cg352_probe2")
    assert seen == {"to_thread": "mcp", "thread": None}


def test_a_background_thread_started_by_an_mcp_call_still_binds_a_walled_project(home):
    """A job queued by an AI app's call that later works on a walled project (the import queue, call
    filing) runs with no surface and is not refused."""
    C.set_share("Alder", "off")
    S = be("Larch")
    out = {}

    def job():
        try:
            with S._bind_profile("Alder"):
                out["name"] = S._resolved().name
        except Exception as e:  # noqa: BLE001
            out["error"] = str(e)
    with surface("mcp"):
        t = threading.Thread(target=job)
        t.start()
        t.join()
    assert out == {"name": "Alder"}


# ── item 4: what an AI app learns of a walled project, and following the person's switch ────────────

@pytest.mark.parametrize("walled", ["Alder", "Larch"])
def test_list_profiles_gives_an_ai_app_only_the_name_across_a_wall(home, walled):
    C.set_share("Alder", "off")
    if walled == "Larch":
        C.set_share("Alder", "linked")
        C.set_share("Larch", "off")
    P.write_about("Alder", "Alder about: Quillfeather budget is large")
    S = be("Larch")
    with surface("mcp"):
        rows = {r["name"]: r for r in S.list_profiles()["profiles"]}
        mem = {r["name"]: r for r in S.memory_status()["memories"]}
    assert rows["Alder"] == {"name": "Alder", "active": False}
    assert mem["Alder"] == {"name": "Alder", "default_write_target": False}
    assert "Quillfeather" not in json.dumps(rows) and MARK["Alder"] not in json.dumps(rows)
    assert rows["Larch"].get("counts") and mem["Larch"].get("documents") is not None   # its own: in full
    # the desktop page and the engine still see everything
    for s in ("rest", None):
        with surface(s):
            assert "counts" in {r["name"]: r for r in S.list_profiles()["profiles"]}["Alder"]
            assert "documents" in {r["name"]: r for r in S.memory_status()["memories"]}["Alder"]


def test_list_profiles_between_unwalled_projects_is_unchanged(home):
    for n in ("Alder", "Sorrel", "Birch"):
        C.link("Larch", n)                          # cg354: details only for the projects it may read
    S = be("Larch")
    with surface("mcp"):
        rows = {r["name"]: r for r in S.list_profiles()["profiles"]}
        mem = {r["name"]: r for r in S.memory_status()["memories"]}
    assert all("counts" in r and "topology" in r for r in rows.values())
    assert all("documents" in r for r in mem.values())


@pytest.mark.parametrize("walled", ["Alder", "Larch"])
def test_an_ai_app_follows_the_person_into_or_out_of_a_walled_project(home, walled):
    """The stdio MCP process stays on Larch; the person opens Alder in the app (the on-disk pointer)."""
    C.set_share(walled, "off")
    S = be("Larch")
    with surface("mcp"):
        refused = S.use_profile("Alder")               # the person has not opened Alder: refused
    assert WALL in refused.get("error", "")
    P.set_active_profile("Alder")                      # the person opens Alder in the app
    with surface("mcp"):
        out = S.use_profile("Alder")
    assert out.get("active") == "Alder", out
    assert S._active_name() == "Alder"


def test_the_refusal_names_the_project_only(home):
    C.set_share("Alder", "off")
    S = be("Larch")
    with surface("mcp"):
        err = S.use_profile("Alder")["error"]
    assert "Alder" in err and MARK["Alder"] not in err and "Quillfeather" not in err


# ── fail closed ───────────────────────────────────────────────────────────────────────────────────

def test_an_unreadable_card_counts_as_walled(home):
    S = be("Larch")
    C.path_for("Alder").write_text("{ not json", encoding="utf-8")
    C._CACHE.clear()
    assert S._walled("Alder")
    with surface("mcp"):
        assert S._wall_words("Alder")
        assert MARK["Alder"] not in named_search("Larch", Q["Alder"], "Alder")


def test_a_project_with_no_card_has_the_default_setting(home):
    S = be("Larch")
    C.path_for("Alder").unlink()
    C._CACHE.clear()
    assert not S._walled("Alder")
    with surface("mcp"):
        assert S._wall_words("Alder") is None
