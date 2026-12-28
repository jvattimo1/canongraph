"""Shared paths for Round 5 and the import of the frozen Round 3 / Round 4 modules it reuses
(mirror + citation checker, writers, the B2 arm, the claude stream parser)."""
from __future__ import annotations

import hashlib
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
R3 = os.path.join(os.path.dirname(HERE), "round3")
R4 = os.path.join(os.path.dirname(HERE), "round4")
for _p in (REPO, R3, R4, HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

OWNER = os.path.realpath(os.path.expanduser("~/.canongraph"))
GROUPS = ("I", "P", "R", "L", "M", "F")
GROUP_NAMES = {"I": "inference", "P": "prediction", "R": "red flags / decision quality",
               "L": "learning across projects", "M": "memo / analysis quality", "F": "fact recall (no-harm floor)"}
PROFILE = "work"              # arm B2: one persistent memory for every project of a track


def sha256_path(p: str) -> str:
    return hashlib.sha256(open(p, "rb").read()).hexdigest()


def refuse_owner(path: str) -> None:
    if os.path.realpath(path).startswith(OWNER):
        raise SystemExit("refusing to use the owner's ~/.canongraph")
