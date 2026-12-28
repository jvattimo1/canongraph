"""cg124: the link stage in batches (related documents together), a bad batch costs only itself,
and a later failed run does not make the latest state look unread. Invented documents; stub caller."""
import json

from canongraph import reading as RD, readbatch as RB
from tests.test_reading import S  # noqa: F401
from tests.test_reading_robust import Stub, big, use, records  # noqa: F401


def card(i, n=400):
    return {"doc_id": i, "summary": "s" * n, "facts": []}


def ids(batches):
    return [[c["doc_id"] for c in b] for b in batches]


def lookup(groups):
    """near() from invented clusters: same cluster first, then the rest by id."""
    where = {d: g for g in groups for d in g}

    def near(d):
        return [x for x in where[d] if x != d] + sorted(x for x in where if x not in where[d])
    return near


# ── the pure planner ──────────────────────────────────────────────────────────────────────────

def test_cards_that_fit_are_one_batch():
    cs = [card(f"d{i}") for i in range(4)]
    assert ids(RB.plan(cs, 10_000)) == [["d0", "d1", "d2", "d3"]]
    assert RB.plan([], 10) == []


def test_too_big_splits_each_under_the_limit_and_covers_every_card():
    cs = [card(f"d{i:02d}") for i in range(12)]
    one = RB.card_tokens(cs[0])
    out = RB.plan(cs, one * 4 + 1)
    assert len(out) >= 3
    assert all(sum(RB.card_tokens(c) for c in b) <= one * 4 + 1 for b in out)
    assert {c["doc_id"] for b in out for c in b} == {c["doc_id"] for c in cs}


def test_similar_documents_share_a_batch():
    cs = [card(f"d{i}") for i in range(8)]
    one = RB.card_tokens(cs[0])
    near = lookup([["d0", "d5", "d2"], ["d1", "d7", "d3"], ["d4", "d6"]])
    out = ids(RB.plan(cs, one * 3 + 1, near))
    assert ["d0", "d5", "d2"] in out and ["d1", "d7", "d3"] in out


def test_bridge_batches_reunite_a_similar_pair_split_across_batches():
    cs = [card(f"d{i}") for i in range(6)]
    one = RB.card_tokens(cs[0])
    # d0's nearest are d1,d2 (fill batch one), d3 is the next nearest but no room; d3~d4 are together
    near = lookup([["d0", "d1", "d2", "d3"], ["d4", "d5"]])
    out = ids(RB.plan(cs, one * 3 + 1, near))
    first = [b for b in out[:2]]
    assert not any({"d0", "d3"} <= set(b) for b in first)          # pass 1 split d0 and d3
    assert any({"d0", "d3"} <= set(b) for b in out[2:])            # the bridge pass brings them back
    assert len(out) <= 4                                           # bounded: at most as many again


def test_without_vectors_the_order_is_deterministic():
    cs = [card(f"d{i}") for i in reversed(range(8))]
    one = RB.card_tokens(cs[0])
    a = ids(RB.plan(cs, one * 3 + 1, None))
    assert a == ids(RB.plan(list(reversed(cs)), one * 3 + 1, None))
    assert a[0] == ["d0", "d1", "d2"] and len(a) == 3
    assert RB.neighbours("/no/such/dir", ["a", "b"]) is None


# ── through _run ──────────────────────────────────────────────────────────────────────────────

def link_calls(stub):
    return [p for p in stub.prompts if stub.kind(p) == "link" and "Below are cards" in p]


def test_small_memories_still_make_one_link_call(big, monkeypatch):
    s = use(monkeypatch, Stub())
    rep = RD.run(big)
    assert rep["outcome"] == "finished" and len(link_calls(s)) == 1
    assert RD.latest(big)["progress"]["link_batches"] == 1


def test_a_big_memory_makes_several_link_calls_and_merges_the_shortlists(big, monkeypatch):
    monkeypatch.setattr(RD, "LINK_BATCH_TOKENS", 40)
    link = {"relations": [{"docs": ["supply.txt", "playbook.txt"], "kind": "explains", "why": "x"}],
            "conflicts": []}
    s = use(monkeypatch, Stub(link=link))
    rep = RD.run(big)
    assert rep["outcome"] == "finished"
    assert len(link_calls(s)) > 1
    confirms = [p for p in s.prompts if s.kind(p) == "confirm"]
    assert len(confirms) == 1                                        # the same pair from every batch, once
    rec = RD.latest(big)
    assert rec["progress"]["link_batches"] == rec["progress"]["link_done"] >= len(link_calls(s)) > 1
    assert rec["progress"]["link_skipped"] == 0 and len(rec["covered"]) == len(RD.documents(big))


