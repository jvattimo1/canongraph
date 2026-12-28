"""Memory cards: a short page per memory, written when it is read, that other memories' questions
check before opening anything. Fictional names only."""
import pytest

from canongraph import cards as C, reading as RD
from tests.test_reading import ANSWER, S, on  # noqa: F401 - S is the shared memory fixture

CARD = {"kind": "carveout", "kind_reason": "A business is being separated from its owner.",
        "summary": "Omega Mills is being separated; Pell Foods keeps supplying it.",
        "workstreams": ["supply", "separation"],
        "figures": [{"what": "Supply term", "value": "18 months", "doc": "supply.txt",
                     "quote": "The supply term is 18 months"},
                    {"what": "Invented", "value": "9", "doc": "supply.txt", "quote": "not in the text"}],
        "decisions": [{"what": "The plant stays with the seller", "doc": "playbook.txt",
                       "quote": "the plant at Ashby Vale stays with the seller"}]}


def _read(S, monkeypatch):
    calls = on(S, monkeypatch, [ANSWER, ANSWER, {}, CARD])     # read, confirm, map, card
    rep = RD.run(S)
    assert rep["ran"] and rep["card"] is True
    return calls


def test_a_read_writes_the_card_and_keeps_only_quoted_figures(S, monkeypatch):
    calls = _read(S, monkeypatch)
    card = C.own(S)
    assert card["by"] == "reading" and card["kind"] == "carveout" and card["kind_by"] == "reading"
    assert [f["what"] for f in card["figures"]] == ["Supply term"]          # the invented one dropped
    assert card["decisions"][0]["doc"] == "playbook.txt" and card["dropped_unquoted"] == 1
    assert "project card" in calls[-1]["prompt"] and "Ashby Vale" in calls[-1]["prompt"]


def test_a_persons_kind_survives_the_next_read(S, monkeypatch):
    _read(S, monkeypatch)
    p = C.own_path(S)
    card = C._load(p)
    card.update(kind="cost takeout", kind_by="person", kind_reason="set by you")
    C._save(p, card)
    on(S, monkeypatch, [ANSWER, ANSWER, {}, CARD])
    assert RD.run(S, force=True)["ran"]
    assert C.own(S)["kind"] == "cost takeout" and C.own(S)["kind_by"] == "person"


def test_a_memory_read_before_cards_gets_one_card_only_run(S, monkeypatch):
    _read(S, monkeypatch)
    C.own_path(S).unlink()
    calls = on(S, monkeypatch, [CARD])
    RD._WATCH.clear()
    assert RD.due(S, now=10.0) is False and RD.due(S, now=10.0 + RD.QUIET_S + 1) is True
    rep = RD.run(S)
    assert rep["route"] == "card" and len(calls) == 1 and C.own(S)["kind"] == "carveout"
    assert RD.run(S)["reason"] == "nothing changed since the last read"


def test_a_basic_card_needs_no_model(S):
    card = C.ensure(S)
    assert card["by"] == "basic" and card["documents"] >= 3 and card["kind"] is None


def test_a_basic_card_does_not_build_every_documents_text(S, monkeypatch):
    """cg193: the names on a card need the documents' ids. Asking Reading for its documents built
    every document's text and all its tables' text: 559 s for one card request on a new project of
    workbooks, in three threads at once."""
    from canongraph import reading as RD

    def boom(*a, **k):
        raise AssertionError("the card built document text")
    want = C.ensure(S)
    monkeypatch.setattr(RD, "documents", boom)
    monkeypatch.setattr(RD, "_tables_text", boom)
    assert C.basic(S, want["memory"])["names"] == want["names"]
    assert C._names(S) is not None


# ── question time, across memories ──────────────────────────────────────────────────────────────

def _card(kind=None, names=(), linked=(), summary="", figures=(), share="open"):
    """A card. `share` is "open" here so the matching rules below are what is tested; the default
    a real memory gets is "linked" (see the cg92 tests at the end)."""
    return {"kind": kind, "names": [list(n) for n in names], "linked": list(linked), "summary": summary,
            "figures": list(figures), "by": "reading", "share": share}


