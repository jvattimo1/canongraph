"""r1: search treats versions of one file as one document family (ORDER only).

Pure parts first (`canongraph/diversify.py`: `family_order`, `cap_per_doc` with a family cap,
`family_lookup`, `pins_a_version`), then through `search` on a small invented project. Invented
names only (Larch, Sorrel, Birch, Alder, Rowan).

DELIBERATE-BREAK notes: each guard names the mutation that makes it fail."""
import os

import pytest

from canongraph import diversify as D
import canongraph.server as S


# ── pure: family_order ───────────────────────────────────────────────────────────────────────

def _rows(spec):
    """spec: (doc, text) in ranked order."""
    return [{"chunk_id": f"{d}#c{i}", "doc_id": d, "text": t} for i, (d, t) in enumerate(spec)]


FAM = {"L1": ("fam:L", False), "L2": ("fam:L", False), "L3": ("fam:L", True),
       "B1": ("fam:B", False), "B2": ("fam:B", True)}


def fam_of(r):
    return FAM.get(r["doc_id"])


def ids(rows):
    return [r["chunk_id"] for r in rows]


def test_family_cap_moves_overflow_behind_other_families_and_drops_nothing():
    rows = _rows([("L3", "a"), ("L2", "b"), ("L1", "c"), ("L3", "d"), ("solo", "e"), ("B2", "f")])
    out = D.family_order(rows, 2, fam_of, False)
    assert [r["doc_id"] for r in out] == ["L3", "L2", "solo", "B2", "L1", "L3"]
    assert sorted(ids(out)) == sorted(ids(rows))          # a permutation: nothing dropped


def test_a_document_in_no_family_is_never_moved():
    rows = _rows([("x", "a"), ("x", "b"), ("x", "c"), ("y", "d")])
    assert D.family_order(rows, 1, fam_of, True) is rows       # the very same list back


def test_one_family_alone_keeps_all_its_passages_in_order():
    rows = _rows([("L1", "a"), ("L2", "b"), ("L3", "c"), ("L3", "d")])
    out = D.family_order(rows, 1, fam_of, False)
    assert ids(out) == ids(rows)


def test_same_text_current_version_leads_and_older_copies_wait_at_the_end():
    rows = _rows([("L1", "Fees are due in thirty days."), ("solo", "other"),
                  ("L2", "FEES are due\tin thirty days."), ("L3", "fees are due   in thirty days."),
                  ("B1", "unrelated words")])
    out = D.family_order(rows, 0, fam_of, True)
    # L3 (current) takes the first copy's place; L1 and L2 copies go last, in their old order
    assert [r["doc_id"] for r in out] == ["L3", "solo", "B1", "L1", "L2"]
    assert sorted(ids(out)) == sorted(ids(rows))


def test_same_text_without_the_current_copy_changes_nothing():
    rows = _rows([("L1", "same words here"), ("L2", "same words here"), ("solo", "x")])
    assert D.family_order(rows, 0, fam_of, True) is rows


def test_same_text_differing_text_is_not_a_copy():
    rows = _rows([("L1", "notice is thirty days"), ("L3", "notice is forty-five days")])
    assert D.family_order(rows, 0, fam_of, True) is rows


def test_old_copies_wait_at_the_end_and_a_lone_current_version_is_not_capped():
    rows = _rows([("L1", "x y"), ("L3", "x y"), ("L3", "p"), ("L3", "q"), ("solo", "s")])
    out = D.family_order(rows, 2, fam_of, True)       # (experimental cap) L3 is alone once L1's copy left
    assert [r["text"] for r in out] == ["x y", "p", "q", "s", "x y"]
    assert out[-1]["doc_id"] == "L1"
    rows = _rows([("L1", "x y"), ("L3", "x y"), ("L2", "m"), ("L3", "p"), ("L3", "q"), ("solo", "s")])
    out = D.family_order(rows, 2, fam_of, True)       # two documents remain: the cap applies
    assert [r["text"] for r in out] == ["x y", "m", "s", "p", "q", "x y"]


def test_off_is_the_same_list():
    rows = _rows([("L1", "a"), ("L1", "a"), ("L3", "a")])
    assert D.family_order(rows, 0, fam_of, False) is rows


