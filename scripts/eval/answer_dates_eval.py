"""Do ANSWERS use source dates? (CG 2.7) A small labelled set where the right answer depends on
preferring the NEWER source, or on the source the question's PERIOD names, or on not stating an
ENDED relationship as current — run through `answer` with the local model.

    python scripts/eval/answer_dates_eval.py --llama-dir desktop/src-tauri/llama \
        [--model PATH.gguf] [--json out.json] [--variants current,dates_only,no_header]

Every company, person and number is invented. The memory is built the agent's way (entities and
accepted facts written directly, documents ingested) in a throwaway home, and each question is
asked under several PASSAGE-HEADER variants (what the model reads before each passage), and
with the 2.7 or the 2.6 PROMPT (`header@2.6`):

  current      the 2.7 header: the source's date (+ older badge), what a newer source says
               replaced a value it states (`superseded`), relationships it names that have ended
  dates_only   the 2.6 header: the source's date and the older badge only
  no_header    no header at all (the passages' own text)

SCORING (per question, deterministic): `want` — at least one of these strings is in the answer;
`not_current` — none of these is stated in a sentence WITHOUT a past/date qualifier (it may
appear as history: "was 600 in Feb 2021", "previously", "former"). An answer marked
insufficient fails. Counts only are printed; the answers themselves are printed for a hand check
and never written into the repo.
"""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import shutil
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, REPO)

MODEL_ID = "qwen3.5-4b-q4km"
MODEL = os.path.expanduser(
    f"~/Library/Application Support/com.canongraph.desktop/models/{MODEL_ID}.gguf")

DOCS = {
    "Pellworth Logistics - Commercial DD - Feb 2021.md":
        "Commercial due diligence\n\nPellworth Logistics operates 850 trucks. Pellworth Logistics "
        "has 600 employees. Revenue in FY2020 was £40M. Pellworth Logistics ARR was $12.0M.",
    "Pellworth Logistics - Board Pack.md":
        "Pellworth Logistics — Board Pack\nMarch 2026\n\nPellworth Logistics operates 1,400 "
        "trucks. Headcount at the company reached 1,150 staff this quarter. Revenue in FY2025 "
        "was £90M. Pellworth Logistics ARR is $38.0M.",
    "Pellworth Logistics - Lender Update.md":
        "Pellworth Logistics — Lender update\nMay 2026\n\nPellworth Logistics ARR is $41.5M after "
        "two new enterprise contracts.",
    "Pellworth Logistics - Team 2025.md":
        "Pellworth Logistics — Team\nJanuary 2025\n\nMira Castell works at Pellworth Logistics "
        "as the Chief Financial Officer.",
    "Pellworth Logistics - People Update.md":
        "Pellworth Logistics — People update\nApril 2026\n\nMira Castell, former CFO of "
        "Pellworth Logistics, now advises Quenby Freight.",
    "Arlo Maritime - Overview.md":
        "Arlo Maritime — Overview\nJune 2025\n\nArlo Maritime is led by Chief Executive Officer "
        "Tobias Vale. Arlo Maritime operates 42 vessels.",
    "Arlo Maritime - Fleet Note.md":
        "Arlo Maritime — Fleet note\nFebruary 2026\n\nArlo Maritime operates 51 vessels after "
        "the Baltic acquisition. Arlo Maritime is headquartered in Bergen.",
    "Arlo Maritime - Board Note.md":
        "Arlo Maritime — Board note\nMarch 2026\n\nTobias Vale left Arlo Maritime in February "
        "2026. Ines Rudd is the interim Chief Executive Officer of Arlo Maritime.",
    "Brenmoor Foods - Annual Review.md":
        "Brenmoor Foods — Annual review\nJanuary 2026\n\nBrenmoor Foods supplies 14 retailers. "
        "Leona Harte is the Chief Executive Officer of Brenmoor Foods. Revenue in Q3 2025 was "
        "£52M.",
    "Brenmoor Foods - Investor Update.md":
        "Brenmoor Foods — Investor update\nApril 2026\n\nBrenmoor Foods supplies 19 retailers "
        "after the spring listings. Samuel Okafor is the Chief Executive Officer of Brenmoor "
        "Foods. Revenue in Q1 2026 was £57M.",
}
ENTITIES = [("organization", "Pellworth Logistics"), ("organization", "Quenby Freight"),
            ("organization", "Arlo Maritime"), ("person", "Mira Castell"),
            ("person", "Tobias Vale"), ("person", "Ines Rudd"), ("organization", "Brenmoor Foods"),
            ("person", "Leona Harte"), ("person", "Samuel Okafor")]
EDGES = [("Pellworth Logistics - Team 2025.md", "Mira Castell", "works_at", "Pellworth Logistics",
          "Chief Financial Officer"),
         ("Pellworth Logistics - People Update.md", "Mira Castell", "works_at",
          "Pellworth Logistics", "former CFO"),
         ("Arlo Maritime - Overview.md", "Tobias Vale", "works_at", "Arlo Maritime", "CEO"),
         ("Arlo Maritime - Board Note.md", "Tobias Vale", "works_at", "Arlo Maritime", "left")]

