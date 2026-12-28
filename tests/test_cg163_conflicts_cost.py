"""cg163 - the Conflicts page during an import: the same answer, the base never built on the
request, a bounded background rebuild, "building" when there is nothing yet. Invented data only."""
import random
import threading
import time
from typing import Any, Dict, List, Optional

import pytest

from canongraph.conflicts import issues as I, questions as Q
from tests import cg163_project as G


@pytest.fixture()
def S(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    monkeypatch.setenv("CG_INGEST_ROOTS", str(tmp_path))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE",
              "CG_READ_ONLY", "CG_STRICT_PROPERTIES", "CG_TOKENS", "CG_AUTH_TOKEN"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("CG_SPOTTER", "off")
    import canongraph.server as srv
    from canongraph import profile as P
    monkeypatch.setattr(srv, "_warm_read_caches", lambda: None)
    P.create_profile("cg163", topology_src="canongraph/topologies/universal.yaml")
    P.set_active_profile("cg163")
    srv._reset_backend()
    srv.tmp = tmp_path
    yield srv
    _quiet(srv)
    srv._reset_backend()


def _quiet(S):
    from canongraph import lastgood
    try:
        lastgood.drop(S._store())
    except Exception:  # noqa: BLE001
        pass
    end = time.monotonic() + 30
    for th in threading.enumerate():
        if th.name.startswith(("cg-lastgood-", "cg-behind-", "cg-conflicts-rebuild",
                               "cg-spine-admission", "cg-derived-")):
            th.join(max(0.0, end - time.monotonic()))


# ── the reference: issues() exactly as it was before cg163 (main 42ebb379) ────────────────────

def _old_where(store, cache: Dict[str, Any], src: Dict[str, Any]) -> Optional[str]:
    """Where in the document a quote sits: a sheet cell, "p.12", "slide 4", "line 40"."""
    from canongraph import locators
    if src.get("cell"):
        return str(src["cell"])
    cid = src.get("chunk_id")
    if not cid:
        return None
    try:
        if cid not in cache:
            # the one change to the reference (second cg163 commit): the column that does not
            # exist (`page_end`) is no longer asked for, so `where` is compared for real
            rows = store.query("SELECT page, heading_path, char_start, doc_id FROM "
                               "document_chunk WHERE chunk_id = ?", (cid,))
            cache[cid] = rows[0] if rows else None
        c = cache[cid]
        if not c:
            return None
        doc = c["doc_id"]
        if doc not in cache:
            d = store.query("SELECT source, text FROM document WHERE doc_id = ?", (doc,))
            cache[doc] = (d[0]["source"], d[0]["text"] or "") if d else (None, "")
        source, text = cache[doc]
        return locators.locator(source, page=c["page"], page_end=c.get("page_end"),
                                heading_path=c["heading_path"], text=text,
                                char_start=src.get("char_start") if src.get("char_start")
                                is not None else c["char_start"])
    except Exception:  # noqa: BLE001
        return None

def _old_issues(S, status: str = "open", limit: int = 60, entity: Optional[str] = None
           ) -> Dict[str, Any]:
    """The Conflicts page. status: "open" (worth checking) | "checked" (a person answered)."""
    from canongraph.conflicts import authority as AU, service as CS
    if status not in ("open", "checked"):
        raise ValueError("status must be open or checked")
    idx = CS._read_index(S)
    about = CS.about_mention(S)
    every = [c for c in CS._mention_view(idx["conflicts"], about, False)
             if c.get("verdict") == "conflict"]
    explained = sum(1 for c in every if c.get("status") == "auto")
    want = "open" if status == "open" else "resolved"
    rows = [c for c in every if c.get("status") == want]
    if entity:
        e = entity.casefold()
        rows = [c for c in rows if e in (str(c.get("entity") or "").casefold(), c["entity_id"])]
    qs = Q.build(rows)
    s = S._store()
    try:
        st = AU.setting(s, stale_ok=True)     # cg156: a display; never recomputed per request
    except Exception:  # noqa: BLE001
        st = None
    by_id = idx["by_id"]
    cache: Dict[str, Any] = {}
    out = []
    for q in qs:
        cs = [by_id[i] for i in q["conflict_ids"] if i in by_id]
        sides_by_claim = {}
        for c in cs:
            for sd in c["sides"]:
                sides_by_claim[sd["claim_id"]] = sd
        values = []
        ranks = []
        newest = None
        for v in q["values"]:
            srcs = []
            for src in v["sources"]:
                raw = sides_by_claim.get(src.get("claim_id")) or {}
                cls = raw.get("authority")
                rk = AU.rank(st, cls) if st and cls else None
                if rk is not None:
                    ranks.append(rk)
                newest = newest or raw.get("document_date")
                srcs.append({k: src.get(k) for k in (
                    "doc_id", "name", "quote", "char_start", "char_end", "chunk_id",
                    "document_date", "document_date_display", "trust")}
                    | {"document": raw.get("document"),
                       "where": _old_where(s, cache, {**src, "cell": raw.get("cell")}),
                       "authority": raw.get("authority_label"), "authority_rank": rk})
            values.append({"value": v["value"], "display": v.get("display") or v["value"],
                           "forms": v.get("forms") or [], "documents": v["documents"],
                           "trust": v.get("trust"), "sources": srcs})
        diff = I._difference(values)
        gap_auth = (max(ranks) - min(ranks)) / max(1, (len(st["order"]) - 1)) \
            if ranks and st else 0.0
        parts = I._rank(S, q, diff, gap_auth, newest)
        ent = q.get("entity") or q["entity_id"]
        res = next((c.get("resolution") for c in cs if c.get("resolution")), None)
        checked = None
        if status == "checked" and res:
            kept = None
            if res.get("resolution") == "pick" and res.get("pick") in (0, 1):
                kept = cs[0]["sides"][res["pick"]].get("display")
            checked = {"answer": res.get("resolution"), "kept": kept, "note": res.get("note"),
                       "by": res.get("actor"), "at": res.get("at")}
        out.append({
            "id": q["id"], "entity_id": q["entity_id"], "entity": ent, "aspect": q["aspect"],
            "measure": I.measure_label(q["aspect"]), "headline": I._headline(
                ent, I.measure_label(q["aspect"]), values, diff),
            "values": values, "difference": diff,
            "documents": q["documents"],
            "same_in": q["documents"],
            "klass": "genuine", "rank": parts["score"], "rank_parts": parts,
            "conflict_ids": q["conflict_ids"], "checked": checked})
    out.sort(key=lambda x: (-x["rank"], x["entity"] or "", x["measure"]))
    shown = out[:max(1, int(limit))]
    companies: Dict[str, Dict[str, Any]] = {}
    for it in shown:
        g = companies.setdefault(it["entity_id"], {"entity_id": it["entity_id"],
                                                    "entity": it["entity"], "issues": [],
                                                    "top": 0.0})
        g["issues"].append(it)
        g["top"] = max(g["top"], it["rank"])
    n_open = len(out) if status == "open" else None
    if status != "open":
        n_open = sum(1 for x in Q.build([c for c in every if c.get("status") == "open"]))
    return {"status": status, "count": len(out), "shown": len(shown),
            "open": n_open if n_open is not None else 0,
            "checked": len(out) if status == "checked" else sum(
                1 for _ in Q.build([c for c in every if c.get("status") == "resolved"])),
            "explained": explained,
            "headline": (f"{len(out)} disagreement{'s' if len(out) != 1 else ''} worth checking"
                         if status == "open" else
                         f"{len(out)} checked"),
            "companies": sorted(companies.values(), key=lambda g: -g["top"]),
            "issues": shown}


# ── the same answer ──────────────────────────────────────────────────────────────────────────

def _project(S, n=40):
    G.build(S, n_docs=n, n_orgs=n, per_doc=3, filler=3)
    # a document with no page breaks and a long blank run before a figure (the line locator)
    S.ingest_document("notes.md", "Notes\n" + " \n" * 5000 + "\nOrg 0000 Holdings reported ARR "
                      "of $99.0M.\n", source="notes.md")


def _check_one(S):
    out = I.issues(S, "open", 300)
    assert out["issues"], "the generated project has open disagreements"
    it = out["issues"][0]
    I.check(S, it["entity_id"], it["aspect"], "both", "tester")


def test_issues_equal_the_reference_field_by_field(S):
    _project(S)
    _check_one(S)
    from canongraph.conflicts import service as CS
    n = 0
    for status in ("open", "checked"):
        for limit in (1, 5, 60, 300):
            for ent in (None, "Org 0000 Holdings"):
                new = I.issues(S, status, limit, ent)
                old = _old_issues(S, status, limit, ent)
                assert new == old, (status, limit, ent)
                n += len(new["issues"])
    assert n > 20
    wheres = [sc["where"] for it in I.issues(S, "open", 300)["issues"] for v in it["values"]
              for sc in v["sources"]]
    assert sum(1 for w in wheres if w and w.startswith("line ")) > 20      # compared for real
    assert CS.listing(S)["count"] >= 1


def test_where_runs_only_for_the_shown_slice(S, monkeypatch):
    _project(S)
    calls = {"n": 0}
    real = I._where

    def counting(*a, **k):
        calls["n"] += 1
        return real(*a, **k)
    monkeypatch.setattr(I, "_where", counting)
    full = I.issues(S, "open", 300)
    every = calls["n"]
    calls["n"] = 0
    one = I.issues(S, "open", 1)
    assert one["count"] == full["count"] > 1
    assert calls["n"] == sum(len(v["sources"]) for v in one["issues"][0]["values"]) < every


def test_text_upto_reads_what_the_line_count_reads(S):
    from canongraph import locators
    rng = random.Random(7)
    s = S._store()
    texts = {}
    for i in range(30):
        parts = []
        for _ in range(rng.randint(5, 60)):
            parts.append(rng.choice(["word ", "\n", "  ", "\t", " \n" * rng.randint(0, 3000),
                                     "Figure 12. "]))
        t = "".join(parts)
        S.ingest_document(f"t{i}.md", t, source=f"t{i}.md")
        texts[f"t{i}.md"] = s.query("SELECT text FROM document WHERE doc_id=?", (f"t{i}.md",))[0]["text"]
    checked = 0
    for doc, t in texts.items():
        cache: Dict[Any, Any] = {}
        for cs in sorted(rng.sample(range(0, max(1, len(t) + 3)), min(25, len(t) + 3))):
            got = locators.text_upto(s, doc, cs, cache)
            assert locators._block(got, cs) == locators._block(t, cs), (doc, cs)
            checked += 1
    assert checked > 200


@pytest.mark.parametrize("source,page,heading", [
    ("a.pdf", 3, None), ("a.pdf", None, "Intro"), ("a.md", None, "A > B"), ("a.md", 2, None),
    ("a.docx", 4, "Terms"), ("a.docx", None, None), ("a.xlsx", None, "Sheet1 > A1:B3"),
    ("a.pptx", 5, None), ("call.vtt", None, "12:34 · Speaker One"), ("x", None, None)])
def test_needs_text_is_false_only_where_the_locator_ignores_the_text(source, page, heading):
    from canongraph import locators
    t = "one\ntwo\n\nthree four\n" * 5
    if not locators.needs_text(source, page=page, heading_path=heading):
        for cs in (0, 5, 17, 60):
            assert locators.locator(source, page=page, heading_path=heading, text=None,
                                    char_start=cs) == \
                locators.locator(source, page=page, heading_path=heading, text=t, char_start=cs)


# ── the desktop screens: never the base on the request ───────────────────────────────────────

def _desktop(monkeypatch):
    monkeypatch.setenv("CG_EXTRACTION_MODE", "process")
    from canongraph import derived
    monkeypatch.setattr(derived, "request", lambda *a, **k: None)     # no worker in the suite


def _body(S, route="issues", status="open"):
    from canongraph import lastgood
    from canongraph.conflicts import rest, service
    if route == "issues":
        return lastgood.route(S, "conflicts-issues", (status, 60, None),
                              lambda: rest._screen(lambda: I.issues(S, status, 60, None),
                                                   lambda: rest._issues_building(status)),
                              own_exact=True, keep=rest._settled)
    args = (None, None, None, 0.0, 50, "open", None, False, False, None, False)
    return lastgood.route(S, "conflicts-list", args,
                          lambda: rest._screen(lambda: service.listing(S, *args),
                                               rest._listing_building),
                          own_exact=True, keep=rest._settled)


def _builds(monkeypatch):
    from canongraph.conflicts import service
    seen = {"request": 0, "behind": 0}
    real = service._build_base

    def counting(S, s, sig):
        name = threading.current_thread().name
        seen["behind" if name == "cg-conflicts-rebuild" else "request"] += 1
        return real(S, s, sig)
    monkeypatch.setattr(service, "_build_base", counting)
    return seen


def _wait(pred, t=60.0):
    end = time.monotonic() + t
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.05)
    return False


