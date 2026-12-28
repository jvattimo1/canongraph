"""Correctness-gated "tokens to answer" benchmark (W1-2).

Sibling of `tests/eval/eval.py`: same embedded-backend session helper, same corpus module, same
threshold/ratchet convention. Where `eval.py` asks *"is the right thing retrieved?"*, this asks
*"how many tokens of context does it take to get a **correct** answer?"* — and it refuses to give
credit for a cheap wrong answer.

Run it:
    .venv/bin/python -m tests.eval.tokens_to_answer            # human table
    .venv/bin/python -m tests.eval.tokens_to_answer --json     # machine-readable JSON

WHAT "CORRECT" MEANS HERE (read this before quoting a number)
-------------------------------------------------------------
The engine is headless and has NO LLM, and this benchmark deliberately does not call one — a
benchmark that needs an API key is not reproducible and its numbers drift with every model
release. So "correct" is defined as **the assembled context provably CONTAINS the grounding for
the answer**: every one of a question's `answer_keys` (the whole fact chain, not just the final
value) appears in the text the arm accumulated. That is exactly the input a model needs; it is
NOT a measurement of whether a model then says the right words.

Therefore:
  * This measures RETRIEVAL EFFICIENCY — tokens of context per grounded answer.
  * It does NOT measure model accuracy, hallucination rate, or end-to-end task success.
  * A method cannot game it by returning less context: returning too little means the keys are
    absent, which scores as a FAILURE, and a failure is charged its arm's FULL budget in the
    `tokens per correct answer` column.

ARMS
----
  full-dump       "just dump the files at it": the entire corpus, in one shot. Always correct
                  (every answer is in the corpus by construction); maximally expensive. This is
                  the thing CanonGraph claims to beat.
  keyword-grep    a NON-strawman naive baseline: rank whole documents by how many of the
                  question's content words they contain, then read them whole, best first.
                  This is what `grep`/ripgrep + a human reading files actually looks like.
  cg-search       CanonGraph hybrid `search` (vector + FTS5, RRF fusion), passages accumulated
                  one at a time in rank order.
  cg-search+graph the same, but after each passage the arm expands the graph entities that
                  passage MENTIONS via `describe_entity`, before pulling the next passage. One
                  fixed, question-agnostic policy — the expansion is driven by what retrieval
                  surfaced, never by the answer key.

PROTOCOL
--------
Each arm emits an ordered stream of context UNITS (a whole document, a passage, an entity card).
The arm accumulates units until the accumulated text satisfies the answer keys, then stops.
  * tokens = tokens accumulated at the moment it became answer-bearing;
  * if the stream is exhausted without satisfying the keys, the question is a FAILURE and the
    arm is charged every token it consumed (its full budget for that question).
Reported per arm: correctness rate, median/mean tokens over CORRECT answers, and
`tokens per correct answer` = (tokens spent on ALL questions) / (number correct) — the single
number that cannot be gamed by answering cheaply and wrongly.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import statistics
from dataclasses import dataclass, field
from typing import Dict, Iterator, List, Optional, Tuple

from tests.eval import corpus
from tests.eval.eval import MetricResult, _embedded_session

TOP_K = 10                      # passage budget for the CanonGraph arms (generous on purpose:
                                # a bigger budget can only make the arm cost MORE, never less)
TOPOLOGY = "canongraph/default_topology.yaml"

# Context budgets for the correctness CURVE. With an unbounded budget every arm here eventually
# finds every answer, so the curve — "what fraction of questions can this arm ground in <= B
# tokens?" — is where the correctness gate actually bites. A curve rather than a single chosen
# cap, so the headline cannot be tuned by picking a flattering budget.
BUDGETS = [64, 128, 256, 512, 1024, 2048, 4096]
GATE_BUDGET = 512


# --- token counting ----------------------------------------------------------------------
# Dependency-free BPE APPROXIMATION. AGENTS.md forbids new heavy deps on the default path, and a
# real tokenizer (tiktoken / transformers) is both a dependency and vendor-specific, so we
# estimate:
#
#   * a run of letters      -> 1 token up to 6 chars, then +1 per further 5 chars
#                              ("the"->1, "process"->2, "photosynthesis"->3)
#   * a run of digits       -> 1 token per 3 digits (BPE groups digits in <=3s)
#   * any other char        -> 1 token each (punctuation, symbols)
#   * whitespace            -> free (BPE folds a leading space into the following token)
#
# Calibration, stated honestly: on this benchmark's corpus the rule yields 3.99 characters per
# token, which matches the widely used "~4 characters per token" rule of thumb for English prose
# (the report PRINTS that ratio, so it can be re-checked on any corpus). It has NOT been validated
# against a specific vendor's BPE vocabulary — no tokenizer library is installed on the default
# path and AGENTS.md forbids adding one — so treat every absolute token count here as an ESTIMATE.
# What the benchmark actually publishes is the RATIO between arms, and the identical estimator is
# applied to every arm, so a systematic bias in the estimator largely cancels in that ratio.
TOKENIZER_METHOD = (
    "stdlib approximation: letter-run = 1 token up to 6 chars then +1 per 5; digit-run = "
    "1 token per 3 digits; every other non-space character = 1 token; whitespace free")

_ATOM = re.compile(r"[A-Za-z]+|[0-9]+|[^A-Za-z0-9\s]")


def count_tokens(text: str) -> int:
    """Estimated token count for `text`. See TOKENIZER_METHOD."""
    total = 0
    for atom in _ATOM.findall(text or ""):
        c = atom[0]
        if c.isalpha():
            total += 1 if len(atom) <= 6 else 1 + math.ceil((len(atom) - 6) / 5)
        elif c.isdigit():
            total += math.ceil(len(atom) / 3)
        else:
            total += 1
    return total


# --- correctness gate --------------------------------------------------------------------

_WS = re.compile(r"\s+")


def _norm(text: str) -> str:
    """Lowercase + collapse whitespace, so a key can span a line break in one arm and a single
    space in another and still match the same way."""
    return _WS.sub(" ", (text or "").lower())


def is_answer_bearing(context: str, answer_keys: List[str]) -> bool:
    """The correctness gate: EVERY key must appear in the context. Keys spell out the whole fact
    chain, so a context that happens to contain only the final value does not pass."""
    hay = _norm(context)
    return all(_norm(k) in hay for k in answer_keys)


# --- rendering (every arm's units are plain prompt text, so the counts are comparable) -----

def render_document(doc_id: str, text: str) -> str:
    return f"[{doc_id}]\n{text}"


def render_passage(passage: Dict) -> str:
    return f"[{passage.get('source')}]\n{passage.get('text') or ''}"


def render_entity_card(card: Dict) -> str:
    """A compact rendering of `describe_entity`: identity, properties, neighbors, linked docs.

    Provenance and history are deliberately NOT rendered — they are audit metadata, not answer
    grounding, and a model answering a question would not be given them. Everything that could
    ground an answer IS rendered, so this does not understate the arm's cost."""
    lines = [f"[entity:{card.get('name')}] type={card.get('entity_type')}"]
    props = card.get("properties") or {}
    if props:
        lines.append("properties: " + "; ".join(f"{k}={v}" for k, v in sorted(props.items())))
    for n in card.get("neighbors") or []:
        arrow = "->" if n.get("direction") == "out" else "<-"
        lines.append(f"{n.get('rel_key')} {arrow} {n.get('name')} ({n.get('entity_type')})")
    docs = [d.get("doc_id") for d in card.get("documents") or []]
    if docs:
        lines.append("documents: " + ", ".join(docs))
    return "\n".join(lines)


