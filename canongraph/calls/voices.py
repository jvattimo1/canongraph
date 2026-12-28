"""Voice memory: a named voice is remembered, so the same person is recognised on the next call.

When a voice is NAMED (by the person, or by a confident cue from the conversation), its voice
fingerprint (the 192-number ERes2Net vector the call was already separated with; never audio) is
kept here against that name. On a later call each voice is compared with the remembered ones and
the closest, when plainly close, is SUGGESTED (or, very close and unambiguous, applied).

Local only, per memory, in the memory's own folder:  <data_dir>/voiceprints.json  (owner-only
file, 0600, like the rest of the memory: not encrypted beyond the disk's own encryption).

Always removable: `forget_person(name)` / `forget_all()` (Settings › Calls), and redacting or
forgetting a call removes the fingerprints that came from it (`forget_doc`, called by redact).
Renaming a voice back to its label removes the fingerprint that name gave (`drop`).
"""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

FILE = "voiceprints.json"
MAX_PRINTS = 6                  # per person: the newest few, so a voice that changes with a headset still matches
SUGGEST_SIM = 0.62              # cosine similarity at which a remembered voice is suggested
AUTO_SIM = 0.78                 # ... and at which it is applied (with AUTO_MARGIN over the next person)
AUTO_MARGIN = 0.12
_LOCK = threading.Lock()


def _path(S) -> Optional[Path]:
    try:
        dd = S._resolved().data_dir
    except Exception:  # noqa: BLE001
        return None
    return Path(dd) / FILE if dd else None


def _load(p: Optional[Path]) -> Dict[str, Any]:
    if p is None:
        return {"v": 1, "people": {}}
    try:
        obj = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(obj, dict) and isinstance(obj.get("people"), dict):
            return obj
    except (OSError, ValueError):
        pass
    return {"v": 1, "people": {}}


def _save(p: Path, obj: Dict[str, Any]) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    from ..private_fs import unique_tmp as _utmp
    tmp = _utmp(p)
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(json.dumps(obj, separators=(",", ":")))
    os.replace(tmp, p)
    try:
        os.chmod(p, 0o600)
    except OSError:
        pass


def _key(name: str) -> str:
    return " ".join(str(name).split()).casefold()


def _unit(v) -> np.ndarray:
    a = np.asarray(v, dtype=np.float32)
    return a / (np.linalg.norm(a) + 1e-9)


def add(S, name: str, emb: List[float], doc_id: str, label: str, source: str) -> bool:
    """Remember `emb` as the voice of `name` (from voice `label` of call `doc_id`)."""
    name = " ".join(str(name or "").split())[:120]
    p = _path(S)
    if not name or p is None or not emb:
        return False
    with _LOCK:
        obj = _load(p)
        row = obj["people"].setdefault(_key(name), {"name": name, "prints": []})
        row["name"] = name
        row["prints"] = [x for x in row["prints"] if not (x.get("doc_id") == doc_id and x.get("label") == label)]
        row["prints"].append({"emb": [round(float(v), 4) for v in emb], "doc_id": doc_id, "label": label,
                              "source": source, "at": int(time.time())})
        row["prints"] = row["prints"][-MAX_PRINTS:]
        _save(p, obj)
    return True


def drop(S, doc_id: str, label: str) -> int:
    """Forget the fingerprint that voice `label` of call `doc_id` gave (its name was taken back)."""
    return _remove(S, lambda x: x.get("doc_id") == doc_id and x.get("label") == label)


def forget_doc(S, doc_id: str) -> int:
    return _remove(S, lambda x: x.get("doc_id") == doc_id)


def forget_person(S, name: str) -> int:
    p = _path(S)
    if p is None:
        return 0
    with _LOCK:
        obj = _load(p)
        gone = obj["people"].pop(_key(name), None)
        if gone is not None:
            _save(p, obj)
    return len(gone["prints"]) if gone else 0


def forget_all(S) -> int:
    p = _path(S)
    if p is None:
        return 0
    with _LOCK:
        n = sum(len(r["prints"]) for r in _load(p)["people"].values())
        try:
            p.unlink()
        except OSError:
            pass
    return n