def test_first_open_answers_building_and_builds_behind(S, monkeypatch):
    _project(S, 20)
    _desktop(monkeypatch)
    seen = _builds(monkeypatch)
    from canongraph.conflicts import service
    s = S._store()
    s.__dict__.pop("_conflicts_index", None)
    t = time.monotonic()
    b = _body(S)
    assert time.monotonic() - t < 2.0
    assert b["building"] is True and b["issues"] == [] and b["retry_after"] > 0
    assert _body(S, "list")["building"] is True
    assert _wait(lambda: getattr(s, "_conflicts_index", None) is not None)
    assert seen["request"] == 0 and seen["behind"] >= 1
    b2 = _body(S)
    assert not b2.get("building") and b2["count"] > 0
    assert b2 == I.issues(S, "open", 60) or {k: v for k, v in b2.items() if k != "updating"} \
        == I.issues(S, "open", 60)
    assert service.Building is not None


def test_own_write_does_not_build_on_the_request_and_a_check_shows_at_once(S, monkeypatch):
    _project(S, 20)
    from canongraph.conflicts import service
    service.index(S)                                     # the worker's batch-end build
    _desktop(monkeypatch)
    monkeypatch.setenv("CG_LASTGOOD_MIN_INTERVAL_S", "3600")
    monkeypatch.setenv("CG_LASTGOOD_OWN_FLOOR_S", "3600")
    first = _body(S)
    assert first["count"] > 0 and not first.get("building")
    s0 = S._store()
    seen = _builds(monkeypatch)
    # slow builds, as in the field: a request must never wait for one
    real = service._build_base
    gate = threading.Event()

    def slow(S_, s_, sig):
        gate.wait(30)
        return real(S_, s_, sig)
    monkeypatch.setattr(service, "_build_base", slow)
    # this process writes (not a conflict decision): the old path built the base on the request
    S.ingest_document("late.md", "Org 0001 Holdings reported ARR of $77.0M.", source="late.md")
    t = time.monotonic()
    b = _body(S)
    assert time.monotonic() - t < 2.0
    assert b["updating"] is True and isinstance(b["as_of_event"], int)
    assert seen["request"] == 0
    # a person's check through the page: shown at once (the overlay is read per call)
    it = b["issues"][0]
    I.check(S, it["entity_id"], it["aspect"], "both", "tester")
    t = time.monotonic()
    after = _body(S)
    chk = _body(S, status="checked")
    assert time.monotonic() - t < 2.0
    assert it["id"] not in {x["id"] for x in after["issues"]}
    assert it["id"] in {x["id"] for x in chk["issues"]}
    # field by field what the code before cg163 answers from the same base with the check laid
    # over it (only `updating` / `as_of_event` are added)
    base0 = s0._conflicts_index[1]
    monkeypatch.setattr(service, "_read_index", lambda S_: service._overlay(S_._store(), base0))
    for got, status in ((after, "open"), (chk, "checked")):
        ref = _old_issues(S, status, 60, None)
        assert {k: v for k, v in got.items() if k not in ("updating", "as_of_event")} == ref
    gate.set()


