"""cg44 — per-document extraction cost stays ~flat with memory size.

From ~300 documents on, every extracted document took 80-110 s instead of 6-10 s: a claim stated
across the whole data room (the target's name, in 277 of 315 documents) was judged for passage
copies pair by pair (38,000 document pairs) and re-judged for every finding asserting it (201 times
per sweep). `independence.Sources.independent_count` now memoizes per set of cited spans and finds
passage copies with an exact prefix-filtered join. These tests pin (1) the SAME answer as the
pair-by-pair reference, on random inputs, and (2) the operation count per document staying flat
from 50 to 500 documents."""
import random

from canongraph.autonomy import independence as I


# ── the pre-cg44 implementation, verbatim, as the reference ────────────────────────────────────

def _reference_count(src: I.Sources, mentions):
    spans = [m for m in mentions if isinstance(m, dict) and m.get("doc_id")]
    per_doc = {}
    for m in spans:
        per_doc.setdefault(m["doc_id"], []).append(
            src.context(m["doc_id"], m.get("char_start"), m.get("char_end")))
    docs = sorted(per_doc)
    parent = {d: d for d in docs}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)

    copies = []
    fam = src._families_of() if len(docs) > 1 else {}
    for i, a in enumerate(docs):
        for b in docs[i + 1:]:
            if src.cluster_of(a) == src.cluster_of(b) or (
                    fam.get(a) is not None and fam.get(a) == fam.get(b)):
                union(a, b)
                continue
            if I._passage_copied(per_doc[a], per_doc[b]):
                union(a, b)
                copies.append((a, b))
    groups = {}
    for d in docs:
        groups.setdefault(find(d), []).append(d)
    return {"independent": len(groups), "documents": len(docs),
            "clusters": sorted(groups.values()), "copies": copies}


def _reference_pair_jaccard(ids, sig):
    # cg159: only the pairs at or above PAIR_JACCARD_MIN are kept (an absent pair reads as 0.0)
    return {(a, b): j for i, a in enumerate(ids) for b in ids[i + 1:]
            if (j := I.estimated_jaccard(sig[a], sig[b])) >= I.PAIR_JACCARD_MIN}


VOCAB = ("the company revenue grew margin board signed letter intent harbor analytics deal "
         "fund growth capital close review data room ebitda adjusted forecast churn "
         "customer contract renewal team leeds office").split()


def _corpus(rng, n, claim="Harbor Analytics", copy_rate=0.15, dup_rate=0.05):
    """`n` documents of random prose, each stating `claim`; some paste a passage of an earlier
    document (passage copies), some are near-duplicates (document clusters)."""
    texts = {}
    for k in range(n):
        d = f"doc{k:04d}.md"
        r = rng.random()
        if texts and r < dup_rate:
            base = texts[rng.choice(sorted(texts))]
            texts[d] = base.replace("growth", "growth.", 1)
            continue
        words = [rng.choice(VOCAB) for _ in range(rng.randint(30, 140))]
        pos = rng.randint(0, len(words))
        body = " ".join(words[:pos] + claim.split() + words[pos:])
        if texts and r < dup_rate + copy_rate:
            src = texts[rng.choice(sorted(texts))]
            i = src.index(claim)
            body = " ".join(rng.choice(VOCAB) for _ in range(rng.randint(5, 40))) + " " + \
                src[max(0, i - 120):i + 160] + " " + \
                " ".join(rng.choice(VOCAB) for _ in range(rng.randint(5, 40)))
        texts[d] = body
    return {d: {"text": t, "shas": {f"sha-{d}" if rng.random() > 0.03 else "sha-shared"}}
            for d, t in texts.items()}


def _spans(docs, claim="Harbor Analytics", rng=None):
    out = []
    for d, v in docs.items():
        t = v["text"]
        i = t.find(claim)
        if i < 0:
            continue
        out.append({"doc_id": d, "char_start": i, "char_end": i + len(claim)})
        if rng is not None and rng.random() < 0.2:           # a second, shorter span
            out.append({"doc_id": d, "char_start": max(0, i - 3), "char_end": i + 4})
    return out


