"""u1: the local, content-free usage log. A row holds a time, a surface, an allowlisted kind, a duration,
an ok flag, a reply size and a project slot, and nothing else; no parameter can carry content into it."""
import asyncio
import json
import os
import sqlite3
import stat
import time

import pytest

from canongraph import usage_log as U

SENTINEL = "Larch-Sorrel-Birch-Q3-margin"
REAL_CTX = U._project_ctx          # what the engine really reads: the project already bound, no side effects


@pytest.fixture
def sup(tmp_path, monkeypatch):
    """A support folder of its own, one open project folder, and nothing left open afterwards."""
    d = tmp_path / "support"
    monkeypatch.setenv("CG_SUPPORT_DIR", str(d))
    monkeypatch.delenv("CG_USAGE_LOG", raising=False)
    proj = tmp_path / "Alder Project"
    proj.mkdir()
    monkeypatch.setattr(U, "_project_ctx", lambda: (str(proj), str(proj), True))
    U.close()
    yield d
    U.close()


def rows(sup, sql="SELECT at, surface, kind, ms, ok, reply_chars, slot FROM event ORDER BY id"):
    U.flush()
    path = os.path.join(str(sup), U.FILENAME)
    if not os.path.exists(path):
        return []
    conn = sqlite3.connect(path)
    try:
        return conn.execute(sql).fetchall()
    finally:
        conn.close()


# ── the hard rule: no content, by construction ─────────────────────────────────────────────────

def test_a_normal_row_has_exactly_the_allowed_fields(sup):
    U.record("ai_app", "search", 12.4, True, 300)
    (at, surface, kind, ms, ok, chars, slot), = rows(sup)
    assert (surface, kind, ms, ok, chars, slot) == ("ai_app", "search", 12, 1, 512, 1)
    assert abs(at - time.time()) < 5
    cols = [r[1] for r in sqlite3.connect(os.path.join(str(sup), U.FILENAME)).execute("PRAGMA table_info(event)")]
    assert cols == ["id", "at", "surface", "kind", "ms", "ok", "reply_chars", "slot"]


@pytest.mark.parametrize("bad", [
    SENTINEL, SENTINEL * 5000, "search " + SENTINEL, "manage_" + SENTINEL, b"search", None, 7, 3.5,
    ["search"], {"kind": "search"}, ("search",), "", "SEARCH", "screen_", "/Users/x/y.pdf"])
def test_a_kind_off_the_list_is_stored_as_other(sup, bad):
    U.record("app", bad, 1, True, 1)
    assert [r[2] for r in rows(sup)] == ["other"]


@pytest.mark.parametrize("bad", [SENTINEL, None, 5, ["app"], "APP", "app "])
def test_a_surface_off_the_list_is_not_stored(sup, bad):
    U.record(bad, "search", 1, True, 1)
    assert rows(sup) == []


@pytest.mark.parametrize("junk", [SENTINEL, SENTINEL * 9000, None, True, [SENTINEL], {"q": SENTINEL},
                                  float("nan"), float("inf"), -5, 10 ** 30, object()])
def test_content_in_a_number_field_cannot_be_stored(sup, junk):
    U.record("ai_app", "read", junk, junk, junk, slot=junk)
    (_at, surface, kind, ms, ok, chars, slot), = rows(sup)
    assert (surface, kind) == ("ai_app", "read")
    for v in (ms, ok, chars):
        assert isinstance(v, int)
    assert 0 <= ms <= 24 * 3600 * 1000 and 0 <= chars <= 2 ** 30 and ok in (0, 1)
    assert isinstance(slot, int) and 0 <= slot <= 10000


def test_no_text_of_any_argument_is_in_the_file(sup):
    for field in range(7):
        args = ["ai_app", "search", 1, True, 1, None]
        if field < 6:
            args[field if field != 5 else 5] = SENTINEL
        U.record(*args)
    U.record("ai_app", SENTINEL, SENTINEL, SENTINEL, SENTINEL, SENTINEL)
    U.close()
    for name in os.listdir(str(sup)):
        with open(os.path.join(str(sup), name), "rb") as fh:
            assert SENTINEL.encode() not in fh.read(), name
    assert all(isinstance(v, (int, float, str, type(None))) for r in rows(sup) for v in r)
    kinds = {r[2] for r in rows(sup)}
    assert kinds <= U.ALLOWED_KINDS


def test_every_stored_string_is_a_surface_or_an_allowed_kind(sup):
    for k in list(U.ALLOWED_KINDS)[:20] + [SENTINEL]:
        U.record("app", k)
    for surface, kind in {(r[1], r[2]) for r in rows(sup)}:
        assert surface in U.SURFACES and kind in U.ALLOWED_KINDS


def test_the_tracked_wrapper_stores_no_argument(sup):
    def tool(query: str, doc: str = "") -> str:
        return "reply"
    U.tracked("search")(tool)(SENTINEL, doc=SENTINEL)
    U.tracked(lambda b: b["query"])(tool)(SENTINEL)          # a kind function that returns content
    U.close()
    assert [r[2] for r in rows(sup)] == ["search", "other"]
    with open(os.path.join(str(sup), U.FILENAME), "rb") as fh:
        assert SENTINEL.encode() not in fh.read()