def test_never_stale_across_a_rewrite(S, monkeypatch):
    _project(S, 12)
    from canongraph.conflicts import service
    service.index(S)
    _desktop(monkeypatch)
    s = S._store()
    with s.write_lock():
        s._conn.execute("UPDATE log_rewrites SET n = n + 1 WHERE id = 1")
        s._conn.commit()
    assert s.log_signature()[2] != s._conflicts_index[0][2]
    from canongraph import derived
    monkeypatch.setattr(derived, "load_any", lambda *a, **k: None)
    with service.display():
        with pytest.raises(service.Building):
            service._read_index(S)


def test_rebuild_gap_grows_with_the_last_build_and_is_capped(monkeypatch):
    from canongraph.conflicts import service
    monkeypatch.setenv("CG_LASTGOOD_MIN_INTERVAL_S", "30")
    monkeypatch.setenv("CG_LASTGOOD_OWN_FLOOR_S", "3")
    monkeypatch.delenv("CG_CONFLICTS_REBUILD_FACTOR", raising=False)
    monkeypatch.delenv("CG_CONFLICTS_REBUILD_MAX_S", raising=False)
    assert service.rebuild_gap(None) == 0.0
    assert service.rebuild_gap(1.0) == 30.0
    assert service.rebuild_gap(100.0) == 500.0
    assert service.rebuild_gap(800.0) == 1800.0
    assert service.rebuild_gap(0.2, own=True) == 3.0
    assert service.rebuild_gap(100.0, own=True) == 500.0
    assert service.rebuild_gap(800.0, own=True) == 1800.0