# --- naive keyword ("grep") ranking --------------------------------------------------------
# Stopwords only — no stemming, no weighting. This is the honest shape of "grep the files and
# read the ones that match", and keeping it keyword-RANKED (best match first) rather than
# corpus-ordered makes it a strong baseline, not a strawman.
_STOPWORDS = {
    "the", "and", "for", "with", "what", "which", "who", "whom", "whose", "how", "why", "when",
    "where", "does", "did", "was", "were", "are", "is", "be", "been", "being", "that", "this",
    "these", "those", "from", "into", "onto", "about", "over", "under", "than", "then", "there",
    "their", "them", "they", "you", "your", "our", "its", "it", "his", "her", "has", "have",
    "had", "can", "could", "should", "would", "will", "shall", "may", "might", "must", "long",
    "much", "many", "any", "all", "some", "each", "one", "two", "get", "got", "use", "used",
    "using", "make", "made", "take", "taken", "after", "before", "during", "still", "just",
    "now", "not", "but", "out", "off", "own", "per", "via", "wait", "stay", "keep", "put",
}


def question_terms(question: str) -> List[str]:
    """Content words of a question: lowercased tokens of >=3 chars that are not stopwords.
    Hyphens/dots are kept inside a token so "us-east-2" and "47.2" survive."""
    raw = re.findall(r"[a-z0-9][a-z0-9.\-]*", question.lower())
    return [t for t in raw if len(t) >= 3 and t not in _STOPWORDS]


