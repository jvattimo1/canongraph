"""Write FROZEN.json: sha256 of everything that defines the referee (questions, rules, slice, prompts,
graders, worlds). A test fails when any of them changes afterwards; changing one is an amendment.

    python scripts/eval/round4/freeze.py
"""
from __future__ import annotations

import json
import os

import common
import prompts4 as PR

FILES = [
    "scripts/eval/round4/episodes.json", "scripts/eval/round4/rules4.json", "scripts/eval/round4/slice.json",
    "scripts/eval/round4/prompts4.py", "scripts/eval/round4/grade4.py", "scripts/eval/round4/episodes.py",
    "scripts/eval/round3/grade.py", "scripts/eval/round3/prompts.py", "scripts/eval/round3/worlds.json",
    "scripts/eval/round3/dataroom.py", "scripts/eval/round3/mirror.py",
    "scripts/eval/round4/b2_spec.json",           # Amendment 1: arm B2 as declared
    "scripts/eval/round4/b3_spec.json",           # Amendment 3: arm B3 (project ledger) as declared
    "scripts/eval/round4/b5_spec.json",           # cg74: arm B5 (Code Mode 2) as declared
    "scripts/eval/round4/rules_cm2.json",         # cg74: B5 vs B2L hypothesis and rules (draft, to ratify)
    "scripts/eval/round4/b2l_spec.json",          # cg74: arm B2L (B2 before cg74), B5's paired control
    "scripts/eval/round4/prompts_a0.py",          # Amendment 4: arm A0 (raw folder) prompt
    "scripts/eval/round4/rules_a0.json",          # Amendment 4: B2 vs A0 hypothesis and rules
    "scripts/eval/round4/rawfolder.py",           # Amendment 4: A0 exposure probe, messy-room generator
]


def main() -> None:
    out = {"note": "Round 4 referee freeze. Changing any of these after a result exists is an amendment.",
           "prompt_hash": PR.prompt_hash(),
           "files": {f: common.sha256_path(os.path.join(common.REPO, f)) for f in FILES}}
    with open(os.path.join(common.HERE, "FROZEN.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, indent=1)
        f.write("\n")
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