def test_the_rebuild_runs_one_at_a_time_and_respects_the_gap(S, monkeypatch):
    _project(S, 12)
    from canongraph.conflicts import service
    service.index(S)
    _desktop(monkeypatch)
    monkeypatch.setenv("CG_LASTGOOD_MIN_INTERVAL_S", "3600")
    seen = _builds(monkeypatch)
    s = S._store()
    st = service._rebuild_state(s)
    st.last_dur, st.t_end = 1.0, time.monotonic()        # a build just ended: wait the gap
    st.t_start = st.t_end - 1.0                          # cg163c: the gap counts from its start
    S.ingest_document("x1.md", "Org 0002 Holdings has 999 employees.", source="x1.md")
    for _ in range(20):
        _body(S)
    time.sleep(1.0)
    assert seen["behind"] == 0 and seen["request"] == 0
    st.t_end = st.t_start = 0.0
    st.wake.set()
    assert _wait(lambda: s._conflicts_index[0] == s.log_signature())
    assert seen["behind"] == 1 and seen["request"] == 0
    # a project switch never builds the old store
    S.ingest_document("x2.md", "Org 0003 Holdings has 998 employees.", source="x2.md")
    monkeypatch.setattr(S, "_store", lambda: object())
    st.t_end = st.t_start = 0.0
    service.rebuild_behind(S, s)
    time.sleep(1.5)
    assert seen["behind"] == 1


