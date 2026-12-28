"""The incremental ("fast") pass over a recorded call: do the transcription work WHILE the call runs,
keep it, and assemble it at Stop instead of transcribing everything again.

    per track, as chunks close:   [committed ............)[open piece ...)  frontier
                                  speech pieces that ended in a pause are SETTLED: decoded once
                                  with the same VAD + Parakeet as the final pass, kept for good.
                                  A piece still running at the frontier stays OPEN and is re-found
                                  (whole, from its first word) when the next chunk arrives, so no
                                  word is cut at a chunk edge and none is said twice.
    system track, in windows:     a few minutes at a time are separated into voices (the same
                                  pyannote + ERes2Net models); each local voice gets one fingerprint.
                                  At the end the fingerprints are clustered across windows, which
                                  only RE-LABELS turns — it never touches the words.

Everything is persisted (fast.json, atomic) after each step, so a crash costs at most the step in
flight. `FastPass.complete()` says whether the work covers the whole recording; if it does not
(live was off, the engine restarted with a model change, ...) the caller finishes the missing tail
here (`advance(final=True)`) or falls back to the old full re-transcription.
"""
from __future__ import annotations

import json
import logging
import math
import os
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from . import sttmodels as M
from ..private_fs import write_private

_log = logging.getLogger("canongraph")

SR = 16000
ALGO = 5                         # bump when settling/windowing changes: stored work is then ignored
FILE = "fast.json"
DIA_WINDOW_S = 90.0              # system-track diarization window
DIA_MIN_TAIL_S = 20.0            # a final tail shorter than this joins the previous window's voices
SAME_WINDOW_SIM = 0.8
EMB_MAX_S = 24.0                 # audio per voice that goes into one fingerprint
EMB_MIN_S = 0.8
TINY_TALK_S = float(os.getenv("CG_TINY_VOICE_S", "10"))   # a "voice" that speaks less than this in all is noise
TINY_TALK_SHARE = 0.015                                   # ... or less than this share of everything said
MERGE_SIM = float(os.getenv("CG_FAST_MERGE_SIM", "0.55"))   # cosine similarity: same person across windows
CAP_MERGE_FLOOR = 0.20   # the people-count ceiling never merges two voices whose cosine is below this (not measured on real audio)


def _write_json(path: Path, obj: Any) -> None:
    write_private(path, json.dumps(obj, separators=(",", ":")))


class Seg:
    """A settled stretch of speech: [start_s, end_s, text, [(word_start_s, word), ...]]."""
    __slots__ = ("start_s", "end_s", "text", "words")

    def __init__(self, start_s: float, end_s: float, text: str, words: List[Tuple[float, str]]):
        self.start_s, self.end_s, self.text, self.words = start_s, end_s, text, words

    def dump(self) -> list:
        return [round(self.start_s, 3), round(self.end_s, 3), self.text,
                [[round(t, 3), w] for t, w in self.words]]

    @staticmethod
    def load(r: list) -> "Seg":
        return Seg(float(r[0]), float(r[1]), str(r[2]), [(float(a), str(b)) for a, b in r[3]])


class _Run:
    """The live state of one track: its streaming VAD, the pieces found but not decoded yet, and a
    short window of recent audio to decode them from (never persisted; rebuilt from `committed`)."""

    def __init__(self, vad, start: int):
        self.vad = vad
        self.pending: List[Tuple[int, int]] = []
        self.fed_to = start               # absolute sample the VAD has been fed up to
        self.flushed = False
        self.buf = np.zeros(0, dtype=np.float32)
        self.buf_off = start

    def append(self, x: np.ndarray, at: int) -> None:
        self.buf = np.concatenate([self.buf, x]) if self.buf.size else x
        if self.buf.size == len(x):
            self.buf_off = at

    def slice(self, lo: int, hi: int) -> np.ndarray:
        return self.buf[lo - self.buf_off:hi - self.buf_off]

    def trim(self, keep_from: int) -> None:
        """Drop audio no pending piece (or its pad) can still need."""
        need = min([keep_from] + [a for a, _b in self.pending]) - int(0.5 * SR)
        drop = need - self.buf_off
        if drop > 0:
            self.buf = self.buf[drop:]
            self.buf_off += drop