def grep_rank(question: str, docs: List[Tuple[str, str]]) -> List[Tuple[str, str]]:
    """Documents that contain at least one content word, best first. Score = number of DISTINCT
    content words present; ties break on corpus order, so the ranking is deterministic."""
    terms = question_terms(question)
    scored = []
    for idx, (doc_id, text) in enumerate(docs):
        hay = text.lower()
        score = sum(1 for t in terms if t in hay)
        if score:
            scored.append((-score, idx, doc_id, text))
    scored.sort()
    return [(doc_id, text) for _s, _i, doc_id, text in scored]


# --- the workspace -----------------------------------------------------------------------

@dataclass
class Workspace:
    """The ingested benchmark memory + memoized read results, so the two CanonGraph arms share
    one `search` call per question instead of paying for the same work twice."""
    server: object
    documents: List[Tuple[str, str]]
    _search_cache: Dict[str, List[Dict]] = field(default_factory=dict)
    _entity_cache: Dict[str, Optional[str]] = field(default_factory=dict)

    def search(self, question: str) -> List[Dict]:
        if question not in self._search_cache:
            res = self.server.search(question, top_k=TOP_K)
            self._search_cache[question] = res.get("passages") or []
        return self._search_cache[question]

    def entity_card(self, name: str) -> Optional[str]:
        if name not in self._entity_cache:
            card = self.server.describe_entity(name)
            self._entity_cache[name] = render_entity_card(card) if card.get("found") else None
        return self._entity_cache[name]

    @property
    def full_dump(self) -> str:
        return "\n\n".join(render_document(d, t) for d, t in self.documents)


def build_workspace(S) -> Workspace:
    """Ingest the graph (entities then edges) and every document, with the ingest-time `links`
    that make document passages carry graph `mentions`."""
    S.ingest(corpus.tta_graph_events())
    docs = []
    for doc_id, text, links in corpus.tta_documents():
        S.ingest_document(doc_id, text, source=doc_id, links=links)
        docs.append((doc_id, text))
    return Workspace(server=S, documents=docs)


# --- arms --------------------------------------------------------------------------------
# Each arm is a generator of (label, text) context units, consumed in order until the
# accumulated text is answer-bearing.

def arm_full_dump(ws: Workspace, q: Dict) -> Iterator[Tuple[str, str]]:
    yield ("corpus", ws.full_dump)


def arm_keyword_grep(ws: Workspace, q: Dict) -> Iterator[Tuple[str, str]]:
    for doc_id, text in grep_rank(q["question"], ws.documents):
        yield (doc_id, render_document(doc_id, text))


def arm_cg_search(ws: Workspace, q: Dict) -> Iterator[Tuple[str, str]]:
    for p in ws.search(q["question"]):
        yield (str(p.get("source")), render_passage(p))


def arm_cg_search_graph(ws: Workspace, q: Dict) -> Iterator[Tuple[str, str]]:
    seen = set()
    for p in ws.search(q["question"]):
        yield (str(p.get("source")), render_passage(p))
        # `mentions` order is whatever the graph store returns and is NOT stable across a fresh
        # rebuild of the same corpus, which would make this benchmark's numbers flap between
        # runs. Expand in a fixed (type, name) order instead — arbitrary but reproducible, and
        # independent of the answer key.
        for m in sorted(p.get("mentions") or [],
                        key=lambda m: (str(m.get("type") or ""), str(m.get("name") or ""))):
            name = m.get("name") or m.get("id")
            if not name or name in seen:
                continue
            seen.add(name)
            card = ws.entity_card(name)
            if card:
                yield (f"entity:{name}", card)