def _remove(S, pred) -> int:
    p = _path(S)
    if p is None or not p.exists():
        return 0
    n = 0
    with _LOCK:
        obj = _load(p)
        for k in list(obj["people"]):
            row = obj["people"][k]
            keep = [x for x in row["prints"] if not pred(x)]
            n += len(row["prints"]) - len(keep)
            if keep:
                row["prints"] = keep
            else:
                del obj["people"][k]
        if n:
            _save(p, obj)
    return n


def people(S) -> List[Dict[str, Any]]:
    """[{name, prints, last}] — what is remembered, never the fingerprints."""
    obj = _load(_path(S))
    return sorted(({"name": r["name"], "prints": len(r["prints"]),
                    "last": max((x.get("at") or 0 for x in r["prints"]), default=0)}
                   for r in obj["people"].values()), key=lambda r: r["name"].casefold())


def match(S, emb: List[float], exclude: Optional[set] = None) -> List[Dict[str, Any]]:
    """The remembered people this fingerprint resembles, closest first: [{name, sim}] (>= SUGGEST_SIM)."""
    obj = _load(_path(S))
    if not obj["people"] or not emb:
        return []
    q = _unit(emb)
    out = []
    for r in obj["people"].values():
        if exclude and r["name"] in exclude:
            continue
        sims = sorted((float(q @ _unit(x["emb"])) for x in r["prints"] if x.get("emb")), reverse=True)
        if not sims:
            continue
        # the best print, nudged by agreement of the next one (one lucky print is not a match)
        sim = sims[0] if len(sims) == 1 else 0.7 * sims[0] + 0.3 * sims[1]
        if sim >= SUGGEST_SIM:
            out.append({"name": r["name"], "sim": round(sim, 3)})
    out.sort(key=lambda r: -r["sim"])
    return out


def centroid(embs: List[List[float]], weights: Optional[List[float]] = None) -> List[float]:
    u = np.stack([_unit(e) for e in embs])
    w = np.asarray(weights if weights else [1.0] * len(embs), dtype=np.float32)[:, None]
    c = (u * w).sum(0)
    c = c / (np.linalg.norm(c) + 1e-9)
    return [round(float(v), 4) for v in c]


def suggest(S, voices: Dict[str, Dict[str, Any]], taken: Optional[set] = None) -> Dict[str, List[Dict[str, Any]]]:
    """{label: [{name, conf, why}]} from the remembered voices. `voices`: {label: {emb, ...}}.
    Confidence rises with similarity; the same person is never suggested for two labels (the
    closer voice keeps the name)."""
    rows: Dict[str, List[Dict[str, Any]]] = {}
    for label, v in (voices or {}).items():
        hits = match(S, v.get("emb") or [])
        if not hits:
            continue
        top = hits[0]
        margin = top["sim"] - (hits[1]["sim"] if len(hits) > 1 else 0.0)
        conf = 0.55 + 0.4 * min(1.0, (top["sim"] - SUGGEST_SIM) / (1.0 - SUGGEST_SIM))
        if top["sim"] >= AUTO_SIM and margin >= AUTO_MARGIN:
            conf = max(conf, 0.9)
        else:
            conf = min(conf, 0.84)
        rows[label] = [{"name": h["name"], "conf": round(conf - (0.0 if i == 0 else 0.15), 2),
                        "why": f"sounds like {h['name']} from an earlier call", "sim": h["sim"]}
                       for i, h in enumerate(hits[:3])]
    claimed: Dict[str, Tuple[str, float]] = {}
    for label, rs in rows.items():
        n, s = rs[0]["name"], rs[0].get("sim", 0)
        if n not in claimed or s > claimed[n][1]:
            claimed[n] = (label, s)
    for label, rs in list(rows.items()):
        rows[label] = [r for r in rs if claimed.get(r["name"], (label, 0))[0] == label]
        if not rows[label]:
            del rows[label]
    return rows
