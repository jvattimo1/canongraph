"""Relation filling by engine-enumerated pairs (CanonGraph 2.1, canongraph/conductor/pairs.py):
the engine chooses the two entities and the sentence; the model only picks the relation — or
none — in one scored forward pass. Measurements: scripts/pairs_eval.py."""
import re

import pytest

from canongraph.conductor import fill, pairs as P

PER, ORG, TECH = "person", "organization", "technology"


def _topo():
    from canongraph.topology import load_topology
    return load_topology("topologies/tech-diligence.yaml")


def _cands(*ents):
    return [{"name": n, "type": t} for n, t in ents]


def _pairs(text, *ents, coref=True):
    from canongraph import coref as C
    cands = _cands(*ents)
    res = C.resolve(text, C.find_mentions(text, [(c["name"], c["type"]) for c in cands])) \
        if coref else None
    return P.enumerate_pairs(text, cands, _topo(), res)


def test_only_pairs_that_share_a_sentence_and_a_legal_relation_are_asked():
    """DELIBERATE-BREAK (applied, failed, restored): enumerating per PARAGRAPH instead of per
    sentence — Daniel Ferreira / Cortland Freight's sentence-mate pairs grew to include Harbor
    Analytics from the previous sentence."""
    t = ("Maya Okonkwo is the CEO of Harbor Analytics. Daniel Ferreira joined from Cortland "
         "Freight. Harbor Analytics runs on PostgreSQL.")
    got = {(p.x, p.y) for p in _pairs(t, ("Maya Okonkwo", PER), ("Harbor Analytics", ORG),
                                        ("Daniel Ferreira", PER), ("Cortland Freight", ORG),
                                        ("PostgreSQL", TECH))}
    assert got == {("Maya Okonkwo", "Harbor Analytics"), ("Daniel Ferreira", "Cortland Freight"),
                   ("Harbor Analytics", "PostgreSQL")}


def test_no_pair_crosses_a_heading_and_a_person_tech_pair_is_never_asked():
    t = "## A\n\nMaya Okonkwo leads.\n\n## B\n\nHarbor Analytics runs PostgreSQL. Maya uses PostgreSQL."
    got = {(p.x, p.y) for p in _pairs(t, ("Maya Okonkwo", PER), ("Harbor Analytics", ORG),
                                       ("PostgreSQL", TECH))}
    assert got == {("Harbor Analytics", "PostgreSQL")}


def test_a_referred_to_end_counts_and_is_carried_as_a_reference():
    t = "Harbor Analytics sells fleet software. It runs on PostgreSQL."
    (p,) = _pairs(t, ("Harbor Analytics", ORG), ("PostgreSQL", TECH))
    assert t[p.start:p.end] == "It runs on PostgreSQL."
    assert [r.surface for r in p.refs] == ["It"]
    assert "It [= Harbor Analytics] runs on PostgreSQL." in P.question(t, p)[0]
    assert _pairs(t, ("Harbor Analytics", ORG), ("PostgreSQL", TECH), coref=False) == []


def test_direction_and_symmetry_are_options_of_one_question():
    """advises is asymmetric between two organizations -> both directions offered; competes_with
    is symmetric -> offered once.

    DELIBERATE-BREAK (applied, failed, restored): `symmetric()` returning False — competes_with
    appeared twice (A->B and B->A)."""
    opts = P.legal_options(_topo(), "Tallis", ORG, "Halcyon", ORG)
    got = sorted((o.rel_key, o.head, o.tail) for o in opts)
    assert got == [("advises", "Halcyon", "Tallis"), ("advises", "Tallis", "Halcyon"),
                   ("competes_with", "Tallis", "Halcyon")]
    prompt, labels = P.question("Tallis advises Halcyon.", P.Pair(0, 22, "Tallis", "Halcyon",
                                                                    ORG, ORG, [], opts))
    assert labels == ["A", "B", "C", "Z"] and "Z. none of these" in prompt


def test_attendee_lines_are_split_into_entries_and_an_exact_entry_needs_no_model():
    """DELIBERATE-BREAK (applied, failed, restored): `segments` returning the whole line — every
    attendee was paired with Northbeam Ventures, and `entry_statement` never matched."""
    t = "Present: Maya Okonkwo (CEO), Victor Hale (Northbeam Ventures), Rachel Kim (director)."
    ps = _pairs(t, ("Maya Okonkwo", PER), ("Victor Hale", PER), ("Northbeam Ventures", ORG),
                ("Rachel Kim", PER))
    assert [(p.x, p.y) for p in ps] == [("Victor Hale", "Northbeam Ventures")]
    o = P.entry_statement(t, ps[0])
    assert (o.rel_key, o.head, o.tail) == ("works_at", "Victor Hale", "Northbeam Ventures")
    t2 = "Expert: Gail Morrow, former VP Operations, Frostline Logistics"
    (p2,) = _pairs(t2, ("Gail Morrow", PER), ("Frostline Logistics", ORG))
    assert P.entry_statement(t2, p2) is None           # "former" -> the model is asked
    t3 = "Daniel Ferreira (CFO) presented; Victor Hale (Northbeam Ventures) attended."
    assert all(P.entry_statement(t3, p) is None
               for p in _pairs(t3, ("Victor Hale", PER), ("Northbeam Ventures", ORG)))


# ── through plan_document ──────────────────────────────────────────────────────────────────────

TEXT = ("Harbor Analytics sells fleet software. It runs on PostgreSQL. "
        "Samuel Ortega, VP Operations at Meridian Freight, praised it.")


