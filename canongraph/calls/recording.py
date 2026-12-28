"""Live call recording (calls2b), the engine's side: settings, the near-live transcript, and the
whole call after stop.

The desktop shell (desktop/src-tauri/src/recorder/) captures the call as two tracks of 15-second
16 kHz WAV chunks in a session folder:

    <support>/recordings/<id>/session.json   title, memory, layout, the person's name, consent, attendees
                              notes.json     notes typed during the call ({id, at_s, text})
                              mic/000001.wav …     the microphone  — the person ("me")
                              system/000001.wav …  what the Mac played — the other participants
                              live.json      written HERE: the near-live transcript

Chunk k of a track starts at (k-1) x chunk_secs on the call clock (the shell keeps both tracks on
that clock), so a chunk's place in time is its number.

DURING THE CALL (`live_sync`): a worker transcribes each newly closed chunk with the same speech
model as a recording (stt.Recognizer: VAD + Parakeet), no speaker separation — the mic is the
person, the Mac's sound is "Others" — and keeps the result in live.json. A chunk is 15 s, so the
transcript trails the call by 15-25 s. Only while the app keeps asking (the Calls tab polls), and
only when the models are installed and memory allows.

AFTER STOP (`finish`): the session becomes a transcription job (jobs.submit_session): both tracks in
full, the Mac's sound separated into voices (diarization), the person's own echo removed (see
`drop_echo`), notes attached; imported into the chosen memory as a call through the same path as any
recording (audio_transcript JSON -> ingest_file). Audio is deleted afterwards unless the person keeps
it. Nothing here touches the network.
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import threading
import time
import wave
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from . import sttmodels as M
from ..private_fs import write_private

_log = logging.getLogger("canongraph")

SESSION_RX = re.compile(r"^\d{8}-\d{6}-[0-9a-f]{6}$")
TRACKS = ("mic", "system")
SR = 16000
SEPARATION_TAIL = 1_000_000   # speaker id of the words after a separation that stopped part-way (no voice print)
LAYOUTS = ("auto", "management", "expert", "customer", "internal")


class RecordingError(Exception):
    def __init__(self, message: str, code: str):
        super().__init__(message)
        self.code = code


# ── settings (global: they are about this Mac, not one memory) ─────────────────────────────

SETTINGS_FILE = "call-recording.json"
DEFAULTS: Dict[str, Any] = {
    "enabled": False,            # recording is OFF until the person turns it on
    "consent_ack_at": None,      # when they read the first-use notice (epoch seconds)
    "user_name": "",             # how the microphone track is labelled ("Me" when empty)
    "live_transcript": True,     # transcribe chunks while the call runs
    "shortcut": True,            # ⌃⌥⌘R starts / stops (registered only while enabled)
    "calendar": False,           # "meeting starting — record?" from the Mac's calendar (opt-in)
    "mic_offer": True,           # "on a call — record?" when another app holds the microphone
    "floating_bar": True,        # cg212: the small bar above other windows while recording
    "mute_shortcut": False,      # cg212: ⌃⌥⌘M mutes / unmutes the person's side (off by default)
    # cg279: who writes a call's summary, for the whole app: None = never chosen (the default model of
    # this Mac: calls/summary.py `writer_state`), "rules" = the built-in summary, or a provider id
    "summary_writer": None,
    # cg279: the person paused the background catch-up that writes the summaries of calls that still
    # have only the built-in one
    "summary_catchup_paused": False,
    # cg279: how a person who turned calls not yet filed OFF before there was one choice is kept off (set
    # by the migration in calls/summary.py, cleared by the person)
    "unfiled_no_model": None,
    # LEGACY (before cg279): the Mac-wide allowance and the switch for calls not yet filed. Nothing sets
    # them now; they stay in the file so the migration can tell who had written summaries on
    "summary_engine": "rules",
    "unfiled_summaries": False,
    # cg308: summaries are written by the provider's capable model ("sonnet" = Best, the default); "haiku" is
    # the person's own choice of Faster. A value stored before cg308 that named the small model is moved to
    # Best ONCE (`summary_model_migrated` records that it ran, so a later choice of Faster is kept).
    "summary_model": "sonnet",
    "summary_model_migrated": False,
    "summary_budget_usd": 0.50,  # hard cap per CALL to the model (Claude Code --max-budget-usd); was 0.25
}
OLD_BUDGET_USD = 0.25            # the default before cg308: a stored value of exactly this is the old default
_SLOCK = threading.RLock()


def _settings_path() -> Path:
    return M.support_dir() / SETTINGS_FILE


def settings() -> Dict[str, Any]:
    out = dict(DEFAULTS)
    raw = None
    try:
        raw = json.loads(_settings_path().read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            for k, v in raw.items():
                if k in out and _valid(k, v):
                    out[k] = v
    except (OSError, ValueError):
        pass
    if not out["summary_model_migrated"]:
        out = _migrated(out, raw if isinstance(raw, dict) else None)
    out["keep_audio"] = M.settings()["keep_audio"]
    return out


def _migrated(out: Dict[str, Any], raw: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """cg308: the one-time move of a stored small model to Best, and of the old default cap to the new one.
    Applied to what is read at once, and written to the file (with the flag) so it runs once: a person who
    then picks Faster keeps it. A Mac with no settings file has nothing to move."""
    from .. import providers
    out = dict(out)
    if providers.tier_of(out["summary_model"]) == "fast":
        out["summary_model"] = DEFAULTS["summary_model"]
    if out["summary_budget_usd"] == OLD_BUDGET_USD:
        out["summary_budget_usd"] = DEFAULTS["summary_budget_usd"]
    out["summary_model_migrated"] = True
    if raw is not None:
        with _SLOCK:
            try:
                keep = dict(raw)
                keep.update(summary_model=out["summary_model"], summary_budget_usd=out["summary_budget_usd"],
                            summary_model_migrated=True)
                write_private(_settings_path(), json.dumps(keep))
            except OSError:
                pass
    return out


def _valid(k: str, v: Any) -> bool:
    if k in ("enabled", "summary_model_migrated", "unfiled_summaries", "summary_catchup_paused", "live_transcript", "shortcut", "calendar", "mic_offer", "floating_bar", "mute_shortcut"):
        return isinstance(v, bool)
    if k == "consent_ack_at":
        return v is None or (isinstance(v, (int, float)) and not isinstance(v, bool))
    if k == "user_name":
        return isinstance(v, str) and len(v) <= 80 and "\n" not in v
    if k == "summary_writer":
        return v is None or v == "rules" or (isinstance(v, str) and v in ("claude-code", "codex", "local", "command"))
    if k == "unfiled_no_model":
        return v is None or isinstance(v, bool)
    if k == "summary_engine":
        return v == "rules" or (isinstance(v, str) and v in ("claude", "claude-code", "codex", "local", "command"))
    if k == "summary_model":
        return isinstance(v, str) and bool(re.fullmatch(r"[a-z0-9.\-]{2,40}", v))
    if k == "summary_budget_usd":
        return isinstance(v, (int, float)) and not isinstance(v, bool) and 0.01 <= v <= 2.0
    return False


def save_settings(**changes) -> Dict[str, Any]:
    """Apply the valid changes; `keep_audio` goes to the transcription settings it shares."""
    with _SLOCK:
        cur = {k: v for k, v in settings().items() if k in DEFAULTS}
        bad = []
        for k, v in changes.items():
            if k == "keep_audio":
                if isinstance(v, bool):
                    M.save_settings(keep_audio=v)
                continue
            if k in DEFAULTS and _valid(k, v):
                if k == "summary_writer":
                    cur[k] = v
                else:
                    cur[k] = ("claude" if v == "claude-code" else v.strip()) if isinstance(v, str) else v
            else:
                bad.append(k)
        if bad:
            raise RecordingError(f"not a valid setting: {', '.join(sorted(bad))}", "bad_setting")
        write_private(_settings_path(), json.dumps(cur))
    return settings()


# ── session folders ─────────────────────────────────────────────────────────────────────────

def root() -> Path:
    return M.support_dir() / "recordings"


def session_dir(sid: str) -> Path:
    """The folder of a session; only an id the shell could have made is accepted."""
    if not isinstance(sid, str) or not SESSION_RX.match(sid):
        raise RecordingError("not a recording id", "bad_session")
    d = root() / sid
    if not (d / "session.json").is_file():
        raise RecordingError("that recording is no longer on this Mac", "no_session")
    return d


def manifest(sid: str) -> Dict[str, Any]:
    d = session_dir(sid)
    try:
        m = json.loads((d / "session.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise RecordingError("the recording's record could not be read", "bad_session")
    if not isinstance(m, dict):
        raise RecordingError("the recording's record could not be read", "bad_session")
    return m


# One writer at a time per process: the request thread (finish) and the transcription worker
# both rewrite session.json through the same temporary file, and a state change is a
# read-modify-write.
_MLOCK = threading.RLock()


def _write_json(path: Path, obj: Any, durable: bool = False) -> None:
    with _MLOCK:
        write_private(path, json.dumps(obj), durable=durable)


def set_state(sid: str, state: str, **extra) -> None:
    with _MLOCK:                       # the folder is checked under the lock discard removes it under: no folder comes back
        d = session_dir(sid)
        m = manifest(sid)
        m["state"] = state
        m.update(extra)
        _write_json(d / "session.json", m, durable=True)


def release_if_job_over(sid: str, jid: str) -> None:
    """A recorded call whose job ended without a saved call goes back to the finish-or-discard list,
    but only if that job is still over when this runs: a Retry that landed in between keeps it
    submitted. The session lock is taken before the job lock (retry does the same)."""
    from . import jobs
    with _MLOCK:
        try:
            m = manifest(sid)
        except RecordingError:
            return
        if m.get("state") != "submitted" or m.get("job_id") not in (jid, None):
            return
        if not jobs.job_is_active(jid):         # read under the job lock (here, or in the shared file)
            set_state(sid, "stopped")


def notes_of(sid: str) -> List[Dict[str, Any]]:
    try:
        rows = json.loads((session_dir(sid) / "notes.json").read_text(encoding="utf-8"))
    except (OSError, ValueError, RecordingError):
        return []
    out = []
    for r in rows if isinstance(rows, list) else []:
        if isinstance(r, dict) and isinstance(r.get("text"), str) and r["text"].strip():
            at = r.get("at_s")
            out.append({"at_s": float(at) if isinstance(at, (int, float)) else None,
                        "text": " ".join(r["text"].split())[:2000]})
    out.sort(key=lambda r: (r["at_s"] is None, r["at_s"] or 0))
    return out


def chunks(d: Path, track: str) -> List[Tuple[int, Path, bool]]:
    """(index, path, closed) of a track's chunks in order; `.part` = still being written."""
    out = []
    td = d / track
    if not td.is_dir():
        return out
    for p in td.iterdir():
        name = p.name
        closed = name.endswith(".wav")
        stem = name[:-4] if closed else name[:-9] if name.endswith(".wav.part") else None
        if stem and stem.isdigit():
            out.append((int(stem), p, closed))
    out.sort()
    return out