def test_arm_cap_per_family_keeps_other_documents_in_the_pool():
    rows = _rows([("L1", "a"), ("L2", "a"), ("L3", "a"), ("B2", "b"), ("solo", "c")])
    out = D.cap_per_doc(rows, 3, 4, doc_of=lambda r: r["doc_id"], family_of=fam_of, family_cap=2)
    assert [r["doc_id"] for r in out] == ["L1", "L2", "B2", "solo"]
    # the family cap off: exactly today's list
    off = D.cap_per_doc(rows, 3, 4, doc_of=lambda r: r["doc_id"], family_of=fam_of, family_cap=0)
    assert off == D.cap_per_doc(rows, 3, 4, doc_of=lambda r: r["doc_id"])


def test_settings_defaults_and_env(monkeypatch):
    for k in ("CG_SEARCH_ARM_FAMILY_CAP", "CG_SEARCH_FAMILY_CAP", "CG_SEARCH_FAMILY_SAME_TEXT"):
        monkeypatch.delenv(k, raising=False)
    s = D.settings()
    assert (s.arm_family_cap, s.family_cap, s.same_text) == (
        D.DEFAULT_ARM_FAMILY_CAP, D.DEFAULT_FAMILY_CAP, D.DEFAULT_SAME_TEXT)
    monkeypatch.setenv("CG_SEARCH_ARM_FAMILY_CAP", "0")
    monkeypatch.setenv("CG_SEARCH_FAMILY_CAP", "0")
    monkeypatch.setenv("CG_SEARCH_FAMILY_SAME_TEXT", "0")
    assert not D.settings().family_active
    monkeypatch.setenv("CG_SEARCH_FAMILY_CAP", "2")
    assert D.settings().family_active


@pytest.mark.parametrize("q", ["what did version 2 say about fees", "the original notice period",
                               "fees as of March 2024", "Q3 2025 board pack", "draft v3 terms",
                               "what was it previously"])
def test_questions_that_pin_a_version_are_detected(q):
    assert D.pins_a_version(q)


@pytest.mark.parametrize("q", ["payment terms for the supply agreement", "notice period",
                               "the latest supply agreement fees"])
def test_plain_questions_are_not_pinned(q):
    assert not D.pins_a_version(q)


# ── through search ───────────────────────────────────────────────────────────────────────────

KNOBS = ("CG_SEARCH_ARM_FAMILY_CAP", "CG_SEARCH_FAMILY_CAP", "CG_SEARCH_FAMILY_SAME_TEXT")
ON = {"CG_SEARCH_ARM_FAMILY_CAP": "4", "CG_SEARCH_FAMILY_CAP": "2",
      "CG_SEARCH_FAMILY_SAME_TEXT": "1"}


@pytest.fixture()
def project(monkeypatch, tmp_path):
    from canongraph import profile as P
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path))
    for var in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE") + KNOBS:
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("CG_EMBEDDER", "model2vec")
    monkeypatch.setenv("CG_RERANK_DEFAULT", "off")
    P.create_profile("work", topology_src="canongraph/default_topology.yaml")
    P.set_active_profile("work")
    S._reset_backend()
    yield "work"
    log, graph = S._backend()
    log.close()
    graph.close()
    S._reset_backend()


BODY = "\n\n".join([
    "Clause 1. " + "The Supplier delivers turbine blades to the Larch depot every month. " * 9,
    "Clause 2. Payment terms: invoices are paid within {days} days of receipt of the invoice. "
    "Revision {k}: fee schedule reissued. " + "Late payment accrues interest at the agreed rate. " * 9,
    "Clause 3. " + "Either party may end the supply agreement with ninety days written notice. " * 8,
    "Clause 4. " + "Liability under the supply agreement is capped at the annual fees. " * 9])


def _versions(n):
    for k in range(1, n + 1):
        S.ingest_document(f"larch-v{k}", BODY.format(days=20 + k, k=k),
                          source=f"Larch Supply Agreement v{k}.md")


def _others():
    for name, txt in (("sorrel", "Sorrel memo: the supply agreement payment terms were queried."),
                      ("birch", "Birch memo: payment terms for the depot were discussed."),
                      ("alder", "Alder note: supply agreement liability cap was discussed."),
                      ("rowan", "Rowan note: turbine blades delivery slipped one week.")):
        S.ingest_document(name, txt, source=f"{name}.txt")