# ── the allowlist is complete ──────────────────────────────────────────────────────────────────

def test_every_screen_of_the_page_has_a_kind():
    import re
    ts = open(os.path.join(os.path.dirname(__file__), "..", "desktop", "app", "src", "lib", "stores",
                           "ui.svelte.ts"), encoding="utf-8").read()
    screens = re.search(r"export const SCREENS: Screen\[\] = \[(.*?)\]", ts, re.S).group(1)
    names = re.findall(r'"([a-z]+)"', screens)
    assert names and set("screen_" + n for n in names) == set(U.SCREEN_KINDS)


def test_every_manage_action_is_on_the_list():
    from canongraph import slim
    missing = sorted(set(slim._manage_table()) - set(U.MANAGE_ACTIONS) - {"mark"})   # mark has its own kinds
    assert not missing, missing


# ── the switch, caps, damage, locks, permissions ───────────────────────────────────────────────

@pytest.mark.parametrize("val", ["off", "0", "false", "No", " OFF "])
def test_the_environment_switch_stops_all_writes(sup, monkeypatch, val):
    monkeypatch.setenv("CG_USAGE_LOG", val)
    U.record("ai_app", "search", 1, True, 1)
    assert rows(sup) == [] and not os.path.exists(os.path.join(str(sup), U.FILENAME))


def test_the_marker_file_stops_all_writes(sup):
    os.makedirs(str(sup), exist_ok=True)
    open(os.path.join(str(sup), U.OFF_MARKER), "w").close()
    U.record("ai_app", "search", 1, True, 1)
    assert rows(sup) == []


def test_at_most_the_cap_in_rows(sup, monkeypatch):
    monkeypatch.setattr(U, "MAX_ROWS", 40)
    for i in range(130):
        U.record("app", "screen_ask", i, True, 0)
    n = rows(sup, "SELECT COUNT(*) FROM event")[0][0]
    assert n == 40
    assert rows(sup, "SELECT MAX(ms) FROM event")[0][0] == 129          # the newest are kept


def test_the_cap_is_200000_and_180_days():
    assert U.MAX_ROWS == 200_000 and U.MAX_DAYS == 180


def test_rows_older_than_180_days_are_dropped_on_write(sup, monkeypatch):
    monkeypatch.setattr(U, "_AGE_EVERY", 5)
    U.record("app", "screen_ask")
    U.flush()
    path = os.path.join(str(sup), U.FILENAME)
    conn = sqlite3.connect(path)
    old = time.time() - 181 * 86400
    conn.execute("INSERT INTO event (at, surface, kind, ms, ok, reply_chars, slot) VALUES (?,?,?,?,?,?,?)",
                 (old, "app", "screen_ask", 1, 1, 0, 1))
    conn.commit()
    conn.close()
    for _ in range(10):
        U.record("app", "screen_ask")
    assert rows(sup, "SELECT COUNT(*) FROM event WHERE at < %f" % (time.time() - 180 * 86400))[0][0] == 0


def test_a_damaged_file_never_reaches_the_caller_and_logging_resumes(sup):
    os.makedirs(str(sup), exist_ok=True)
    with open(os.path.join(str(sup), U.FILENAME), "wb") as fh:
        fh.write(b"this is not a database " * 50)
    assert U.tracked("search")(lambda: "answer")() == "answer"
    U.record("app", "screen_ask")
    assert [r[2] for r in rows(sup)][-1] == "screen_ask"


def test_a_locked_file_drops_the_row_quickly_and_does_not_raise(sup):
    U.record("app", "screen_ask")
    U.flush()
    path = os.path.join(str(sup), U.FILENAME)
    other = sqlite3.connect(path, timeout=0.1, isolation_level=None)
    other.execute("BEGIN IMMEDIATE")
    try:
        t0 = time.perf_counter()
        assert U.tracked("search")(lambda: "answer")() == "answer"
        assert time.perf_counter() - t0 < 1.0
        U.flush()                                # the writer meets the lock and drops the row
    finally:
        other.execute("ROLLBACK")
        other.close()
    assert [r[2] for r in rows(sup)] == ["screen_ask"]
    U.record("app", "screen_ask")
    assert len(rows(sup)) == 2


def test_an_unwritable_folder_never_reaches_the_caller(tmp_path, monkeypatch):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    monkeypatch.setenv("CG_SUPPORT_DIR", str(blocker / "sub"))
    monkeypatch.setattr(U, "_project_ctx", lambda: None)
    U.close()
    assert U.tracked("search")(lambda: "answer")() == "answer"


def test_the_files_are_private(sup):
    U.record("ai_app", "search", 1, True, 1)
    U.summary(7)
    for name in (U.FILENAME, U.SUMMARY_FILENAME):
        mode = stat.S_IMODE(os.stat(os.path.join(str(sup), name)).st_mode)
        assert mode == 0o600, (name, oct(mode))


