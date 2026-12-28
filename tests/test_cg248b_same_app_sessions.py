"""cg248 follow-up: an AI app that asks for the project's sessions is served its OWN sessions only.
What a person typed into one app is not handed to another app's provider: the same rule the
start-of-chat lines follow. An app that does not say which it is sees only the session it is in."""
import json

from canongraph import session_log as SL
from tests.test_cg246_session_log import mem, run, root  # noqa: F401


_N = [0]


def _as(monkeypatch, app):
    """A new process of that app (so a new session id), as the MCP client would report it."""
    _N[0] += 1
    SL.reset_state()
    monkeypatch.setattr(SL, "_PROCESS", f"p{_N[0]:03d}")
    monkeypatch.setattr(SL, "_APP", [app])


def _asked(S, **args):
    out = run(S, "manage", action="sessions", **({"args": args} if args else {}))
    return out if isinstance(out, str) and out.lstrip().startswith("{") is False else json.loads(out)


def test_an_app_is_served_its_own_sessions_and_not_another_apps(mem, monkeypatch):
    S = mem
    _as(monkeypatch, "claude-code")
    run(S, "search", query="a question typed into the first app")
    first = [s for s in SL.list_sessions(root(S)) if s["app"] == "claude-code"][0]["id"]
    _as(monkeypatch, "codex")
    run(S, "search", query="a question typed into the second app")
    got = _asked(S)
    asked = [q for s in got["sessions"] for q in s["asked"]]
    assert asked == ["a question typed into the second app"]
    assert {s["app"] for s in got["sessions"]} == {"codex"}
    # by id: the other app's session answers exactly like one that does not exist
    other = run(S, "manage", action="sessions", args={"id": first})
    missing = run(S, "manage", action="sessions", args={"id": "no-such-session"})
    assert "first app" not in other
    assert other.replace(first, "X") == missing.replace("no-such-session", "X")
    # and back: the first app sees its own again, in any letter case of its name
    _as(monkeypatch, "Claude-Code")
    asked = [q for s in _asked(S)["sessions"] for q in s["asked"]]
    assert asked == ["a question typed into the first app"]


def test_an_app_that_does_not_say_which_it_is_sees_only_the_session_it_is_in(mem, monkeypatch):
    S = mem
    _as(monkeypatch, "claude-code")
    run(S, "search", query="typed into a named app")
    _as(monkeypatch, None)
    run(S, "search", query="typed by an unnamed process, earlier")
    _as(monkeypatch, None)                                   # another unnamed process
    run(S, "search", query="typed in this session")
    asked = [q for s in _asked(S)["sessions"] for q in s["asked"]]
    assert asked == ["typed in this session"]


def test_the_page_still_lists_every_session(mem, monkeypatch):
    S = mem
    _as(monkeypatch, "claude-code")
    run(S, "search", query="one")
    _as(monkeypatch, "codex")
    run(S, "search", query="two")
    assert {s["app"] for s in SL.list_sessions(root(S))} >= {"claude-code", "codex"}
