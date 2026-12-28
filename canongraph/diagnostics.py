"""Copy diagnostics (CG 2.3): a support bundle a person can LOOK AT, then copy — nothing is sent.

    POST /api/v1/diagnostics   {engine_log?: [str], app?: {...}}  ->  {text, redactions, sections}

It holds versions, the hardware tier, counts, extraction + model status, recent warnings/errors and
the tail of the engine's output. It never holds document text, and every entity name, property
value, document id/title/source, memory name, file path, e-mail address, token and the user's own
account/real name is replaced by a placeholder (`<entity>`, `<doc>`, `<memory>`, `<path>`,
`<email>`, `<token>`, `<user>`, `<text>`) before the text leaves the engine — the app shows exactly
what was built. A READ: it persists nothing.

`RECENT` is a small ring buffer of this process's WARNING+ log records, installed the first time
the routes are built.
"""
from __future__ import annotations

import collections
import getpass
import logging
import os
import platform
import re
import sqlite3
import sys
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional

RECENT: "collections.deque[str]" = collections.deque(maxlen=80)
_INSTALLED = False


class _Ring(logging.Handler):
    def emit(self, record):  # pragma: no cover - trivial
        try:
            RECENT.append(f"{datetime.fromtimestamp(record.created, timezone.utc):%H:%M:%S} "
                          f"{record.levelname} {record.name}: {record.getMessage()}")
        except Exception:  # noqa: BLE001
            pass


def install() -> None:
    global _INSTALLED
    if _INSTALLED:
        return
    h = _Ring(level=logging.WARNING)
    logging.getLogger("canongraph").addHandler(h)
    _INSTALLED = True


# ── redaction ─────────────────────────────────────────────────────────────────────────────────

_PATH = re.compile(r"(?:file://)?(?:~|/(?:Users|home|private|var|Volumes|tmp|opt|Library|mnt|srv|"
                   r"root|etc|Applications|System))(?:/[^\s\"'`,;:()\[\]{}<>]*)+")
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_TOKEN = re.compile(r"(?i)(?:bearer\s+)[A-Za-z0-9._~+/=-]{8,}|\b[A-Fa-f0-9]{32,}\b|"
                    r"\b(?:sk|hf|ghp|gho|xox[abp])[-_][A-Za-z0-9_-]{10,}")
# A quoted run long enough to be prose (a snippet of a document that reached a log line).
_QUOTED = re.compile(r"([\"'“‘])([^\"'“”‘’\n]{25,})([\"'”’])")


class Redactor:
    """Replace every sensitive term with a placeholder. Terms are matched case-insensitively,
    longest first (so "Harbor Analytics Ltd" is not left as "<entity> Ltd")."""

    def __init__(self):
        self.terms: Dict[str, str] = {}
        self.count = 0

    def add(self, values: Iterable[Any], label: str, min_len: int = 3) -> None:
        for v in values:
            if isinstance(v, (int, float, bool)) or v is None:
                continue
            s = str(v).strip()
            if len(s) >= min_len and s.lower() not in self.terms:
                self.terms[s.lower()] = label

    def __call__(self, text: str) -> str:
        if not text:
            return text
        out = _PATH.sub(self._sub("<path>"), text)
        out = _EMAIL.sub(self._sub("<email>"), out)
        out = _TOKEN.sub(self._sub("<token>"), out)
        low = out.lower()
        for term in sorted((t for t in self.terms if t in low), key=len, reverse=True):
            pat = re.compile(re.escape(term), re.IGNORECASE)
            out, n = pat.subn(self.terms[term], out)
            self.count += n
            low = out.lower()
        out = _QUOTED.sub(lambda m: (self._bump(), f"{m.group(1)}<text>{m.group(3)}")[1], out)
        return out

    def _bump(self):
        self.count += 1

    def _sub(self, label):
        def f(_m):
            self.count += 1
            return label
        return f


