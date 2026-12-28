"""Answer-bearing recall: does the TOP passage actually contain the answer?

`eval_search_recall` measures rank position — whether the expected document appears in the
top-k. That is necessary and insufficient. A citation asserts "this span supports this claim",
so the gate has to be on the passage TEXT, not its position. A retrieval change that improves
ranking while returning passages that no longer carry the answer would pass the old metric and
break the product's central promise.
"""
from typing import Dict, List


# (question, answer_keys) — the answer is present when EVERY key appears in the passage text,
# case-insensitively. Keys are deliberately short and factual so the check is unambiguous.
#
# 14 probes over the SAME tokens-to-answer corpus (tests/eval/corpus.py `tta_documents()` /
# `tta_graph_events()`, seeded under canongraph/default_topology.yaml — see
# eval.eval_answer_bearing_recall). 4 probes made every floor either brittle or useless; at 14,
# one probe is ~7% instead of 25%. Split single-hop (a fact stated about one entity) and
# multi-hop (a relationship between two entities, e.g. ownership/role) so the metric measures
# retrieval broadly rather than one narrow shape of question. Every key was verified to appear
# in exactly one source document's text (see corpus.py) except "Northwind", which legitimately
# appears in three notes about Northwind Labs — matching the pre-existing probes' convention.
ANSWER_PROBES: List[Dict] = [
    # --- single-hop: a fact about one entity, stated in one document -----------------------
    {"q": "what was Acme Corporation's third quarter revenue", "keys": ["47.2 million"]},
    {"q": "how long should a good espresso shot be pulled for", "keys": ["25 to 30 seconds"]},
    {"q": "what is Saturn's ring system made of", "keys": ["ice particles"]},
    {"q": "which change request was the us-east-2 outage postmortem filed under",
     "keys": ["CR-8890"]},
    {"q": "how long may billing writes stay frozen during the ledger cutover",
     "keys": ["45 minutes"]},
    {"q": "what command rolls the ledger cutover back",
     "keys": ["ledgerctl rollback --to snapshot-7"]},
    {"q": "why was kafka rejected as the storage substrate for the event log",
     "keys": ["operational cost"]},
    {"q": "how much of the quarterly error budget did the march billing outage burn",
     "keys": ["38 percent"]},
    # --- multi-hop: a relationship between two entities -------------------------------------
    {"q": "who is on call for Project Aspen", "keys": ["Tom Okafor"]},
    {"q": "which organization owns Project Bluefin", "keys": ["Ridgeline"]},
    {"q": "which organization owns Project Aspen", "keys": ["Ridgeline"]},
    {"q": "which organization is Priya Raghavan a member of", "keys": ["Northwind"]},
    {"q": "which organization owns Project Cedar", "keys": ["Northwind"]},
    {"q": "who is the tech lead of Project Bluefin", "keys": ["Dana Reyes"]},
]


def score(search_fn) -> Dict:
    """Run each probe through `search_fn(query, top_k=1)` and report whether the single
    returned passage carries every answer key. Returns the detail dict for MetricResult."""
    per_probe, hits = [], 0
    for probe in ANSWER_PROBES:
        passages = (search_fn(probe["q"], top_k=1) or {}).get("passages") or []
        text = (passages[0].get("text") if passages else "") or ""
        low = text.lower()
        present = all(k.lower() in low for k in probe["keys"])
        hits += 1 if present else 0
        per_probe.append({"query": probe["q"], "answer_present": present,
                          "expected_keys": probe["keys"]})
    scored = len(ANSWER_PROBES)
    return {"scored": scored, "hits": hits, "per_probe": per_probe,
            "value": (hits / scored) if scored else 0.0}
