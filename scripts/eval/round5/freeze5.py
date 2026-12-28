"""Write FROZEN5.json: sha256 of everything that defines the Round 5 referee (names, worlds, renderer, tracks and
gold, rules, prompts, graders, judge rubric, the reused Round 3/4 graders, prompts and B2 arm spec). A test fails
when any of them changes afterwards; changing one is an amendment.

    python scripts/eval/round5/freeze5.py
"""
from __future__ import annotations

import json
import os

import common5 as C
import prompts5 as PR

FILES = [
    "scripts/eval/round5/names_round5.json", "scripts/eval/round5/worlds5.json", "scripts/eval/round5/world5.py",
    "scripts/eval/round5/render5.py", "scripts/eval/round5/items5.py", "scripts/eval/round5/tracks5.json",
    "scripts/eval/round5/rules5.json", "scripts/eval/round5/prompts5.py", "scripts/eval/round5/grade5.py",
    "scripts/eval/round5/judge5.py", "scripts/eval/round5/rubric5.md",
    "scripts/eval/round3/grade.py", "scripts/eval/round3/prompts.py", "scripts/eval/round3/mirror.py",
    "scripts/eval/round3/dataroom.py", "scripts/eval/round4/prompts4.py", "scripts/eval/round4/b2_spec.json",
    "scripts/eval/round4/b3_spec.json",            # Amendment 1: arm B3 (project ledger) as declared
]


def main() -> None:
    out = {"note": "Round 5 referee freeze. Changing any of these after a result exists is an amendment.",
           "prompt_hash": PR.prompt_hash(),
           "files": {f: C.sha256_path(os.path.join(C.REPO, f)) for f in FILES}}
    with open(os.path.join(C.HERE, "FROZEN5.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, indent=1)
        f.write("\n")
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
