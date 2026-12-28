"""Arm D: an AI-designed, per-memory graph schema (Joe's idea), built as an EXPERIMENT on a copy.

For each corpus: sample passages for VARIETY (round-robin across documents, the same principle as
canongraph/topology_induction.sample_corpus, over the deterministic mirror), ask a model to design a
COMPLETE topology for this corpus — no fixed core schema: the universal base ontology is replaced,
not extended — validate it with `canongraph validate`, retry on a validation error (at most twice),
and freeze the result as RUN/topologies_d/<corpus>.yaml with its prompt, cost and sha256. Then
build.py builds the D memories with those topologies (`memories --home-name ai_schema
--topologies RUN/topologies_d`). No product code changes.

    python scripts/eval/round3/arm_d.py propose --run RUN [--proposer claude|stub] [--model opus]

The `stub` proposer returns a fixed hand-written schema; it exists ONLY to dry-run the plumbing and
is never used for a scored run.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from typing import Any, Dict, List, Optional, Tuple

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
for p in (REPO, HERE):
    if p not in sys.path:
        sys.path.insert(0, p)

import mirror as MI    # noqa: E402

SAMPLE_K = 40
PASSAGE_CHARS = 900

PROPOSE = """You are designing the knowledge-graph SCHEMA (a "topology") for ONE memory: a folder of
documents used by private-equity analysts. Design it for THIS corpus — the kinds of things these
documents are about and the relations between them that an analyst would want to traverse, count
and compare. There is no fixed core schema: include only what this corpus needs (typically 6–14
entity types and 8–20 relationships). Prefer types that recur across documents.

Below is a sample of {k} passages chosen for variety across {n_docs} documents ({missed} documents
contributed no passage — do not assume a type is absent just because you did not see it).

