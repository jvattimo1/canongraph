"""cg163 - a fictional project for the Conflicts page measurements: many documents that state
ARR / headcount / contract value for the same organisations with different numbers, so the
conflicts index has thousands of findings. Invented names and numbers only.

    build(S, n_docs=800, n_orgs=160, filler=6)  -> {"documents": n, ...}

`S` is the server module with an active, empty profile. Deterministic for a seed.
"""
from __future__ import annotations

import random

_FILLER = ("The operating review covered pipeline, delivery and hiring plans for the period. "
           "Management noted that the regional teams met most milestones and that the "
           "integration work continues on schedule. ")


def build(S, n_docs: int = 800, n_orgs: int = 160, filler: int = 6, per_doc: int = 12,
          seed: int = 163, pages: bool = True):
    rng = random.Random(seed)
    orgs = [f"Org {i:04d} Holdings" for i in range(n_orgs)]
    ents = [{"kind": "entity", "entity_type": "organization", "entity_key": o,
             "payload": {"properties": {"name": o}}} for o in orgs]
    for i in range(0, len(ents), 500):
        S.ingest(ents[i:i + 500])
    for d in range(n_docs):
        q, y = d % 4 + 1, 2023 + (d // 40) % 3
        lines = [f"# Operating pack Q{q} {y} - number {d}", ""]
        picked = rng.sample(orgs, min(len(orgs), per_doc))
        for k, o in enumerate(picked):
            if pages and k % 4 == 0:
                lines.append("\f")                       # a page break: locators say "p.N"
                lines.append(f"## Section {k // 4 + 1}")
            lines.append(_FILLER * filler)
            lines.append(f"{o} reported ARR of ${rng.choice([38.4, 41.0, 44.2, 47.5, 52.0])}M.")
            lines.append(f"{o} has {rng.choice([120, 135, 150, 180])} employees.")
            lines.append(f"The {o} contract value is ${rng.choice([2.1, 2.4, 3.0])}M.")
        text = "\n".join(lines)
        S.ingest_document(f"pack{d:04d}.md", text, source=f"pack{d:04d}.md")
    return {"documents": n_docs, "orgs": n_orgs}
