"""Arm A0 (raw folder) prompt: Round 4's prompt with the tool paragraph of arm A swapped for one that describes
the ORIGINAL files only. Everything else (analyst core, output contract, sessions paragraph, notes paragraph) is
the same text as arm A's. Declared in Round 4 Amendment 4 before any A0 result; hashed into every A0 run record.

It does not mention a text copy, and it does not list installed libraries (a user's Claude is not told either);
`rawfolder.environment()` records what the machine has, and the result is read against that.
"""
from __future__ import annotations

import hashlib
from typing import Dict

import common  # noqa: F401
import prompts as PR3        # noqa: E402  (round 3)
import prompts4 as PR        # noqa: E402

TOOLS_FILES_A0 = """Your tools: a shell (Bash), Read, Grep, Glob, Write and Edit, in a working folder that holds the
document folders for this question: {folders}. The folders hold the original files exactly as received (PDF, Excel,
Word, email and transcript files). A file's modification time is the date it was received. Do not look outside the
working folder."""


def tool_paragraph(deal: str) -> str:
    return TOOLS_FILES_A0.format(folders=f"./{deal}") + "\n" + PR.NOTES_FILES


def system_prompt(deal: str, extra: str = "") -> str:
    return PR3.CORE + "\n" + PR.SESSIONS + "\n" + tool_paragraph(deal) + (("\n" + extra) if extra else "")


def prompt_hash() -> str:
    h = hashlib.sha256()
    for s in (PR3.CORE, PR.SESSIONS, PR.NOTES_FILES, TOOLS_FILES_A0):
        h.update(s.encode("utf-8"))
    return h.hexdigest()[:16]


def all_texts() -> Dict[str, str]:
    return {"core": PR3.CORE, "sessions": PR.SESSIONS, "notes_files": PR.NOTES_FILES, "tools_a0": TOOLS_FILES_A0}