def _warm():
    from canongraph.doclayer import fold as DL
    DL.layer(S._store())


def _ask(q, env=None, monkeypatch=None, k=10):
    for key in KNOBS:
        monkeypatch.setenv(key, (env or {}).get(key, "0"))
    return S.search(q, top_k=k)


def _srcs(res):
    return [p["source"] for p in res["passages"]]


def _fams(res):
    return len({s.split(" v")[0] if s.startswith("Larch") else s for s in _srcs(res)})


def test_versions_stop_filling_the_answer(project, monkeypatch):
    _versions(6)
    _others()
    _warm()
    q = "supply agreement payment terms"
    off = _ask(q, None, monkeypatch)
    on = _ask(q, ON, monkeypatch)
    larch_in_top5 = sum(s.startswith("Larch") for s in _srcs(on)[:5])
    assert larch_in_top5 <= 2
    assert sum(s.startswith("Larch") for s in _srcs(off)[:5]) > 2      # the problem this fixes
    assert _fams(on) >= _fams(off)
    # the other documents that say something about payment terms are now reachable in the first 5
    assert {"sorrel.txt", "birch.txt"} <= set(_srcs(on)[:5])
    # DELIBERATE BREAK: family_order returning its input makes the line above fail
    assert len(on["passages"]) == len(off["passages"])      # order only: the length is unchanged


def test_current_version_first_among_identical_passages(project, monkeypatch):
    _versions(6)
    _warm()
    on = _ask("Clause 4 liability supply agreement capped annual fees",
              {"CG_SEARCH_FAMILY_SAME_TEXT": "1"}, monkeypatch)
    first = [p for p in on["passages"] if "Liability" in p["text"]]
    assert first and first[0]["source"] == "Larch Supply Agreement v6.md"
    older = [i for i, p in enumerate(on["passages"]) if "Liability" in p["text"]
             and p["source"] != "Larch Supply Agreement v6.md"]
    assert older and min(older) > [i for i, p in enumerate(on["passages"])
                                   if p["source"] == "Larch Supply Agreement v6.md"
                                   and "Liability" in p["text"]][0]


def test_older_copies_are_still_in_the_list(project, monkeypatch):
    _versions(4)
    _warm()
    q = "Clause 4 liability supply agreement capped annual fees"
    off = _ask(q, None, monkeypatch, k=20)
    on = _ask(q, {"CG_SEARCH_FAMILY_SAME_TEXT": "1"}, monkeypatch, k=20)
    assert sorted(p["chunk_id"] for p in on["passages"]) == sorted(p["chunk_id"] for p in off["passages"])


@pytest.mark.parametrize("q", ["version 2 of the supply agreement payment terms",
                               "the original supply agreement payment terms",
                               "supply agreement payment terms as of March 2024"])
def test_a_question_that_names_a_version_gets_todays_order(project, monkeypatch, q):
    _versions(6)
    _others()
    _warm()
    assert _ask(q, ON, monkeypatch) == _ask(q, None, monkeypatch)


def test_an_older_version_that_matches_the_period_still_leads(project, monkeypatch):
    S.ingest_document("larch-old", "Fees review for March 2024: invoices are paid within 21 days.",
                      source="Larch Fees Review March 2024.md")
    S.ingest_document("larch-new", "Fees review for March 2025: invoices are paid within 25 days.",
                      source="Larch Fees Review March 2025.md")
    _warm()
    q = "fees review March 2024 invoices paid"
    on = _ask(q, ON, monkeypatch)
    assert _srcs(on)[0] == "Larch Fees Review March 2024.md"
    assert on == _ask(q, None, monkeypatch)


def test_missing_family_map_is_todays_behaviour_and_builds_nothing(project, monkeypatch):
    _versions(5)
    _others()
    # no layer built: the cache is absent
    store = S._store()
    assert getattr(store, "_doclayer_cache", None) is None
    from canongraph.doclayer import fold as DL
    from canongraph.families import fold as FF
    built = []
    monkeypatch.setattr(DL, "_build", lambda *a, **k: built.append(1) or (_ for _ in ()).throw(RuntimeError))
    monkeypatch.setattr(FF, "compute", lambda *a, **k: built.append(1) or (_ for _ in ()).throw(RuntimeError))
    assert D.family_lookup(store) is None
    q = "supply agreement payment terms"
    for key in KNOBS:
        monkeypatch.setenv(key, "0")
    off = S.search(q, top_k=10)
    for key, v in ON.items():
        monkeypatch.setenv(key, v)
    on = S.search(q, top_k=10)
    assert on == off
    assert D.family_lookup.__name__ == "family_lookup"


