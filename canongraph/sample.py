"""cg249 - the SAMPLE PROJECT: a first-time person sees a full, cited Overview in one click, with no
documents of their own, no model call and nothing sent anywhere.

What ships (built by `python -m sampleroom.bundle`, staged beside the engine by desktop/build.sh):

    sample-project/files/*          the invented data room (a memorandum, a presentation, a model, a due
                                    diligence report, registers, a request list, a call transcript)
    sample-project/answers.json     the fact-sheet answers a perfect reader gives for those files, one quote
                                    each: nothing else of the evaluation's key

The click (`create`, behind POST /v1/sample) makes a project, copies the files to the app's own import
folder and queues them through the ordinary import queue, so the tray, the documents list, search, tables
and the call list behave exactly as with real files. The Overview's build then reads each key document
as it always does (`factsheet.ask_document`: the same prompt, the same checks - the quote must be in the
document, an answer that fails is dropped and counted, never forced - the same `answers` record) but the
reader that answers is `replay` below, not Claude: a sample project's `factsheet.Spend` never sends a
prompt anywhere, counts no call, writes no consent record and uses none of any daily limit.

The project is marked by `<data_dir>/sample.json` and `sample: true` in its profile.json. Reading stays OFF
for it and cannot be switched on; a document of the person's own is refused; deleting it is an ordinary
project delete. Nothing here is read when no project is a sample.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
import threading
from typing import Any, Callable, Dict, List, Optional, Tuple

NAME = "Sample-Linden"          # profile names are letters, digits, '.', '_' and '-' only (profile._PROFILE_NAME_RE)
DISPLAY = "Sample: Linden"
MARK = "sample.json"
BUNDLE = "sample-project"
ABOUT = "A sample project with invented data (Linden Hydraulics). Make a project of your own for your documents."
LABEL = ("A sample project with invented data. Its facts were prepared in advance; on your own projects "
         "they are read from your documents once you switch on Reading.")
REFUSED = "Make a project of your own for your documents."
NOT_HERE = "This copy of CanonGraph does not include the sample project."
ANSWERS_VERSION = 1


class SampleError(RuntimeError):
    """The sample could not be made; the message is for the person."""


# ── where the bundle is ───────────────────────────────────────────────────────────────────

def bundle_dir() -> Optional[str]:
    """The folder holding `files/` and `answers.json`: in the frozen app the folder beside the engine's executable
    (desktop/build.sh stages it there) and nothing else; from source CG_SAMPLE_DIR (a test, a dev run). None when
    this build has none."""
    # cg251: the shipped app reads ONLY its own bundle. The environment is not the app's to vouch for (an AI
    # app's MCP config, `launchctl setenv`), and the folder decides the answers the sample's Overview shows
    # with no model and which staged files a sample accepts.
    exe = getattr(sys, "executable", "") or ""
    if getattr(sys, "frozen", False):
        cands = [os.path.join(os.path.dirname(os.path.realpath(exe)), BUNDLE)] if exe else []
    else:
        env = (os.environ.get("CG_SAMPLE_DIR") or "").strip()
        cands = [os.path.expanduser(env)] if env else []
    for c in cands:
        if os.path.isfile(os.path.join(c, "answers.json")) and os.path.isdir(os.path.join(c, "files")):
            return c
    return None


def available() -> bool:
    return bundle_dir() is not None


def load_answers(root: Optional[str] = None) -> Dict[str, Any]:
    root = root or bundle_dir()
    if not root:
        raise SampleError(NOT_HERE)
    with open(os.path.join(root, "answers.json"), encoding="utf-8") as fh:
        got = json.load(fh)
    if not isinstance(got, dict) or got.get("version") != ANSWERS_VERSION or not isinstance(got.get("answers"), dict):
        raise SampleError(NOT_HERE)
    return got


def file_names(root: Optional[str] = None) -> List[str]:
    root = root or bundle_dir()
    if not root:
        return []
    d = os.path.join(root, "files")
    return sorted(n for n in os.listdir(d) if os.path.isfile(os.path.join(d, n)) and not n.startswith("."))


# ── the marker ────────────────────────────────────────────────────────────────────────────

def _data_dir(S) -> Optional[str]:
    try:
        return S._resolved().data_dir or None
    except Exception:  # noqa: BLE001 - no project open: not a sample
        return None


def is_sample(S) -> bool:
    """Is the project `S` serves (the one a job is pinned to, else the open one) the sample project?"""
    d = _data_dir(S)
    return bool(d) and os.path.exists(os.path.join(d, MARK))


def is_sample_dir(data_dir: Optional[str]) -> bool:
    return bool(data_dir) and os.path.exists(os.path.join(data_dir, MARK))


def is_sample_name(name: str) -> bool:
    from . import profile as P
    try:
        return is_sample_dir(P.profile_dir(name))
    except Exception:  # noqa: BLE001
        return False


def existing_name() -> Optional[str]:
    """The sample project this Mac already has, if any."""
    from . import profile as P
    for n in P.list_profiles():
        if is_sample_name(n):
            return n
    return None


def mark(name: str) -> None:
    from . import profile as P
    root = P.profile_dir(name)
    with open(os.path.join(root, MARK), "w", encoding="utf-8") as fh:
        json.dump({"sample": True, "display": DISPLAY, "version": ANSWERS_VERSION}, fh)
    meta = P.read_profile_meta(root)
    meta["sample"] = True
    P.write_profile_meta(root, meta)
    P.write_about(name, ABOUT)


# ── the import folder ─────────────────────────────────────────────────────────────────────

def staging_dir() -> str:
    """Where the sample's files are copied to be imported: inside the folders the app reads from
    (`server._app_data_allowed`)."""
    st = (os.environ.get("CG_IMPORT_STAGING") or "").strip()
    if st:
        return os.path.join(os.path.expanduser(st), BUNDLE)
    return os.path.join(os.path.expanduser("~"), "Library", "Application Support", "com.canongraph.desktop", BUNDLE)


def stage_files(root: Optional[str] = None) -> List[str]:
    """Copy the bundled files to `staging_dir()` (the same bytes every time) and return their paths."""
    root = root or bundle_dir()
    if not root:
        raise SampleError(NOT_HERE)
    dst = staging_dir()
    os.makedirs(dst, mode=0o700, exist_ok=True)
    out = []
    for n in file_names(root):
        p = os.path.join(dst, n)
        shutil.copyfile(os.path.join(root, "files", n), p)
        out.append(p)
    return out


def is_staged_path(path: str) -> bool:
    """Is `path` one of the sample's own import copies (the only files a sample project accepts)?"""
    real = os.path.realpath(os.path.expanduser(path))
    base = os.path.realpath(staging_dir())
    return os.path.dirname(real) == base and os.path.basename(real) in set(file_names())