def test_one_bad_link_batch_is_skipped_and_the_others_kept(big, monkeypatch):
    monkeypatch.setattr(RD, "LINK_BATCH_TOKENS", 40)
    n = len(RD.documents(big))
    link = {"relations": [{"docs": ["supply.txt", "playbook.txt"], "kind": "explains", "why": "x"}],
            "conflicts": []}

    class FirstLinkBad(Stub):
        def __call__(self, prompt, model, budget):
            if "Below are cards" in prompt and not getattr(self, "hit", 0) >= 2:
                self.hit = getattr(self, "hit", 0) + 1
                self.n += 1
                self.prompts.append(prompt)
                return "not json", {"cost_usd": 0.01}                # the first link batch, both tries
            return super().__call__(prompt, model, budget)
    s = use(monkeypatch, FirstLinkBad(link=link))
    rep = RD.run(big)
    rec = RD.latest(big)
    assert rep["ran"] and rec["outcome"] == "incomplete" and rec["progress"]["link_skipped"] == 1
    assert 0 < len(rec["covered"]) < n
    assert "documents" in RD.progress_line(rec) and "no usable answer" in RD.progress_line(rec)
    assert len(link_calls(s)) >= 3                                   # one batch twice, then the rest


def test_every_link_batch_failing_is_still_link_failed(big, monkeypatch):
    monkeypatch.setattr(RD, "LINK_BATCH_TOKENS", 40)
    use(monkeypatch, Stub(bad_kind="link"))
    rep = RD.run(big)
    assert rep["ran"] is False and rep["outcome"] == "unreachable"   # MAX_STREAK failures in a row


# ── resume ────────────────────────────────────────────────────────────────────────────────────

def test_a_run_after_failed_links_does_not_remap_or_recard(big, monkeypatch):
    n = len(RD.documents(big))
    use(monkeypatch, Stub(bad_kind="link"))
    RD.run(big)                                                      # cards done, links failed
    s1 = use(monkeypatch, Stub())
    rep = RD.run(big)
    assert rep["outcome"] == "finished"
    assert s1.card_docs() == []
    assert len(link_calls(s1)) == 1
    assert len(records(big)[-1]["covered"]) == n


def test_an_ordinary_run_after_failed_links_does_not_remap_what_is_mapped(big, monkeypatch):
    n = len(RD.documents(big))

    class LinkBadTwice(Stub):
        hit = 0

        def __call__(self, prompt, model, budget):
            if "Below are cards" in prompt and self.hit < 2:
                self.hit += 1
                self.n += 1
                self.prompts.append(prompt)
                return "not json", {"cost_usd": 0.01}
            return super().__call__(prompt, model, budget)
    s0 = use(monkeypatch, LinkBadTwice())
    RD.run(big)                                                      # cards + map done, links failed
    assert sum(s0.kind(p) == "map" for p in s0.prompts) >= 1 and RD.latest(big)["covered"] == []
    s1 = use(monkeypatch, Stub())
    rep = RD.run(big)                                                # ordinary: links only
    assert rep["outcome"] == "finished" and len(link_calls(s1)) == 1
    assert s1.card_docs() == [] and sum(s1.kind(p) == "map" for p in s1.prompts) == 0
    assert len(RD.latest(big)["covered"]) == n
    s2 = use(monkeypatch, Stub())
    RD.run(big, force=True)                                          # forced: everything again, cards cached
    assert s2.card_docs() == [] and sum(s2.kind(p) == "map" for p in s2.prompts) >= 1


def test_a_failed_later_run_does_not_make_the_latest_state_look_unread(big, monkeypatch):
    from canongraph.tabular import model_map
    n = len(RD.documents(big))
    use(monkeypatch, Stub())
    RD.run(big)
    use(monkeypatch, Stub(always=model_map.ModelFailed("Claude Code is not installed or not signed in")))
    RD.run(big, force=True)
    last = RD.latest(big)
    assert last["outcome"] == "unreachable"
    assert last["progress"]["read"] == n and last["progress"]["map_remaining"] == 0
    assert RD.progress_line(last).startswith(f"Read all {n} documents")
    assert RD.status(big)["last"]["relations"] == 0


def test_neighbours_read_the_memorys_stored_vectors(S):
    docs = [d["doc_id"] for d in RD.documents(S)]
    near = RB.neighbours(str(S._resolved().data_dir), docs)
    assert near is not None
    got = near(docs[0])
    assert sorted(got) == sorted(d for d in docs if d != docs[0])