def test_only_cards_that_match_the_question_are_checked():
    cards = {"harbor": _card("carveout", [("Harbor",)], linked=["harbor-addon"]),
             "harbor-addon": _card("add-on acquisition", [("Kestrel Tools",)]),
             "tundra": _card("carveout", [("Tundra Parking", "Tundra")]),
             "polar": _card("cost takeout", [("Polar Freight",)]),
             "misc": _card(None, [("Canteen",)])}
    names = lambda q: [n for n, _c, _w in C.related("harbor", q, cards)]  # noqa: E731
    assert names("What is the IT budget?") == ["harbor-addon"]                    # linked: always
    assert names("How did Polar Freight handle the TSA?")[:2] == ["harbor-addon", "polar"]
    assert "tundra" in names("How long do TSAs usually run?")                     # a pattern, same kind
    assert "tundra" in names("Compare carve-out costs")                            # the kind, written another way
    assert "polar" not in names("How long do TSAs usually run?")                 # a different kind
    why = dict((n, w) for n, _c, w in C.related("harbor", "Polar Freight costs", cards))
    assert why["polar"] == "names Polar Freight"


def test_link_and_kind_are_a_persons_and_two_way(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "home"))
    from canongraph import profile as P
    for n in ("alpha", "beta"):
        P.create_profile(n, topology_src="canongraph/topologies/universal.yaml")
    C.link("alpha", "beta")
    assert C.load("alpha")["linked"] == ["beta"] and C.load("beta")["linked"] == ["alpha"]
    C.link("alpha", "beta", on=False)
    assert C.load("beta")["linked"] == []
    with pytest.raises(ValueError):
        C.link("alpha", "nope")
    assert C.set_kind("alpha", "Carveout")["kind"] == "carveout"
    assert C.set_kind("alpha", None)["kind"] is None