class Track:
    def __init__(self, name: str):
        self.name = name
        self.committed = 0                       # samples: everything before is transcribed
        self.scanned = 0                         # samples the speech finder has been through
        self.segs: List[Seg] = []

    def dump(self) -> dict:
        return {"committed": self.committed, "scanned": self.scanned, "segs": [s.dump() for s in self.segs]}

    def load(self, o: dict) -> None:
        self.committed = int(o.get("committed") or 0)
        self.scanned = max(self.committed, int(o.get("scanned") or 0))
        self.segs = [Seg.load(r) for r in o.get("segs") or []]


class FastPass:
    def __init__(self, d: Path, chunk_secs: int):
        self.d = Path(d)
        self.per = int(chunk_secs) * SR
        self.chunk_secs = int(chunk_secs)
        self.tracks = {"mic": Track("mic"), "system": Track("system")}
        self.windows: List[dict] = []            # diarization windows (see _dia_window)
        self.dia_committed = 0                   # samples of the system track already separated
        self.final = False                       # the whole recording has been processed
        self.total = 0                           # samples in the recording when `final`
        self.dia_failed: Optional[str] = None
        self.lock = threading.RLock()
        self._runs: Dict[str, _Run] = {}

    # ── persistence ─────────────────────────────────────────────────────────────────────────
    def save(self) -> None:
        with self.lock:
            _write_json(self.d / FILE, {
                "algo": ALGO, "chunk_secs": self.chunk_secs, "model": M.VERSION,
                "tracks": {k: t.dump() for k, t in self.tracks.items()},
                "windows": self.windows, "dia_committed": self.dia_committed,
                "final": self.final, "total": self.total, "dia_failed": self.dia_failed})

    @classmethod
    def load(cls, d: Path, chunk_secs: int) -> "FastPass":
        fp = cls(d, chunk_secs)
        try:
            o = json.loads((Path(d) / FILE).read_text(encoding="utf-8"))
            if (o.get("algo") != ALGO or o.get("chunk_secs") != int(chunk_secs)
                    or o.get("model") != M.VERSION):
                return fp                        # made by other code or settings: start over
            for k, t in fp.tracks.items():
                t.load((o.get("tracks") or {}).get(k) or {})
            fp.windows = [w for w in o.get("windows") or [] if isinstance(w, dict)]
            fp.dia_committed = int(o.get("dia_committed") or 0)
            fp.final, fp.total = bool(o.get("final")), int(o.get("total") or 0)
            fp.dia_failed = o.get("dia_failed")
        except (OSError, ValueError, TypeError, KeyError, IndexError):
            return cls(d, chunk_secs)
        return fp

    # ── reading audio ───────────────────────────────────────────────────────────────────────
    def _listing(self, track: str):
        from .recording import chunks
        return chunks(self.d, track)

    def frontier(self, track: str, final: bool) -> int:
        """Samples of the track that are final on disk: closed chunks only, or (final) everything."""
        from .recording import read_pcm
        parts = self._listing(track)
        if final:
            if not parts:
                return 0
            i, p, _c = parts[-1]
            return (i - 1) * self.per + len(read_pcm(p))
        closed = [i for i, _p, c in parts if c]
        return max(closed) * self.per if closed else 0

    def read(self, track: str, lo: int, hi: int, final: bool) -> np.ndarray:
        """float32 samples [lo, hi) on the call clock (gaps silent)."""
        from .recording import read_pcm
        out = np.zeros(max(hi - lo, 0), dtype=np.float32)
        if hi <= lo:
            return out
        by = {i: p for i, p, c in self._listing(track) if c or final}
        for i in range(lo // self.per + 1, (hi - 1) // self.per + 2):
            p = by.get(i)
            if p is None:
                continue
            x = read_pcm(p)
            a = (i - 1) * self.per
            s, e = max(a, lo), min(a + len(x), hi)
            if e > s:
                out[s - lo:e - lo] = x[s - a:e - a]
        return out

    # ── the work ────────────────────────────────────────────────────────────────────────────
    def advance_track(self, rec, track: str, final: bool = False, cancel=None) -> bool:
        """Settle what the closed chunks of `track` allow. True when anything moved.

        One streaming VAD per track lives for the whole call (so its pieces are exactly the ones a
        single pass over the finished track finds); a piece is decoded once it is complete and its
        trailing pad of audio has arrived. `committed` is where the last decoded piece ended: after
        a crash the VAD restarts there (a silence), and voice windows are cut there."""
        from .stt import PAD_S
        t = self.tracks[track]
        run = self._runs.get(track)
        if run is None:
            run = self._runs[track] = _Run(rec.vad_run(t.committed), t.committed)
        front = self.frontier(track, final)
        if front > run.fed_to:
            x = self.read(track, run.fed_to, front, final)
            found = run.vad.feed(x, cancel)          # (a cancel raises before anything is consumed)
            run.append(x, run.fed_to)
            run.pending += found
            run.fed_to = front
            t.scanned = max(t.scanned, front)
        if final and not run.flushed:
            run.pending += run.vad.flush()
            run.flushed = True
        pad = int(PAD_S * SR)
        ready = [p for p in run.pending if final or run.fed_to >= p[1] + pad]
        if not ready:
            run.trim(t.committed)
            return False
        lo = max(0, ready[0][0] - pad)
        hi = min(run.fed_to, ready[-1][1] + pad)
        x = run.slice(lo, hi)
        segs = rec.decode_pieces(x, [(a - lo, b - lo) for a, b in ready], cancel)
        run.pending = [p for p in run.pending if p not in ready]   # only once decoded: a cancel loses nothing
        off = lo / SR
        for s in segs:
            t.segs.append(Seg(off + s.start_s, off + s.end_s, s.text, [(off + a, w) for a, w in s.words]))
        t.committed = max(t.committed, ready[-1][1])
        run.trim(t.committed)
        return True

    def advance_diarization(self, dz, emb, final: bool = False, cancel=None) -> bool:
        """Separate voices in the next window of the system track, up to where it is settled."""
        if self.dia_failed:
            return False
        t = self.tracks["system"]
        ready = self.frontier("system", final) if final else t.committed
        lo = self.dia_committed
        short = ready - lo < (DIA_MIN_TAIL_S if final else DIA_WINDOW_S) * SR
        if short and not (final and ready > lo):
            return False
        hi = ready
        if not short and ready - lo > 1.5 * DIA_WINDOW_S * SR:
            # catching up (no live work, a restart): still window by window, each cut where a spoken
            # piece ended (a silence), never one giant window the separation over-splits
            ends = [int(sg.end_s * SR) for sg in t.segs if lo + DIA_WINDOW_S * SR * 0.6 <= int(sg.end_s * SR) <= lo + DIA_WINDOW_S * SR]
            if ends:
                hi = max(ends)
        if short:                # a tail too short to tell voices apart on its own: the words keep
            self.dia_committed = hi          # the nearest voice (diarize.assign)
            return True
        x = self.read("system", lo, hi, final)
        if x.size < SR or float(np.abs(x).max(initial=0.0)) < 0.003:
            self.dia_committed = hi
            return True
        try:
            turns = dz.run(x, cancel, None)
            win = {"lo": lo / SR, "turns": [], "voices": {}}
            by: Dict[int, List[Any]] = {}
            for tr in turns:
                by.setdefault(tr.speaker, []).append(tr)
            for loc, trs in by.items():
                v = emb.voice(x, trs)
                if v is not None:
                    win["voices"][str(loc)] = v
            win["turns"] = [[round(lo / SR + tr.start_s, 3), round(lo / SR + tr.end_s, 3), tr.speaker]
                            for tr in turns if str(tr.speaker) in win["voices"]]
            self.windows.append(win)
        except Exception as e:  # noqa: BLE001 - voices are a bonus; the words stand without them
            from .stt import Cancelled
            if isinstance(e, Cancelled):
                raise
            _log.warning("speaker separation of a window failed: %s", type(e).__name__)
            self.dia_failed = type(e).__name__
            return False
        self.dia_committed = hi
        return True

    def ready_for_step(self) -> bool:
        """True when a closed chunk or a full voice window is waiting to be settled."""
        ahead = any(self.frontier(t, False) > self.tracks[t].scanned for t in self.tracks)
        return ahead or self.window_due()

    def window_due(self) -> bool:
        return (not self.dia_failed and
                self.tracks["system"].committed - self.dia_committed >= DIA_WINDOW_S * SR)

    def step(self, rec, voices: dict, cancel=None) -> None:
        """One round of live work: settle the closed chunks of both tracks, then one voice window
        if a full one is ready. `voices` holds the (lazily made) Diarizer/Embedder between rounds."""
        for t in self.tracks:
            self.advance_track(rec, t, False, cancel)
        if self.window_due():
            if "dz" not in voices:
                from .diarize import Diarizer
                voices["dz"], voices["emb"] = Diarizer(), Embedder()
            self.advance_diarization(voices["dz"], voices["emb"], False, cancel)

    def behind_s(self) -> float:
        """Seconds of audio, over both tracks, not yet settled (a tail plus whatever live missed)."""
        return sum(max(0, self.frontier(k, True) - self.tracks[k].scanned) for k in self.tracks) / SR

    # ── voices -> global labels ─────────────────────────────────────────────────────────────
    def voice_table(self):
        """(ids, fingerprints, weights, talk seconds) of every local voice of every window."""
        ids: List[Tuple[int, str]] = []
        vecs: List[np.ndarray] = []
        wts: List[float] = []
        talk: List[float] = []
        for wi, w in enumerate(self.windows):
            for loc, v in (w.get("voices") or {}).items():
                ids.append((wi, loc))
                vecs.append(np.asarray(v["emb"], dtype=np.float32))
                wts.append(float(v.get("secs") or 1.0))
                talk.append(float(v.get("talk") or v.get("secs") or 1.0))
        return ids, vecs, wts, talk

    def global_voices(self, cap: Optional[int] = None) -> Dict[Tuple[int, str], int]:
        ids, vecs, wts, talk = self.voice_table()
        return cluster_voices(ids, vecs, wts, MERGE_SIM, talk=talk, cap=cap)

    def prints(self, cap: Optional[int] = None) -> Dict[int, Dict[str, Any]]:
        """{global voice: {emb (centroid), secs, talk}} — what each voice sounds like, for voice memory."""
        from .voices import centroid
        ids, vecs, wts, talk = self.voice_table()
        glob = cluster_voices(ids, vecs, wts, MERGE_SIM, talk=talk, cap=cap)
        by: Dict[int, list] = {}
        for k, v, w, tk in zip(ids, vecs, wts, talk):
            by.setdefault(glob[k], []).append((v, w, tk))
        return {g: {"emb": centroid([list(v) for v, _w, _t in rows], [w for _v, w, _t in rows]),
                    "secs": round(sum(w for _v, w, _t in rows), 1), "talk": round(sum(t for _v, _w, t in rows), 1)}
                for g, rows in by.items()}

    def turns(self, cap: Optional[int] = None) -> list:
        """diarize.Turn rows with speakers numbered across windows (clustering only re-labels).
        `cap`: the most voices the other side can plausibly have (invitees), when known."""
        from .diarize import Turn
        glob = self.global_voices(cap)
        out = []
        for wi, w in enumerate(self.windows):
            for a, b, loc in w.get("turns") or []:
                g = glob.get((wi, str(loc)))
                if g is not None:
                    out.append(Turn(float(a), float(b), int(g)))
        out.sort(key=lambda r: r.start_s)
        return out


def cluster_voices(ids, vecs, weights, sim: float, talk=None, cap: Optional[int] = None,
                   tiny_s: Optional[float] = None) -> Dict[Tuple[int, str], int]:
    """Average-linkage agglomerative clustering of voice fingerprints by cosine similarity. Two
    voices of the SAME window merge only above SAME_WINDOW_SIM (the window already told them
    apart; a clustering that split one person in two is repaired, a close call is left alone)."""
    n = len(vecs)
    if n == 0:
        return {}
    u = np.stack([v / (np.linalg.norm(v) + 1e-9) for v in vecs])
    clusters: List[List[int]] = [[i] for i in range(n)]

    def link(a: List[int], b: List[int]) -> float:
        shared = bool({ids[i][0] for i in a} & {ids[j][0] for j in b})
        wa = np.array([weights[i] for i in a])[:, None]
        wb = np.array([weights[j] for j in b])[:, None]
        ca = (u[a] * wa).sum(0) / wa.sum()
        cb = (u[b] * wb).sum(0) / wb.sum()
        v = float(ca @ cb / (np.linalg.norm(ca) * np.linalg.norm(cb) + 1e-9))
        # two voices the window told apart merge only when they are plainly one voice
        return v if not shared or v >= SAME_WINDOW_SIM else -1.0

    while len(clusters) > 1:
        best, bi, bj = -2.0, -1, -1
        for i in range(len(clusters)):
            for j in range(i + 1, len(clusters)):
                s = link(clusters[i], clusters[j])
                if s > best:
                    best, bi, bj = s, i, j
        if best < sim:
            break
        clusters[bi] += clusters[bj]
        del clusters[bj]
    clusters = absorb_small(clusters, u, ids, weights, talk or weights, cap, tiny_s)
    # number clusters by first appearance in time (ids are in window order)
    clusters.sort(key=lambda c: min(c))
    return {ids[i]: k for k, c in enumerate(clusters) for i in c}


def _centroid(u: np.ndarray, members: List[int], weights) -> np.ndarray:
    w = np.array([weights[i] for i in members])[:, None]
    c = (u[members] * w).sum(0) / w.sum()
    return c / (np.linalg.norm(c) + 1e-9)


def absorb_small(clusters: List[List[int]], u: np.ndarray, ids, weights, talk, cap: Optional[int],
                 tiny_s: Optional[float] = None) -> List[List[int]]:
    """Over-splitting repair. A "voice" that speaks only a few seconds in the whole call (or a sliver
    of what was said) is almost always a fragment of a real voice (a cough, an overlap, a noisy
    fingerprint), not a person: it joins the nearest real voice. Then, when the number of people on
    the other side is known (`cap`: the invitees, with a little slack), the least-spoken voices
    join their nearest neighbour until that many remain. Never merges the last two clusters away
    when none is real (a call of only short remarks keeps its voices)."""
    if len(clusters) <= 1:
        return clusters
    tiny_s = TINY_TALK_S if tiny_s is None else tiny_s

    def secs(c):
        return sum(talk[i] for i in c)

    def nearest(c, pool):
        cc = _centroid(u, c, weights)
        best, bj = -2.0, None
        for j, o in enumerate(pool):
            if o is c:
                continue
            s_ = float(cc @ _centroid(u, o, weights))
            if s_ > best:
                best, bj = s_, j
        return bj

    total = sum(secs(c) for c in clusters) or 1.0
    if tiny_s > 0:                       # a short call has little talk in all: scale the floor down to it
        tiny_s = min(tiny_s, max(3.0, 0.05 * total))
    while len(clusters) > 1:
        small = [c for c in clusters if secs(c) < tiny_s or secs(c) / total < TINY_TALK_SHARE]
        real = [c for c in clusters if c not in small]
        if not small or not real:
            break
        c = min(small, key=secs)
        j = nearest(c, real)
        tgt = real[j] if j is not None else None
        if tgt is None:
            break
        tgt += c
        clusters = [x for x in clusters if x is not c]
    if cap is not None and cap >= 1:
        while len(clusters) > cap:
            # the invitee count is a candidate list, not proof: two plainly different voices stay
            # two. Each round the MOST ALIKE pair at or above the floor becomes one voice (the less
            # spoken joins the more spoken); when no pair is that alike, the rest stay apart.
            cents = [_centroid(u, c, weights) for c in clusters]
            best, pair = CAP_MERGE_FLOOR, None
            for a in range(len(clusters)):
                for b in range(a + 1, len(clusters)):
                    s_ = float(cents[a] @ cents[b])
                    if s_ >= best:
                        best, pair = s_, (a, b)
            if pair is None:
                break
            a, b = sorted(pair, key=lambda i: secs(clusters[i]))
            small = clusters[a]
            clusters[b] += small
            clusters = [x for x in clusters if x is not small]
    return clusters


class Embedder:
    """One ERes2Net fingerprint per voice of a window, from its longest turns."""

    def __init__(self, threads: int = 2) -> None:
        self._ex = None
        self.threads = threads

    def _load(self):
        if self._ex is not None:
            return
        import sherpa_onnx as so
        cfg = so.SpeakerEmbeddingExtractorConfig(model=M.path_of("embedding", "eres2net.onnx"),
                                                 num_threads=self.threads)
        self._ex = so.SpeakerEmbeddingExtractor(cfg)

    def close(self) -> None:
        self._ex = None

    def voice(self, x: np.ndarray, turns) -> Optional[dict]:
        self._load()
        spans = sorted(((tr.end_s - tr.start_s, tr.start_s, tr.end_s) for tr in turns), reverse=True)
        take, got = [], 0.0
        for dur, a, b in spans:
            if dur < 0.4:
                continue
            take.append((a, b)); got += dur
            if got >= EMB_MAX_S:
                break
        if got < EMB_MIN_S:
            return None
        audio = np.concatenate([x[int(a * SR):int(b * SR)] for a, b in sorted(take)])
        st = self._ex.create_stream()
        st.accept_waveform(SR, audio)
        st.input_finished()
        e = np.asarray(self._ex.compute(st), dtype=np.float32)
        talk = sum(tr.end_s - tr.start_s for tr in turns)
        return {"emb": [round(float(v), 5) for v in e], "secs": round(got, 1), "talk": round(talk, 1)}