def test_keep_drops_a_provisional_value():
    from canongraph import lastgood

    class Box:
        sig = (1, 1, 0)

        def log_signature(self):
            return self.sig
    b = Box()
    n = {"c": 0}

    def compute():
        n["c"] += 1
        return {"building": n["c"] == 1}
    keep = lambda v: not v.get("building")  # noqa: E731
    v1, _ = lastgood.serve(b, "x", 1, compute, stale_ok=True, keep=keep)
    v2, _ = lastgood.serve(b, "x", 1, compute, stale_ok=True, keep=keep)
    v3, _ = lastgood.serve(b, "x", 1, compute, stale_ok=True, keep=keep)
    assert v1["building"] and not v2["building"] and not v3["building"] and n["c"] == 2


def test_spine_display_admission_serves_the_cached_one_after_an_own_write(S, monkeypatch):
    from canongraph import spine
    _project(S, 12)
    monkeypatch.setenv("CG_EXTRACTION_MODE", "process")
    s = S._store()
    A = spine.admission(s, wait=True)
    if not A.active:
        pytest.skip("spine admission off for this topology")
    calls = {"n": 0}
    real = spine._admission_now

    def counting(*a, **k):
        if threading.current_thread() is threading.main_thread():
            calls["n"] += 1
        return real(*a, **k)
    monkeypatch.setattr(spine, "_admission_now", counting)
    monkeypatch.setattr(spine, "_refresh_behind", lambda store: None)
    S.ingest_document("own.md", "Org 0004 Holdings has 12 employees.", source="own.md")
    got = spine.admission_for_display(s)
    assert got is A and calls["n"] == 0


# ── What changed: no whole-text reads, the same answer ───────────────────────────────────────

from typing import Set, Tuple  # noqa: E402
from canongraph import changes as CH  # noqa: E402