def test_a_map_behind_the_log_is_not_used(project, monkeypatch):
    _versions(3)
    _warm()
    assert D.family_lookup(S._store()) is not None
    S.ingest_document("late", "A late note about the supply agreement.", source="late.txt")
    assert D.family_lookup(S._store()) is None        # the layer is behind the log: go without


def test_knobs_off_and_no_families_are_byte_identical(project, monkeypatch):
    _others()
    S.ingest_document("solo-1", "Solo document one about turbine blades and payment terms.",
                      source="solo-one.txt")
    _warm()
    q = "payment terms turbine blades"
    off = _ask(q, None, monkeypatch)
    assert _ask(q, ON, monkeypatch) == off            # a project with no families
    assert _ask(q, None, monkeypatch) == off


def test_knobs_off_equals_the_knobs_not_set_with_families_present(project, monkeypatch):
    _versions(5)
    _others()
    _warm()
    q = "supply agreement payment terms"
    for key in KNOBS:
        monkeypatch.setenv(key, "0")
    a = S.search(q, top_k=10)
    for key in KNOBS:
        monkeypatch.delenv(key)
    monkeypatch.setattr(D, "DEFAULT_ARM_FAMILY_CAP", 0)
    monkeypatch.setattr(D, "DEFAULT_FAMILY_CAP", 0)
    monkeypatch.setattr(D, "DEFAULT_SAME_TEXT", 0)
    assert S.search(q, top_k=10) == a


def test_the_added_work_is_counted_not_timed(project, monkeypatch):
    _versions(6)
    _others()
    _warm()
    from canongraph.doclayer import fold as DL
    from canongraph.families import fold as FF
    calls = {"layer": 0, "compute": 0}
    real_build = DL._build
    monkeypatch.setattr(DL, "_build", lambda *a, **k: calls.__setitem__("layer", calls["layer"] + 1)
                        or real_build(*a, **k))
    real_compute = FF.compute
    monkeypatch.setattr(FF, "compute", lambda *a, **k: calls.__setitem__("compute", calls["compute"] + 1)
                        or real_compute(*a, **k))
    for key, v in ON.items():
        monkeypatch.setenv(key, v)
    D.WORK.update(lookups=0, normalised=0)
    res = S.search("supply agreement payment terms", top_k=10)
    assert calls == {"layer": 0, "compute": 0}        # no family or layer computed on the request path
    # lookups: at most one per row of each arm (<= 2 x pool x depth) and a handful at the end;
    # text normalisations only for rows of documents in a family
    assert D.WORK["lookups"] <= 2 * 40 * D.DEFAULT_ARM_DEPTH + 2 * 40 + 40
    assert D.WORK["normalised"] <= D.WORK["lookups"]
    assert len(res["passages"]) > 0
    print("lookups", D.WORK["lookups"], "normalised", D.WORK["normalised"])


def test_reply_shape_is_unchanged(project, monkeypatch):
    _versions(4)
    _others()
    _warm()
    a = _ask("supply agreement payment terms", None, monkeypatch)
    b = _ask("supply agreement payment terms", ON, monkeypatch)
    assert set(a) == set(b)
    assert [set(p) for p in a["passages"]][:1] == [set(p) for p in b["passages"]][:1]


def test_arm_family_overflow_fills_the_pool_when_there_is_room():
    rows = _rows([("L1", "a"), ("L2", "a"), ("L3", "a"), ("B2", "b")])
    out = D.cap_per_doc(rows, 3, 10, doc_of=lambda r: r["doc_id"], family_of=fam_of, family_cap=1)
    assert [r["doc_id"] for r in out] == ["L1", "B2", "L2", "L3"]      # waiting, not dropped


# ── round 2: the family steps must not change WHICH family is first (invariants) ─────────────

import re  # noqa: E402


def _stem(source):
    return re.sub(r"( v\d+)?\.md$|\.txt$", "", source)