def _user_terms() -> List[str]:
    out = []
    try:
        out.append(getpass.getuser())
    except Exception:  # noqa: BLE001
        pass
    try:
        import pwd
        gecos = pwd.getpwuid(os.getuid()).pw_gecos or ""
        full = gecos.split(",")[0].strip()
        if full:
            out.append(full)
            out += [p for p in full.split() if len(p) >= 3]
    except Exception:  # noqa: BLE001
        pass
    home = os.path.expanduser("~")
    out.append(os.path.basename(home.rstrip("/")))
    return [t for t in out if t and t not in ("root", "user")]


class DiagnosticsRefused(RuntimeError):
    """The bundle was refused because names could not be hidden; the message is plain words."""


def build_redactor(store, memories: List[str]) -> Redactor:
    r = Redactor()
    r.add(_user_terms(), "<user>")
    r.add(memories, "<memory>")
    # FAIL CLOSED. If the names in the memory cannot be listed, the bundle cannot hide them, so
    # there is no bundle: a report that quietly leaves client names in is worse than no report.
    try:
        for e in store.current_entities():
            props = e.get("properties") or {}
            r.add([props.get("name")], "<entity>")
            r.add([v for k, v in props.items() if k != "name" and isinstance(v, str)], "<entity>",
                  min_len=4)
        for d in store.current_documents():
            src = d.get("source") or ""
            r.add([d.get("doc_id"), src, os.path.basename(str(src)),
                   os.path.splitext(os.path.basename(str(d.get("doc_id") or "")))[0]], "<doc>")
    except Exception as e:  # noqa: BLE001
        logging.getLogger(__name__).warning("diagnostics: could not list names to hide", exc_info=True)
        raise DiagnosticsRefused(
            "The report was not made: CanonGraph could not read your memory to hide the names "
            "in it, and it will not send a report that might include them. Try again once the "
            "memory opens (quit and reopen CanonGraph if it keeps happening).") from e
    return r


# ── the bundle ────────────────────────────────────────────────────────────────────────────────

def _pkg(name: str) -> Optional[str]:
    try:
        from importlib.metadata import version
        return version(name)
    except Exception:  # noqa: BLE001
        return None


def _cg_version() -> Optional[str]:
    try:
        from .cli import _version
        return _version()
    except Exception:  # noqa: BLE001
        return _pkg("canongraph")