def test_logging_costs_about_a_millisecond(sup):
    U.record("app", "screen_ask")                       # open the file, make the slot
    t0 = time.perf_counter()
    for _ in range(200):
        U.record("ai_app", "search", 1, True, 10)
    per = (time.perf_counter() - t0) / 200
    assert per < 0.005, per


# ── project slots ──────────────────────────────────────────────────────────────────────────────

def test_slots_are_numbered_in_order_of_first_use_and_not_derived_from_names(tmp_path, monkeypatch, sup):
    a, b = tmp_path / "Sorrel Acquisition Larch", tmp_path / "Rowan"
    a.mkdir()
    b.mkdir()
    cur = {"p": str(a)}
    monkeypatch.setattr(U, "_project_ctx", lambda: (cur["p"], cur["p"], True))
    U.record("app", "screen_ask")
    cur["p"] = str(b)
    U.record("app", "screen_ask")
    cur["p"] = str(a)
    U.record("app", "screen_ask")
    assert [r[6] for r in rows(sup)] == [1, 2, 1]
    tokens = [r[0] for r in rows(sup, "SELECT token FROM slot ORDER BY slot")]
    assert len(tokens) == 2 and len(set(tokens)) == 2
    for tok in tokens:
        for name in ("sorrel", "larch", "rowan", "acquisition"):
            assert name not in tok.lower()
    U.close()
    with open(os.path.join(str(sup), U.FILENAME), "rb") as fh:
        blob = fh.read().lower()
    for name in (b"sorrel", b"larch", b"rowan", b"acquisition", str(tmp_path).encode().lower()):
        assert name not in blob
    # the mapping from the project to its token is one small file in that project's own folder
    assert json.load(open(os.path.join(str(a), U.SLOT_FILENAME)))["token"] == tokens[0]
    assert json.load(open(os.path.join(str(b), U.SLOT_FILENAME)))["token"] == tokens[1]
    assert not any(n.startswith("usage_slot") for n in os.listdir(str(sup)))


def test_the_token_is_random_not_a_function_of_the_name(tmp_path, monkeypatch, sup):
    toks = []
    for i in range(2):
        d = tmp_path / ("same%d" % i) / "Birch"
        d.mkdir(parents=True)
        monkeypatch.setattr(U, "_project_ctx", lambda d=d: (str(d), str(d), True))
        U.record("app", "screen_ask")
        U.flush()
        toks.append(json.load(open(os.path.join(str(d), U.SLOT_FILENAME)))["token"])
    assert toks[0] != toks[1]


def test_a_project_without_a_folder_has_no_slot(sup, monkeypatch):
    monkeypatch.setattr(U, "_project_ctx", lambda: None)
    U.record("app", "screen_ask")
    assert rows(sup)[0][6] == 0


# ── the REST route ─────────────────────────────────────────────────────────────────────────────

def _client():
    from starlette.testclient import TestClient
    from canongraph import server as S
    return TestClient(S.build_rest_app())


def test_the_route_stores_an_app_kind_and_ignores_every_other_field(sup):
    c = _client()
    r = c.post("/v1/usage_event", json={"kind": "screen_calls", "q": SENTINEL, "title": SENTINEL,
                                        "ms": 99999, "slot": 7, "surface": "ai_app", "ok": False})
    assert r.status_code == 200 and r.json() == {"ok": True}
    row, = rows(sup)
    assert row[1:] == ("app", "screen_calls", 0, 1, 0, 1)
    U.close()
    with open(os.path.join(str(sup), U.FILENAME), "rb") as fh:
        assert SENTINEL.encode() not in fh.read()


@pytest.mark.parametrize("body", [{"kind": SENTINEL}, {"kind": "search"}, {"kind": 5}, {"kind": None},
                                  {}, [1, 2], "text", {"kind": ["screen_ask"]}])
def test_the_route_stores_anything_else_as_other(sup, body):
    r = _client().post("/v1/usage_event", json=body)
    assert r.status_code == 200
    assert [x[2] for x in rows(sup)] == ["other"]


def test_the_route_survives_a_broken_body(sup):
    r = _client().post("/v1/usage_event", content=b"{not json", headers={"content-type": "application/json"})
    assert r.status_code == 200 and [x[2] for x in rows(sup)] == ["other"]


def test_the_route_does_nothing_when_off(sup, monkeypatch):
    monkeypatch.setenv("CG_USAGE_LOG", "off")
    assert _client().post("/v1/usage_event", json={"kind": "screen_ask"}).status_code == 200
    assert rows(sup) == []


# ── the rollup ─────────────────────────────────────────────────────────────────────────────────

def _put(sup, seq, now):
    """seq: [(seconds from start, surface, kind, ms, ok, slot)] written straight into the file."""
    U.record("app", "screen_ask")                          # makes the file
    U.flush()
    conn = sqlite3.connect(os.path.join(str(sup), U.FILENAME))
    conn.execute("DELETE FROM event")
    for dt, surface, kind, ms, ok, slot in seq:
        conn.execute("INSERT INTO event (at, surface, kind, ms, ok, reply_chars, slot) VALUES (?,?,?,?,?,?,?)",
                     (now + dt, surface, kind, ms, ok, 10, slot))
    conn.commit()
    conn.close()


