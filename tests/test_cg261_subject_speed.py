"""cg261 - "which company is this project about" ran 196 seconds in the background on a project of
1,500 documents and 12,800 named nodes: one regular expression over a document's text per NAME per
DOCUMENT (`candidate_forms`, `form_spans`), and `title_region` + `names_in` once per organization per
document (`_ranked`, `infer`). Now one pass per document finds the names a text might hold
(`FormIndex`), titles are read once per document (`subject.titled_counts`), patterns are compiled
once per form, and the whole status is reused while nothing it reads has changed (`signature`).

These tests: (1) old against new, key by key, on an invented project of the benchmark's shape
(tests/cg261_bench.py; the old functions are kept verbatim in tests/cg261_reference.py);
(2) hand-made cases for the rules that are easy to break (flexible spacing, glued words, the
capital-letters rule, "drop spans inside a longer one", a dotless i); (3) a time bound at a fraction
of the full scale that today's code fails; (4) the cache signature. Invented data only.
"""
import re
import time

import pytest

from canongraph import subject as SJ, subject_links as SL, subject_rest as SR
from tests import cg261_bench as B, cg261_reference as OLD


@pytest.fixture(scope="module")
def small():
    return B.make(0.08)


def _forms_inputs(inp):
    orgs = inp["orgs"]
    org_rows = {eid: {"name": forms[0], "forms": list(forms)} for eid, forms in orgs.items()}
    names = {eid: {"name": e["name"], "type": e["type"]} for eid, e in inp["ents"].items()
             if not e["demoted"]}
    return org_rows, names


# ── (1) old against new ──────────────────────────────────────────────────────────────────────

def test_candidate_forms_identical_on_the_benchmark(small):
    inp = small
    rows, names = _forms_inputs(inp)
    sid = inp["subject"]
    subj = inp["orgs"][sid][0]
    new = SL.candidate_forms(subj, rows, inp["docs"], names, inp["by_doc"], subject_id=sid)
    old = OLD.candidate_forms_old(subj, rows, inp["docs"], names, inp["by_doc"], subject_id=sid)
    assert new == old
    assert any(c["kind"] == "title_only" for c in new), "the benchmark must exercise title_only"


def test_ranked_and_infer_identical_on_the_benchmark(small):
    inp = small
    d, o, b = inp["docs"], inp["orgs"], inp["by_doc"]
    assert SR._ranked(d, o, b) == OLD.ranked_old(d, o, b)
    fam = {"o3": ["p1", "p2"], "o4": ["p5"]}
    assert SJ.infer(d, o, b, fam) == OLD.infer_old(d, o, b, fam)
    assert SJ.infer_by_title(d, o, b) == OLD.infer_by_title_old(d, o, b)


def test_scores_are_identical_for_every_organization(small):
    inp = small
    d, o, b = inp["docs"], inp["orgs"], inp["by_doc"]
    regions = [SJ.title_region(x.get("source"), x.get("text") or "") for x in d]
    got = SJ.titled_counts(regions, o)
    for eid, forms in o.items():
        assert got.get(eid, 0) == sum(1 for r in regions if SJ.names_in(r, forms)), eid
    got_m = SJ.mentioned_counts(d, o, b)
    for eid in o:
        assert got_m.get(eid, 0) == sum(1 for x in d if (b.get(x["doc_id"]) or {}).get(eid)), eid


FORMS = ["Kestrel Point", "KESTREL POINT LTD", "KPL", "kp", "Tern", "Tern Ocean Analytics",
         "O'Neil & Sons", "Ünal Ölçer", "Ioannis", "Σίσυφος", "A B", "J&J", "Ab", "AB", "Straße",
         "Kestrel", "Point"]