def test_search_names_what_another_memory_holds_with_its_passages(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("CG_INGEST_ROOTS", str(tmp_path))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_TOKENS", "CG_AUTH_TOKEN", "CG_SPOTTER", "CG_MIRROR"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("CG_MCP_TOOLS", "slim")
    from canongraph import profile as P, slim
    import canongraph.server as Srv
    try:
        for n, text in (("other", "Kestrel Tools runs a transition services agreement of nine months "
                                  "for its finance systems after closing. " * 4),
                        ("here", "The Harbor separation plan covers payroll, hosting and the service desk. " * 4)):
            P.create_profile(n, topology_src="canongraph/topologies/universal.yaml")
            P.set_active_profile(n)
            Srv._reset_backend()
            Srv.ingest_document(f"{n}.md", text, source=f"{n}.md")
        C.save("other", _card("add-on acquisition", [("Kestrel Tools",)],
                              summary="Kestrel Tools is the add-on being bought.",
                              figures=[{"what": "TSA length", "value": "nine months", "doc": "other.md"}]))
        C.set_share("here", "open")
        out = slim.search("What TSA did Kestrel Tools have?", fresh=True)
        assert "other memory other (add-on acquisition; names Kestrel Tools)" in out
        assert "card figure: TSA length = nine months" in out
        assert "[other · other.md] Kestrel Tools runs a transition services agreement" in out
        quiet = slim.search("What does the separation plan cover?", fresh=True)
        assert "other memory" not in quiet                          # no match: nothing opened
    finally:
        Srv._reset_backend()


def test_the_app_reads_and_corrects_the_card(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "home"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_TOKENS", "CG_AUTH_TOKEN", "CG_SPOTTER"):
        monkeypatch.delenv(v, raising=False)
    from starlette.testclient import TestClient
    from canongraph import profile as P
    import canongraph.server as Srv
    try:
        for n in ("addon", "main"):
            P.create_profile(n, topology_src="canongraph/topologies/universal.yaml")
        P.set_active_profile("main")
        Srv._reset_backend()
        c = TestClient(Srv.build_rest_app())
        got = c.get("/v1/reading/card").json()
        assert got["memory"] == "main" and got["others"] == [{"name": "addon", "kind": None, "linked": False, "read": False}]
        assert c.post("/v1/reading/card", json={"kind": "carveout"}).json()["card"]["kind_by"] == "person"
        assert c.post("/v1/reading/card", json={"kind": "a vibe"}).status_code == 400
        got = c.post("/v1/reading/card", json={"link": "addon", "linked": True}).json()
        assert got["others"][0]["linked"] is True and C.load("addon")["linked"] == ["main"]
    finally:
        Srv._reset_backend()


def test_the_card_prompt_stays_under_its_cap_however_many_documents():
    docs = [{"doc_id": f"c{i}.pdf", "source": f"Vendor SOW {i}.pdf", "text": "Fee 100 per month. " * 400}
            for i in range(500)]
    docs.append({"doc_id": "dd.pdf", "source": "Technology Carve-Out Diligence.pdf", "text": "The TSA runs 12 months. " * 400})
    p = C.card_prompt("big", docs, [], [], [], None)
    assert len(p) < C.TOTAL_CHARS + 8000
    assert p.index('source="Technology Carve-Out Diligence.pdf"') < p.index('source="Vendor SOW 0.pdf"')
    assert "<also_holds" in p


def test_a_memory_is_found_by_its_own_name_and_not_by_words_every_project_shares():
    cards = {"harbor": _card("carveout", C._with_code_name("ProjectHarbor", [["EBITDA"], ["Pell Foods"]]),
                            summary="Standalone EBITDA and the TSA."),
             "tundra": _card("acquisition diligence", C._with_code_name("ProjectTundra", [["EBITDA"], ["Aimo Park"]]))}
    cards["harbor"]["names"] = C._with_code_name("ProjectHarbor", [["EBITDA"], ["Pell Foods"]])
    names = lambda q: [n for n, _c, _w in C.related("harbor", q, cards)]  # noqa: E731
    assert names("On Tundra, how many sites are there?") == ["tundra"]
    assert names("What was standalone EBITDA?") == []                  # Harbor holds EBITDA too
    assert names("How did Aimo Park's EBITDA move?") == ["tundra"]
    assert names("What standalone costs does the plan assume?") == []  # a topic word, not a kind


class _Words:
    """A stand-in embedder: one dimension per word, enough to test the rule, not the model."""
    VOCAB = ["aws", "hosting", "cost", "month", "tsa", "payroll", "ebitda", "licence"]

    def embed(self, texts):
        return [[1.0 if w in t.casefold() else 0.0 for w in self.VOCAB] + [0.1] for t in texts]


def test_a_question_in_other_words_reaches_the_memory_whose_themes_it_matches():
    here = _card("carveout", [["Harbor"]])
    here.update(workstreams=["Payroll separation", "EBITDA bridge"], updated="1")
    there = _card("carveout", [["Meridian"]])
    there.update(workstreams=["AWS hosting cost per month"], updated="1")
    cards = {"harbor": here, "meridian": there}
    got = C.related("harbor", "What monthly AWS hosting cost did they show?", cards, mine=here, embedder=_Words())
    assert [n for n, _c, _w in got] == ["meridian"] and "about AWS hosting" in got[0][2]
    assert C.related("harbor", "What is the payroll separation plan?", cards, mine=here, embedder=_Words()) == []


# ── cg92: which memories may be opened from which ────────────────────────────────────────────

def test_by_default_only_linked_memories_are_opened():
    """Two clients' projects: a question in one must not pull passages from the other unless a
    person linked them or opened both."""
    cards = {"harbor": _card("carveout", [("Harbor",)], linked=["harbor-addon"], share=None),
             "harbor-addon": _card("add-on acquisition", [("Kestrel Tools",)], share=None),
             "tundra": _card("carveout", [("Tundra Parking", "Tundra")], share=None),
             "polar": _card("cost takeout", [("Polar Freight",)], share=None)}
    for c in cards.values():
        c.pop("share")
    names = lambda q: [n for n, _c, _w in C.related("harbor", q, cards)]  # noqa: E731
    assert names("How long do TSAs usually run on our past carve-outs?") == ["harbor-addon"]
    assert names("How did Polar Freight handle the TSA?") == ["harbor-addon"]     # named, not linked
    assert names("On Tundra, how many sites are there?") == ["harbor-addon"]


def test_open_must_be_set_on_both_sides_and_a_wall_beats_a_link():
    here = _card("carveout", [("Harbor",)], share="open")
    cards = {"harbor": here,
             "tundra": _card("carveout", [("Tundra Parking", "Tundra")], share="open"),
             "closed": _card("carveout", [("Corvid Rail",)], share="linked"),
             "walled": _card("carveout", [("Aster Mills",)], linked=["harbor"], share="off")}
    names = lambda q: [n for n, _c, _w in C.related("harbor", q, cards, mine=here)]  # noqa: E731
    got = names("How long do TSAs usually run on past carve-outs?")
    assert got == ["tundra"]                         # open on both sides; the others stay shut
    assert names("What did Corvid Rail and Aster Mills pay?") == []
    here["share"] = "off"                            # this project walled: it opens nothing
    assert names("How long do TSAs usually run on past carve-outs?") == []


def test_share_is_a_persons_setting_and_survives_a_rewrite_of_the_card(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "home"))
    from canongraph import profile as P
    P.create_profile("alpha", topology_src="canongraph/topologies/universal.yaml")
    assert C.share_of(C.load("alpha")) == "linked"
    assert C.set_share("alpha", "Open")["share"] == "open"
    assert C._keep_person(C.load("alpha"), {"kind": None})["share"] == "open"
    with pytest.raises(ValueError):
        C.set_share("alpha", "everyone")