def _family_project():
    """Two big families whose versions share a title stem, rivals with similar titles, and
    one-passage documents."""
    sec = ("Late payment accrues interest at the agreed rate. " * 9,
           "Either party may end the agreement with ninety days written notice. " * 8,
           "Liability under the agreement is capped at the annual fees. " * 9)
    for fam, n in (("Larch", 13), ("Sorrel", 12)):
        for k in range(1, n + 1):
            body = "\n\n".join([
                f"Clause 1. The {fam} Supplier delivers turbine blades to the depot every month. " * 9,
                f"Clause 2. {fam} payment terms: invoices are paid within {20 + k} days. "
                f"Revision {k:02d}: fee schedule reissued. " + sec[0],
                f"Clause 3. {fam} " + sec[1], f"Clause 4. {fam} " + sec[2]])
            S.ingest_document(f"{fam.lower()}-v{k}", body, source=f"{fam} Supply Agreement v{k}.md")
    rivals = {
        "Larch Supply Summary.md": "Larch supply summary: turbine blades delivered monthly, supply agreement terms listed.",
        "Supply Agreement Larch Notes.md": "Notes on the Larch supply agreement: payment terms and the liability cap.",
        "Birch Supply Agreement.md": "Birch supply agreement: Birch delivers valves, payment within thirty days.",
        "Sorrel Supply Agreement Overview.md": "Sorrel supply agreement overview: payment terms, notice and liability.",
        "Alder Note.md": "Alder note: Larch depot gate code changed.",
        "Rowan Larch Memo.md": "Rowan memo about Larch turbine blades.",
    }
    for k, (src, txt) in enumerate(rivals.items()):
        S.ingest_document(f"rival-{k}", txt, source=src)
    titles = ["Larch Supply Agreement", "Sorrel Supply Agreement", "Larch Supply Summary",
              "Supply Agreement Larch Notes", "Birch Supply Agreement", "Sorrel Supply Agreement Overview",
              "Alder Note", "Rowan Larch Memo", "Larch Supply", "Sorrel Supply", "Supply Agreement"]
    passages = ["Larch payment terms invoices paid", "Sorrel liability capped annual fees",
                "Larch notice ninety days written", "Sorrel late payment interest agreed rate",
                "Larch turbine blades depot every month", "Birch valves payment thirty days",
                "Alder gate code changed", "Rowan memo turbine blades", "Larch supply summary monthly",
                "Sorrel overview notice liability"]
    return titles, passages


@pytest.mark.parametrize("rerank", ["off", "on"])
def test_the_first_family_never_changes_and_no_family_leaves_the_top(project, monkeypatch, rerank):
    if rerank == "on" and not S._rerank_available():
        pytest.skip("no reranker on this machine")
    monkeypatch.setenv("CG_RERANK_DEFAULT", rerank)
    titles, passages = _family_project()
    _warm()
    defaults = {"CG_SEARCH_ARM_FAMILY_CAP": str(D.DEFAULT_ARM_FAMILY_CAP),
                "CG_SEARCH_FAMILY_CAP": str(D.DEFAULT_FAMILY_CAP),
                "CG_SEARCH_FAMILY_SAME_TEXT": str(D.DEFAULT_SAME_TEXT)}
    bad_first, bad_subset, bad_reply, n = [], [], [], 0
    for k in (3, 5, 10):
        for q in titles + passages:
            offr = _ask(q, None, monkeypatch, k)["passages"]
            onr = _ask(q, defaults, monkeypatch, k)["passages"]
            off, on = [p["source"] for p in offr], [p["source"] for p in onr]
            if not off or not on:
                continue
            n += 1
            if _stem(off[0]) != _stem(on[0]):
                bad_first.append((k, q, _stem(off[0]), _stem(on[0])))
            if not {_stem(s) for s in off[:5]} <= {_stem(s) for s in on[:10]}:
                bad_subset.append((k, q))
            # the reply: everything the knobs-0 reply held is still in it, except an exact copy of
            # a passage it still holds
            on_ids = {p["chunk_id"] for p in onr}
            on_by_txt = {}
            for p in onr:
                key = " ".join(p["text"].split()).casefold()
                if key not in on_by_txt or _ver(p["source"]) > _ver(on_by_txt[key]["source"]):
                    on_by_txt[key] = p
            for p in offr:
                if p["chunk_id"] not in on_ids:
                    got = on_by_txt.get(" ".join(p["text"].split()).casefold())
                    # the surviving copy must come from the family's CURRENT (higher) version
                    if got is None or _stem(got["source"]) != _stem(p["source"]) \
                            or _ver(got["source"]) <= _ver(p["source"]):
                        bad_reply.append((k, q, p["source"]))
            # a one-passage document never loses a top-5 place
            for s in off[:5]:
                if s in ("Alder Note.md", "Rowan Larch Memo.md"):
                    assert s in on[:5], (k, q, s)
    print(f"\nrerank {rerank}: {n} (query, top_k) pairs; first family changed {len(bad_first)}; "
          f"top-5 families not in top 10: {len(bad_subset)}; passages lost from the reply: {len(bad_reply)}")
    assert not bad_first, bad_first
    assert not bad_subset, bad_subset
    assert not bad_reply, bad_reply