# ── the reader that replaces Claude ───────────────────────────────────────────────────────

_WHERE = re.compile(r'Document: "(.*?) · part (\d+) of (\d+) · from character ([\d,]+)"')


def _piece(prompt: str) -> Tuple[str, str]:
    m = re.search(r"<document-([0-9a-f]+)>\n(Document: .*?)\n\n(.*?)\n</document-\1>", prompt, re.S)
    if not m:
        return "", ""
    w = _WHERE.match(m.group(2))
    return (w.group(1) if w else ""), m.group(3)


def summary_reply(prompt: str) -> str:
    """The Overview's one line, from the facts the prompt lists (the same words the evaluation's scripted
    reader uses): "<company> makes <what it does>."."""
    facts: Dict[str, Dict[str, Any]] = {}
    for ln in prompt.splitlines():
        if ln.startswith('{"id": "f'):
            try:
                d = json.loads(ln)
            except ValueError:
                continue
            facts.setdefault(str(d.get("fact")), d)
    name, what = facts.get("Company"), facts.get("What it does")
    if not name:
        return json.dumps({"sentences": []})
    text = f"{name['value']} makes {what['value']}." if what else f"{name['value']}."
    ids = [name["id"]] + ([what["id"]] if what else [])
    return json.dumps({"sentences": [{"text": text[:160], "facts": ids}]})


