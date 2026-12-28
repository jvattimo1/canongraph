"""Reference resolution's hooks (CanonGraph 2.1): the conductor's quote check, the spotter's
relation citation, and the policy rule that a finding verified only
through a reference is never accepted automatically. The rules themselves: tests/test_coref.py."""
import re

import pytest

from canongraph import coref as C

P, O = "person", "organization"


# ── hook 1: the conductor's quote check ────────────────────────────────────────────────────────

@pytest.fixture(autouse=True)
def _prose_relations_let_through(monkeypatch):
    """cg104 holds every relation the local model reads in prose (measured precision 0.29). These
    tests are about what happens to one that IS let through, so they turn the hold off; the hold
    itself is tested in tests/test_relcues.py."""
    monkeypatch.setenv("CG_TAGGER_RELATIONS", "auto")


TEXT = ("Maya Chen founded Harbor Analytics in 2017. She joined the company full time in 2018. "
        "Stripe is a customer.")


def _chunk(text=TEXT, base=40):
    ents = []
    for name, t in (("Maya Chen", P), ("Harbor Analytics", O), ("Stripe", O)):
        i = text.index(name)
        ents.append({"text": name, "start": i, "end": i + len(name), "confidence": 0.99,
                     "entity_type": t, "basis": "extracted"})
    return [({"chunk_id": "c1", "text": text, "char_start": base}, {"entities": ents})]


def _asker(rels):
    def ask(task, schema, prompt, inputs, **kw):
        name = re.search(r"EXPLICITLY about (.+?) \(", prompt).group(1)
        out = {k: [] for k in schema["properties"]}
        if "relations" in out and name == "Maya Chen":
            out["relations"] = rels
        return {"output": out, "model_id": "m", "usage": {}}
    return ask


def _topo():
    from canongraph.topology import load_topology
    return load_topology("topologies/tech-diligence.yaml")


def test_fill_admits_a_quote_that_refers_to_an_endpoint_and_cites_both_spans(monkeypatch):
    """"She joined the company full time in 2018." names neither endpoint. With resolution on, the
    engine resolves She -> Maya Chen and the company -> Harbor Analytics; the item cites the quote
    AND both antecedent spans, and is marked `basis: coref`.

    DELIBERATE-BREAK (applied, failed, restored): `endpoint_references` returning [] instead of
    None for an unresolved endpoint — the Stripe relation below (the quote never refers to Stripe)
    was admitted. (A first draft of this fixture said "after leaving Stripe" before "the company";
    resolution correctly refused it as two organizations in scope.)"""
    from canongraph.conductor import fill
    monkeypatch.delenv("CG_COREF", raising=False)
    q = "She joined the company full time in 2018."
    rels = [{"quote": q, "from": "Maya Chen", "rel": "works_at", "to": "Harbor Analytics"},
            {"quote": q, "from": "Maya Chen", "rel": "works_at", "to": "Stripe"}]
    items, rep = fill.plan_document("d.md", _chunk(), _topo(), _asker(rels))
    (it,) = [i for i in items if i["change"]["kind"] == "relationship"]
    assert it["change"]["to_key"] == "Harbor Analytics"
    sig = it["extra"]["signals"]
    assert sig["basis"] == "coref" and sig["extractor"] == "model"
    assert sig["cited"] == "She [= Maya Chen] joined the company [= Harbor Analytics] full time " \
                           "in 2018."
    assert it["extra"]["basis"] == "model_extracted"
    body = " " * 40 + TEXT
    quotes = [body[e["char_start"]:e["char_end"]] for e in it["evidence"]]
    assert it["evidence"][0]["char_start"] == 40 + TEXT.index(q)
    assert quotes == [q, "Maya Chen", "Harbor Analytics"]
    assert rep["dropped"].get("quote_missing_endpoint") == 1
    assert rep["via_coref"] == 1


def test_fill_with_resolution_off_is_the_names_only_rule(monkeypatch):
    from canongraph.conductor import fill
    monkeypatch.setenv("CG_COREF", "off")
    q = "She joined the company full time in 2018."
    items, rep = fill.plan_document(
        "d.md", _chunk(), _topo(),
        _asker([{"quote": q, "from": "Maya Chen", "rel": "works_at", "to": "Harbor Analytics"}]))
    assert not [i for i in items if i["change"]["kind"] == "relationship"]
    assert rep["dropped"] == {"quote_missing_endpoint": 1}