def test_same_answer_as_the_pair_by_pair_reference():
    for seed in range(40):
        rng = random.Random(seed)
        docs = _corpus(rng, rng.randint(2, 60), copy_rate=rng.choice([0.0, 0.2, 0.6]),
                       dup_rate=rng.choice([0.0, 0.1]))
        src = I.Sources(docs)
        fams = {}
        if seed % 3 == 0:          # a families assignment over some documents
            ids = sorted(docs)
            for d in ids:
                if rng.random() < 0.3:
                    fams[d] = f"fam:{rng.randint(0, 3)}"
        src._families_of = lambda fams=fams: fams
        spans = _spans(docs, rng=rng)
        for sub in (spans, spans[: len(spans) // 2], spans[:1], []):
            assert src.independent_count(sub) == _reference_count(src, sub), seed


def test_the_join_finds_exactly_the_copied_pairs_near_the_threshold():
    """Contexts built to land around Jaccard 0.5 (a run of one context's words inside another),
    where a too-short prefix misses copies: `_copied_pairs` equals the pair-by-pair check.

    DELIBERATE-BREAK (applied, failed, restored): the prefix one shingle shorter
    (`[:len(s) // 2]`) — copies at the threshold missed."""
    for seed in range(60):
        rng = random.Random(1000 + seed)
        base = [f"w{seed}x{i}" for i in range(400)]
        per_doc = {}
        for k in range(rng.randint(2, 25)):
            ctxs = []
            for _ in range(rng.randint(1, 3)):
                n = rng.randint(4, 40)
                i = rng.randint(0, 40)
                run = base[i:i + n]
                extra = [f"u{seed}y{k}z{rng.randint(0, 10 ** 9)}" for _ in range(rng.randint(0, n))]
                cut = rng.randint(0, len(run))
                ctxs.append(" ".join(run[:cut] + extra + run[cut:]))
            per_doc[f"d{k:02d}"] = ctxs
        docs = sorted(per_doc)
        want = {(a, b) for i, a in enumerate(docs) for b in docs[i + 1:]
                if I._passage_copied(per_doc[a], per_doc[b])}
        assert I._copied_pairs(per_doc) == want, seed


def test_pair_jaccard_is_the_reference():
    rng = random.Random(7)
    docs = _corpus(rng, 40, copy_rate=0.3, dup_rate=0.2)
    src = I.Sources(docs)
    ref = _reference_pair_jaccard(sorted(docs), src._sig)
    assert src.pair_jaccard == ref
    assert all(type(v) is float for v in src.pair_jaccard.values())


def test_the_memo_hands_out_copies_and_follows_families():
    rng = random.Random(3)
    docs = _corpus(rng, 12, copy_rate=0.0, dup_rate=0.0)
    src = I.Sources(docs)
    fams = {}
    src._families_of = lambda: fams
    spans = _spans(docs)
    a = src.independent_count(spans)
    a["extractors"] = ["x"]
    a["clusters"].append(["junk"])
    b = src.independent_count(spans)
    assert "extractors" not in b and ["junk"] not in b["clusters"]
    assert b["independent"] == 12
    ids = sorted(docs)
    fams.update({ids[0]: "fam:a", ids[1]: "fam:a"})          # families changed underneath
    assert src.independent_count(spans)["independent"] == 11


def _ops(n, monkeypatch):
    rng = random.Random(n)
    docs = _corpus(rng, n, copy_rate=0.1, dup_rate=0.0)
    src = I.Sources(docs)
    src._families_of = lambda: {}
    calls = {"jaccard": 0}
    real = I.jaccard

    def counting(a, b):
        calls["jaccard"] += 1
        return real(a, b)
    monkeypatch.setattr(I, "jaccard", counting)
    spans = _spans(docs)
    for _ in range(200):          # the same claim, asserted by 200 findings of one sweep
        src.independent_count(spans)
    monkeypatch.setattr(I, "jaccard", real)
    return calls["jaccard"] / n


def test_operations_per_document_stay_flat_from_50_to_500_documents(monkeypatch):
    """A claim stated in EVERY document, judged for 200 findings: passage comparisons per
    document stay under an absolute ceiling (1.5 per document) at both 50 and 500 documents —
    with the fix ~0.08 at 50 and ~0.5 at 500; the old pair-by-pair path is ~250 per document,
    so the ceiling catches the quadratic regression. Before cg44 it was ~10x per document
    (every pair of documents, every finding): 50 docs -> 245,000 comparisons, 500 -> 25 million.

    DELIBERATE-BREAK (applied, failed, restored): the memo off (`key = None`) -> 200x the
    comparisons; the join replaced by every pair of contexts -> ratio ~10."""
    small = _ops(50, monkeypatch)
    large = _ops(500, monkeypatch)
    assert small <= 1.5 and large <= 1.5, (small, large)   # absolute ceiling per document