def replay(answers: Dict[str, Any]) -> Callable[[str, str, float], Tuple[str, Dict[str, Any]]]:
    """A reader with the shape of `factsheet.CALLER` that answers each prompt from the bundled answers: for the
    piece of the document the prompt holds, every stored answer whose quote is in that piece. Any prompt it
    does not know gets no answer. It reads the bundle only: no network, no process, no Claude."""
    by_file: Dict[str, List[Dict[str, Any]]] = answers.get("answers") or {}

    def reader(prompt: str, model: str, budget: float) -> Tuple[str, Dict[str, Any]]:
        usage = {"cost_usd": 0.0}
        if "<facts-" in prompt:
            return summary_reply(prompt), usage
        if "<listed-" in prompt:                                  # a follow-up: the first pass gave every row
            return json.dumps({"answers": []}), usage
        name, piece = _piece(prompt)
        out = [a for a in by_file.get(name, []) if a.get("quote") and a["quote"] in piece]
        return json.dumps({"answers": out}), usage
    return reader


_READER: Dict[str, Any] = {}


def reader() -> Callable[[str, str, float], Tuple[str, Dict[str, Any]]]:
    """The replay reader of this build's bundle (loaded once); one that answers nothing when there is none."""
    root = bundle_dir()
    key = root or ""
    if _READER.get("key") != key:
        try:
            fn = replay(load_answers(root)) if root else replay({})
        except (OSError, ValueError, SampleError):
            fn = replay({})
        _READER.update(key=key, fn=fn)
    return _READER["fn"]


# ── the click ─────────────────────────────────────────────────────────────────────────────

_CREATE = threading.Lock()


def _free_name() -> str:
    """NAME, or NAME-2, NAME-3 ... when a project of the person's already holds that name (compared as the Mac's
    file system compares names: `sample-linden` is the same folder). The sample is never made over a project
    that exists: `create_profile` returns an existing project unchanged, and marking it would turn the person's
    own project into a 'sample' whose Overview is replayed with no model and no consent record."""
    from . import profile as P
    taken = {n.casefold() for n in P.list_profiles()}
    n, i = NAME, 2
    while n.casefold() in taken or os.path.lexists(P.profile_dir(n)):
        n, i = f"{NAME}-{i}", i + 1
    return n


def create(S, template: str = "universal") -> Dict[str, Any]:
    """Make the sample project and queue its files through the ordinary import. {name, display, queued, existing}.
    Raises SampleError with a sentence for the person."""
    from . import import_queue
    root = bundle_dir()
    if not root:
        raise SampleError(NOT_HERE)
    load_answers(root)                                  # a bundle that cannot be read is no sample
    with _CREATE:                                       # two clicks make one project
        have = existing_name()
        if have:
            return {"name": have, "display": DISPLAY, "queued": 0, "existing": True}
        name = _free_name()
        res = S.create_profile(name, template)
        if "error" in res:
            raise SampleError(res["error"])
        try:
            mark(name)
            paths = stage_files(root)
            got = import_queue.enqueue(S, paths, memory=name)
        except Exception:
            _undo(S, name)
            raise
    try:
        from .overview import view
        with S._bind_profile(name):
            view.schedule(S, now=True)
    except Exception:  # noqa: BLE001 - the Overview's first read asks for it as well
        pass
    return {"name": name, "display": DISPLAY, "queued": got.get("queued", 0), "existing": False}


def _undo(S, name: str) -> None:
    """A sample that could not be started leaves no half-made project behind (only the one `create` just made)."""
    try:
        from . import profile as P
        with S._bgw_going_away(name):      # cg265: the enqueue may have started a worker
            S._reset_backend()
            S._stop_workers_for(name)
            P.delete_profile(name)
    except Exception:  # noqa: BLE001
        pass