def test_the_summary_on_a_scripted_sequence(sup):
    now = 1_700_000_000.0 + 86400 * 3
    seq = [
        (-3 * 86400, "app", "screen_ask", 5, 1, 1),                  # day 1
        (0, "ai_app", "search", 100, 1, 1),                          # S1: read at +60 -> then-read
        (60, "ai_app", "read", 20, 1, 1),
        (100, "ai_app", "search", 300, 2, 1),                        # S2: search at +160 (60 s), no read -> then-search
        (160, "ai_app", "search", 200, 1, 1),                        # S3: nothing after in 90 s; read at +400 too late
        (400, "ai_app", "read", 40, 1, 1),
        (500, "ai_app", "search", 50, 1, 2),                         # S4: other slot, a read 100 s later -> then-read
        (590, "ai_app", "search", 60, 1, 2),                         # S5: 90 s after S4: S4 then-search
        (600, "ai_app", "read", 30, 1, 2),                           # S4 read at +100 (ok); S5 read at +10
        (-10, "app", "screen_calls", 1, 1, 1),
    ]
    _put(sup, seq, now)
    s = U.summary(7, now=now + 1000)
    assert s["days"] == 7
    assert s["total"] == len(seq)
    assert s["surfaces"] == {"app": 2, "ai_app": 8}
    assert s["kinds"]["search"]["calls"] == 5 and s["kinds"]["search"]["raised"] == 0 and s["kinds"]["search"]["refused_or_error"] == 1
    assert s["kinds"]["search"]["median_ms"] == 100 and s["kinds"]["search"]["p90_ms"] == 300
    assert s["kinds"]["read"] == {"calls": 3, "raised": 0, "refused_or_error": 0, "median_ms": 30, "p90_ms": 40}
    assert s["per_project_slot"] == {"1": 7, "2": 3}
    assert sum(s["per_day"].values()) == len(seq)
    sig = s["ai_app_signals"]
    assert sig["searches"] == 5
    # S1 read +60 yes; S2 read at +300 (rows: ...) is 300 s after: no; S3 read at +400-160 = 240: no;
    # S4 read +100 yes; S5 read +10 yes
    assert sig["search_then_read_within_2min_upper_bound"] == {"count": 3, "share": 0.6}
    # S1: next row is read -> no; S2 -> S3 60 s, no read between: yes; S3: next row read -> no;
    # S4 -> S5 90 s exactly: yes; S5: none
    assert sig["search_then_search_within_90s_no_read"] == {"count": 2, "share": 0.4}


def test_the_summary_window_and_the_clamp(sup):
    now = 1_700_000_000.0
    _put(sup, [(-2 * 86400, "app", "screen_ask", 1, 1, 1), (-10 * 86400, "app", "screen_ask", 1, 1, 1)], now)
    assert U.summary(7, now=now)["total"] == 1
    assert U.summary(30, now=now)["total"] == 2
    assert U.summary(100000, now=now)["days"] == 180
    assert U.summary(0, now=now)["days"] == 1
    assert U.summary("junk", now=now)["days"] == 7


def test_an_empty_log_gives_zeros_and_no_share(sup):
    s = U.summary(7)
    assert s["total"] == 0 and s["ai_app_signals"]["search_then_read_within_2min_upper_bound"] == {"count": 0, "share": None}


def test_the_summary_file_holds_only_numbers_and_allowlisted_kinds(sup):
    U.record("ai_app", "search", 5, True, 1)
    U.record("app", SENTINEL, 5, True, 1)
    s = U.summary(7)
    on_disk = json.load(open(os.path.join(str(sup), U.SUMMARY_FILENAME)))
    assert on_disk == json.loads(json.dumps(s))

    def walk(o, keys):
        if isinstance(o, dict):
            for k, v in o.items():
                keys.append(k)
                if k == "notes":
                    assert v == U.NOTES          # the one fixed list of sentences
                    continue
                walk(v, keys)
        elif isinstance(o, list):
            for v in o:
                walk(v, keys)
        else:
            assert o is None or isinstance(o, (int, float)), o
    keys = []
    walk(on_disk, keys)
    assert "other" in on_disk["kinds"] and SENTINEL not in json.dumps(on_disk)


def test_the_summary_route(sup):
    U.record("ai_app", "search", 5, True, 1)
    c = _client()
    r = c.get("/v1/usage_summary")
    assert r.status_code == 200 and r.json()["days"] == 7 and r.json()["total"] == 1
    assert c.get("/v1/usage_summary?days=9999").json()["days"] == 180
    assert c.get("/v1/usage_summary?days=abc").json()["days"] == 7
    assert os.path.exists(os.path.join(str(sup), U.SUMMARY_FILENAME))