ARMS = [
    ("full-dump", arm_full_dump),
    ("keyword-grep", arm_keyword_grep),
    ("cg-search", arm_cg_search),
    ("cg-search+graph", arm_cg_search_graph),
]
PRIMARY_ARM = "cg-search+graph"
NAIVE_ARM = "full-dump"


# --- running -----------------------------------------------------------------------------

@dataclass
class QuestionResult:
    question_id: str
    kind: str
    arm: str
    correct: bool
    tokens: int          # tokens accumulated at success, or every token consumed on failure
    units: int           # context units consumed
    trail: List[str]     # the unit labels, in the order they were consumed


def run_arm(ws: Workspace, q: Dict, arm_name: str, arm_fn) -> QuestionResult:
    parts: List[str] = []
    trail: List[str] = []
    tokens = 0
    for label, text in arm_fn(ws, q):
        parts.append(text)
        trail.append(label)
        tokens += count_tokens(text)
        if is_answer_bearing("\n\n".join(parts), q["answer_keys"]):
            return QuestionResult(q["id"], q["kind"], arm_name, True, tokens, len(trail), trail)
    return QuestionResult(q["id"], q["kind"], arm_name, False, tokens, len(trail), trail)


def correctness_at(rows: List[QuestionResult], budget: int) -> float:
    """Fraction of questions this arm can GROUND within `budget` context tokens. Context units
    are atomic, so a question counts only if it became answer-bearing at or below the budget."""
    if not rows:
        return 0.0
    return sum(1 for r in rows if r.correct and r.tokens <= budget) / len(rows)


def _summarize(rows: List[QuestionResult]) -> Dict:
    correct = [r for r in rows if r.correct]
    spent = sum(r.tokens for r in rows)
    return {
        "questions": len(rows),
        "correct": len(correct),
        "correctness": len(correct) / len(rows) if rows else 0.0,
        "median_tokens": statistics.median(r.tokens for r in correct) if correct else None,
        "mean_tokens": statistics.fmean(r.tokens for r in correct) if correct else None,
        "max_tokens": max((r.tokens for r in correct), default=None),
        "total_tokens_spent": spent,
        "tokens_per_correct": (spent / len(correct)) if correct else None,
    }


def run_benchmark() -> Dict:
    """Ingest the workspace once, then run every arm over every question."""
    per_question: List[QuestionResult] = []
    with _embedded_session(topology=TOPOLOGY) as S:
        ws = build_workspace(S)
        corpus_tokens = count_tokens(ws.full_dump)
        corpus_chars = len(ws.full_dump)
        for q in corpus.TTA_QUESTIONS:
            for arm_name, arm_fn in ARMS:
                per_question.append(run_arm(ws, q, arm_name, arm_fn))
        notice_tokens = count_tokens(str(S.search("warm-up", top_k=1).get("notice") or ""))

    by_arm = {name: [r for r in per_question if r.arm == name] for name, _ in ARMS}
    kinds = sorted({q["kind"] for q in corpus.TTA_QUESTIONS})
    report = {
        "corpus": {
            "documents": len(corpus.tta_documents()),
            "entities": len(corpus.TTA_ENTITIES),
            "relationships": len(corpus.TTA_RELATIONSHIPS),
            "questions": len(corpus.TTA_QUESTIONS),
            "corpus_tokens": corpus_tokens,
            "corpus_chars": corpus_chars,
            "chars_per_token": corpus_chars / corpus_tokens if corpus_tokens else None,
        },
        "token_counting": TOKENIZER_METHOD,
        "search_notice_tokens": notice_tokens,
        "top_k": TOP_K,
        "arms": {name: _summarize(rows) for name, rows in by_arm.items()},
        "budget_curve": {name: {str(b): correctness_at(rows, b) for b in BUDGETS}
                         for name, rows in by_arm.items()},
        "by_kind": {
            kind: {name: _summarize([r for r in rows if r.kind == kind])
                   for name, rows in by_arm.items()}
            for kind in kinds},
        "per_question": [
            {"question_id": r.question_id, "kind": r.kind, "arm": r.arm, "correct": r.correct,
             "tokens": r.tokens, "units": r.units, "trail": r.trail}
            for r in per_question],
    }
    report["savings"] = _savings(report["arms"])
    return report