def _old_arrivals(store) -> List[Dict[str, Any]]:
    """Every document version's arrival, in log order: `{event_id, ts, doc_id, version_id,
    ordinal, source}`. A store that records versions gives one per version; otherwise one per
    `document` event whose text changed (a re-ingest of the same text is not an arrival)."""
    rows = store.query("SELECT event_id, ts, kind, payload FROM event_log WHERE kind IN "
                       "('document_version_created', 'document') ORDER BY event_id")
    versioned: Set[str] = set()
    out: List[Dict[str, Any]] = []
    seen_v: Set[Tuple[str, str]] = set()
    for r in rows:
        if r["kind"] != "document_version_created":
            continue
        p = CH._payload(r["payload"])
        did, vid = p.get("doc_id"), p.get("document_version_id")
        if not did or (did, vid) in seen_v:
            continue
        seen_v.add((did, vid))
        versioned.add(did)
        out.append({"event_id": r["event_id"], "ts": r["ts"], "doc_id": did, "version_id": vid,
                    "ordinal": p.get("ordinal"), "source": p.get("source") or did})
    last_text: Dict[str, str] = {}
    for r in rows:
        if r["kind"] != "document":
            continue
        p = CH._payload(r["payload"])
        did = p.get("doc_id")
        if not did or did in versioned:
            continue
        text = p.get("text") or ""
        if last_text.get(did) == text:
            continue
        n = sum(1 for a in out if a["doc_id"] == did) + 1
        last_text[did] = text
        out.append({"event_id": r["event_id"], "ts": r["ts"], "doc_id": did, "version_id": None,
                    "ordinal": n, "source": p.get("source") or did})
    out.sort(key=lambda a: a["event_id"])
    try:
        live = {d["doc_id"] for d in store.current_documents()}
    except Exception:  # noqa: BLE001
        live = None
    if live is not None:
        out = [a for a in out if a["doc_id"] in live]
    return out




def test_what_changed_arrivals_and_locators_equal_the_reference(S):
    _project(S, 30)
    S.ingest_document("pack0003.md", "A new version.\nOrg 0001 Holdings has 5 employees.",
                      source="pack0003.md")
    s = S._store()
    # an older store's arrival: a `document` event with no version rows (re-ingest of one text
    # twice is one arrival, a changed text another)
    old_style = [{"kind": "document", "actor": "t", "payload": {
        "doc_id": "legacy.md", "source": "legacy.md", "text": t}} for t in ("one", "one", "two")]
    try:
        s.append_events(old_style)
    except Exception:  # noqa: BLE001 - a store that refuses a bare document event
        pass
    assert CH.arrivals(s) == _old_arrivals(s)
    arr = CH.arrivals(s)
    ctx = CH._Ctx(S, s, arr)
    from canongraph import locators
    n = 0
    for c in s.query("SELECT chunk_id, doc_id, char_start, page, heading_path FROM document_chunk"):
        d = s.query("SELECT source, text FROM document WHERE doc_id=?", (c["doc_id"],))[0]
        for at in (c["char_start"], (c["char_start"] or 0) + 7):
            ref = locators.locator(d["source"] or c["doc_id"], page=c["page"],
                                   heading_path=c["heading_path"], text=d["text"], char_start=at)
            ref = ref.split(" · ", 1)[0] if ref else ref
            assert ctx.locator(c["doc_id"], c["chunk_id"], at, None) == ref
            n += 1
    assert n > 50
    out = CH.list_imports(S, 10, False)
    assert out["imports"]


def test_where_names_the_place_of_every_shown_quote(S):
    """Before cg163 the chunk query asked for a column the table does not have, so every `where`
    was None. Each shown quote now carries the locator of its chunk (the full-text reference)."""
    _project(S, 30)
    from canongraph import locators
    s = S._store()
    out = I.issues(S, "open", 300)
    n = 0
    for it in out["issues"]:
        for v in it["values"]:
            for src in v["sources"]:
                c = s.query("SELECT page, heading_path, char_start, doc_id FROM document_chunk "
                            "WHERE chunk_id = ?", (src["chunk_id"],))[0]
                d = s.query("SELECT source, text FROM document WHERE doc_id = ?",
                            (c["doc_id"],))[0]
                at = src["char_start"] if src["char_start"] is not None else c["char_start"]
                ref = locators.locator(d["source"], page=c["page"],
                                       heading_path=c["heading_path"], text=d["text"],
                                       char_start=at)
                assert src["where"] == ref and ref
                n += 1
    assert n > 20