Output ONLY a YAML document in exactly this format (the FORMAT reference is the base ontology shown
after the sample; copy its structure and field names, NOT its types):
- `vertical:` a short name
- `spine: {{types: [...], relation_only: [...]}}` — the entity types that become graph nodes
- `entities:` each with key (snake_case), label, description (what counts and what does NOT — this
  text is the extractor's prompt), properties (always include `name`), optional
  property_descriptions, resolution_keys: [name], optional single_valued
- `relationships:` each with key, from, to, rel_type (UPPER_SNAKE), description, optional properties
- no `queries:` section

=== SAMPLE ===
{sample}
=== FORMAT REFERENCE (structure only) ===
{reference}
"""


def sample_passages(root: str, k: int = SAMPLE_K) -> Tuple[List[Dict[str, str]], Dict[str, Any]]:
    docs = []
    for rel in MI.corpus_files(root):
        us = [(loc, t) for loc, t in MI.units(os.path.join(root, rel)) if len(t.strip()) >= 80]
        if us:
            docs.append((rel, us))
    out: List[Dict[str, str]] = []
    depth = 0
    while len(out) < k and any(depth < len(us) for _, us in docs):
        for rel, us in docs:
            if depth < len(us) and len(out) < k:
                loc, t = us[depth]
                out.append({"file": os.path.basename(rel), "locator": loc, "text": t[:PASSAGE_CHARS]})
        depth += 1
        if depth > 3:
            break
    used = {o["file"] for o in out}
    cov = {"documents": len(docs), "documents_missed": [os.path.basename(r) for r, _ in docs
                                                        if os.path.basename(r) not in used]}
    return out, cov


def propose_prompt(root: str) -> str:
    sample, cov = sample_passages(root)
    ref = open(os.path.join(REPO, "topologies", "universal.yaml"), encoding="utf-8").read()
    ref = ref.split("\nqueries:")[0]
    text = "\n\n".join(f"[{s['file']} · {s['locator']}]\n{s['text']}" for s in sample)
    return PROPOSE.format(k=len(sample), n_docs=cov["documents"], missed=len(cov["documents_missed"]),
                          sample=text, reference=ref)


def _yaml_block(text: str) -> str:
    m = re.findall(r"```(?:ya?ml)?\s*\n(.*?)```", text, re.S)
    return (m[-1] if m else text).strip() + "\n"


def validate(path: str, python: Optional[str] = None) -> Tuple[bool, str]:
    env = dict(os.environ, CANONGRAPH_HOME=tempfile.mkdtemp(prefix="r3d-val-"), PYTHONPATH=REPO)
    p = subprocess.run([python or sys.executable, "-m", "canongraph.cli", "validate", path],
                       capture_output=True, text=True, env=env, cwd=REPO, timeout=120)
    out = (p.stdout + p.stderr).strip()
    return p.returncode == 0 and out.startswith("OK"), out[-2000:]


STUB = """# STUB schema — dry-run plumbing only, never scored. Fictional, hand-written.
vertical: r3_stub
spine:
  types: [company, person, supplier, system, product, customer]
  relation_only: []
entities:
  - key: company
    label: Company
    description: A named company that is the subject of the documents, an adviser or a bank. Not a product.
    properties: [name]
    resolution_keys: [name]
  - key: person
    label: Person
    description: A named human being. Not a job title alone.
    properties: [name, role]
    resolution_keys: [name]
    personal_name_keys: [name]
  - key: supplier
    label: Supplier
    description: A vendor the company buys a service or software from, under a contract.
    properties: [name, category]
    resolution_keys: [name]
  - key: system
    label: System
    description: An internal software system or platform the company runs.
    properties: [name, tier]
    resolution_keys: [name]
  - key: product
    label: Product
    description: A product the company sells to customers.
    properties: [name]
    resolution_keys: [name]
  - key: customer
    label: Customer
    description: A business that buys the company's products.
    properties: [name]
    resolution_keys: [name]
relationships:
  - key: supplied_by
    from: system
    to: supplier
    rel_type: SUPPLIED_BY
    description: A system is provided by a supplier.
  - key: depends_on
    from: product
    to: system
    rel_type: DEPENDS_ON
    description: A product is built on or needs a system.
  - key: works_at
    from: person
    to: company
    rel_type: WORKS_AT
    description: A person works at a company.
"""


def propose(run: str, proposer: str = "claude", model: str = "opus", claude_bin: str = "claude",
            corpora: Tuple[str, ...] = ("fund", "deal_a", "deal_b")) -> Dict[str, Any]:
    outdir = os.path.join(run, "topologies_d")
    os.makedirs(outdir, exist_ok=True)
    meta: Dict[str, Any] = {"proposer": proposer, "model": model if proposer == "claude" else None,
                            "corpora": {}}
    for c in corpora:
        root = os.path.join(run, "corpora", c)
        if not os.path.isdir(root):
            continue
        prompt = propose_prompt(root)
        dst = os.path.join(outdir, f"{c}.yaml")
        cost, tries, ok, msg = 0.0, 0, False, ""
        feedback = ""
        while tries < 3 and not ok:
            tries += 1
            if proposer == "stub":
                text = STUB
            else:
                cmd = [claude_bin, "-p", prompt + feedback, "--model", model, "--tools", "",
                       "--setting-sources", "", "--no-session-persistence", "--strict-mcp-config",
                       "--output-format", "json"]
                p = subprocess.run(cmd, capture_output=True, text=True, timeout=900, stdin=subprocess.DEVNULL)
                try:
                    d = json.loads(p.stdout)
                    cost += float(d.get("total_cost_usd") or 0.0)
                    text = d.get("result") or ""
                except ValueError:
                    text = p.stdout
            with open(dst, "w", encoding="utf-8") as f:
                f.write(_yaml_block(text))
            ok, msg = validate(dst)
            feedback = f"\n\nYour previous YAML failed validation:\n{msg}\nFix it and output the full YAML again."
        with open(os.path.join(outdir, f"{c}.prompt.txt"), "w", encoding="utf-8") as f:
            f.write(prompt)
        meta["corpora"][c] = {"valid": ok, "tries": tries, "cost_usd": round(cost, 4), "validate": msg[-400:],
                              "sha256": hashlib.sha256(open(dst, "rb").read()).hexdigest()}
    with open(os.path.join(outdir, "meta.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, indent=1)
    return meta


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["propose", "prompt"])
    ap.add_argument("--run", required=True)
    ap.add_argument("--proposer", default="claude", choices=["claude", "stub"])
    ap.add_argument("--model", default="opus")
    ap.add_argument("--corpus", default="deal_a")
    a = ap.parse_args()
    if a.cmd == "prompt":
        print(propose_prompt(os.path.join(a.run, "corpora", a.corpus)))
    else:
        print(json.dumps(propose(a.run, a.proposer, a.model), indent=1))