TEXTS = [
    "Kestrel Point and kestrel-point and KestrelPoint and Kestrel   .  Point.",
    "Kestrel Pointe is not it; neither is pre-Kestrel Point_x or x_Kestrel Point.",
    "KPL signed. kpl did not. KP and kp. K P L",
    "Tern Ocean Analytics Ltd; TERN OCEAN ANALYTICS; tern ocean analytics. Tern, Tern-Ocean.",
    "O'Neil & Sons, o’neil&sons, O Neil Sons.",
    "ÜNAL ÖLÇER and ünal ölçer; Ünal  Ölçer",
    "IOANNIS İOANNIS ıoannis ioannis",           # dotted capital I, dotless i
    "ΣΊΣΥΦΟΣ σίσυφος Σίσυφος ςίσυφος",
    "A B, a b, AB, A-B; Ab, ab; J&J, j&j; J & J",
    "STRASSE Straße straße STRAßE",
    "Kestrel Kestrel Point Point Kestrel Point Kestrel",
    "",
]


@pytest.mark.parametrize("text", TEXTS)
def test_form_spans_and_the_index_agree_with_the_old_function(text):
    for f in FORMS:
        assert SL.form_spans(text, [f]) == OLD.form_spans_old(text, [f]), (f, text)
    assert SL.form_spans(text, FORMS) == OLD.form_spans_old(text, FORMS)
    idx = SL.FormIndex(FORMS)
    cand = idx.candidates(text)
    for f in FORMS:                 # the index never loses a form the exact rule finds
        if OLD.form_spans_old(text, [f]):
            assert f in cand, (f, text)


def test_the_fold_never_separates_what_re_ignorecase_equates():
    """The index's fold must give equal results for every pair of characters `re` matches under
    IGNORECASE - checked for every character of the basic multilingual plane against its case
    variants."""
    for cp in range(0x20, 0x10000):
        ch = chr(cp)
        if not ch.isalpha():
            continue
        for other in {ch.lower(), ch.upper(), ch.title()}:
            if len(other) == 1 and re.fullmatch(re.escape(other), ch, re.I):
                a, b = SL.fold_text(ch), SL.fold_text(other)
                assert a == b, (hex(cp), hex(ord(other)))


def test_title_only_rules_on_hand_made_documents():
    """Titled twice and never named in a body -> offered; named in a body, or titled once -> not;
    a name written again below its own title line counts as a body mention."""
    def doc(i, title, body):
        return {"doc_id": f"d{i}", "source": f"f{i}.txt", "text": f"{title}\n\n{body}"}
    docs = [doc(0, "Acorn Project note", "nothing here"),
            doc(1, "Acorn Project minutes", "still nothing"),
            doc(2, "Birch Project plan", "Birch Project is discussed below."),
            doc(3, "Birch Project plan 2", "other"),
            doc(4, "Cedar Project once", "x"),
            doc(5, "Fern Project a", "Fern Project again"),
            doc(6, "Fern Project b", "x"),
            doc(7, "Plain", "Alder Systems Ltd is the company. Alder Systems.")]
    ents = {"s": {"name": "Alder Systems", "type": "organization"}}
    orgs = {"s": {"name": "Alder Systems", "forms": ["Alder Systems", "Alder Systems Ltd"]}}
    for i, n in enumerate(["Acorn Project", "Birch Project", "Cedar Project", "Fern Project"]):
        ents[f"x{i}"] = {"name": n, "type": "project"}
        orgs[f"x{i}"] = {"name": n, "forms": [n]}
    new = SL.candidate_forms("Alder Systems", {"s": orgs["s"]}, docs, ents, {}, subject_id="s")
    old = OLD.candidate_forms_old("Alder Systems", {"s": orgs["s"]}, docs, ents, {}, subject_id="s")
    assert new == old
    assert [c["form"] for c in new if c["kind"] == "title_only"] == ["Acorn Project"]


# ── (3) the time bound ───────────────────────────────────────────────────────────────────────

BOUND = 2.0


def test_the_status_computation_is_fast_on_a_fraction_of_the_full_scale():
    """At 0.3 of the benchmark's scale the old code takes about ten seconds (it is names times
    documents); the bound is a fifth of that."""
    inp = B.make(0.3)

    class Store:
        def query(self, *a, **k):
            raise RuntimeError("no sql")

        def read_events(self):
            return []

    class S:
        def _subject_inputs(self):
            return inp

    t = time.perf_counter()
    out = SR._compute(S(), Store())
    dt = time.perf_counter() - t
    assert out["state"] == "inferred" and out["subject"]["entity_id"] == inp["subject"]
    assert dt < BOUND, f"{dt:.1f}s"