def test_fill_prompt_invites_references_only_when_resolution_is_on(monkeypatch):
    from canongraph.conductor import fill
    seen = []

    def ask(task, schema, prompt, inputs, **kw):
        seen.append(prompt)
        return None
    monkeypatch.setenv("CG_COREF", "off")
    fill.plan_document("d.md", _chunk(), _topo(), ask)
    monkeypatch.setenv("CG_COREF", "on")
    fill.plan_document("d.md", _chunk(), _topo(), ask)
    off, on = seen[0], seen[len(seen) // 2]
    assert '"she"' not in off and '"she"' in on
    assert off == on.replace(fill._refer_slots()["refer"], "").replace(
        fill._refer_slots()["refer_other"], "")


# ── hook 2: the spotter's relation citation ────────────────────────────────────────────────────

def test_spotter_cites_the_sentence_that_refers_to_an_endpoint(monkeypatch):
    """The relation's endpoints sit in different sentences; the second sentence names Maya and
    REFERS to Harbor Analytics ("It"). The citation becomes that sentence plus the antecedent,
    basis coref; with resolution off it is the old two-sentence span, basis extracted.

    DELIBERATE-BREAK (applied, failed, restored): `to_proposals` keeping `_basis` = the extractor's
    `extracted` for a coref-cited relation — the policy would then have treated a sentence that
    says "It" as naming Harbor Analytics."""
    from canongraph import spotter as sp
    text = "Harbor Analytics sells fleet software. It was founded in 2017 by Maya Okonkwo."
    h = text.index("Maya Okonkwo")
    t = text.index("Harbor Analytics")
    found = {"entities": [
        {"text": "Maya Okonkwo", "start": h, "end": h + 12, "confidence": 0.99,
         "entity_type": P, "basis": "extracted"},
        {"text": "Harbor Analytics", "start": t, "end": t + 16, "confidence": 0.99,
         "entity_type": O, "basis": "extracted"}],
        "relations": [{"rel_key": "works_at", "from_type": P, "to_type": O, "confidence": 0.9,
                       "basis": "extracted",
                       "head": {"text": "Maya Okonkwo", "start": h, "end": h + 12,
                                "confidence": 0.9},
                       "tail": {"text": "Harbor Analytics", "start": t, "end": t + 16,
                                "confidence": 0.9}}]}
    chunk = {"chunk_id": "c1", "text": text, "char_start": 0}
    monkeypatch.delenv("CG_COREF", raising=False)
    (rel,) = [p for p in sp.to_proposals("d", chunk, found)
              if p["change"]["kind"] == "relationship"]
    assert rel["_basis"] == "coref"
    assert [text[e["char_start"]:e["char_end"]] for e in rel["evidence"]] == [
        "It was founded in 2017 by Maya Okonkwo.", "Harbor Analytics"]
    assert rel["_coref"][0]["surface"] == "It" and rel["_coref"][0]["rule"] == "pron.it"
    assert "It [= Harbor Analytics] was founded" in rel["rationale"]
    monkeypatch.setenv("CG_COREF", "off")
    # CG 2.8 (relcues.near_reference): running prose whose later sentence refers back ("It")
    # and carries the cue ("founded … by") is still filed, quoted by the span covering both
    (rel,) = [p for p in sp.to_proposals("d", chunk, found)
              if p["change"]["kind"] == "relationship"]
    assert rel["_basis"] == "extracted" and len(rel["evidence"]) == 1
    assert text[rel["evidence"][0]["char_start"]:rel["evidence"][0]["char_end"]] == text
    assert rel["_unsupported"] is None


def test_spotter_leaves_a_one_sentence_relation_alone():
    from canongraph import spotter as sp
    text = "Maya Okonkwo is the CEO of Harbor Analytics. It sells fleet software."
    h, t = text.index("Maya Okonkwo"), text.index("Harbor Analytics")
    found = {"entities": [], "relations": [{
        "rel_key": "works_at", "from_type": P, "to_type": O, "confidence": 0.9,
        "basis": "extracted",
        "head": {"text": "Maya Okonkwo", "start": h, "end": h + 12, "confidence": 0.9},
        "tail": {"text": "Harbor Analytics", "start": t, "end": t + 16, "confidence": 0.9}}]}
    (rel,) = sp.to_proposals("d", {"chunk_id": "c", "text": text, "char_start": 0}, found)
    assert rel["_basis"] == "extracted" and rel["_coref"] is None


# ── the policy: coref-only is never automatic ──────────────────────────────────────────────────

def test_policy_never_auto_accepts_a_coref_only_finding():
    """DELIBERATE-BREAK (applied, failed, restored): removing the `coref` gate from
    `policy.gates_pass` — this corroborated, name-like, verified finding auto-accepted."""
    from canongraph.autonomy import policy
    f = {"change_kind": "relationship", "verified_quote": True, "name_like": True,
         "ends_exist": True, "corroborated": True, "min_independent": 2, "coref": True}
    d = policy.decide(f, {"effective": "on", "kind": "relationship", "type": "works_at"})
    assert not d["auto"] and "refers to it" in d["reason"]
    f["coref"] = False
    assert policy.decide(f, {"effective": "earning"})["auto"]
