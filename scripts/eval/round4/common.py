"""Shared paths and the import of the frozen Round 3 modules (worlds, mirror, grader, agent parsing).

Round 3 modules use bare imports (`import grade`), so the round3 directory goes on sys.path; the round4
modules have names that do not collide with them (episodes, prompts4, arms4, workspace, agent4, run4,
grade4, score4).
"""
from __future__ import annotations

import hashlib
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
R3 = os.path.join(os.path.dirname(HERE), "round3")
for _p in (REPO, R3, HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

OWNER = os.path.realpath(os.path.expanduser("~/.canongraph"))
DEALS = ("deal_a", "deal_b")
GROUPS = ("L", "V", "T", "C", "N", "X", "S", "A")
GROUP_NAMES = {"L": "lookup", "V": "vocabulary mismatch", "T": "update / currency", "C": "change",
               "N": "numeric / aggregate", "X": "conflict", "S": "session continuity", "A": "abstain"}


def sha256_path(p: str) -> str:
    return hashlib.sha256(open(p, "rb").read()).hexdigest()


def refuse_owner(path: str) -> None:
    if os.path.realpath(path).startswith(OWNER):
        raise SystemExit("refusing to use the owner's ~/.canongraph")