# ── (4) the cache signature ──────────────────────────────────────────────────────────────────

class _Rows:
    """A store that answers the signature's queries from lists, with a movable log head."""
    def __init__(self):
        self.ent = [{"entity_id": "o1", "entity_type": "organization", "natural_key": "Aspen",
                     "properties": '{"name": "Aspen"}', "demoted": False}]
        self.ident = [{"entity_type": "organization", "source": "natural_key",
                       "source_id": "name=aspen", "entity_id": "o1"}]
        self.doc = [{"doc_id": "d1", "source": "a.txt", "demoted": False, "n": 100}]
        self.ver = [{"doc_id": "d1", "ordinal": 1, "content_sha256": "aa"}]
        self.head = 1
        self.doc_event = 1
        self.events = []
        self.resolution = {"organization": ["name"]}

    def query(self, sql, params=()):
        if "FROM entity_identifier" in sql:
            return [dict(r) for r in self.ident]
        if "FROM entity " in sql:
            return [dict(r) for r in self.ent]
        if "FROM document_version" in sql:
            return [dict(r) for r in self.ver]
        if "FROM document " in sql:
            return [dict(r) for r in self.doc]
        if "MAX(event_id)" in sql:                   # cg264: the newest document event
            return [{"m": self.doc_event}]
        raise RuntimeError(sql)

    def read_events(self):
        return list(self.events)

    def head_event_id(self):
        return self.head


class _Topo:
    entities = []


class _S:
    def __init__(self):
        self.calls = 0

    def _topo(self):
        return _Topo()

    def _subject_inputs(self):
        self.calls += 1
        return {"skipped": "nothing to read"}


def test_signature_ignores_the_head_and_follows_documents_and_nodes():
    s, S = _Rows(), _S()
    base = SR.signature(S, s)
    assert base
    s.head = 99                                      # a figure was read, a proposal was made
    s.events.append({"event_id": 98, "kind": "proposal_created", "payload": {}})
    assert SR.signature(S, s) == base
    s.ver.append({"doc_id": "d1", "ordinal": 2, "content_sha256": "bb"})     # a document changed
    changed_doc = SR.signature(S, s)
    assert changed_doc != base
    s.doc.append({"doc_id": "d2", "source": "b.txt", "demoted": False, "n": 5})
    assert SR.signature(S, s) not in (base, changed_doc)
    t = _Rows()
    t.ent[0]["properties"] = '{"name": "Aspen Ltd"}'                          # a node was renamed
    assert SR.signature(S, t) != base
    t = _Rows()
    t.ident.append({"entity_type": "organization", "source": "alias", "source_id": "name=asp",
                    "entity_id": "o1"})                                       # an alias was added
    assert SR.signature(S, t) != base
    t = _Rows()
    t.ent[0]["demoted"] = True
    assert SR.signature(S, t) != base


def test_the_status_is_not_recomputed_when_only_the_head_moved(monkeypatch):
    s, S = _Rows(), _S()
    first = SR._status(S, s)
    assert S.calls == 1
    s.head = 50
    again = SR._status(S, s)
    assert S.calls == 1 and again == first           # nothing it reads changed: reused
    s.doc.append({"doc_id": "d2", "source": "b.txt", "demoted": False, "n": 5})
    SR._status(S, s)
    assert S.calls == 2                              # a document arrived: computed again
    # a person's confirmation is a different event: computed again
    monkeypatch.setattr(SL, "confirmation", lambda store: {"event_id": 7, "subject": "x",
                                                           "forms": []})
    SR._status(S, s)
    assert S.calls == 3
    SR._status(S, s)
    assert S.calls == 3


def test_an_unreadable_store_is_never_reused():
    class Bad(_Rows):
        def query(self, sql, params=()):
            raise RuntimeError("no such table")
    s, S = Bad(), _S()
    SR._status(S, s)
    SR._status(S, s)
    assert S.calls == 2