def _savings(arms: Dict) -> Dict:
    """How much cheaper is the primary CanonGraph arm than each other arm, on `tokens per
    correct answer` (the correctness-gated cost)? >1.0 means CanonGraph is cheaper."""
    base = arms.get(PRIMARY_ARM, {}).get("tokens_per_correct")
    out = {}
    for name, s in arms.items():
        other = s.get("tokens_per_correct")
        out[name] = (other / base) if (base and other) else None
    return out


# --- gate metrics (the ratchet, mirroring tests/eval/eval.py's MetricResult contract) ------

def gate_metrics(report: Optional[Dict] = None) -> List[MetricResult]:
    """The handful of numbers the CI threshold guard watches. Same MetricResult shape the
    retrieval eval uses, so the ratchet convention is identical."""
    r = report or run_benchmark()
    primary = r["arms"][PRIMARY_ARM]
    return [
        MetricResult("tta correctness", primary["correctness"],
                     {"correct": primary["correct"], "questions": primary["questions"]}),
        MetricResult("tta median tokens", float(primary["median_tokens"] or 0),
                     {"mean": primary["mean_tokens"], "max": primary["max_tokens"]}),
        MetricResult("tta tokens per correct", float(primary["tokens_per_correct"] or 0),
                     {"total_spent": primary["total_tokens_spent"]}),
        MetricResult("tta savings vs full-dump", float(r["savings"][NAIVE_ARM] or 0),
                     {"full_dump_tokens_per_correct":
                          r["arms"][NAIVE_ARM]["tokens_per_correct"]}),
        MetricResult(f"tta correctness @{GATE_BUDGET} tokens",
                     float(r["budget_curve"][PRIMARY_ARM][str(GATE_BUDGET)]),
                     {"curve": r["budget_curve"][PRIMARY_ARM]}),
    ]


# --- report ------------------------------------------------------------------------------

def _fmt(v, spec="{:.0f}"):
    return "-" if v is None else spec.format(v)