def _per_chunk(text=TEXT, base=10):
    ents = []
    for n, t in (("Harbor Analytics", ORG), ("PostgreSQL", TECH), ("Samuel Ortega", PER),
                 ("Meridian Freight", ORG)):
        i = text.index(n)
        ents.append({"text": n, "start": i, "end": i + len(n), "confidence": 0.99,
                     "entity_type": t, "basis": "extracted"})
    return [({"chunk_id": "c1", "text": text, "char_start": base}, {"entities": ents})]


class Scorer:
    """Answers each pair question by the entity pair it names; records every prompt."""
    def __init__(self, answers, p=0.9):
        self.answers, self.p, self.prompts = answers, p, []

    def __call__(self, prompt, labels, **kw):
        self.prompts.append(prompt)
        if prompt.startswith("Answer with the letter A."):
            return {"probs": {"A": 1.0}, "label": "A", "model_id": "m"}
        m = re.search(r"Entities: (.+?) \(.+?\) and (.+?) \(", prompt)
        want = self.answers.get((m.group(1), m.group(2)), "Z")
        rest = (1 - self.p) / (len(labels) - 1)
        return {"probs": {l: (self.p if l == want else rest) for l in labels}, "label": want,
                "model_id": "m", "model_sha256": None, "prompt_sha256": "x"}


def _no_ask(*a, **k):
    return None


def test_the_model_only_picks_the_relation_and_the_quote_is_the_sentence(monkeypatch):
    monkeypatch.delenv("CG_FILL_RELATIONS", raising=False)
    sc = Scorer({("Harbor Analytics", "PostgreSQL"): "A", ("Samuel Ortega", "Meridian Freight"): "A"})
    items, rep = fill.plan_document("d", _per_chunk(), _topo(), _no_ask, score=sc)
    rels = [i for i in items if i["change"]["kind"] == "relationship"]
    got = {(i["change"]["from_key"], i["change"]["rel_key"], i["change"]["to_key"]) for i in rels}
    assert got == {("Harbor Analytics", "uses", "PostgreSQL"),
                   ("Samuel Ortega", "works_at", "Meridian Freight")}
    assert rep["relation_mode"] == "pairs" and rep["pairs_asked"] == 2
    body = " " * 10 + TEXT
    uses = next(i for i in rels if i["change"]["rel_key"] == "uses")
    assert [body[e["char_start"]:e["char_end"]] for e in uses["evidence"]] == [
        "It runs on PostgreSQL.", "Harbor Analytics"]
    assert uses["extra"]["signals"]["basis"] == "coref"
    assert uses["extra"]["signals"]["pair"]["p"] == 0.9
    assert all(i["confidence"] is None for i in items)


def test_none_is_an_answer(monkeypatch):
    """Z files nothing, whatever the bar.

    DELIBERATE-BREAK (applied, failed, restored): `ask_pair` treating Z as "take the best other
    letter" — with CG_PAIR_MIN=0 both pairs became edges."""
    monkeypatch.setenv("CG_PAIR_MIN", "0")
    items, rep = fill.plan_document("d", _per_chunk(), _topo(), _no_ask, score=Scorer({}))
    assert not [i for i in items if i["change"]["kind"] == "relationship"]
    assert rep["pairs_none"] == 2


def test_a_low_probability_answer_is_not_filed(monkeypatch):
    """DELIBERATE-BREAK (applied, failed, restored): dropping the `min_p()` check — the p=0.4
    answer was filed."""
    monkeypatch.setenv("CG_PAIR_MIN", "0.5")
    sc = Scorer({("Samuel Ortega", "Meridian Freight"): "A"}, p=0.4)
    items, rep = fill.plan_document("d", _per_chunk(), _topo(), _no_ask, score=sc)
    assert not [i for i in items if i["change"]["kind"] == "relationship"]


def test_pairs_mode_never_asks_the_model_for_triples(monkeypatch):
    seen = []

    def ask(task, schema, prompt, inputs, **kw):
        seen.append(schema)
        return None
    fill.plan_document("d", _per_chunk(), _topo(), ask, score=Scorer({}))
    assert seen and all("relations" not in s["properties"] for s in seen)


def test_a_scorer_that_cannot_score_falls_back_to_triples():
    """DELIBERATE-BREAK (applied, failed, restored): no probe — the ValueError from a model whose
    letters are not single tokens propagated and the document filed nothing."""
    def bad(prompt, labels, **kw):
        raise ValueError("label 'A' is 2 tokens")
    items, rep = fill.plan_document("d", _per_chunk(), _topo(), _no_ask, score=bad)
    assert rep["relation_mode"] == "triples" and "single-token" in rep["relation_fallback"]


def test_the_pair_budget_stops_pairs_not_properties(monkeypatch):
    monkeypatch.setenv("CG_CONDUCTOR_MAX_PAIRS", "1")
    asked = []

    def ask(task, schema, prompt, inputs, **kw):
        asked.append(1)
        return None
    _items, rep = fill.plan_document("d", _per_chunk(), _topo(), ask, score=Scorer({}))
    assert rep["pairs_asked"] == 1 and rep["pairs_truncated"] == "max_pairs"
    assert asked and rep["truncated"] is None


def test_the_worker_hands_the_scorer_to_the_fill_pass():
    import inspect
    from canongraph.conductor import jobs
    assert "score=llm.score" in inspect.getsource(jobs.document_pass)