def read_pcm(path: Path) -> np.ndarray:
    """float32 samples of one chunk. A `.part` (or a WAV whose header lags) is read from its bytes."""
    try:
        raw = path.read_bytes()
    except OSError:
        return np.zeros(0, dtype=np.float32)
    if len(raw) <= 44 or raw[:4] != b"RIFF":
        return np.zeros(0, dtype=np.float32)
    body = raw[44:]
    body = body[:len(body) // 2 * 2]
    return np.frombuffer(body, dtype="<i2").astype(np.float32) / 32768.0


def load_track(d: Path, track: str, chunk_secs: int) -> np.ndarray:
    """A whole track on the call clock: chunk k placed at (k-1) x chunk_secs, gaps silent."""
    parts = chunks(d, track)
    if not parts:
        return np.zeros(0, dtype=np.float32)
    per = int(chunk_secs) * SR
    last_idx = parts[-1][0]
    pcm = {i: read_pcm(p) for i, p, _c in parts}
    total = (last_idx - 1) * per + len(pcm[last_idx])
    out = np.zeros(max(total, 0), dtype=np.float32)
    for i, x in pcm.items():
        a = (i - 1) * per
        n = min(len(x), per if i != last_idx else len(x), len(out) - a)
        if n > 0:
            out[a:a + n] = x[:n]
    return out


def pending_sessions() -> List[Dict[str, Any]]:
    """Sessions stopped or interrupted that were never handed over (the shell repairs crashed ones
    when it starts; this only lists)."""
    from . import jobs
    out = []
    try:
        entries = list(root().iterdir())
    except OSError:
        return out
    for d in entries:
        if not SESSION_RX.match(d.name):
            continue
        try:
            m = json.loads((d / "session.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(m, dict) and (m.get("state") in ("stopped", "interrupted") or (
                m.get("state") == "submitted" and not jobs.job_is_active(m.get("job_id")))):   # its job is gone or over
            out.append({k: m.get(k) for k in ("id", "title", "memory", "state", "duration_s",
                                               "local_date", "started_at")})
            if out[-1]["state"] == "submitted":
                out[-1]["state"] = "stopped"          # the page and the shell know two states here
    out.sort(key=lambda r: r["id"] or "", reverse=True)
    return out


LIVE_FRESH_S = 300          # a "recording" session with no audio written for this long is stale
PAUSED_FRESH_S = 2 * 3600   # a paused one that nobody touched for this long is stale


def call_in_progress(now: Optional[float] = None) -> bool:
    """A call is being recorded on this Mac right now (or is paused), or a recording's transcript is
    being made. Background work that can wait asks this first (Reading's automatic run): it leans
    on the same memory and processor, and a call cannot be recorded a second time. A session left
    in "recording" by a crash does not count: its audio must still be growing."""
    now = time.time() if now is None else now
    try:
        entries = sorted((d for d in root().iterdir() if SESSION_RX.match(d.name)),
                         key=lambda d: d.name, reverse=True)[:6]      # ids start with date and time
    except OSError:
        entries = []
    for d in entries:
        try:
            m = json.loads((d / "session.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        state = m.get("state") if isinstance(m, dict) else None
        try:
            if state == "recording":
                newest = max((p.stat().st_mtime for p in (d / "mic").iterdir()), default=0.0)
                if now - newest <= LIVE_FRESH_S:
                    return True
            elif state == "paused" and now - (d / "session.json").stat().st_mtime <= PAUSED_FRESH_S:
                return True
        except OSError:
            continue
    try:
        from . import jobs
        return any(j.get("state") in jobs.ACTIVE for j in jobs.jobs())
    except Exception:  # noqa: BLE001 - an unreadable queue never holds other work back
        return False


def discard(sid: str) -> bool:
    from . import jobs
    d = session_dir(sid)
    m = manifest(sid)
    if m.get("state") in ("recording", "paused"):
        raise RecordingError("stop the recording first", "still_recording")
    if jobs.job_is_active(m.get("job_id")):
        raise RecordingError("this recording is being transcribed - cancel that first", "busy")
    _FASTPASS.pop(sid, None)
    _stop_live(sid)
    with _MLOCK:
        if jobs.job_is_active(manifest(sid).get("job_id")):     # a retry landed while the live pass was stopping
            raise RecordingError("this recording is being transcribed - cancel that first", "busy")
        shutil.rmtree(d, ignore_errors=True)
    return True


# ── echo: my words heard back through the speakers ───────────────────────────────────────────

_WORD = re.compile(r"[a-z0-9']+")
ECHO_MIN_WORDS, ECHO_MIN_CONTENT = 5, 3
_FILLER = frozenset("a an the and or but so to of in on at is are was be it we you i yes yeah yep no okay ok right sure thanks thank agreed".split())


def _words(t: str) -> List[str]:
    return _WORD.findall((t or "").lower())


def is_echo(mic_text: str, mic_start: float, mic_end: float,
            system: List[Tuple[float, float, str]], slack: float = 2.0, share: float = 0.6,
            sound=None) -> bool:
    """True when what the mic heard is (mostly) what the Mac played at that moment — the other side
    coming out of the speakers into the microphone, not the person speaking.

    By the words: most of them are words the other side said then. By the sound (`sound`, an
    `echo.Sound` of the recording, when its audio is there): most of the microphone's energy is the
    Mac's own sound. The words alone miss an echo that was transcribed differently from the clean
    copy, which is the usual case with laptop speakers."""
    mine = _words(mic_text)
    if not mine:
        return False
    near = set()
    for a, b, t in system:
        if a <= mic_end + slack and b >= mic_start - slack:
            near.update(_words(t))
    words = sum(1 for w in mine if w in near) / len(mine) if near else 0.0
    # a short line made of words the other side just said ("yes, agreed") is the person answering as
    # often as an echo: by the words alone only a line of some substance is called an echo
    if words >= share and len(mine) >= ECHO_MIN_WORDS and sum(1 for w in mine if w not in _FILLER) >= ECHO_MIN_CONTENT:
        return True
    if sound is None:
        return False
    from . import echo as E
    try:
        heard = sound.share(mic_start, mic_end)
    except (OSError, ValueError, FloatingPointError):     # unreadable audio: the words decide
        heard = None
    if heard is None:
        return False
    return heard >= E.ECHO_SHARE or (heard >= E.ECHO_SHARE_WITH_WORDS and words >= E.WORDS_WITH_SOUND)


def drop_echo(mic: list, system: list, sound=None) -> list:
    """The mic segments that are not echoes of the system track (Segment-like: start_s/end_s/text)."""
    sys_rows = [(s.start_s or 0.0, s.end_s or s.start_s or 0.0, s.text) for s in system]
    return [m for m in mic
            if not is_echo(m.text, m.start_s or 0.0, m.end_s or m.start_s or 0.0, sys_rows, sound=sound)]


def _sound_of(sid: str, m: Dict[str, Any]):
    """The recording's audio for the echo check, or None when it cannot be read."""
    try:
        from . import echo as E
        d = root() / sid
        if (d / "mic").is_dir() and (d / "system").is_dir():
            return E.Sound(d, int(m.get("chunk_secs") or 15))
    except (OSError, ValueError, TypeError):
        pass
    return None


# ── during the call: the near-live transcript ────────────────────────────────────────────────

class _Live:
    def __init__(self, sid: str):
        self.sid = sid
        self.lock = threading.Lock()
        self.done: Dict[str, int] = {"mic": 0, "system": 0}   # highest chunk index transcribed
        self.segments: List[Dict[str, Any]] = []
        self.state = "starting"        # starting | running | waiting_memory | unavailable | off | ended
        self.note: Optional[str] = None
        self.last_ask = time.monotonic()
        self.stop = threading.Event()
        self.thread: Optional[threading.Thread] = None


_LIVE: Dict[str, _Live] = {}
_FASTPASS: Dict[str, Any] = {}         # the live pass's in-memory state, handed to the job at Stop
_LLOCK = threading.Lock()
IDLE_STOP_S = 45.0                     # nobody asked for this long: the worker goes away


def _live_file(sid: str) -> Path:
    return root() / sid / "live.json"


def _load_live(lv: _Live) -> None:
    try:
        obj = json.loads(_live_file(lv.sid).read_text(encoding="utf-8"))
        lv.done = {k: int((obj.get("done") or {}).get(k, 0)) for k in TRACKS}
        lv.segments = [s for s in obj.get("segments") or [] if isinstance(s, dict)]
    except (OSError, ValueError, TypeError):
        pass


def _save_live(lv: _Live) -> None:
    try:
        _write_json(_live_file(lv.sid), {"done": lv.done, "segments": lv.segments})
    except OSError:
        _log.debug("could not save the live transcript", exc_info=True)


def _public_live(lv: _Live, m: Dict[str, Any]) -> Dict[str, Any]:
    with lv.lock:
        segs = sorted(lv.segments, key=lambda s: (s["start_s"], s["track"]))
        state, note = lv.state, lv.note
        done = dict(lv.done)
    closed = {t: sum(1 for _i, _p, c in chunks(root() / lv.sid, t) if c) for t in TRACKS}
    return {"session": lv.sid, "state": state, "note": note, "segments": segs[-400:],
            "segments_total": len(segs), "behind_chunks": sum(max(0, closed[t] - done[t]) for t in TRACKS),
            "chunk_secs": m.get("chunk_secs", 15)}


def muted_spans(m: Dict[str, Any]) -> List[Tuple[float, float]]:
    """cg212: the stretches (call seconds) in which the person muted their side in CanonGraph; an open
    span runs to the end. The microphone track is digital silence there."""
    out: List[Tuple[float, float]] = []
    for sp in (m.get("mic_muted") or []):
        try:
            a = float(sp["from_s"])
            b = sp.get("to_s")
            out.append((a, float(b) if b is not None else float("inf")))
        except (KeyError, TypeError, ValueError):
            continue
    return out


def drop_muted(segs: list, m: Dict[str, Any]) -> list:
    """cg212: microphone segments wholly inside a muted span are not the person speaking (silence
    can be 'heard' as words): drop them, so no 'Me' lines come from silence."""
    spans = muted_spans(m)
    if not spans:
        return segs
    return [s for s in segs
            if not any(s.start_s >= a - 0.05 and s.end_s <= b + 0.05 for a, b in spans)]


def _display(fp, m: Dict[str, Any], sound=None) -> List[Dict[str, Any]]:
    """The live transcript rows from the settled segments (the person's echo of the speakers removed)."""
    import bisect
    who = m.get("user_name") or "Me"
    sysr = [(s.start_s, s.end_s, s.text) for s in fp.tracks["system"].segs]
    starts = [r[0] for r in sysr]
    rows = [{"track": "system", "speaker": "Others", "start_s": round(a, 2), "end_s": round(b, 2),
             "text": t} for a, b, t in sysr]
    for s in drop_muted(list(fp.tracks["mic"].segs), m):
        lo, hi = bisect.bisect_left(starts, s.start_s - 40.0), bisect.bisect_right(starts, s.end_s + 3.0)
        if not is_echo(s.text, s.start_s, s.end_s, sysr[lo:hi], sound=sound):
            rows.append({"track": "mic", "speaker": who, "start_s": round(s.start_s, 2),
                         "end_s": round(s.end_s, 2), "text": s.text})
    rows.sort(key=lambda r: (r["start_s"], r["track"]))
    return rows


def _live_loop(lv: _Live) -> None:
    """Settle the words of each closed chunk, and the voices window by window, keeping all of it
    (fastpass.py) so Stop only has a tail left to do."""
    from . import fastpass, stt
    from .. import bgpriority
    try:
        bgpriority.mark()
    except Exception:  # noqa: BLE001
        pass
    stt.set_qos("utility")
    rec = fp = snd = None
    voices: Dict[str, Any] = {}
    try:
        while not lv.stop.is_set():
            try:
                m = manifest(lv.sid)
            except RecordingError:
                break
            live_states = ("recording", "paused")
            recording_now = m.get("state") in live_states
            # nobody asking is fine WHILE the call runs (the work is for Stop); afterwards it stops
            if not recording_now and time.monotonic() - lv.last_ask > IDLE_STOP_S:
                break
            if not settings()["live_transcript"]:
                lv.state = "off"
                break
            if not stt.Recognizer.available():
                lv.state, lv.note = "unavailable", ("turn on call transcription in Settings to see "
                                                    "the transcript while you record")
                break
            d = root() / lv.sid
            if fp is None:
                fp = _FASTPASS.get(lv.sid) or fastpass.FastPass.load(d, int(m.get("chunk_secs") or 15))
                _FASTPASS[lv.sid] = fp
            if not fp.ready_for_step():
                if not recording_now:
                    lv.state = "ended"
                    break
                lv.state = "running" if rec is not None else lv.state
                lv.stop.wait(1.5)
                continue
            if rec is None:
                mem = M.memory_check()
                if not mem["ok"]:
                    lv.state = "waiting_memory"
                    lv.note = (f"the live transcript waits for memory ({mem['available_gb']} GB free); "
                               "the full transcript is made after the call")
                    lv.stop.wait(10)
                    continue
                rec = stt.Recognizer()
            lv.state, lv.note = "running", None
            try:
                fp.step(rec, voices, lv.stop)
            except stt.Cancelled:
                break
            except Exception as e:  # noqa: BLE001 - one bad step never ends the live transcript
                _log.warning("live transcription step failed: %s", type(e).__name__)
                lv.stop.wait(2.0)
                continue
            if snd is None:
                snd = _sound_of(lv.sid, m)
            rows = _display(fp, m, snd)
            with lv.lock:
                lv.segments = rows
                for t in TRACKS:
                    lv.done[t] = fp.frontier(t, False) // fp.per
            try:
                fp.save()
            except OSError:
                _log.debug("could not save the fast pass", exc_info=True)
            _save_live(lv)
    finally:
        if rec is not None:
            rec.close()
        for v in voices.values():
            v.close()
        if lv.state not in ("unavailable", "off", "waiting_memory"):
            lv.state = "ended" if lv.state != "starting" else "idle"
        with _LLOCK:
            if _LIVE.get(lv.sid) is lv:
                lv.thread = None


def live_sync(sid: str) -> Dict[str, Any]:
    """The live transcript so far; (re)starts the worker while the call is being recorded."""
    m = manifest(sid)
    with _LLOCK:
        lv = _LIVE.get(sid)
        if lv is None:
            lv = _Live(sid)
            _load_live(lv)
            _LIVE[sid] = lv
        lv.last_ask = time.monotonic()
        recording = m.get("state") in ("recording", "paused")
        if recording and lv.thread is None and not lv.stop.is_set():
            lv.state = "starting"
            lv.thread = threading.Thread(target=_live_loop, args=(lv,), name="cg-live-stt", daemon=True)
            lv.thread.start()
    return _public_live(lv, m)


# ── the engine drives the live pass itself ────────────────────────────────────────────────────
# The app used to start the live worker by polling /recording/live; an app that never polled (a
# closed window, a crashed webview, an agent starting the recording) left every chunk for Stop.
# The engine now looks at the recordings folder itself, so the work is done DURING the call and Stop
# is fast whoever is watching.

WATCH_EVERY_S = float(os.getenv("CG_LIVE_WATCH_S", "3"))
_WATCH: Dict[str, Any] = {"thread": None, "stop": threading.Event()}


def watch_once() -> List[str]:
    """Start the live worker of every session being recorded that has none. Returns the ids started."""
    started: List[str] = []
    if not settings()["live_transcript"]:
        return started
    try:
        entries = list(root().iterdir())
    except OSError:
        return started
    for d in entries:
        if not SESSION_RX.match(d.name):
            continue
        try:
            m = json.loads((d / "session.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(m, dict) or m.get("state") not in ("recording", "paused"):
            continue
        with _LLOCK:
            lv = _LIVE.get(d.name)
            busy = lv is not None and (lv.thread is not None or lv.stop.is_set()
                                       or lv.state in ("unavailable", "off"))
        if busy:
            continue
        try:
            live_sync(d.name)
            started.append(d.name)
        except RecordingError:
            pass
    return started


def _watch_loop() -> None:
    stop: threading.Event = _WATCH["stop"]
    while not stop.is_set():
        try:
            watch_once()
        except Exception:  # noqa: BLE001 - the watcher never dies of one bad folder
            _log.debug("live watch step failed", exc_info=True)
        stop.wait(WATCH_EVERY_S)


def start_watcher() -> bool:
    """Start the folder watcher (idempotent). False when it was already running."""
    with _LLOCK:
        th = _WATCH.get("thread")
        if th is not None and th.is_alive():
            return False
        _WATCH["stop"] = threading.Event()
        _WATCH["thread"] = threading.Thread(target=_watch_loop, name="cg-live-watch", daemon=True)
        _WATCH["thread"].start()
    return True


def stop_watcher() -> None:
    _WATCH["stop"].set()
    th = _WATCH.get("thread")
    if th is not None:
        th.join(5)
    _WATCH["thread"] = None


def _stop_live(sid: str, wait: float = 30.0) -> None:
    with _LLOCK:
        lv = _LIVE.pop(sid, None)
    if lv is None:
        return
    lv.stop.set()
    th = lv.thread
    if th is not None:
        th.join(wait)


# ── after stop ───────────────────────────────────────────────────────────────────────────────

def finish(S, sid: str, title: Optional[str] = None, memory: Optional[str] = None,
           layout: Optional[str] = None, keep_audio: Optional[bool] = None,
           unsorted: Optional[bool] = None) -> Dict[str, Any]:
    """Hand a stopped recording to the transcription queue. Idempotent: a session already handed
    over answers with its job. `unsorted` (cg154; else the session's own `unsorted` flag): into no
    project — transcribed, then kept until the person files it."""
    from . import jobs
    m = manifest(sid)
    if m.get("state") in ("recording", "paused"):
        raise RecordingError("the recording is still running — stop it first", "still_recording")
    if m.get("job_id") and (m.get("state") == "to_sort" or (
            m.get("state") == "submitted" and jobs.job_is_active(m["job_id"]))):
        j = jobs.get_any(m["job_id"])           # waiting to be filed, or its job is running: nothing to queue
        if j:
            return {"job": j, "session": sid}
    if not M.settings()["enabled"] or not M.is_installed():
        raise RecordingError("call transcription is off — turn it on in Settings to transcribe this "
                             "recording (it stays on this Mac until you do)", "transcription_off")
    changes: Dict[str, Any] = {}
    if isinstance(title, str) and title.strip():
        changes["title"] = " ".join(title.split())[:140]
    if isinstance(memory, str):
        changes["memory"] = memory.strip()[:120] or None
    if layout in LAYOUTS:
        changes["layout"] = layout
    if unsorted is None:
        unsorted = m.get("unsorted") is True
    if unsorted:
        changes.update(memory=None, unsorted=True)
    if changes:
        m.update(changes)
        _write_json(session_dir(sid) / "session.json", m, durable=True)
    _stop_live(sid)                    # one speech model in memory at a time
    job = jobs.submit_session(S, sid, m, keep_audio, unsorted=bool(unsorted))
    set_state(sid, "submitted", job_id=job["id"])
    # the worker can fail (nothing was said) before the line above runs; its "stopped" would
    # then be overwritten and the recording left as submitted with a dead job
    release_if_job_over(sid, job["id"])
    return {"job": job, "session": sid}


def doc_name(m: Dict[str, Any]) -> str:
    """The call's document id: '2026-09-14 Harbor Foods management call · 14.03' (unique per start)."""
    day = m.get("local_date") or str(m.get("started_at") or "")[:10]
    hhmm = str(m.get("id") or "")[9:13]
    t = re.sub(r"[/\\\x00-\x1f]", " ", m.get("title") or "Call").strip() or "Call"
    tail = f" · {hhmm[:2]}.{hhmm[2:]}" if len(hhmm) == 4 else ""
    return f"{day} {t}{tail}".strip()


def _build_full(sid: str, progress=None, cancel=None, recognizer=None):
    """The whole recording transcribed from scratch (both tracks in full, the Mac's sound
    diarized in one pass). The fallback when the live work is missing; also the reference the fast
    path is measured against. Raises audio.AudioError (nothing said), stt.SttUnavailable,
    stt.Cancelled."""
    from . import attendees, audio, diarize, fastpass, speakers, stt
    from .model import Segment, Transcript
    progress = progress or (lambda f, s: None)
    cancel = cancel or threading.Event()
    m = manifest(sid)
    d = session_dir(sid)
    chunk_secs = int(m.get("chunk_secs") or 15)
    me = (m.get("user_name") or "").strip() or "Me"
    t0 = time.monotonic()
    progress(0.0, "Reading the recording")
    xm = load_track(d, "mic", chunk_secs)
    xs = load_track(d, "system", chunk_secs)
    dur = max(len(xm), len(xs)) / SR
    rec = recognizer or stt.Recognizer()

    def scaled(a, b):
        return lambda f, s: progress(a + (b - a) * f, s)

    # the Mac's sound: words + voices (in parallel, as for a recording)
    sys_segments: List[Segment] = []
    sys_prints: Dict[str, Any] = {}
    vp: Dict[int, Any] = {}
    dia_err: List[Exception] = []
    if xs.size and float(np.abs(xs).max(initial=0.0)) >= 0.003:
        turns: list = []

        def run_dia():
            stt.set_qos("utility")
            try:
                dz = diarize.Diarizer()
                turns.extend(dz.run(xs, cancel, None))
                dz.close()
            except stt.Cancelled:
                pass
            except Exception as e:  # noqa: BLE001
                dia_err.append(e)
        th = threading.Thread(target=run_dia, name="cg-diarize-system", daemon=True)
        th.start()
        try:
            segs = rec.transcribe(xs, cancel, scaled(0.02, 0.6))
        finally:
            th.join()
        if cancel.is_set():
            raise stt.Cancelled()
        use = turns if not dia_err else []
        if use:
            try:
                emb = fastpass.Embedder(threads=2)
                use, vp = speakers.relabel_turns(xs, use, emb, attendees.expected_cap(m))
                emb.close()
            except stt.Cancelled:
                raise
            except Exception as e:  # noqa: BLE001 - the plain separation stands
                _log.warning("repairing the voices failed: %s", type(e).__name__)
                vp = {}
        lm: Dict[int, str] = {}
        sys_segments = diarize.assign(segs, use, lm)
        sys_prints = {lm[g]: p for g, p in vp.items() if g in lm} if use else {}
    # the microphone: the person, no separation needed
    mic_segments: List[Segment] = []
    if xm.size and float(np.abs(xm).max(initial=0.0)) >= 0.003:
        segs = rec.transcribe(xm, cancel, scaled(0.6, 0.95))
        if cancel.is_set():
            raise stt.Cancelled()
        for s in diarize.assign(segs, []):
            s.speaker = me
            mic_segments.append(s)
    return _assemble(sid, m, mic_segments, sys_segments, dia_err[0] if dia_err else None, dur, t0, "full",
                     voices=sys_prints)


def _assemble(sid, m, mic_segments, sys_segments, dia_err, dur, t0, mode, extra=None, voices=None):
    """Diarized system turns + the person's turns -> (Transcript, stats, meta, names)."""
    from . import attendees, audio, partial, speakers
    from .model import Segment, Transcript
    me = (m.get("user_name") or "").strip() or "Me"
    mic_segments = drop_muted(mic_segments, m)
    by_words = drop_echo(mic_segments, sys_segments)
    mic_kept = drop_echo(by_words, sys_segments, _sound_of(sid, m))
    echoes = len(mic_segments) - len(mic_kept)
    echoes_by_sound = len(by_words) - len(mic_kept)
    merged = sorted(mic_kept + sys_segments, key=lambda s: (s.start_s or 0.0))
    turns_out: List[Segment] = []
    for s in merged:
        if turns_out and turns_out[-1].speaker == s.speaker and (s.start_s or 0) - (turns_out[-1].end_s or 0) < 4.0:
            p = turns_out[-1]
            p.text += " " + s.text
            p.end_s = s.end_s
            p.parts.extend(s.parts or [(s.start_s, s.text)])
        else:
            turns_out.append(Segment(s.speaker, s.start_s, s.end_s, s.text, list(s.parts or [(s.start_s, s.text)])))
    if not turns_out:
        raise audio.AudioError("nothing was said in this recording (both tracks are silent) — check "
                               "the microphone and System Audio Recording permissions", "no_speech")
    notes = [(n["at_s"], n["text"]) for n in notes_of(sid)]
    tr = Transcript(title=m.get("title") or "Call", duration_s=round(dur, 1),
                    platform="Recorded on this Mac", segments=turns_out, format="audio", notes=notes)
    day = m.get("local_date") or str(m.get("started_at") or "")[:10]
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", day or ""):
        tr.started_at, tr.date_basis = day, "recording"
    tail_label = (extra or {}).get("separation_tail_label")
    sys_labels = sorted({s.speaker for s in sys_segments} - {tail_label})
    names: Dict[str, str] = {}
    att = [a for a in (m.get("attendees") or []) if isinstance(a, str) and a.strip()]
    if len(sys_labels) == 1 and len(att) == 1:
        names[sys_labels[0]] = att[0].strip()    # a one-to-one call: the other voice is the invitee
    first = min(((s.start_s or 0.0, s.text) for s in mic_kept + sys_segments if (s.text or "").strip()),
                default=None, key=lambda r: r[0])
    part = partial.detect(m, {"start_s": first[0], "text": first[1]} if first else None)
    if part:
        tr.extra["partial"] = part["label"]
    cal = attendees.calendar_of(m) or {}
    meta = {"session": sid, "me": me, "consent_told": bool(m.get("consent_told")),
            "layout": m.get("layout") if m.get("layout") in LAYOUTS else "auto",
            "attendees": att[:30], "invited": attendees.invited(m)[:60], "started_at": m.get("started_at"),
            "calendar": ({k: cal.get(k) for k in ("title", "starts_at", "ends_at")} if cal else None),
            "partial": part, "system_audio": bool(sys_segments), "echo_removed": echoes,
            "echo_removed_by_sound": echoes_by_sound,
            "pauses": (m.get("pauses") or [])[:50], "voices": voices or {}}
    el = max(time.monotonic() - t0, 1e-6)
    stats = {"audio_s": round(dur, 1), "seconds": round(el, 1), "x_realtime": round(dur / el, 1),
             "speakers": speakers.voice_count(s.speaker for s in turns_out),
             "words": sum(len(s.text.split()) for s in turns_out),
             "diarized": bool(sys_segments) and not dia_err,
             "diarization_error": str(dia_err)[:160] if dia_err else None, "mode": mode}
    stats.update(extra or {})
    return tr, stats, meta, names




def build_transcript(sid: str, progress=None, cancel=None, recognizer=None):
    """Both tracks of a session -> (Transcript, stats, recording-meta, names).

    FAST PATH: the live pass (fastpass.py) already settled the words of both tracks and separated
    the voices window by window while the call ran; here only the tail is transcribed, the voices
    are clustered, and the call is assembled — seconds, whatever the length. FALLBACK: when the live
    work is missing or covers too little (live transcript off, models were absent, a crash before
    anything was kept), the whole recording is transcribed from scratch (`_build_full`).
    Raises audio.AudioError (nothing said), stt.SttUnavailable, stt.Cancelled."""
    from . import fastpass, stt
    m = manifest(sid)
    d = session_dir(sid)
    chunk_secs = int(m.get("chunk_secs") or 15)
    if os.getenv("CG_FASTCALLS", "1") == "0":
        return _build_full(sid, progress, cancel, recognizer)
    # same process as the live pass: take its state as it is (its speech finders are mid-stream,
    # so the tail is cut exactly as a single pass would cut it); else what was saved on disk
    fp = _FASTPASS.pop(sid, None)
    if fp is None or fp.chunk_secs != chunk_secs:
        fp = fastpass.FastPass.load(d, chunk_secs)
    fronts = sum(fp.frontier(t, True) for t in TRACKS)
    if fronts == 0 or fp.behind_s() * fastpass.SR > 0.5 * fronts:
        return _build_full(sid, progress, cancel, recognizer)
    return _build_fast(sid, m, d, fp, progress, cancel, recognizer)


def _build_fast(sid, m, d, fp, progress, cancel, recognizer):
    from . import attendees, diarize, fastpass, stt
    from .stt import SttSegment
    progress = progress or (lambda f, s: None)
    cancel = cancel or threading.Event()
    me = (m.get("user_name") or "").strip() or "Me"
    t0 = time.monotonic()
    tail_s = fp.behind_s()
    dia_s = max(0.0, (fp.frontier("system", True) - fp.dia_committed) / SR)
    eta = int(tail_s / 20 + dia_s / 9) + 2
    progress(0.02, f"Finishing the transcript, about {eta} s")
    rec = recognizer or stt.Recognizer()
    for t in TRACKS:
        fp.advance_track(rec, t, final=True, cancel=cancel)
    progress(0.4, "Telling the voices apart")
    dz = emb = None
    if fp.tracks["system"].segs and not fp.dia_failed:
        try:
            dz, emb = diarize.Diarizer(threads=4), fastpass.Embedder(threads=4)   # the person is waiting
            while fp.advance_diarization(dz, emb, False, cancel):
                pass
            fp.advance_diarization(dz, emb, True, cancel)
        except stt.Cancelled:
            raise
        except Exception as e:  # noqa: BLE001
            fp.dia_failed = type(e).__name__
        finally:
            if dz is not None:
                dz.close()
            if emb is not None:
                emb.close()
    fp.final = True
    try:
        fp.save()
    except OSError:
        pass
    dur = max(fp.frontier(t, True) for t in TRACKS) / SR
    progress(0.8, "Putting the call together")

    def stt_segs(t):
        return [SttSegment(s.start_s, s.end_s, s.text, list(s.words)) for s in fp.tracks[t].segs]
    sys_stt = stt_segs("system")
    cap = attendees.expected_cap(m)
    turns = fp.turns(cap)          # a failed window stops further work only: windows already separated stand
    lm: Dict[int, str] = {}
    until_s = None
    cut_s = fp.dia_committed / SR
    rest_s = sum(max(0.0, s.end_s - max(s.start_s, cut_s)) for s in sys_stt if s.end_s > cut_s)
    if fp.dia_failed and fp.windows and rest_s > 0:
        # separation stopped part-way: every word after the last separated window is ONE voice of
        # its own (no voice print, never named, never remembered), not the voice that spoke last.
        # With nothing said after the separated part there is no "rest": the call reads as separated.
        until_s = cut_s
        turns = list(turns) + [diarize.Turn(until_s, max(dur, until_s) + 1.0, SEPARATION_TAIL)]
    sys_segments = diarize.assign(sys_stt, turns, lm) if sys_stt else []
    pr = fp.prints(cap)
    sys_prints = {lm[g]: p for g, p in pr.items() if g in lm}
    extra = {"tail_s": round(tail_s, 1), "voice_windows": len(fp.windows)}
    if until_s is not None:
        extra["diarized_until_s"] = round(until_s, 1)
        if SEPARATION_TAIL in lm:
            extra["separation_tail_label"] = lm[SEPARATION_TAIL]
    mic_segments = []
    for s in diarize.assign(stt_segs("mic"), []):
        s.speaker = me
        mic_segments.append(s)
    return _assemble(sid, m, mic_segments, sys_segments, fp.dia_failed, dur, t0, "fast",
                     extra, voices=sys_prints)


def remove_audio(sid: str) -> None:
    """Delete the audio of a session (its tracks and live transcript), keep its small record."""
    d = root() / sid
    _FASTPASS.pop(sid, None)
    for t in TRACKS:
        shutil.rmtree(d / t, ignore_errors=True)
    for f in ("live.json", "fast.json"):
        try:
            (d / f).unlink()
        except OSError:
            pass