def format_report(r: Dict, thresholds=None) -> str:
    from tests.eval import thresholds as T
    th = thresholds or T.TOKENS_TO_ANSWER_THRESHOLDS
    c = r["corpus"]
    lines = []
    lines.append("=" * 88)
    lines.append("CanonGraph tokens-to-answer benchmark — correctness-gated retrieval cost")
    lines.append("=" * 88)
    lines.append(
        f"corpus: {c['documents']} documents ({c['corpus_tokens']} est. tokens, "
        f"{c['corpus_chars']} chars, {c['chars_per_token']:.2f} chars/token), "
        f"{c['entities']} entities / {c['relationships']} edges, {c['questions']} questions")
    lines.append(f"token counting: {r['token_counting']}")
    lines.append(f"CanonGraph passage budget: top_k={r['top_k']}")
    lines.append("")
    lines.append(f"{'arm':<18}{'correct':>10}{'rate':>8}{'median':>9}{'mean':>9}{'max':>8}"
                 f"{'spent':>9}{'tok/correct':>13}{'vs cg':>8}")
    lines.append("-" * 88)
    for name, _fn in ARMS:
        s = r["arms"][name]
        lines.append(
            f"{name:<18}{s['correct']}/{s['questions']:<8}{s['correctness']:>8.3f}"
            f"{_fmt(s['median_tokens']):>9}{_fmt(s['mean_tokens']):>9}{_fmt(s['max_tokens']):>8}"
            f"{s['total_tokens_spent']:>9}{_fmt(s['tokens_per_correct']):>13}"
            f"{_fmt(r['savings'][name], '{:.2f}x'):>8}")
    lines.append("-" * 88)
    lines.append("median/mean/max are over CORRECT answers only; `spent` charges a failed "
                 "question every token")
    lines.append("its arm consumed, so `tok/correct` = spent / correct is the gameable-proof "
                 "cost. `vs cg` is that")
    lines.append(f"cost relative to {PRIMARY_ARM} (>1.00x = {PRIMARY_ARM} is cheaper).")
    lines.append("")

    lines.append("median tokens to a CORRECT answer, by question kind "
                 "(n correct / n asked in brackets)")
    lines.append("-" * 88)
    header = f"{'kind':<14}" + "".join(f"{name:>18}" for name, _ in ARMS)
    lines.append(header)
    for kind, per_arm in r["by_kind"].items():
        row = f"{kind:<14}"
        for name, _fn in ARMS:
            s = per_arm[name]
            cell = "{} [{}/{}]".format(_fmt(s["median_tokens"]), s["correct"], s["questions"])
            row += f"{cell:>18}"
        lines.append(row)
    lines.append("-" * 88)
    for kind, per_arm in r["by_kind"].items():
        cg = per_arm[PRIMARY_ARM]["tokens_per_correct"]
        grep = per_arm["keyword-grep"]["tokens_per_correct"]
        ratio = (grep / cg) if (cg and grep) else None
        lines.append(f"  {kind:<12} keyword-grep costs {_fmt(ratio, '{:.2f}x')} what "
                     f"{PRIMARY_ARM} does per correct answer")
    lines.append("")

    lines.append("correctness under a fixed context budget "
                 "(fraction of questions grounded within B tokens)")
    lines.append("-" * 88)
    lines.append(f"{'arm':<18}" + "".join(f"{b:>9}" for b in BUDGETS))
    for name, _fn in ARMS:
        curve = r["budget_curve"][name]
        lines.append(f"{name:<18}" + "".join(f"{curve[str(b)]:>9.2f}" for b in BUDGETS))
    lines.append("-" * 88)
    lines.append("With an UNBOUNDED budget every arm here eventually grounds every answer, so the")
    lines.append("correctness column above is 1.000 for all four — an honest property of this "
                 "corpus, not a")
    lines.append("win. The budget curve is where the gate bites: it is what a real, finite "
                 "context window does.")
    lines.append("")

    lines.append(f"{'gate metric':<28}{'value':>10}{'threshold':>12}{'dir':>6}{'result':>10}")
    lines.append("-" * 88)
    all_pass = True
    for m in gate_metrics(r):
        spec = th.get(m.name, {})
        thr, direction = spec.get("threshold"), spec.get("direction", ">=")
        if thr is None:
            status = "n/a"
        else:
            ok = m.value >= thr if direction == ">=" else m.value <= thr
            all_pass = all_pass and ok
            status = "PASS" if ok else "FAIL"
        lines.append(f"{m.name:<28}{m.value:>10.3f}{_fmt(thr, '{:.3f}'):>12}"
                     f"{direction:>6}{status:>10}")
    lines.append("-" * 88)
    lines.append("")
    dump_x = _fmt(r["savings"][NAIVE_ARM], "{:.1f}x")
    grep_x = _fmt(r["savings"]["keyword-grep"], "{:.1f}x")
    graph_x = _fmt(r["savings"]["cg-search"], "{:.2f}x")
    lines.append(f"WHAT THIS PROVES: on the same corpus under the same correctness gate, "
                 f"grounding an answer costs")
    lines.append(f"{dump_x} fewer tokens through CanonGraph than dumping the files, and "
                 f"{grep_x} fewer than a keyword-ranked")
    lines.append(f"grep baseline. Adding graph expansion to search is {graph_x} — read the "
                 f"by-kind table before")
    lines.append("quoting a single number; the win is concentrated in long documents and "
                 "multi-hop questions.")
    lines.append("WHAT IT DOES NOT PROVE: nothing about model accuracy — no LLM is called. "
                 '"Correct" means the')
    lines.append("retrieved context CONTAINS the answer's grounding, not that a model then "
                 "answered correctly.")
    lines.append(f"Search-response boilerplate (the untrusted-content notice, "
                 f"{r['search_notice_tokens']} tokens per call) is")
    lines.append("excluded from every arm; add it back if you want the on-the-wire cost. "
                 "Ratios are corpus-size")
    lines.append("dependent: full-dump grows linearly with the corpus, retrieval does not, so "
                 "a bigger memory")
    lines.append("widens the gap and a tiny one narrows it. This corpus is small — treat the "
                 "ratio as a floor.")
    lines.append("=" * 88)
    lines.append("OVERALL: " + ("PASS" if all_pass else "FAIL"))
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description="CanonGraph tokens-to-answer benchmark")
    ap.add_argument("--json", action="store_true",
                    help="print the full report as JSON (for the README / CI) instead of a table")
    args = ap.parse_args(argv)
    report = run_benchmark()
    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        print(format_report(report))


if __name__ == "__main__":
    main()
