"""cg354: an AI app that wants to switch the open project asks the person, once per session.

`use_profile` moves the open project, and with it everything an AI app reads and writes without naming a
project. The rules for a call from an AI app (the MCP surface):

  * the target is the project the person has open in the desktop app right now (the on-disk pointer): allowed
    without asking. This is how an AI app follows the person (cg352).
  * otherwise the PERSON agrees, through the client's own question (MCP elicitation), the way a removal does
    (`slim.removal_question`): "<app> wants to switch to <A>. Allow?". A client that cannot ask is refused in
    words that say what to do: open <A> in CanonGraph, then ask again (after which the first rule lets it
    through). Text in the chat is never approval.
  * "Ask me once per session" (the default): an approval covers the further switches of that same AI-app
    session (one MCP connection of one app) until the session ends or 12 hours pass. It never covers another
    app or another session, and never a walled project (the wall is checked first, and is never asked about).
    It is kept in memory only. "Always ask" asks every time; "Never ask" is the behaviour before cg354.

The setting lives beside "Always ask / When checked" (`overview/direct.py`, Settings > AI). Every switch an AI
app makes, asked or not, is written to the session log by `use_profile` (`session_log.note_switch`).
"""
from __future__ import annotations

import contextvars
import threading
import time
import uuid
import weakref
from typing import Any, Dict, Optional, Tuple

MODES = ("session", "always", "never")
DEFAULT_MODE = "session"
TTL_S = 12 * 3600
NEW_AND_EMPTY = "a new, empty project this app just created"

# the words of how a switch was allowed, set by the async wrapper that asked (or found the person's own
# open project) for the duration of the call; `use_profile` refuses an AI app's real switch without it
OK: "contextvars.ContextVar[Optional[str]]" = contextvars.ContextVar("cg_switch_ok", default=None)

_LOCK = threading.Lock()
_APPROVED: Dict[Tuple[Any, ...], float] = {}      # AI-app session -> the time its approval ends (memory only)


def mode() -> str:
    """The person's choice: session (ask once per session), always, or never."""
    try:
        from .overview import direct
        v = direct.switch_mode()
    except Exception:  # noqa: BLE001 - an unreadable setting asks (the safe side)
        return DEFAULT_MODE
    return v if v in MODES else DEFAULT_MODE


def reset() -> None:
    """Tests: forget every approval."""
    with _LOCK:
        _APPROVED.clear()
        _CREATED.clear()


def app_name(ctx: Any = None) -> str:
    """The AI app's name as its client reported it, or "An AI app"."""
    try:
        info = ctx.session.client_params.clientInfo
        name = " ".join(str(getattr(info, "name", "") or "").split())[:60]
        if name:
            return name
    except Exception:  # noqa: BLE001
        pass
    try:
        from . import session_log
        return session_log._app() or "An AI app"
    except Exception:  # noqa: BLE001
        return "An AI app"


def session_key(ctx: Any = None) -> Tuple[Any, ...]:
    """One AI-app session: this process, the app's name and its MCP connection. Another app, or the same
    app connecting again, is another key."""
    from . import session_log
    sess = None
    try:
        sess = ctx.session
    except Exception:  # noqa: BLE001
        pass
    return (session_log._PROCESS, app_name(ctx), _session_token(sess))


_TOKENS: "weakref.WeakKeyDictionary[Any, str]" = weakref.WeakKeyDictionary()
_TOKENS_BY_ID: Dict[int, Tuple[Any, str]] = {}


def _session_token(sess: Any) -> str:
    """cg356: a token that lives and dies with the MCP session object. `id(session)` was reused by the next
    session allocated at the same address once the old one was freed (an HTTP transport serves many sessions
    in one process), and that next session inherited the approval. A session object that cannot carry a
    weak reference keeps a strong one here (bounded by the sessions of this process)."""
    if sess is None:
        return "no-session"
    with _LOCK:
        try:
            tok = _TOKENS.get(sess)
            if tok is None:
                tok = _TOKENS[sess] = uuid.uuid4().hex
            return tok
        except TypeError:                       # not weak-referenceable: hold it, so its id is never reused
            held = _TOKENS_BY_ID.get(id(sess))
            if held is None or held[0] is not sess:
                held = _TOKENS_BY_ID[id(sess)] = (sess, uuid.uuid4().hex)
            return held[1]