# ── round 3: the review's probes, made exact ──────────────────────────────────────────────────

@pytest.mark.parametrize("a,b", [
    ("EBITDA margin was -5% in the year", "EBITDA margin was 5% in the year"),
    ("Net result (4.2) million", "Net result 4.2 million"),
    ("Fee is $500 per site", "Fee is €500 per site"),
    ("Capacity is 1,000 spaces", "Capacity is 1.000 spaces"),
    ("Growth of 5% in the year", "Growth of 5 in the year"),
    ("Change +3% versus budget", "Change -3% versus budget"),
    ("Fee is 5.", "Fee is 5"),
])
def test_same_text_key_keeps_every_character_that_carries_a_figure(a, b):
    assert D.same_text_key(a) != D.same_text_key(b)


def test_same_text_key_ignores_only_case_and_whitespace_runs():
    assert D.same_text_key("Fee is  $500\n per site ") == D.same_text_key("fee IS $500 per\tsite")


def test_older_version_with_other_sign_is_not_demoted_as_a_copy():
    rows = _rows([("L1", "Margin outlook: -5% in FY25."), ("solo", "x"),
                  ("L3", "Margin outlook: 5% in FY25."), ("solo2", "y"), ("solo3", "z")])
    out = D.family_order(rows, 0, fam_of, True)
    assert out is rows


def test_family_order_is_a_permutation_keeps_the_first_family_and_every_prefix():
    import random
    rnd = random.Random(7)
    docs = ["L1", "L2", "L3", "B1", "B2", "s1", "s2", "s3"]
    texts = ["a", "b", "a b", "c"]
    for _ in range(1500):
        rows = _rows([(rnd.choice(docs), rnd.choice(texts)) for _ in range(rnd.randint(0, 25))])
        for st in (False, True):
            out = D.family_order(rows, 0, fam_of, st)          # the default: no cap
            assert sorted(map(id, out)) == sorted(map(id, rows))
            assert len(out) == len(rows)
            if rows:
                f0 = (fam_of(rows[0]) or (rows[0]["doc_id"],))[0]
                g0 = (fam_of(out[0]) or (out[0]["doc_id"],))[0]
                assert f0 == g0
            # every prefix: each text the old first k held is in the new first k
            for k in range(1, len(rows) + 1):
                new = {D.same_text_key(r["text"]) for r in out[:k]}
                assert {D.same_text_key(r["text"]) for r in rows[:k]} <= new
            for cap in (1, 2, 3):          # the experimental cap is still a permutation
                capped = D.family_order(rows, cap, fam_of, st)
                assert sorted(map(id, capped)) == sorted(map(id, rows))


def test_the_current_copy_takes_the_best_ranked_copys_place_so_prefixes_keep_their_texts():
    rows = _rows([("L1", "x"), ("s1", "a"), ("L2", "x"), ("s2", "b"), ("L3", "x"), ("s3", "c")])
    out = D.family_order(rows, 0, fam_of, True)
    assert [(r["doc_id"], r["text"]) for r in out] == [
        ("L3", "x"), ("s1", "a"), ("s2", "b"), ("s3", "c"), ("L1", "x"), ("L2", "x")]


