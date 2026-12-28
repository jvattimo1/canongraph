"""The call-transcription models: what they are, where they live, and how they are fetched.

NOT in the DMG. "Enable call transcription" downloads them (about 530 MB over the wire, about 690 MB
on disk) once, checksum-verified, into Application Support; after that the feature works offline.

    parakeet   NVIDIA Parakeet TDT 0.6B v3, int8 ONNX (speech to text, 25 European languages)
    segment    pyannote segmentation-3.0, int8 ONNX as converted by sherpa-onnx (who speaks when)
    embedding  3D-Speaker ERes2Net (English, VoxCeleb), ONNX (which voice is which)
    vad        Silero VAD v5, ONNX (speech vs silence, cuts long audio into short pieces)

Licences, verified from the official pages on 2026-10-22 (also shown in the app's About):
    Parakeet TDT 0.6B v3   CC-BY-4.0 (huggingface.co/nvidia/parakeet-tdt-0.6b-v3, not gated)
                           REQUIRES ATTRIBUTION: ATTRIBUTION below is shown in About
    pyannote segmentation  MIT, (c) 2020-present CNRS. The HF repo is gated "auto" (a contact-info
                           form); the MIT licence itself permits redistribution, and the converted
                           copy we fetch is the one k2-fsa/sherpa-onnx publishes publicly with the
                           LICENSE file inside. The licence text is installed beside the model.
    ERes2Net (3D-Speaker)  Apache-2.0 (modelscope iic/speech_eres2net_sv_en_voxceleb_16k)
    Silero VAD             MIT, (c) 2020-present Silero Team
    sherpa-onnx (runtime)  Apache-2.0

Pins are sha256 of the exact artifact; the ERes2Net pin is the one sherpa-onnx's own checksum.txt
publishes. A download that does not match is deleted, never installed.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import tarfile
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional

from ..private_fs import write_private

VERSION = "1"
_REL = "https://github.com/k2-fsa/sherpa-onnx/releases/download"

ATTRIBUTION = (
    "Speech recognition uses NVIDIA Parakeet TDT 0.6B v3 (CC-BY-4.0, "
    "https://huggingface.co/nvidia/parakeet-tdt-0.6b-v3), run through the sherpa-onnx runtime "
    "(Apache-2.0). Speaker separation uses pyannote segmentation-3.0 (MIT, (c) CNRS), the "
    "3D-Speaker ERes2Net voice model (Apache-2.0) and Silero VAD (MIT).")

LICENCES = [
    {"component": "NVIDIA Parakeet TDT 0.6B v3 (speech recognition model)", "licence": "CC-BY-4.0",
     "url": "https://creativecommons.org/licenses/by/4.0/", "attribution_required": True},
    {"component": "pyannote segmentation-3.0 (speaker segmentation model)", "licence": "MIT",
     "url": "https://huggingface.co/pyannote/segmentation-3.0", "attribution_required": True},
    {"component": "3D-Speaker ERes2Net (voice embedding model)", "licence": "Apache-2.0",
     "url": "https://github.com/modelscope/3D-Speaker", "attribution_required": True},
    {"component": "Silero VAD", "licence": "MIT", "url": "https://github.com/snakers4/silero-vad",
     "attribution_required": True},
    {"component": "sherpa-onnx (runtime)", "licence": "Apache-2.0",
     "url": "https://github.com/k2-fsa/sherpa-onnx", "attribution_required": True},
]


@dataclass(frozen=True)
class Artifact:
    key: str
    url: str
    sha256: str               # of the downloaded artifact (the tarball, or the file itself)
    size: int                 # bytes over the wire
    # files kept on disk -> sha256 (for an archive: member name inside it -> (dest name, sha256))
    members: Dict[str, "tuple"] = field(default_factory=dict)
    dest: str = ""            # subdirectory under the models root


ARTIFACTS: List[Artifact] = [
    Artifact("vad", f"{_REL}/asr-models/silero_vad.onnx",
             "9e2449e1087496d8d4caba907f23e0bd3f78d91fa552479bb9c23ac09cbb1fd6", 643854,
             {"": ("silero_vad.onnx",
                   "9e2449e1087496d8d4caba907f23e0bd3f78d91fa552479bb9c23ac09cbb1fd6")}, "vad"),
    Artifact("segment", f"{_REL}/speaker-segmentation-models/sherpa-onnx-pyannote-segmentation-3-0.tar.bz2",
             "24615ee884c897d9d2ba09bb4d30da6bb1b15e685065962db5b02e76e4996488", 6958444,
             {"model.int8.onnx": ("model.int8.onnx",
                                  "d582f4b4c6b48205de7e0643c57df0df5615a3c176189be3fc461e9d18827b5d"),
              "LICENSE": ("LICENSE",
                          "14d7016ad68e7394d6e6b78d96cc2ae431c905287b89674cfdf021e79e62b8ba")},
             "segment"),
    Artifact("embedding", f"{_REL}/speaker-recongition-models/3dspeaker_speech_eres2net_sv_en_voxceleb_16k.onnx",
             "c59158379255ad66e161679cca6af8d52d51e389e3224ab7d7a7baae295c2db5", 26485263,
             {"": ("eres2net.onnx",
                   "c59158379255ad66e161679cca6af8d52d51e389e3224ab7d7a7baae295c2db5")}, "embedding"),
    Artifact("parakeet", f"{_REL}/asr-models/sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8.tar.bz2",
             "5793d0fd397c5778d2cf2126994d58e9d56b1be7c04d13c7a15bb1b4eafb16bf", 487170055,
             {"encoder.int8.onnx": ("encoder.int8.onnx",
                                    "acfc2b4456377e15d04f0243af540b7fe7c992f8d898d751cf134c3a55fd2247"),
              "decoder.int8.onnx": ("decoder.int8.onnx",
                                    "179e50c43d1a9de79c8a24149a2f9bac6eb5981823f2a2ed88d655b24248db4e"),
              "joiner.int8.onnx": ("joiner.int8.onnx",
                                   "3164c13fc2821009440d20fcb5fdc78bff28b4db2f8d0f0b329101719c0948b3"),
              "tokens.txt": ("tokens.txt",
                             "d58544679ea4bc6ac563d1f545eb7d474bd6cfa467f0a6e2c1dc1c7d37e3c35d")},
             "parakeet"),
]
DOWNLOAD_BYTES = sum(a.size for a in ARTIFACTS)


class ModelError(Exception):
    def __init__(self, message: str, code: str = "model_error"):
        super().__init__(message)
        self.code = code


# ── where things live ───────────────────────────────────────────────────────────────────────

def support_dir() -> Path:
    env = os.getenv("CG_SUPPORT_DIR")
    if env and env.strip():
        return Path(os.path.expanduser(env.strip()))
    return Path.home() / "Library" / "Application Support" / "CanonGraph"


def models_root() -> Path:
    env = os.getenv("CG_STT_MODELS_DIR")
    if env and env.strip():
        return Path(os.path.expanduser(env.strip()))
    return support_dir() / "models" / "call-transcription" / f"v{VERSION}"


def path_of(key: str, name: str) -> str:
    for a in ARTIFACTS:
        if a.key == key:
            return str(models_root() / a.dest / name)
    raise KeyError(key)


def installed_size() -> int:
    total = 0
    for a in ARTIFACTS:
        for dest_name, _sha in a.members.values():
            p = models_root() / a.dest / dest_name
            if p.is_file():
                total += p.stat().st_size
    return total


def is_installed(deep: bool = False) -> bool:
    """Every file present with its recorded size; `deep` re-hashes them (slow: ~1 GB)."""
    for a in ARTIFACTS:
        for dest_name, sha in a.members.values():
            p = models_root() / a.dest / dest_name
            if not p.is_file() or p.stat().st_size == 0:
                return False
            if deep and sha256_file(str(p)) != sha:
                return False
    return (models_root() / "installed.json").is_file()


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for blk in iter(lambda: fh.read(1 << 20), b""):
            h.update(blk)
    return h.hexdigest()


# ── settings (machine-level, beside the models) ─────────────────────────────────────────────

SETTINGS_FILE = "call-transcription.json"
DEFAULT_SETTINGS = {"enabled": False, "keep_audio": False}
_SLOCK = threading.Lock()


def settings() -> Dict[str, bool]:
    p = support_dir() / SETTINGS_FILE
    out = dict(DEFAULT_SETTINGS)
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
        for k in out:
            if isinstance(raw.get(k), bool):
                out[k] = raw[k]
    except (OSError, ValueError):
        pass
    return out


def save_settings(**changes) -> Dict[str, bool]:
    with _SLOCK:
        cur = settings()
        for k, v in changes.items():
            if k in cur and isinstance(v, bool):
                cur[k] = v
        write_private(support_dir() / SETTINGS_FILE, json.dumps(cur))
    return cur


# ── the memory footprint guard ──────────────────────────────────────────────────────────────

MIN_FREE_GB = 4.0


def min_free_bytes() -> int:
    try:
        return int(float(os.getenv("CG_STT_MIN_FREE_GB", MIN_FREE_GB)) * (1 << 30))
    except ValueError:
        return int(MIN_FREE_GB * (1 << 30))


def available_ram_bytes() -> Optional[int]:
    """Memory the OS can hand out without swapping: free + inactive + speculative + purgeable
    pages. None where that cannot be read (then the guard does not block).

    cg159: read with one Mach call through `sysmem.available_bytes` (cached a few seconds), not a
    `vm_stat` child per poll - spawning it from the engine under swap pressure took 34 s."""
    try:
        from .. import sysmem
        return sysmem.available_bytes()
    except Exception:  # noqa: BLE001
        return None


def memory_check() -> Dict[str, object]:
    avail = available_ram_bytes()
    need = min_free_bytes()
    ok = avail is None or avail >= need
    return {"ok": ok, "available_gb": round(avail / (1 << 30), 1) if avail is not None else None,
            "needed_gb": round(need / (1 << 30), 1)}


# ── the download ─────────────────────────────────────────────────────────────────────────────

class Cancelled(Exception):
    pass


Progress = Callable[[float, str], None]       # (0..1, what is happening)


def _fetch(url: str, dest: Path, expect_sha: str, expect_size: int, on_bytes: Callable[[int], None],
           cancel: threading.Event) -> None:
    """Download `url` to `dest` (resuming a partial file), verify its sha256, or raise."""
    part = dest.with_suffix(dest.suffix + ".part")
    part.parent.mkdir(parents=True, exist_ok=True)
    have = part.stat().st_size if part.exists() else 0
    if have > expect_size:
        part.unlink()
        have = 0
    if have < expect_size:
        req = urllib.request.Request(url, headers={"User-Agent": "CanonGraph"})
        if have:
            req.add_header("Range", f"bytes={have}-")
        with urllib.request.urlopen(req, timeout=60) as resp:
            if have and getattr(resp, "status", 200) != 206:
                have = 0                                  # server ignored Range: start over
            mode = "ab" if have else "wb"
            on_bytes(have)
            with open(part, mode) as fh:
                while True:
                    if cancel.is_set():
                        raise Cancelled()
                    blk = resp.read(1 << 20)
                    if not blk:
                        break
                    fh.write(blk)
                    on_bytes(len(blk))
    else:
        on_bytes(have)
    if sha256_file(str(part)) != expect_sha:
        part.unlink(missing_ok=True)
        raise ModelError(f"a downloaded model file failed its checksum ({dest.name}); it was "
                         "discarded — try again", "checksum_mismatch")
    os.replace(part, dest)


def _install_archive(archive: Path, art: Artifact) -> None:
    out_dir = models_root() / art.dest
    out_dir.mkdir(parents=True, exist_ok=True)
    wanted = {}
    with tarfile.open(archive, "r:bz2") as tf:
        for m in tf:
            base = os.path.basename(m.name)
            if m.isfile() and base in art.members:
                wanted[base] = m
        missing = set(art.members) - set(wanted)
        if missing:
            raise ModelError(f"the model archive is missing {sorted(missing)}", "bad_archive")
        for base, m in wanted.items():
            dest_name, sha = art.members[base]
            tmp = out_dir / (dest_name + ".tmp")
            src = tf.extractfile(m)
            with open(tmp, "wb") as fh:
                shutil.copyfileobj(src, fh, 1 << 20)
            if sha256_file(str(tmp)) != sha:
                tmp.unlink(missing_ok=True)
                raise ModelError(f"{dest_name} failed its checksum after unpacking", "checksum_mismatch")
            os.replace(tmp, out_dir / dest_name)


def download(progress: Optional[Progress] = None, cancel: Optional[threading.Event] = None) -> None:
    """Fetch and install every model. Idempotent: files already present and correct are kept.
    Raises ModelError (checksum / disk / network) or Cancelled. The `.part` files of an
    interrupted download are kept so the next attempt resumes."""
    cancel = cancel or threading.Event()
    progress = progress or (lambda f, s: None)
    root = models_root()
    root.mkdir(parents=True, exist_ok=True)
    free = shutil.disk_usage(root).free
    if free < int(1.6e9):
        raise ModelError(f"not enough disk space for the call-transcription models "
                         f"(needs about 1.2 GB while installing, {free / 1e9:.1f} GB free)",
                         "no_disk_space")
    done_bytes = 0
    total = float(DOWNLOAD_BYTES)
    for art in ARTIFACTS:
        if all((root / art.dest / n).is_file() and sha256_file(str(root / art.dest / n)) == sha
               for n, sha in art.members.values()):
            done_bytes += art.size
            progress(min(done_bytes / total, 0.99), f"{art.key}: already installed")
            continue
        base_done = done_bytes
        seen = {"n": 0}
        label = {"vad": "voice-activity model", "segment": "speaker segmentation model",
                 "embedding": "voice model", "parakeet": "speech recognition model"}[art.key]

        def on_bytes(n: int, _b=base_done, _l=label, _s=seen) -> None:
            _s["n"] += n
            progress(min((_b + _s["n"]) / total, 0.99), f"Downloading the {_l}")
        name = art.url.rsplit("/", 1)[-1]
        arc = root / ".download" / name
        try:
            _fetch(art.url, arc, art.sha256, art.size, on_bytes, cancel)
            progress(min((base_done + art.size) / total, 0.99), f"Unpacking the {label}")
            if name.endswith(".tar.bz2"):
                _install_archive(arc, art)
            else:
                (root / art.dest).mkdir(parents=True, exist_ok=True)
                dest_name = art.members[""][0]
                shutil.copyfile(arc, root / art.dest / (dest_name + ".tmp"))
                os.replace(root / art.dest / (dest_name + ".tmp"), root / art.dest / dest_name)
        except (urllib.error.URLError, OSError) as e:
            if isinstance(e, ModelError):
                raise
            raise ModelError(f"could not download the {label}: {e}", "network") from e
        finally:
            if arc.exists() and arc.name.endswith(".tar.bz2") and not cancel.is_set():
                arc.unlink(missing_ok=True)
        done_bytes += art.size
    (root / "ATTRIBUTION.txt").write_text(ATTRIBUTION + "\n", encoding="utf-8")
    (root / "installed.json").write_text(json.dumps({
        "version": VERSION, "installed_at": int(time.time()),
        "files": {f"{a.dest}/{n}": sha for a in ARTIFACTS for n, sha in a.members.values()},
    }, indent=1), encoding="utf-8")
    shutil.rmtree(root / ".download", ignore_errors=True)
    progress(1.0, "Ready")


def remove() -> None:
    """Delete the downloaded models (Settings -> Remove)."""
    shutil.rmtree(models_root(), ignore_errors=True)


def status() -> Dict[str, object]:
    st = settings()
    return {
        "installed": is_installed(), "enabled": bool(st["enabled"]), "keep_audio": bool(st["keep_audio"]),
        "download_bytes": DOWNLOAD_BYTES, "installed_bytes": installed_size(),
        "models": [{"key": a.key, "name": {"vad": "Silero VAD", "segment": "pyannote segmentation 3.0",
                                          "embedding": "3D-Speaker ERes2Net",
                                          "parakeet": "NVIDIA Parakeet TDT 0.6B v3 (int8)"}[a.key],
                    "bytes": a.size} for a in ARTIFACTS],
        "memory": memory_check(), "licences": LICENCES, "attribution": ATTRIBUTION,
    }