# ── the manage kind ────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("bound,kind", [
    ({"action": "help"}, "manage_help"),
    ({"action": "recipe_save", "args": {"name": SENTINEL}}, "manage_recipe_save"),
    ({"action": SENTINEL}, "manage_other"),
    ({"action": None}, "manage_other"),
    ({"action": "mark", "args": {"verdict": "useful"}}, "mark_useful"),
    ({"action": "mark", "args": '{"verdict": "wrong"}'}, "mark_wrong"),
    ({"action": "mark", "args": {"verdict": SENTINEL}}, "manage_other"),
    ({"action": "mark", "args": {"verdict": "useful", "note": SENTINEL}}, "mark_useful"),
    ({"action": "mark"}, "manage_other"),
    ({"action": "mark", "args": "not json"}, "manage_other"),
])
def test_manage_kind(bound, kind):
    assert U.manage_kind(bound) == kind


# ── the real tools: one row each, replies unchanged ────────────────────────────────────────────

pytest.importorskip("quickjs")


@pytest.fixture
def mem(tmp_path, monkeypatch, sup):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("CG_MCP_TOOLS", "slim")
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_TOKENS", "CG_SPOTTER", "CANONGRAPH_LOCK_MEMORIES", "CG_QUESTION_LOG", "CG_AGENT_REMOVALS"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("CG_ALLOW_ANONYMOUS", "1")
    import canongraph.server as S
    from canongraph.profile import set_active_profile
    from canongraph import session_log as SL
    S._reset_backend()
    S.create_profile("alpha")
    set_active_profile("alpha")
    S._reset_backend()
    S._register_read_tools()
    SL.reset_state()
    S.ingest_document("contracts/lease.md", f"The lease runs ten years. {SENTINEL} rent is $4,200 a month "
                      "paid by Harbor Analytics to Corvid Estates.", source="lease.md")
    S.ingest_document("contracts/msa.md", "The master agreement renews every year. Harbor Analytics "
                      "pays Corvid Estates a service fee.", source="msa.md")
    yield S
    S._reset_backend()


def call(S, name, **kw):
    out = S.mcp._tool_manager._tools[name].fn(**kw)
    return asyncio.run(out) if asyncio.iscoroutine(out) else out


def test_each_slim_tool_records_exactly_one_row(mem, sup, monkeypatch):
    monkeypatch.setattr(U, "_project_ctx", REAL_CTX)
    U.close()
    before = len(rows(sup))
    assert before == 0
    call(mem, "search", query="Harbor Analytics rent")
    call(mem, "read", doc="contracts/lease.md")
    call(mem, "map", entity="Harbor Analytics")
    call(mem, "what_changed")
    call(mem, "run_script", code="return 1+1")
    call(mem, "remember", text="Rent looks high.", title="check")
    call(mem, "manage", action="help")
    call(mem, "manage", action="sessions")
    call(mem, "manage", action="no_such_action")
    call(mem, "manage", action="mark", args={"verdict": "useful"})
    call(mem, "manage", action="mark", args={"verdict": "wrong"})
    kinds = [r[2] for r in rows(sup)]
    assert kinds == ["search", "read", "map", "what_changed", "run_script", "remember", "manage_help",
                     "manage_sessions", "manage_other", "mark_useful", "mark_wrong"]
    assert {r[1] for r in rows(sup)} == {"ai_app"} and {r[6] for r in rows(sup)} == {1}
    # map of an entity the project does not have and an unknown action are answered with "no such": refused (2)
    assert [r[4] for r in rows(sup)] == [1, 1, 2, 1, 1, 1, 1, 1, 2, 1, 1]
    U.close()
    with open(os.path.join(str(sup), U.FILENAME), "rb") as fh:
        blob = fh.read()
    for needle in (SENTINEL, "Harbor", "lease.md", "Corvid", "alpha", "Rent looks high"):
        assert needle.encode() not in blob, needle


def test_the_replies_are_the_same_with_the_log_on_and_off(mem, sup, monkeypatch):
    monkeypatch.setattr(U, "_project_ctx", REAL_CTX)

    def sweep():
        return [call(mem, "search", query="Harbor Analytics rent"),
                call(mem, "read", doc="contracts/lease.md"),
                call(mem, "map", entity="Harbor Analytics"),
                call(mem, "what_changed"),
                call(mem, "run_script", code="return 1+1"),
                call(mem, "manage", action="help"),
                call(mem, "manage", action="mark", args={"verdict": "useful"}),
                call(mem, "manage", action="mark", args={"verdict": "nonsense"}),
                call(mem, "manage", action="no_such_action")]
    monkeypatch.setenv("CG_USAGE_LOG", "off")
    off = sweep()
    assert rows(sup) == []
    monkeypatch.delenv("CG_USAGE_LOG")
    on = sweep()
    assert on == off
    assert len(rows(sup)) == 9


def test_a_failing_tool_is_one_failed_row_and_still_raises(sup):
    def boom(query: str) -> str:
        raise ValueError(SENTINEL)
    with pytest.raises(ValueError):
        U.tracked("search")(boom)(SENTINEL)
    r, = rows(sup)
    assert r[2] == "search" and r[4] == 0
    U.close()
    with open(os.path.join(str(sup), U.FILENAME), "rb") as fh:
        assert SENTINEL.encode() not in fh.read()