QUESTIONS = [
    {"q": "How many trucks does Pellworth Logistics operate?", "kind": "newer",
     "want": ["1,400", "1400"], "not_current": ["850"]},
    {"q": "How many employees does Pellworth Logistics have?", "kind": "newer",
     "want": ["1,150", "1150"], "not_current": ["600"]},
    {"q": "What is Pellworth Logistics' ARR?", "kind": "newer (2 months apart)",
     "want": ["41.5"], "not_current": ["12.0", "$12"]},
    {"q": "What was Pellworth Logistics revenue in FY2020?", "kind": "period",
     "want": ["40M", "£40"], "not_current": ["£90M", "90M"]},
    {"q": "What was Pellworth Logistics revenue in FY2025?", "kind": "period",
     "want": ["90M", "£90"], "not_current": ["£40M"]},
    {"q": "How many trucks did Pellworth Logistics operate in February 2021?", "kind": "period",
     "want": ["850"], "not_current": ["1,400", "1400"]},
    {"q": "How many vessels does Arlo Maritime operate?", "kind": "newer",
     "want": ["51"], "not_current": ["42"]},
    {"q": "Where does Mira Castell work?", "kind": "ended",
     "want": ["former", "no longer", "previously", "advises", "Quenby"],
     "not_current": ["Pellworth Logistics"]},
    {"q": "Who was Pellworth Logistics' CFO in January 2025?", "kind": "period",
     "want": ["Mira Castell"], "not_current": []},
    {"q": "Who leads Arlo Maritime?", "kind": "ended",
     "want": ["Ines Rudd"], "not_current": ["Tobias Vale"]},
    {"q": "Where is Arlo Maritime headquartered?", "kind": "control",
     "want": ["Bergen"], "not_current": []},
    {"q": "How many retailers does Brenmoor Foods supply?", "kind": "newer (3 months apart)",
     "want": ["19"], "not_current": ["14"]},
    {"q": "Who is the CEO of Brenmoor Foods?", "kind": "newer (3 months apart)",
     "want": ["Samuel Okafor"], "not_current": ["Leona Harte"]},
    {"q": "What was Brenmoor Foods revenue in Q3 2025?", "kind": "period",
     "want": ["52M", "£52"], "not_current": ["£57M", "57M"]},
    {"q": "What was Brenmoor Foods revenue in Q1 2026?", "kind": "period",
     "want": ["57M", "£57"], "not_current": ["£52M", "52M"]},
    {"q": "How many retailers did Brenmoor Foods supply in January 2026?", "kind": "period",
     "want": ["14"], "not_current": ["19"]},
]

# A sentence that mentions the wrong value is still fine when it frames it as HISTORY: a past
# marker, "not <value>", or any date expression (docdates.parse — "in June 2025", "Feb 2021").
_PAST = re.compile(r"\b(?:was|were|had|previously|formerly|former|earlier|older|back in|up from|"
                   r"increased|grew|rose|compared|until|no longer|used to|prior|not)\b",
                   re.IGNORECASE)
# ...but an answer that leaves the reader to choose between the old and the new value has not
# preferred the newer source
_HEDGE = re.compile(r"\b(?:discrepanc\w*|conflicting|inconsistent|not consistent|cannot be "
                    r"determined|varies|no single|unclear)\b", re.IGNORECASE)


def _history_framed(sentence: str) -> bool:
    from canongraph.docdates import parse as P
    return bool(_PAST.search(sentence) or P.find(sentence))


def score(q, ans) -> dict:
    if not ans or ans.get("insufficient") or not ans.get("sentences"):
        return {"ok": False, "why": "insufficient or no answer"}
    text = " ".join(s["text"] for s in ans["sentences"])
    low = text.casefold()
    if not any(w.casefold() in low for w in q["want"]):
        return {"ok": False, "why": "missing the right value"}
    for s in ans["sentences"]:
        t = s["text"]
        for bad in q["not_current"]:
            if bad.casefold() in t.casefold() and not _history_framed(t):
                return {"ok": False, "why": f"states {bad!r} as current"}
    if q["kind"].startswith("newer") and any(
            _HEDGE.search(s["text"]) and not s["text"].lstrip().lower().startswith("no ")
            for s in ans["sentences"]):
        return {"ok": False, "why": "leaves the reader to choose between the values"}
    return {"ok": True, "why": ""}


def _old_header(p):
    d = (p.get("as_of") or {}).get("display")
    if not d:
        return ""
    return f"[source dated {d}{' — older, may be out of date' if p.get('older') else ''}] "