def build(engine_log: Optional[List[str]] = None, app: Optional[Dict[str, Any]] = None) -> Dict:
    from . import server as S
    from .profile import list_profiles
    memories = list_profiles()
    s = S._store()
    red = build_redactor(s, memories)
    sections: Dict[str, Any] = {}

    sections["versions"] = {
        "canongraph": _cg_version(),
        "app": (app or {}).get("version"),
        "python": sys.version.split()[0],
        "platform": f"{platform.system()} {platform.mac_ver()[0] or platform.release()} "
                    f"({platform.machine()})",
        "sqlite": sqlite3.sqlite_version,
        "onnxruntime": _pkg("onnxruntime"),
        "frozen": bool(getattr(sys, "frozen", False)),
    }
    hw = (app or {}).get("hardware") or {}
    sections["hardware"] = {k: hw.get(k) for k in ("chip", "ram_gb", "free_disk_gb", "tier",
                                                   "power") if k in hw}

    mem: Dict[str, Any] = {"memories": len(memories)}
    try:
        st = S.memory_status()
        if "ready" in st:
            mem["ready"] = st["ready"]
        if st.get("version"):
            sections["versions"]["canongraph"] = st["version"]
    except Exception as e:  # noqa: BLE001
        mem["status_error"] = red(f"{type(e).__name__}: {e}")
    try:
        mem["events"] = s.head_event_id()
        mem["entities"] = s.count_entities()
        mem["relationships"] = s.count_relationships()
        mem["documents"] = s.query("SELECT COUNT(*) AS n FROM document")[0]["n"]
        mem["pending_review"] = s.query(
            "SELECT COUNT(*) AS n FROM proposal WHERE status='pending'")[0]["n"]
    except Exception:  # noqa: BLE001
        pass
    try:
        mem["schema_version"] = s.schema_version()
    except Exception:  # noqa: BLE001
        pass
    try:
        emb = S._embedder().identity()
        mem["embedder"] = f"{emb.get('provider')}/{emb.get('model')} dim {emb.get('dim')}"
    except Exception:  # noqa: BLE001
        pass
    sections["memory"] = mem

    try:
        xs = S.extraction_status()
    except Exception as e:  # noqa: BLE001
        xs = {"error": f"{type(e).__name__}: {e}"}
    if isinstance(xs, dict):
        errs = [red(str(d.get("reason") or d.get("error") or "failed"))
                for d in (xs.get("documents") or [])
                if isinstance(d, dict) and (d.get("state") == "failed" or d.get("error"))][-10:]
        sections["extraction"] = {"counts": xs.get("counts"), "idle": xs.get("idle"),
                                  "recent_failures": errs}
    try:
        from .model_status import models_status
        ms = models_status()
        sections["models"] = {
            "embedder": {k: (ms.get("embedder") or {}).get(k) for k in ("name", "loaded")},
            "reranker": {k: (ms.get("reranker") or {}).get(k) for k in ("backend", "loaded")},
            "extractor": {k: (ms.get("extractor") or {}).get(k)
                          for k in ("enabled", "backend", "loaded")},
            "llm": {k: (ms.get("llm") or {}).get(k)
                    for k in ("configured", "model_id", "calls", "failures", "reachable")},
        }
    except Exception as e:  # noqa: BLE001
        sections["models"] = {"error": red(f"{type(e).__name__}: {e}")}
    llm_app = (app or {}).get("llm")
    if isinstance(llm_app, dict):
        sections["local_model"] = {k: llm_app.get(k) for k in ("status", "model_id", "restarts")}
        if llm_app.get("detail"):
            sections["local_model"]["detail"] = red(str(llm_app["detail"]))

    sections["recent_errors"] = [red(x) for x in list(RECENT)[-25:]]
    tail = [str(x) for x in (engine_log or [])][-150:]
    sections["engine_log"] = [red(x) for x in tail]

    text = render(sections)
    return {"text": text, "redactions": red.count, "sections": sections,
            "generated_at": datetime.now(timezone.utc).isoformat()}


def render(sections: Dict[str, Any]) -> str:
    lines = ["# CanonGraph diagnostics",
             f"generated {datetime.now(timezone.utc):%Y-%m-%d %H:%M UTC} — names, paths and "
             "document text are replaced with <placeholders>; nothing was sent anywhere", ""]
    for key in ("versions", "hardware", "memory", "extraction", "models", "local_model"):
        val = sections.get(key)
        if not val:
            continue
        lines.append(f"## {key.replace('_', ' ')}")
        for k, v in val.items():
            if isinstance(v, dict):
                v = ", ".join(f"{a}={b}" for a, b in v.items())
            elif isinstance(v, list):
                v = "; ".join(map(str, v)) if v else "none"
            lines.append(f"- {k}: {v}")
        lines.append("")
    lines.append("## recent warnings and errors")
    lines += [f"    {x}" for x in sections.get("recent_errors") or []] or ["- none"]
    lines += ["", "## engine output (last lines)"]
    lines += [f"    {x}" for x in sections.get("engine_log") or []] or ["- none captured"]
    return "\n".join(lines) + "\n"


def routes():
    import asyncio
    from starlette.responses import JSONResponse
    from starlette.routing import Route
    install()

    async def rest_diagnostics(request):
        from . import server as S
        body = await S._rest_body(request) if await request.body() else {}
        log = body.get("engine_log")
        if log is not None and not (isinstance(log, list) and all(isinstance(x, str) for x in log)):
            raise S._RestError(400, "'engine_log' must be a list of strings")
        app = body.get("app")
        if app is not None and not isinstance(app, dict):
            raise S._RestError(400, "'app' must be an object")
        try:
            return JSONResponse(await asyncio.to_thread(build, log, app))
        except DiagnosticsRefused as e:
            raise S._RestError(503, str(e))

    return [Route("/v1/diagnostics", rest_diagnostics, methods=["POST"])]