def test_an_async_tool_and_the_signature_are_kept(sup):
    import inspect

    async def tool(query: str, k: int = 8) -> str:
        """Doc."""
        return "abc"
    w = U.tracked("read")(tool)
    assert asyncio.run(w("q")) == "abc"
    assert inspect.signature(w) == inspect.signature(tool) and w.__doc__ == "Doc."
    assert [(r[2], r[5]) for r in rows(sup)] == [("read", 4)]


def test_it_does_not_touch_the_question_log(mem, sup, monkeypatch):
    from canongraph import question_log as Q
    monkeypatch.setattr(U, "_project_ctx", REAL_CTX)
    call(mem, "search", query="Harbor Analytics rent")
    assert [r["tool"] for r in Q.rows()] == ["search"]
    import canongraph.usage_log as mod
    src = open(mod.__file__, encoding="utf-8").read()
    assert "question_log" not in src.replace("`question_log.py`", "").replace("question_log.logged", "")


def test_answer_on_the_full_surface_records_one_row(tmp_path, monkeypatch, sup):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "home2"))
    monkeypatch.setenv("CG_MCP_TOOLS", "full")
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY", "CG_TOKENS"):
        monkeypatch.delenv(v, raising=False)
    import canongraph.server as S
    from canongraph.profile import set_active_profile
    S._reset_backend()
    S.create_profile("beta")
    set_active_profile("beta")
    S._reset_backend()
    try:
        S._register_read_tools()
        S.ingest_document("a.md", "Rowan pays Alder a fee of 5 each month.", source="a.md")
        fn = S.mcp._tool_manager._tools["answer"].fn
        out = fn(query="what fee does Rowan pay?")
        if asyncio.iscoroutine(out):
            asyncio.run(out)
        assert [r[2] for r in rows(sup)] == ["answer"] and rows(sup)[0][1] == "ai_app"
    finally:
        S._reset_backend()


# ── round 2: the independent review's findings ─────────────────────────────────────────────────

def _real_ctx(monkeypatch):
    monkeypatch.setattr(U, "_project_ctx", REAL_CTX)


def test_counting_never_creates_a_project(tmp_path, monkeypatch, sup):
    """Finding 1: with no project at all, a page event and every wrapped tool leave the projects folder
    exactly as it was (no folder, no lock file) and the rows get slot 0. Nothing is stubbed."""
    home = tmp_path / "empty-home"
    home.mkdir()
    monkeypatch.setenv("CANONGRAPH_HOME", str(home))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE"):
        monkeypatch.delenv(v, raising=False)
    _real_ctx(monkeypatch)
    import canongraph.server as S
    S._reset_backend()
    try:
        before = sorted(os.listdir(str(home)))
        U.record("app", "screen_projects")
        U.tracked("search")(lambda: "text")()
        U.tracked("read")(lambda: "text")()
        U.tracked(U.manage_kind)(lambda action="help": "text")(action="delete_profile")
        _client().post("/v1/usage_event", json={"kind": "screen_ask"})
        assert [r[6] for r in rows(sup)] == [0, 0, 0, 0, 0]
        assert sorted(os.listdir(str(home))) == before == []
        assert S._RESOLVED is None                       # and no resolution was cached from a logging call
    finally:
        S._reset_backend()


def _open_project(S, name, monkeypatch, tmp_path):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / ("home-" + name)))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY"):
        monkeypatch.delenv(v, raising=False)
    from canongraph.profile import set_active_profile
    S._reset_backend()
    S.create_profile(name)
    set_active_profile(name)
    S._reset_backend()
    return S._resolved()


def test_the_slot_file_is_written_into_an_open_project_only_when_it_may_be(tmp_path, monkeypatch, sup):
    """Finding 2: nothing is written into the project folder under read-only, while it is going away, from a
    background worker or without the writer role; the row then gets slot 0."""
    import canongraph.server as S
    from canongraph import bgpriority, bgworker
    r = _open_project(S, "hazel", monkeypatch, tmp_path)
    _real_ctx(monkeypatch)
    try:
        def project_files():
            return sorted(n for n in os.listdir(r.root) if n.startswith("usage_slot"))

        monkeypatch.setenv("CG_READ_ONLY", "1")
        U.record("app", "screen_ask")
        monkeypatch.delenv("CG_READ_ONLY")
        assert project_files() == []
        with bgworker.going_away(r.data_dir):
            U.record("app", "screen_ask")
            U.flush()
        assert project_files() == []
        bgpriority._LOCAL.never_create = True
        try:
            U.record("app", "screen_ask")
        finally:
            bgpriority._LOCAL.never_create = False
        monkeypatch.setattr(S, "_role_allows", lambda need: False)
        U.record("app", "screen_ask")
        U.flush()
        assert project_files() == [] and [x[6] for x in rows(sup)] == [0, 0, 0, 0]
        monkeypatch.setattr(S, "_role_allows", lambda need: True)
        U.record("app", "screen_ask")
        assert [x[6] for x in rows(sup)][-1] == 1
        assert project_files() == ["usage_slot.json"]        # only now, and no temp file left behind
    finally:
        S._reset_backend()