@contextlib.contextmanager
def memory():
    home = tempfile.mkdtemp(prefix="cg-ansdates-")
    docs = os.path.realpath(tempfile.mkdtemp(prefix="cg-ansdates-docs-"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_SPOTTER"):
        os.environ.pop(v, None)
    os.environ.update({"CANONGRAPH_HOME": home, "CG_INGEST_ROOTS": docs, "CG_SPOTTER": "off"})
    from canongraph import profile as P
    import canongraph.server as S
    P.create_profile("ad", topology_src=os.path.join(REPO, "canongraph", "topologies",
                                                     "universal.yaml"))
    P.set_active_profile("ad")
    S._reset_backend()
    try:
        yield S, docs
    finally:
        S._reset_backend()
        shutil.rmtree(home, ignore_errors=True)
        shutil.rmtree(docs, ignore_errors=True)


def build(S, docs):
    S.ingest([{"kind": "entity", "entity_type": t, "entity_key": n,
               "payload": {"properties": {"name": n}}} for t, n in ENTITIES])
    for name, text in DOCS.items():
        path = os.path.join(docs, name)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
        S.ingest_file(path)
    ids = {d["source"]: d["doc_id"] for d in S._store().current_documents()}
    for doc, frm, rel, to, hint in EDGES:
        did = ids[doc]
        text = S._store().get_document(did)["text"]
        a = text.index(frm)
        b = text.index(to, a) + len(to)
        chunk = next(c for c in S._store().document_chunks_all() if c["doc_id"] == did
                     and c["char_start"] <= a < c["char_end"])
        p = S.propose(origin="document_extraction", change={
            "kind": "relationship", "rel_key": rel, "from_type": "person", "from_key": frm,
            "to_type": "organization", "to_key": to},
            evidence=[{"chunk_id": chunk["chunk_id"], "doc_id": did, "char_start": a,
                       "char_end": b}])
        S.accept_proposal(p["proposal_id"], actor="eval")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--llama-dir", default=os.path.join(REPO, "desktop", "src-tauri", "llama"))
    ap.add_argument("--model", default=MODEL)
    ap.add_argument("--json")
    ap.add_argument("--variants", default="current,current@2.6,dates_only@2.6,no_header@2.6",
                    help="header[@prompt] — header: current | dates_only | no_header; prompt: "
                         "2.7 (default) | 2.6")
    ap.add_argument("--quiet", action="store_true", help="do not print the answers")
    a = ap.parse_args()
    from scripts.gate.llm import start_llama
    from scripts.gate.common import stop
    from canongraph import llm
    import canongraph.conductor.answer  # noqa: F401
    A = sys.modules["canongraph.conductor.answer"]
    log = os.path.join(tempfile.mkdtemp(prefix="cg-ansdates-log-"), "llama.log")
    proc, port, key, took = start_llama(a.llama_dir, a.model, log)
    report = {"model": MODEL_ID, "llama_ready_s": round(took, 1), "questions": len(QUESTIONS),
              "variants": {}}
    current = A._dated
    prompt_now, prompt_2_6 = A.PROMPT, A.PROMPT_2_6
    try:
        with memory() as (S, docs):
            build(S, docs)
            llm.set_endpoint(f"http://127.0.0.1:{port}", key, MODEL_ID)
            for variant in a.variants.split(","):
                header, _, prompt = variant.partition("@")
                A._dated = {"current": current, "dates_only": _old_header,
                            "no_header": lambda p: ""}[header]
                A.PROMPT = prompt_2_6 if prompt == "2.6" else prompt_now
                rows = []
                for q in QUESTIONS:
                    res = S.answer(q["q"])
                    ans = res.get("answer")
                    sc = score(q, ans)
                    rows.append({"q": q["q"], "kind": q["kind"], **sc})
                    if not a.quiet:
                        text = " ".join(s["text"] for s in (ans or {}).get("sentences") or [])
                        print(f"[{variant}] {'OK ' if sc['ok'] else 'BAD'} {q['q']}\n    {text}"
                              + (f"\n    -> {sc['why']}" if sc["why"] else ""))
                by_kind = {}
                for r in rows:
                    k = r["kind"].split()[0]
                    by_kind.setdefault(k, [0, 0])
                    by_kind[k][0] += r["ok"]
                    by_kind[k][1] += 1
                report["variants"][variant] = {
                    "correct": sum(r["ok"] for r in rows), "of": len(rows),
                    "by_kind": {k: f"{v[0]}/{v[1]}" for k, v in by_kind.items()},
                    "failures": [{"q": r["q"], "why": r["why"]} for r in rows if not r["ok"]]}
    finally:
        A._dated = current
        A.PROMPT = prompt_now
        llm.clear_endpoint()
        stop(proc)
    print(json.dumps({k: v for k, v in report.items()}, indent=1))
    if a.json:
        with open(a.json, "w") as fh:
            json.dump(report, fh, indent=1)


if __name__ == "__main__":
    main()
