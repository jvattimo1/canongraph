"""How many people spoke: one count, used everywhere.

The count is the number of distinct VOICES that have words in the call (the microphone's person
counts once; an invitee who never spoke is not a speaker; a "voice" that is a fragment of another is
repaired in fastpass.cluster_voices / relabel_turns). The header, the job card, the call record and
the chips under it all read it from here, so they cannot disagree.
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional, Tuple

import numpy as np


def voice_count(labels: Iterable[str]) -> int:
    """Distinct non-empty speaker labels."""
    return len({str(x).strip() for x in labels if str(x or "").strip()})


def relabel_turns(x: np.ndarray, turns: list, emb, cap: Optional[int] = None):
    """The whole-track diarization (the fallback path) repaired the way the windowed one is: one
    fingerprint per voice, fragments absorbed into their nearest real voice, then `cap` (the people
    expected on the other side) enforced. -> (turns, {speaker_id: {emb, secs, talk}})."""
    from . import fastpass as F
    from .diarize import Turn
    by: Dict[int, list] = {}
    for t in turns:
        by.setdefault(t.speaker, []).append(t)
    idx = {spk: k for k, spk in enumerate(sorted(by))}
    ids: List[Tuple[int, str]] = []
    vecs: List[np.ndarray] = []
    wts: List[float] = []
    talk: List[float] = []
    for spk, trs in sorted(by.items()):
        v = emb.voice(x, trs)
        if v is None:                       # too little speech to fingerprint: it follows its neighbours
            continue
        ids.append((idx[spk], str(spk)))    # every voice its own "window": merging is by similarity alone
        vecs.append(np.asarray(v["emb"], dtype=np.float32))
        wts.append(float(v["secs"]))
        talk.append(float(v["talk"]))
    if len(ids) < 2:
        return turns, {}
    glob = F.cluster_voices(ids, vecs, wts, F.MERGE_SIM, talk=talk, cap=cap)
    mapped = [glob.get((idx[t.speaker], str(t.speaker))) for t in turns]
    last = None
    for i, g in enumerate(mapped):          # a fragment too short to fingerprint takes the voice before it
        if g is None:
            mapped[i] = last
        else:
            last = g
    nxt = next((g for g in mapped if g is not None), 0)
    out = [Turn(t.start_s, t.end_s, int(g if g is not None else nxt)) for t, g in zip(turns, mapped)]
    prints: Dict[int, Dict[str, Any]] = {}
    for key, v, w, tk in zip(ids, vecs, wts, talk):
        g = glob[key]
        prints.setdefault(g, {"vecs": [], "w": [], "talk": 0.0})
        prints[g]["vecs"].append(v)
        prints[g]["w"].append(w)
        prints[g]["talk"] += tk
    from .voices import centroid
    return out, {g: {"emb": centroid([list(v) for v in p["vecs"]], p["w"]), "secs": round(sum(p["w"]), 1),
                     "talk": round(p["talk"], 1)} for g, p in prints.items()}