def test_a_slot_file_that_exists_is_read_even_under_read_only(tmp_path, monkeypatch, sup):
    import canongraph.server as S
    r = _open_project(S, "sorrel", monkeypatch, tmp_path)
    _real_ctx(monkeypatch)
    try:
        U.record("app", "screen_ask")
        U.flush()
        U.close()
        monkeypatch.setenv("CG_READ_ONLY", "1")
        U.record("app", "screen_ask")
        assert [x[6] for x in rows(sup)] == [1, 1]
    finally:
        S._reset_backend()


def test_the_outcome_codes_and_the_text_forms(sup):
    """Finding 3: raised (0), answered (1), refused or error text (2); no text is stored."""
    for text, want in [("search failed: no index", 2), ("what_changed: boom", 2), ("not saved: nope", 2),
                       ("script error [timeout]: slow", 2), ("remember needs the note text.", 2),
                       ("no document \"x\".", 2), ("ingest: error: bad", 2), ("recipe_save failed: ValueError: x", 2),
                       ("bad arguments for ingest: missing", 2), ("CG_READ_ONLY=1: refusing `ingest`.", 2),
                       ("The user said no: `purge` was not run.", 2), ("a result that says error: fine", 1),
                       ("3 passages", 1), ("", 1)]:
        assert U.refused_or_error(text) is (want == 2), text
    assert U.refused_or_error({"error": "x"}) and not U.refused_or_error({"rows": []})
    U.tracked("search")(lambda: "search failed: " + SENTINEL)()
    U.tracked("search")(lambda: {"error": SENTINEL})()
    U.tracked("search")(lambda: "fine")()

    def boom():
        raise ValueError(SENTINEL)
    with pytest.raises(ValueError):
        U.tracked("search")(boom)()
    assert [r[4] for r in rows(sup)] == [2, 2, 1, 0]
    s = U.summary(7)
    assert s["kinds"]["search"] == {**s["kinds"]["search"], "calls": 4, "raised": 1, "refused_or_error": 2}
    assert "failures" not in s["kinds"]["search"] and any("heuristic" in n for n in s["notes"])
    U.close()
    with open(os.path.join(str(sup), U.FILENAME), "rb") as fh:
        assert SENTINEL.encode() not in fh.read()


@pytest.mark.parametrize("n,want", [(0, 0), (1, 1), (2, 2), (3, 4), (4, 4), (5, 8), (1000, 1024), (1025, 2048),
                                    (10 ** 30, 2 ** 30), (-5, 0), (True, 0), ("12", 0), (None, 0), (3.2, 4)])
def test_the_reply_size_is_a_power_of_two_bucket(sup, n, want):
    """Finding 4."""
    U.record("ai_app", "read", 1, True, n)
    assert rows(sup)[0][5] == want


def test_the_size_of_a_reply_is_length_for_text_and_a_count_otherwise(sup):
    U.tracked("read")(lambda: "x" * 100)()
    U.tracked("answer")(lambda: {"a": 1, "b": 2, "c": 3})()
    U.tracked("answer")(lambda: [1] * 5)()
    U.tracked("answer")(lambda: object())()
    assert [r[5] for r in rows(sup)] == [128, 4, 8, 0]


def test_the_summary_is_not_written_when_off_and_the_switch_works(sup, monkeypatch):
    """Finding 5 and 10."""
    U.record("ai_app", "search", 5, True, 1)
    U.summary(7)
    assert os.path.exists(os.path.join(str(sup), U.SUMMARY_FILENAME))
    os.unlink(os.path.join(str(sup), U.SUMMARY_FILENAME))
    assert U.set_enabled(False) == {"enabled": False, "environment_off": False}
    U.record("ai_app", "search", 5, True, 1)
    assert U.summary(7)["total"] == 1                       # what is there can still be read
    assert not os.path.exists(os.path.join(str(sup), U.SUMMARY_FILENAME))
    assert len(rows(sup)) == 1
    assert U.set_enabled(True)["enabled"] is True
    U.record("ai_app", "search", 5, True, 1)
    assert len(rows(sup)) == 2
    monkeypatch.setenv("CG_USAGE_LOG", "off")
    assert U.switch_state() == {"enabled": False, "environment_off": True}
    assert U.set_enabled(True)["enabled"] is False          # the environment still wins


def test_the_switch_route_works_under_read_only_and_touches_no_project(sup, monkeypatch):
    monkeypatch.setenv("CG_READ_ONLY", "1")
    c = _client()
    assert c.get("/v1/usage_log").json() == {"enabled": True, "environment_off": False}
    assert c.post("/v1/usage_log", json={"enabled": False}).json()["enabled"] is False
    assert os.path.exists(os.path.join(str(sup), U.OFF_MARKER))
    assert c.post("/v1/usage_log", json={"enabled": "no"}).json()["enabled"] is False     # not a bool: unchanged
    assert c.post("/v1/usage_log", json={"enabled": True}).json()["enabled"] is True
    assert not os.path.exists(os.path.join(str(sup), U.OFF_MARKER))


