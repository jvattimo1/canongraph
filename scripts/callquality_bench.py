"""Speaker-count accuracy on the fictional many-voice call (see callquality_synth).

    python scripts/callquality_bench.py prep  --work DIR --minutes 30   # builds audio, runs speech + voice passes, keeps fast.json
    python scripts/callquality_bench.py score --work DIR [--legacy] [--cap N]

`score` clusters the stored voice fingerprints (fast.json) and compares with the truth: how many
voices were found (truth: the people on the system track, a person on two devices counting once)
and how many turns went to the right voice.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
SID = "20260914-140305-a1b2c3"


def setup_env(work: Path, models: str) -> None:
    os.environ["CG_SUPPORT_DIR"] = str(work / "support")
    os.environ["CG_STT_MODELS_DIR"] = models


def prep(work: Path, minutes: float, seed: int) -> None:
    import shutil
    from canongraph.calls import fastpass, recording as REC, stt, diarize
    import callquality_synth as C
    d = REC.root() / SID
    shutil.rmtree(d, ignore_errors=True)
    info = C.build_session(REC.root(), SID, minutes, work / "bank", seed=seed)
    (work / "truth.json").write_text(json.dumps(info))
    fp = fastpass.FastPass(d, 15)
    rec = stt.Recognizer()
    for t in REC.TRACKS:
        fp.advance_track(rec, t, final=True)
    dz, emb = diarize.Diarizer(threads=4), fastpass.Embedder(threads=4)
    while fp.advance_diarization(dz, emb, False):
        pass
    fp.advance_diarization(dz, emb, True)
    fp.final = True
    fp.save()
    print("windows", len(fp.windows), "voices", sum(len(w["voices"]) for w in fp.windows))


def redia(work: Path) -> None:
    """Redo only the voice windows over the kept speech (the words in fast.json stay)."""
    from canongraph.calls import fastpass, recording as REC, diarize
    fp = fastpass.FastPass.load(REC.root() / SID, 15)
    fp.windows, fp.dia_committed, fp.dia_failed = [], 0, None
    dz, emb = diarize.Diarizer(threads=4), fastpass.Embedder(threads=4)
    while fp.advance_diarization(dz, emb, False):
        pass
    fp.advance_diarization(dz, emb, True)
    fp.save()
    print("windows", len(fp.windows), "voices", sum(len(w["voices"]) for w in fp.windows))


def score(work: Path, legacy: bool, cap) -> dict:
    from canongraph.calls import fastpass, recording as REC
    truth = json.loads((work / "truth.json").read_text())
    fp = fastpass.FastPass.load(REC.root() / SID, 15)
    if legacy:
        fastpass.TINY_TALK_SHARE = 0.0
        ids, vecs, wts, talk = fp.voice_table()
        glob = fastpass.cluster_voices(ids, vecs, wts, fastpass.MERGE_SIM, tiny_s=-1.0)
        from canongraph.calls.diarize import Turn
        turns = sorted((Turn(float(a), float(b), int(glob[(wi, str(l))]))
                        for wi, w in enumerate(fp.windows) for a, b, l in w["turns"] if (wi, str(l)) in glob),
                       key=lambda r: r.start_s)
    else:
        turns = fp.turns(cap)
    sysu = [(w, a, b) for w, a, b, _t in truth["timeline"] if w != truth["me"]]
    got = []
    for w, a, b in sysu:
        ov = Counter()
        for tr in turns:
            if tr.start_s >= b:
                break
            o = min(b, tr.end_s) - max(a, tr.start_s)
            if o > 0:
                ov[tr.speaker] += o
        got.append((w, ov.most_common(1)[0][0] if ov else None))
    byc = {}
    for w, c in got:
        byc.setdefault(c, Counter())[w] += 1
    right = sum(max(cn.values()) for c, cn in byc.items() if c is not None)
    n_all = len({tr.speaker for tr in turns})
    secs = Counter()
    for tr in turns:
        secs[tr.speaker] += tr.end_s - tr.start_s
    truth_n = len({w for w, _a, _b in sysu})
    return {"truth_others": truth_n, "found_voices": n_all, "voices_over_10s": sum(1 for v in secs.values() if v >= 10),
            "utterances": len(got), "right": right, "accuracy": round(right / max(len(got), 1), 3),
            "clusters": {str(c): dict(cn) for c, cn in byc.items()}}


def e2e(work: Path) -> dict:
    """Stop -> call in a memory, over the work `prep` kept: the speaker count, the names the engine
    applied or suggested (from the calendar's invitees and what was said) against the truth."""
    import shutil
    from collections import Counter
    from canongraph import profile as P
    import canongraph.server as Srv
    from canongraph.calls import jobs, recording as REC, service as SV, sttmodels as M
    truth = json.loads((work / "truth.json").read_text())
    os.environ.update({"CANONGRAPH_HOME": str(work / "home"), "CG_INGEST_ROOTS": str(work),
                       "CG_CALL_QUEUE_DIR": str(work / "support" / "call-queue"), "CG_SPOTTER": "off"})
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY", "CG_TOKENS", "CG_AUTH_TOKEN"):
        os.environ.pop(v, None)
    shutil.rmtree(work / "home", ignore_errors=True)
    P.create_profile("calls", topology_src=str(Path(__file__).resolve().parents[1] / "canongraph/topologies/universal.yaml"))
    P.set_active_profile("calls")
    Srv._reset_backend()
    M.save_settings(enabled=True)
    REC.set_state(SID, "stopped")
    t0 = time.monotonic()
    out = REC.finish(Srv, SID)
    assert jobs.wait_idle(7200)
    j = jobs.get(out["job"]["id"])
    res = {"job_state": j["state"], "stop_to_ready_s": round(time.monotonic() - t0, 1)}
    if j["state"] != "done":
        res["error"] = j.get("error")
        return res
    got = SV.get_call(Srv, j["doc_id"], max_turns=100000)
    sp = SV.list_speakers(Srv, j["doc_id"])["speakers"]
    res["header_speakers"] = got.get("speakers")
    res["chips"] = len(sp)
    res["partial"] = got.get("partial")
    lines = got["lines"]
    names_ok = names_wrong = suggested_ok = 0
    detail = {}
    for r in sp:
        if r["label"] == truth["people"][truth["me"]]:
            continue
        c = Counter()
        for w, a, b, _t in truth["timeline"]:
            if w == truth["me"]:
                continue
            seg_ = [l for l in lines if l["speaker"] in (r["label"], r["name"]) and l["start_s"] is not None and abs(l["start_s"] - a) < 3.0]
            if seg_:
                c[w] += 1
        top = c.most_common(1)[0][0] if c else None
        want = truth["people"].get(top) if top else None
        sg = [x["name"] for x in r.get("suggestions") or []]
        detail[r["label"]] = {"name": r["name"], "truth": want, "suggestions": sg, "turns": r["turns"]}
        if r["name"]:
            names_ok += r["name"] == want
            names_wrong += r["name"] != want
        elif want in sg:
            suggested_ok += 1
    res.update(truth_people_incl_me=len(truth["people"]), names_applied_right=names_ok, names_applied_wrong=names_wrong,
               names_suggested_right=suggested_ok, labels=detail)
    return res


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=("prep", "score", "e2e", "redia"))
    ap.add_argument("--work", required=True)
    ap.add_argument("--minutes", type=float, default=30)
    ap.add_argument("--seed", type=int, default=11)
    ap.add_argument("--legacy", action="store_true")
    ap.add_argument("--cap", type=int, default=None)
    ap.add_argument("--models", default=str(Path.home() / "Library/Application Support/CanonGraph/models/call-transcription/v1"))
    a = ap.parse_args()
    w = Path(a.work)
    w.mkdir(parents=True, exist_ok=True)
    setup_env(w, a.models)
    if a.mode == "prep":
        prep(w, a.minutes, a.seed)
    elif a.mode == "redia":
        redia(w)
    elif a.mode == "e2e":
        print(json.dumps(e2e(w), indent=1))
    else:
        print(json.dumps(score(w, a.legacy, a.cap), indent=1))