# cg356: projects an AI app created in this process (the AI-app session on stdio), name -> when. A project
# made a moment ago by this process and still empty may be switched to without asking: the setup wizard and
# "create, then fill it" (skills setup, context-init, manage-memory) need that, and an empty project holds
# nothing to read. Memory only, like the approvals.
_CREATED: Dict[str, float] = {}
CREATED_TTL_S = 3600


def note_created(name: str, now: Optional[float] = None) -> None:
    now = time.time() if now is None else now
    with _LOCK:
        _CREATED[name] = now


def new_and_empty(S: Any, name: str, now: Optional[float] = None) -> bool:
    """Did an AI app make `name` in this process within the hour, and does it still hold nothing?"""
    now = time.time() if now is None else now
    with _LOCK:
        at = _CREATED.get(name)
    if at is None or now - at > CREATED_TTL_S:
        return False
    try:
        c = S._profile_counts(name)
        return c.get("documents") == 0 and c.get("entities") == 0 and c.get("relationships") == 0
    except Exception:  # noqa: BLE001 - cannot tell: ask
        return False


def person_has_open(name: str) -> bool:
    """cg356: is `name` the project the PERSON has open (the on-disk pointer, written by the desktop page or
    the CLI)? A pointer an AI app's own switch wrote does not count: otherwise one session's approval passed
    to every other AI app, and outlived the session and its 12 hours."""
    from .profile import active_set_by_person, read_active_profile
    try:
        return bool(name) and name == read_active_profile() and active_set_by_person()
    except Exception:  # noqa: BLE001
        return False


def _note_refused(S: Any, target: str, why: str) -> None:
    """cg356: a refused or declined switch is written to the open project's session log, so the person sees
    that an AI app tried. Never raises."""
    try:
        from . import session_log
        session_log.note_switch_refused(S._active_name(), target, why)
    except Exception:  # noqa: BLE001
        pass


def covered(key: Tuple[Any, ...], now: Optional[float] = None) -> bool:
    now = time.time() if now is None else now
    with _LOCK:
        end = _APPROVED.get(key)
        if end is None:
            return False
        if now >= end:
            _APPROVED.pop(key, None)
            return False
        return True


def remember(key: Tuple[Any, ...], now: Optional[float] = None) -> None:
    now = time.time() if now is None else now
    with _LOCK:
        for k in [k for k, e in _APPROVED.items() if e <= now]:
            _APPROVED.pop(k, None)               # never grows without bound
        _APPROVED[key] = now + TTL_S


def question(app: str, target: str) -> str:
    return f"{app} wants to switch to {target}. Allow?"


def refused_words(target: str) -> str:
    return (f"Switching to {target} needs the person's yes, and this app cannot ask them. Nothing was "
            f"changed. Tell the person: open {target} in CanonGraph, then ask again.")


def declined_words(target: str) -> str:
    return f"The user said no: the switch to {target} was not made and nothing was changed."


async def authorize(S: Any, ctx: Any, target: Any, ask: Any) -> Tuple[Optional[str], Optional[str]]:
    """(how, refusal). `how` is the words recorded for an allowed switch (None when no switch is being made
    or nothing is to be said); `refusal` is the words for the AI app when it is refused (the call must then
    not run). `ask(ctx, question)` is the client's question to the person: True, False or None (cannot ask).
    Anything that is not a plain, existing, different project is left to `use_profile` to answer."""
    from .profile import list_profiles
    name = target if isinstance(target, str) else ""
    if not name or name not in set(list_profiles()):
        return None, None                        # `use_profile` says "no such project"
    if name == S._active_name() or person_has_open(name):
        return "follows the person's open project", None
    words = S._wall_words(name)                  # the wall stays: never asked about, never covered
    if words:
        _note_refused(S, name, f"{app_name(ctx)}: refused, walled")
        return None, words
    if new_and_empty(S, name):
        return NEW_AND_EMPTY, None
    m = mode()
    if m == "never":
        return "setting: never ask", None
    key = session_key(ctx)
    if m == "session" and covered(key):
        return "approved earlier in this session", None
    answer = await ask(ctx, question(app_name(ctx), name))
    if answer is None:
        _note_refused(S, name, f"{app_name(ctx)}: refused, could not ask the person")
        return None, refused_words(name)
    if not answer:
        _note_refused(S, name, f"{app_name(ctx)}: the person declined")
        return None, declined_words(name)
    if m == "session":
        remember(key)
    return "approved by the person", None
