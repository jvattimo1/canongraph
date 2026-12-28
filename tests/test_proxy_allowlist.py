"""The desktop proxy's route allow-list must only name routes the engine really serves.

`desktop/src-tauri/allowed_routes.txt` is the single source of truth: the Rust proxy refuses any
call not listed, `desktop/app/tests/route-allowlist.test.ts` checks the page against it, and this
test checks it against the engine's own REST router. A route renamed or removed in the engine
fails here instead of failing for a person at runtime.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

LIST = Path(__file__).resolve().parent.parent / "desktop" / "src-tauri" / "allowed_routes.txt"


def _shape(path: str) -> str:
    return re.sub(r"\{[^}/]+\}", "{}", path)


def _rows() -> list[tuple[str, str, str | None]]:
    """(method, path, tag). `tag` is the optional third token: `!` (the Rust shell asks the person in
    a native dialog before forwarding) or `!if:field` (only when the body has `field: true`)."""
    if not LIST.parent.parent.is_dir():
        pytest.skip("no desktop/ tree in this checkout")
    out = []
    for raw in LIST.read_text().splitlines():
        line = raw.strip()
        if line and not line.startswith("#"):
            parts = line.split()
            assert 2 <= len(parts) <= 3, line
            out.append((parts[0], parts[1], parts[2] if len(parts) == 3 else None))
    return out


def _listed() -> list[tuple[str, str]]:
    return [(m, p) for m, p, _ in _rows()]


def _engine() -> dict[str, set[str]]:
    from canongraph.server import build_rest_app

    served: dict[str, set[str]] = {}
    for r in build_rest_app().routes:
        full = "/api" + r.path
        served.setdefault(_shape(full), set()).update(m for m in (r.methods or ()) if m != "HEAD")
    return served


def test_the_list_is_well_formed_without_duplicates():
    rows = _listed()
    assert rows, "the allow-list is empty"
    assert len(rows) == len(set(rows)), "duplicate lines in allowed_routes.txt"
    for method, path in rows:
        assert method in ("GET", "POST"), (method, path)
        assert path.startswith("/api/v1/") and "?" not in path and ".." not in path, path
        assert not path.endswith("/"), path


def test_every_listed_route_is_served_by_the_engine():
    served = _engine()
    missing = [f"{m} {p}" for m, p in _listed() if m not in served.get(_shape(p), set())]
    assert missing == [], f"allow-listed routes the engine does not serve: {missing}"


# ---- destructive routes must be marked `!` (the Rust shell then asks the person natively) ----------

import re  # noqa: E402

_DESTRUCTIVE = re.compile(r"delete|purge|forget|redact|wipe|retract|discard|remove", re.I)

# Routes whose engine handler or path LOOKS destructive but is not, each reviewed on 2026-11-13.
# Adding a line here is a decision: say what is lost (or why nothing is).
REVIEWED_NOT_DESTRUCTIVE = {
    "GET /api/v1/documents/{doc_id}/removal_preview":
        "read-only: reports what a removal would take, deletes nothing",
    "POST /api/v1/calls/transcription/remove":
        "deletes the downloaded speech models (gigabytes the app downloads again on request), not the person's data",
    "POST /api/v1/doc-templates/remove":
        "removes the app's stored copy of a template the person added from their own file; outputs built from it stay",
    "POST /api/v1/subject/links/remove":
        "records a removal event for weak 'appears in the subject's documents' links; context, not facts, and the log keeps it",
}


def _engine_handlers() -> dict[tuple[str, str], str]:
    """(method, path-shape) -> handler function name, for every route of the REST router."""
    from canongraph.server import build_rest_app

    out: dict[tuple[str, str], str] = {}
    for r in build_rest_app().routes:
        name = getattr(r.endpoint, "__name__", "") or ""
        for m in (r.methods or ()):
            if m != "HEAD":
                out[(m, _shape("/api" + r.path))] = name
    return out


def test_the_marks_are_well_formed_and_only_on_writes():
    for method, path, tag in _rows():
        if tag is not None:
            assert re.fullmatch(r"!(if:[A-Za-z0-9_]+)?", tag), (method, path, tag)
            assert method == "POST", f"only a write can be marked: {method} {path}"


def test_the_expected_destructive_routes_are_marked():
    # What a reviewer decided in cg110; a removal of a mark has to change this list on purpose.
    marked = {f"{m} {p}": t for m, p, t in _rows() if t}
    assert marked == {
        "POST /api/v1/archive": "!if:confirm",              # cg259
        "POST /api/v1/archive/delete": "!if:confirm",       # cg259
        "POST /api/v1/archive/restore": "!",                # cg265: erases the archive once restored
        "POST /api/v1/calls/recording/discard": "!",
        "POST /api/v1/calls/jobs/{id}/discard": "!",
        "POST /api/v1/calls/not-a-call": "!",
        "POST /api/v1/calls/jobs/{id}/unfile": "!",
        "POST /api/v1/calls/unfile": "!",
        "POST /api/v1/documents/{doc_id}/forget": "!",
        "POST /api/v1/panels/{name}/remove": "!",
        "POST /api/v1/panels/proposals/{id}/approve": "!",
        "POST /api/v1/facts/merge": "!",
        "POST /api/v1/facts/retract": "!",
        "POST /api/v1/profiles/delete": "!if:confirm",
        # cg247: installs a program the engine runs with the documents' text on its input
        "POST /api/v1/reading/command": "!",
        "POST /api/v1/session-log/clear": "!",
    }


def test_a_route_that_looks_destructive_is_marked_or_reviewed():
    handlers = _engine_handlers()
    unreviewed = []
    for method, path, tag in _rows():
        key = f"{method} {path}"
        name = handlers.get((method, _shape(path)), "")
        looks = bool(_DESTRUCTIVE.search(path) or _DESTRUCTIVE.search(name))
        if looks and tag is None and key not in REVIEWED_NOT_DESTRUCTIVE:
            unreviewed.append(f"{key}  (handler {name})")
    assert unreviewed == [], (
        "these allow-listed routes look destructive (delete/purge/forget/redact/wipe/retract/discard/"
        "remove) but are not marked `!` in desktop/src-tauri/allowed_routes.txt: mark them and add a "
        f"dialog sentence in src-tauri/src/confirm.rs, or review them into REVIEWED_NOT_DESTRUCTIVE: {unreviewed}"
    )


def test_a_reviewed_exception_is_still_a_listed_unmarked_route():
    rows = {f"{m} {p}": t for m, p, t in _rows()}
    for key in REVIEWED_NOT_DESTRUCTIVE:
        assert key in rows, f"{key} is no longer on the list: drop it from REVIEWED_NOT_DESTRUCTIVE"
        assert rows[key] is None, f"{key} is marked `!` now: drop it from REVIEWED_NOT_DESTRUCTIVE"


def test_the_destructive_heuristic_catches_a_new_route():
    # The check above is only worth having if it fires: a made-up handler named like these is caught.
    for name in ("rest_purge_everything", "_rest_delete_memory", "rest_wipe", "rest_redact_doc", "rest_forget"):
        assert _DESTRUCTIVE.search(name), name
    for name in ("rest_search", "rest_undo", "rest_alias"):
        assert not _DESTRUCTIVE.search(name), name