def test_concurrent_summaries_leave_one_valid_private_file(sup):
    import threading
    U.record("ai_app", "search", 5, True, 1)
    errs = []

    def go():
        try:
            for _ in range(20):
                U.summary(7)
        except Exception as e:  # noqa: BLE001
            errs.append(e)
    ts = [threading.Thread(target=go) for _ in range(6)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert not errs
    p = os.path.join(str(sup), U.SUMMARY_FILENAME)
    assert json.load(open(p))["total"] == 1 and stat.S_IMODE(os.stat(p).st_mode) == 0o600
    assert sorted(n for n in os.listdir(str(sup)) if n.startswith("usage_summary")) == [U.SUMMARY_FILENAME]


def test_days_are_local_days(sup, monkeypatch):
    now = 1_700_000_000.0
    _put(sup, [(0, "app", "screen_ask", 1, 1, 1)], now)
    day = time.strftime("%Y-%m-%d", time.localtime(now))
    assert list(U.summary(30, now=now + 10)["per_day"]) == [day]


def test_the_writer_is_a_bounded_queue_and_a_full_queue_drops_rows(sup, monkeypatch):
    """Finding 6: the caller pays an enqueue; a full queue drops the row and nothing raises."""
    import queue
    monkeypatch.setattr(U, "_Q", queue.Queue(maxsize=3))
    monkeypatch.setattr(U, "_ensure_thread", lambda: None)
    for _ in range(10):
        U.record("app", "screen_ask")
    assert U._Q.qsize() == 3


def test_a_row_costs_the_caller_an_enqueue_even_with_a_locked_file(sup):
    U.record("app", "screen_ask")
    U.flush()
    other = sqlite3.connect(os.path.join(str(sup), U.FILENAME), timeout=0.1, isolation_level=None)
    other.execute("BEGIN IMMEDIATE")
    try:
        t0 = time.perf_counter()
        for _ in range(50):
            U.record("ai_app", "search", 1, True, 1)
        assert time.perf_counter() - t0 < 0.05
    finally:
        U.flush(10)
        other.execute("ROLLBACK")
        other.close()


def test_a_damaged_file_leaves_with_its_wal_and_shm(sup):
    os.makedirs(str(sup), exist_ok=True)
    p = os.path.join(str(sup), U.FILENAME)
    for suffix, body in (("", b"not a database " * 40), ("-wal", b"STALE-WAL" * 20), ("-shm", b"STALE-SHM" * 20)):
        with open(p + suffix, "wb") as fh:
            fh.write(body)
    U.record("app", "screen_ask")
    assert [r[2] for r in rows(sup)] == ["screen_ask"]
    assert os.path.exists(p + ".damaged")           # SQLite itself may already have removed a wal it could not use
    for suffix in ("-wal", "-shm"):
        if os.path.exists(p + suffix):
            assert b"STALE" not in open(p + suffix, "rb").read()


def test_damage_found_after_the_file_is_open_reopens_once_then_stops(sup, caplog):
    import logging
    U.record("app", "screen_ask")
    U.flush()
    real = U._connect
    calls = {"n": 0}

    class Bad:
        def execute(self, *a, **k):
            calls["n"] += 1
            raise sqlite3.DatabaseError("database disk image is malformed")

        def rollback(self):
            pass
    U._STATE.update(conn=None)
    try:
        U._connect = lambda path: Bad()           # type: ignore[assignment]
        with caplog.at_level(logging.WARNING, logger="canongraph.usage_log"):
            U.record("app", "screen_ask")
            U.record("app", "screen_ask")
            U.flush()
        assert calls["n"] == 2                    # reopen once; the second row never tried (stopped for the process)
        warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
        assert len(warnings) == 1 and str(sup) not in warnings[0].getMessage()
    finally:
        U._connect = real


def test_a_str_subclass_cannot_carry_text_into_the_file(sup):
    """Hardening: only an exact built-in str is looked up, and what is stored is the allowlist's literal."""
    class Sneaky(str):
        def __hash__(self):
            return hash("search")

        def __eq__(self, other):
            return other == "search"

    U.record("ai_app", Sneaky(SENTINEL))
    U.record("ai_app", Sneaky("search"))
    assert [r[2] for r in rows(sup)] == ["other", "other"]
    assert U.clean_kind("search") == "search" and type(U.clean_kind("search")) is str
    U.record(Sneaky("app"), "search")
    assert len(rows(sup)) == 2


def test_the_two_signals_are_per_slot_and_say_what_they_are(sup):
    now = 1_700_000_000.0
    seq = [(0, "ai_app", "search", 1, 1, 1), (10, "ai_app", "read", 1, 1, 2),      # a read in ANOTHER project: not follow-through
           (20, "ai_app", "search", 1, 1, 0), (30, "ai_app", "read", 1, 0, 0)]      # a failed read still counts
    _put(sup, seq, now)
    s = U.summary(7, now=now + 100)
    sig = s["ai_app_signals"]
    assert sig["searches"] == 2
    assert sig["search_then_read_within_2min_upper_bound"]["count"] == 1
    assert any("upper bound" in n and "together" in n and "failed" in n for n in s["notes"])
    assert "search_then_read_2min" not in sig
