"""cg249 - build the app's sample project bundle.

    python -m sampleroom.bundle --out <dir> [--work <scratch dir>]

writes `<dir>/sample-project/files/` (the invented data room, deterministic: a fixed seed, fixed document
properties) and `<dir>/sample-project/answers.json` (the fact-sheet answers a perfect reader gives, taken from
the evaluation's key by the same scripted reader the scorer's fake mode uses, one quote each). Nothing else of
the key is written: not its facts, traps, must-not values or deliberately wrong answers. desktop/build.sh
runs this beside the frozen engine, which finds the folder next to its executable (`canongraph/sample.py`).

The answers are made by reading the room through the engine once (a temporary memory, no model): each
answer carries the quote as the engine reads the document, which is what the Overview's own checks need.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
from typing import Any, Dict, List

BUNDLE = "sample-project"
VERSION = 1
MIN_ANSWERS = 100            # the first room gives 169


def _room(work: str):
    from . import make_room as MR
    src = os.path.join(work, "room")
    shutil.rmtree(src, ignore_errors=True)
    key = MR.build(src)
    return key, src


def _answers(key: Dict[str, Any], src: str, work: str) -> Dict[str, List[Dict[str, Any]]]:
    home = os.path.join(work, "home")
    shutil.rmtree(home, ignore_errors=True)
    os.environ["CANONGRAPH_HOME"] = home
    os.environ["CG_INGEST_ROOTS"] = src
    os.environ["CG_EXTRACTION_MODE"] = "inline"
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY", "CG_TOKENS",
              "CG_AUTH_TOKEN", "CG_SPOTTER", "CG_OVERVIEW_DAILY_CALLS"):
        os.environ.pop(v, None)
    os.environ["CG_OVERVIEW_DAILY_CALLS"] = "200"
    repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    from canongraph import profile as P, reading
    import canongraph.server as S
    from canongraph.overview import build as BD
    from .fake_claude import FakeClaude
    P.create_profile("room", topology_src=os.path.join(repo, "canongraph/topologies/universal.yaml"))
    P.set_active_profile("room")
    S._reset_backend()
    for f in sorted(os.listdir(src)):
        if f != "answer_key.json":
            S.ingest_file(os.path.join(src, f))
    S.wait_for_extraction(120)
    reading.change_settings(S, engine="claude")
    fake = FakeClaude(key, inject=False)
    got: Dict[str, List[Dict[str, Any]]] = {}
    seen = set()

    def recorder(prompt: str, model: str, budget: float):
        reply, usage = fake(prompt, model, budget)
        name = fake.asked_files[-1] if fake.asked_files else ""
        if name and "<facts-" not in prompt and "<listed-" not in prompt:
            for a in json.loads(reply).get("answers") or []:
                a = {k: v for k, v in a.items() if v is not None}
                k = (name, json.dumps(a, sort_keys=True, ensure_ascii=False))
                if k not in seen:
                    seen.add(k)
                    got.setdefault(name, []).append(a)
        return reply, usage

    BD.collect(S, recorder, max_calls=60)
    return got


def build(out: str, work: str | None = None) -> Dict[str, Any]:
    own = work is None
    work = work or tempfile.mkdtemp(prefix="cg249-")
    try:
        key, src = _room(work)
        got = _answers(key, src, work)
        # cg251: a room the engine read to (almost) nothing is no sample: fail the build, never ship an empty one
        n = sum(len(v) for v in got.values())
        if n < MIN_ANSWERS:
            raise SystemExit(f"sampleroom.bundle: only {n} answers were made (at least {MIN_ANSWERS} expected): "
                             "the engine did not read the room; no bundle written")
        dst = os.path.join(out, BUNDLE)
        shutil.rmtree(dst, ignore_errors=True)
        os.makedirs(os.path.join(dst, "files"))
        names = sorted(n for n in os.listdir(src) if n != "answer_key.json")
        for n in names:
            shutil.copyfile(os.path.join(src, n), os.path.join(dst, "files", n))
        doc = {"version": VERSION, "company": "Linden Hydraulics GmbH", "files": names,
               "answers": {n: got[n] for n in sorted(got)}}
        with open(os.path.join(dst, "answers.json"), "w", encoding="utf-8") as fh:
            json.dump(doc, fh, indent=1, ensure_ascii=False, sort_keys=True)
            fh.write("\n")
        size = sum(os.path.getsize(os.path.join(d, f)) for d, _s, fs in os.walk(dst) for f in fs)
        return {"dir": dst, "files": len(names), "answers": sum(len(v) for v in got.values()), "bytes": size}
    finally:
        if own:
            shutil.rmtree(work, ignore_errors=True)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", required=True, help="folder that will hold sample-project/")
    ap.add_argument("--work", default=None, help="scratch folder (default: a temporary one, removed after)")
    a = ap.parse_args(argv)
    r = build(os.path.abspath(a.out), os.path.abspath(a.work) if a.work else None)
    print(f"sample project: {r['files']} files, {r['answers']} answers, {r['bytes'] / 1e6:.2f} MB -> {r['dir']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