def test_family_cap_is_off_by_default_and_a_lone_version_is_not_capped_after_the_copy_step():
    assert D.DEFAULT_FAMILY_CAP == 0 and D.DEFAULT_ARM_FAMILY_CAP == 0
    # (experimental cap) the older version appears only as an exact copy far down: it moves to the end
    # first, so the current version is a lone document and keeps its depth
    rows = _rows([("L3", "p"), ("L3", "q"), ("L3", "r"), ("s1", "x"), ("s2", "y"), ("s3", "z"),
                  ("s4", "w"), ("L1", "p")])
    out = D.family_order(rows, 2, fam_of, True)
    assert [r["doc_id"] for r in out[:3]] == ["L3", "L3", "L3"]
    assert out[-1]["doc_id"] == "L1"
    # two different documents with different text: the cap applies
    rows = _rows([("L3", "p"), ("L2", "q"), ("L3", "r"), ("s1", "x")])
    assert [r["doc_id"] for r in D.family_order(rows, 2, fam_of, False)] == ["L3", "L2", "s1", "L3"]


def test_two_current_copies_in_one_document_are_both_kept_in_place():
    rows = _rows([("L1", "x y"), ("L3", "x y"), ("L3", "x y"), ("solo", "z")])
    out = D.family_order(rows, 0, fam_of, True)
    assert [r["doc_id"] for r in out] == ["L3", "L3", "solo", "L1"]


@pytest.mark.parametrize("q", [
    "the original agreement payment terms", "payment terms before the amendment",
    "superseded fee schedule", "previous fee schedule", "fee schedule in March", "FY24 fee schedule",
    "last year's fee schedule", "the earlier deck fee schedule", "the old payment terms",
    "the pre-amendment payment terms", "the post-closing fee", "the 2023 agreement payment terms",
    "the initial proposal fee", "fee after the renewal", "prior to signing the fee",
    "the first draft fee", "the fee as originally agreed", "the fee at signing",
    "what was the fee previously", "fees used to be higher", "the fee in May", "the oldest fee",
    "historical fee schedule"])
def test_pins_a_version_detects_looking_back(q):
    assert D.pins_a_version(q)


@pytest.mark.parametrize("q", ["payment terms for the supply agreement", "notice period",
                               "the latest supply agreement fees", "turbine blades depot",
                               "either party may end the agreement"])
def test_plain_questions_still_get_the_family_steps(q):
    assert not D.pins_a_version(q)


@pytest.fixture()
def one_family_project(project):
    return project


R3_BODY = "\n\n".join([
    "Clause 1. " + "The Supplier delivers turbine blades to the Larch depot every month. " * 9,
    "Clause 2. Margin outlook for the depot: {sign}5% in the plan year. "
    + "The outlook is reviewed by the board each quarter. " * 9,
    "Clause 3. " + "Either party may end the supply agreement with ninety days written notice. " * 8,
    "Clause 4. " + "Liability under the supply agreement is capped at the annual fees. " * 9])


def _r3_ingest(signs):
    for k, sign in enumerate(signs, 1):
        S.ingest_document(f"larch-v{k}", R3_BODY.format(sign=sign),
                          source=f"Larch Supply Agreement v{k}.md")
    for name, txt in (("sorrel", "Sorrel memo: the margin outlook was queried by the board."),
                      ("birch", "Birch memo: margin outlook for the depot discussed."),
                      ("alder", "Alder note: board reviewed the outlook each quarter.")):
        S.ingest_document(name, txt, source=f"{name}.txt")
    _warm()


def _r3_ask(q, on, monkeypatch, k):
    for key in KNOBS:
        monkeypatch.delenv(key, raising=False) if on else monkeypatch.setenv(key, "0")
    return S.search(q, top_k=k)


def test_an_older_versions_different_figure_stays_in_the_reply(project, monkeypatch):
    _r3_ingest(["-", ""])       # v1 says -5%, v2 (current) says 5%
    q = "margin outlook depot plan year"
    off = _r3_ask(q, False, monkeypatch, 3)
    on = _r3_ask(q, True, monkeypatch, 3)
    assert [p for p in off["passages"] if p["source"].endswith("v1.md") and "Margin" in p["text"]]
    assert [p for p in on["passages"] if p["source"].endswith("v1.md") and "Margin" in p["text"]]


def _ver(source):
    m = re.search(r" v(\d+)", source or "")
    return int(m.group(1)) if m else 0


def _norm(t):
    return " ".join(t.split()).casefold()


R4_PROJECTS = {"two-signs": ["-", ""], "three-signs": ["-", "", "+"], "four-identical": ["", "", "", ""],
               "copy-group-plus-other": ["", "", "-"]}
