"""Each confirmed conflict is asked about again on its own, with only its two documents. The
caller is a stub; the documents are the invented ones of the shared fixture."""
import json

import pytest

from canongraph import reading as RD
from tests.test_reading import S  # noqa: F401 - the shared memory fixture
from tests.test_reading_robust import big, use  # noqa: F401


def _pair(S):
    docs = RD.documents(S)
    a, b = docs[0], docs[1]

    def q(d):
        return d["text"].strip().split("\n")[0][:24]
    con = {"doc_a": a["doc_id"], "doc_b": b["doc_id"], "what": "the figure", "value_a": "1", "value_b": "2",
           "evidence": [{"doc": a["doc_id"], "quote": q(a)}, {"doc": b["doc_id"], "quote": q(b)}]}
    sup = {"docs": [a["doc_id"], b["doc_id"]], "kind": "supersedes", "statement": "b replaces a",
           "newer": b["doc_id"], "evidence": con["evidence"]}
    return con, sup


class Caller:
    def __init__(self, con, look):
        self.con, self.look, self.looks = con, look, 0

    def __call__(self, prompt, model, budget):
        u = {"cost_usd": 0.01}
        if "Write a card" in prompt:
            return json.dumps({"summary": "A document.", "facts": ["a fact"]}), u
        if "ONE possible conflict" in prompt:
            self.looks += 1
            assert prompt.count("<document id=") == 2          # only the two documents
            return (self.look if isinstance(self.look, str) else json.dumps(self.look)), u
        if "<shortlist>" in prompt:
            return json.dumps({"relations": [], "conflicts": [self.con]}), u
        if "mapping what these documents are about" in prompt:
            return json.dumps({"things": [], "links": [], "noise": []}), u
        short = {k: self.con[k] for k in ("doc_a", "doc_b", "what", "value_a", "value_b")}
        return json.dumps({"relations": [], "conflicts": [short]}), u


def test_a_conflict_the_second_look_repeats_is_kept(big, monkeypatch):
    con, _ = _pair(big)
    c = use(monkeypatch, Caller(con, {"relations": [], "conflicts": [con]}))
    rep = RD.run(big)
    assert rep["conflicts"] == 1 and c.looks == 1
    assert RD.latest(big)["progress"]["second_look"] == 1 and RD.latest(big)["progress"]["second_look_dropped"] == 0


def test_a_conflict_the_second_look_does_not_repeat_is_dropped(big, monkeypatch):
    con, _ = _pair(big)
    use(monkeypatch, Caller(con, {"relations": [], "conflicts": []}))
    rep = RD.run(big)
    assert rep["conflicts"] == 0 and rep["outcome"] == "finished"
    assert RD.latest(big)["progress"]["second_look_dropped"] == 1


def test_a_version_difference_becomes_a_supersedes_link(big, monkeypatch):
    con, sup = _pair(big)
    use(monkeypatch, Caller(con, {"relations": [sup], "conflicts": []}))
    rep = RD.run(big)
    last = RD.latest(big)
    assert rep["conflicts"] == 0 and [r["kind"] for r in last["relations"]] == ["supersedes"]


def test_a_second_look_with_no_usable_answer_leaves_the_conflict(big, monkeypatch):
    con, _ = _pair(big)
    c = use(monkeypatch, Caller(con, "this is not json"))
    rep = RD.run(big)
    assert rep["conflicts"] == 1 and c.looks == 2            # asked, retried once, then left as it was


def test_the_strict_sentences_are_only_in_the_second_look():
    assert RD._CONFLICT_STRICT not in RD.confirm_prompt({"relations": [], "conflicts": []}, [])
    assert RD._CONFLICT_STRICT in RD.second_look_prompt(
        {"doc_a": "a", "doc_b": "b", "what": "w", "value_a": "1", "value_b": "2"}, [])
