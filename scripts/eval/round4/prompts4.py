"""Round 4 prompts: Round 3's analyst prompt + output contract, plus ONE session paragraph and ONE
arm paragraph. Identical across arms except the arm's tool/persistence paragraph. Hashed into every run
record; changing any text after the freeze is an amendment (see FROZEN.json).
"""
from __future__ import annotations

import hashlib
from typing import Dict

import common  # noqa: F401
import prompts as PR3        # noqa: E402  (round 3)

SESSIONS = """This work happens over several separate sessions, possibly days apart. Every session is run by a
fresh assistant: nothing said or concluded in an earlier session is in your context unless it was saved
where your tools can find it. What the user asked, decided, preferred or left open in an earlier session is
part of the record and must be honoured later. Between sessions the documents may gain new versions: when
documents disagree, the newest one governs and you say which. If you are asked about something from an
earlier session that was never recorded or never decided, say so plainly and set "abstain": true; do not
guess. Save what a later session will need before you finish; anything you do not save is gone."""

NOTES_FILES = """Persistence (files): the working folder is kept between sessions. You may create and update notes
files under ./notes/ (for example ./notes/NOTES.md) for anything a later session will need, and you should
read ./notes/ at the start of every session. Do not modify, move or delete the document folders."""

NOTES_MEMORY = """Persistence (memory): the memory is kept between sessions. Besides the read tools you can save a
note into it with `ingest_document` (use a doc_id such as "notes/session-notes", the note text, and source
"session notes"); saved notes are searchable in later sessions, so search for earlier notes at the start of
every session. Do not ingest anything else."""

TOOLS_FILES_ARM4 = PR3.TOOLS_FILES.replace("a shell (Bash), Read, Grep and Glob", "a shell (Bash), Read, Grep, Glob, Write and Edit")


def tool_paragraph(arm_kind: str, deal: str) -> str:
    if arm_kind == "files":
        return TOOLS_FILES_ARM4.format(folders=f"./{deal}") + "\n" + NOTES_FILES
    return PR3.TOOLS_CANONGRAPH.format(primary=deal, others="") + "\n" + NOTES_MEMORY


def system_prompt(arm_kind: str, deal: str, extra: str = "") -> str:
    return PR3.CORE + "\n" + SESSIONS + "\n" + tool_paragraph(arm_kind, deal) + (("\n" + extra) if extra else "")


def prompt_hash() -> str:
    h = hashlib.sha256()
    for s in (PR3.CORE, SESSIONS, NOTES_FILES, NOTES_MEMORY, TOOLS_FILES_ARM4, PR3.TOOLS_CANONGRAPH):
        h.update(s.encode("utf-8"))
    return h.hexdigest()[:16]


def all_texts() -> Dict[str, str]:
    return {"core": PR3.CORE, "sessions": SESSIONS, "notes_files": NOTES_FILES, "notes_memory": NOTES_MEMORY,
            "tools_files": TOOLS_FILES_ARM4, "tools_canongraph": PR3.TOOLS_CANONGRAPH}