R4_QUERIES = ["margin outlook depot plan year", "liability supply agreement capped annual fees",
              "latest margin outlook for the depot", "supply agreement notice"]


@pytest.mark.parametrize("rerank", [False, True], ids=["rr-off", "rr-on"])
@pytest.mark.parametrize("name", list(R4_PROJECTS))
def test_the_reply_has_the_same_length_and_every_prefix_keeps_its_texts(project, monkeypatch, name, rerank):
    """The promise at every k = 1..10: with the defaults the reply is exactly as long as with the
    knobs at 0, and its first k rows hold every text the knobs-0 first k held, an older version's text
    coming from the family's CURRENT version; the first family is unchanged."""
    if rerank and not S._rerank_available():
        pytest.skip("no reranker on this machine")
    _r3_ingest(R4_PROJECTS[name])
    for q in R4_QUERIES:
        for top_k in (3, 10):
            monkeypatch.setenv("CG_RERANK_DEFAULT", "on" if rerank else "off")
            off = _r3_ask(q, False, monkeypatch, top_k)["passages"]
            on = _r3_ask(q, True, monkeypatch, top_k)["passages"]
            assert len(on) == len(off)
            assert off[0]["source"].split(" v")[0] == on[0]["source"].split(" v")[0]
            for k in range(1, len(off) + 1):
                on_first = {}
                for p in on[:k]:
                    on_first.setdefault(_norm(p["text"]), []).append(p)
                for p in off[:k]:
                    got = on_first.get(_norm(p["text"]))
                    assert got, (name, q, k, p["source"])
                    if p["source"].startswith("Larch"):
                        assert max(_ver(g["source"]) for g in got) >= _ver(p["source"])   # current copy


@pytest.mark.parametrize("name", ["two-signs", "three-signs"])
def test_the_ai_app_paths_lose_nothing_the_knobs_0_first_k_held(project, monkeypatch, name):
    """Read the reply the way the AI-app search (slim) and the recall check do: ask for 2k+2, collapse
    identical passages, keep the first k."""
    from canongraph import recallcheck, slim
    _r3_ingest(R4_PROJECTS[name])
    q = "margin outlook depot plan year"
    check = recallcheck._default_search(S)
    for k in (2, 3, 4, 5, 8):
        shown = {}
        for on in (False, True):
            for key in KNOBS:
                monkeypatch.delenv(key, raising=False) if on else monkeypatch.setenv(key, "0")
            out = S.search(q, top_k=min(2 * k + 2, 40))
            ps, _also = slim._one_per_text(list(out.get("passages") or []))
            shown[on] = ps[:k]
        on_texts = {_norm(p["text"]) for p in shown[True]}
        for p in shown[False]:
            assert _norm(p["text"]) in on_texts, (name, k, p["source"])
    # the recall check's own search (its real function) and slim's text
    for key in KNOBS:
        monkeypatch.setenv(key, "0")
    base = [_norm(p["text"]) for p in check(q)[0]]
    for key in KNOBS:
        monkeypatch.delenv(key, raising=False)
    now = [_norm(p["text"]) for p in check(q)[0]]
    assert set(base) <= set(now) and len(now) == len(base)
    txt = slim.search(q, k=5, fresh=True)
    assert "-5%" in txt or "5%" in txt


def test_a_project_without_families_is_untouched_even_with_the_document_cap_off(project, monkeypatch):
    _others()
    _warm()
    assert D.family_lookup(S._store()) is None
    q = "payment terms turbine blades"
    monkeypatch.setenv("CG_SEARCH_DOC_CAP", "0")
    monkeypatch.setenv("CG_SEARCH_ARM_DOC_CAP", "0")
    a = _r3_ask(q, False, monkeypatch, 5)
    b = _r3_ask(q, True, monkeypatch, 5)
    assert a == b


@pytest.mark.parametrize("q", [
    "how did the payment terms change", "what changed in the fee schedule",
    "compare the fee schedules", "difference between the decks on fees",
    "redline of the payment terms", "history of the fee schedule", "the fee back then",
    "the fee last time we negotiated", "evolution of the fee schedule", "fees over time",
    "fees versus budget"])
def test_pins_a_version_detects_change_and_comparison_questions(q):
    assert D.pins_a_version(q)
