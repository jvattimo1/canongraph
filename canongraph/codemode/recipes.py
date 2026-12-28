"""Saved analysis RECIPES (cg74): a working `run_script` program kept as a named, versioned,
parameterised procedure, event-sourced in the memory's log.

    recipe_saved    one version of a recipe: {name, code, description, params[], code_sha, actor, at}
    recipe_run      (legacy kind, no longer written: a run now goes to the local RUN CACHE,
                    `recipe_runs.sqlite`, as {name, version, code_sha, params_sha,
                    inputs[{doc_id, version_id, fp}], inputs_total, reads[bindings],
                    head_event_id, saved_event_id, ok, cites, actor, at})
    recipe_removed  the recipe is retired: {name, actor, at}

The kinds are read straight off the log (`fold`); none materializes, none is a marker, none forces a
full replay, so an incremental apply and a rebuild agree by construction (a rebuild never touches
them). A VERSION is a position in the log: the Nth `recipe_saved` of a name since its last removal
(a save with the same code, description and parameters as the version in force is not a new one).
The payload never carries a result, a hash of one, or a quote — a run records WHICH document versions
it read — so nothing in a run record outlives the document it came from:
redacting a document deletes the cached runs that read it (sqlite_log_store).

Recipes are code that only touches the READ bindings: they run in the same sandbox as `run_script`
(no files, network or writes), with `params` bound as a constant. Citations are recomputed on every
run from what the script reads — a recipe stores no numbers.

STALENESS (cg74 fix I3). A run records, per document it read, the document VERSION and a
fingerprint of that document's live figures and tables (`fp`), plus the log's head. A recipe is

    stale     a document it read has a newer version, is gone, or its figures / tables changed
              (a new, revised, retracted or re-attributed figure on the SAME version)  (certain)
    edited    its code is newer than its last run
    unrun     it has never run, or only failed
    maybe     nothing it read changed, but the memory's data changed after the run and the recipe
              reads populations (query, tables, sql, figures, grep, search...) or its list of
              documents read was cut (`inputs_total` > the 500 kept)                   (possible)
    fresh     none of the above

`what_changed` lists the stale and maybe recipes ("revenue bridge is stale: model.xlsx changed").
A run with the same version, parameters, inputs (versions + fingerprints) and reads as the
previous one, with no data change in between, is not recorded again (cg74 fix M2).

PRIVACY (cg74 fix I4). A run stores no result and no hash of one. Redacting a document deletes
every run that read it (and every run of an affected recipe, so its state is `unrun`), every run
whose input list was cut, and QUARANTINES each saved version whose code, description or
parameters name the document or quote text found only in it: the version keeps its place and
parameter names, its text is withheld (`redaction_plan`).
"""
from __future__ import annotations

import hashlib
import json
import re
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

from ..backends.kinds import KindHandler, register

SAVED = "recipe_saved"
RUN = "recipe_run"
REMOVED = "recipe_removed"
KINDS = (SAVED, RUN, REMOVED)

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
PARAM_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,39}$")
PARAM_TYPES = ("string", "number", "boolean", "any")
MAX_CODE = 100_000
MAX_PARAMS = 20
MAX_INPUTS = 500
# reads of ONE thing: a new document elsewhere does not change what they return
POINT_READS = frozenset({"get_document", "describe_entity", "observation_at", "resolve",
                         "get_topology", "memory_status", "recipes", "recipe", "help"})


class RecipeError(ValueError):
    def __init__(self, message: str, code: str = "invalid_request"):
        super().__init__(message)
        self.code = code


# ── validation of the three kinds ───────────────────────────────────────────────────────────

def _str(p, f):
    if not isinstance(p.get(f), str) or not p[f].strip():
        raise ValueError(f"{p.get('kind', 'recipe')} event requires payload.{f} (a non-empty string)")


def _validate_saved(store, entity_type, entity_key, p) -> None:
    for f in ("name", "code", "code_sha", "actor", "at"):
        _str(p, f)
    if not NAME_RE.match(p["name"]):
        raise ValueError("recipe name must be lowercase letters, digits, '.', '_' or '-'")
    if len(p["code"]) > MAX_CODE:
        raise ValueError(f"recipe code longer than {MAX_CODE} characters")
    if not isinstance(p.get("description", ""), str):
        raise ValueError("recipe description must be a string")
    ps = p.get("params", [])
    if not isinstance(ps, list) or len(ps) > MAX_PARAMS:
        raise ValueError("recipe params must be a list")
    for s in ps:
        if not isinstance(s, dict) or not PARAM_NAME_RE.match(str(s.get("name", ""))) \
                or s.get("type") not in PARAM_TYPES:
            raise ValueError("a recipe param needs a name and a type of string|number|boolean|any")


def _validate_run(store, entity_type, entity_key, p) -> None:
    for f in ("name", "code_sha", "params_sha", "actor", "at"):
        _str(p, f)
    if not isinstance(p.get("version"), int) or isinstance(p.get("version"), bool):
        raise ValueError("recipe_run payload.version must be an integer")
    ins = p.get("inputs", [])
    if not isinstance(ins, list):
        raise ValueError("recipe_run payload.inputs must be a list")
    for s in ins:
        if not isinstance(s, dict) or not isinstance(s.get("doc_id"), str) or not s["doc_id"]:
            raise ValueError("a recipe input names a doc_id")
    if not isinstance(p.get("ok"), bool):
        raise ValueError("recipe_run payload.ok must be a boolean")


def _validate_removed(store, entity_type, entity_key, p) -> None:
    for f in ("name", "actor", "at"):
        _str(p, f)


for _k, _v in ((SAVED, _validate_saved), (RUN, _validate_run), (REMOVED, _validate_removed)):
    register(KindHandler(_k, _v, is_marker=False, forces_full_replay=False, materializes=False))


# ── helpers ─────────────────────────────────────────────────────────────────────────────────

def now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def sha(text: Any) -> str:
    if not isinstance(text, str):
        text = json.dumps(text, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9._-]+", "-", str(name or "").strip().lower()).strip("-._")[:64]


def normalise_params(spec: Any) -> List[Dict[str, Any]]:
    """A parameter spec as a list of {name, type, description?, default?, required}. Accepts a list
    of such objects, or {name: type | {type, description, default}}."""
    if spec in (None, "", [], {}):
        return []
    items: List[Tuple[str, Any]]
    if isinstance(spec, dict):
        items = list(spec.items())
    elif isinstance(spec, list):
        items = []
        for s in spec:
            if isinstance(s, str):
                items.append((s, "any"))
            elif isinstance(s, dict) and "name" in s:
                items.append((str(s["name"]), {k: v for k, v in s.items() if k != "name"}))
            else:
                raise RecipeError("each param is a name or {name, type, description?, default?}")
    else:
        raise RecipeError("params is a list or an object")
    if len(items) > MAX_PARAMS:
        raise RecipeError(f"at most {MAX_PARAMS} params")
    out, seen = [], set()
    for name, body in items:
        if not PARAM_NAME_RE.match(name or ""):
            raise RecipeError(f"param name {name!r} must be a plain identifier")
        if name in seen:
            raise RecipeError(f"param {name!r} is listed twice")
        seen.add(name)
        d = {"type": body} if isinstance(body, str) else dict(body or {})
        typ = d.get("type", "any")
        if typ not in PARAM_TYPES:
            raise RecipeError(f"param {name!r}: type must be one of {', '.join(PARAM_TYPES)}")
        entry: Dict[str, Any] = {"name": name, "type": typ}
        if d.get("description"):
            entry["description"] = str(d["description"])[:200]
        if "default" in d:
            if not _fits(typ, d["default"]):
                raise RecipeError(f"param {name!r}: default is not a {typ}")
            entry["default"] = d["default"]
        entry["required"] = bool(d.get("required", "default" not in d))
        out.append(entry)
    return out


def _fits(typ: str, v: Any) -> bool:
    if typ == "any":
        return True
    if typ == "string":
        return isinstance(v, str)
    if typ == "boolean":
        return isinstance(v, bool)
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def bind_params(recipe: Dict[str, Any], supplied: Any) -> Dict[str, Any]:
    """The values a run binds as `params`: supplied, else the default; unknown names, missing
    required ones and wrong types are refused (a recipe is a contract, not a free-for-all)."""
    supplied = {} if supplied in (None, "") else supplied
    if not isinstance(supplied, dict):
        raise RecipeError("params must be an object {name: value}")
    spec = {s["name"]: s for s in recipe.get("params") or []}
    unknown = sorted(set(supplied) - set(spec))
    if unknown:
        raise RecipeError(f"recipe {recipe['name']!r} has no param(s) {unknown}; it takes "
                          f"{sorted(spec) or 'none'}")
    out: Dict[str, Any] = {}
    for name, s in spec.items():
        if name in supplied:
            if not _fits(s["type"], supplied[name]):
                raise RecipeError(f"param {name!r} must be a {s['type']}")
            out[name] = supplied[name]
        elif "default" in s:
            out[name] = s["default"]
        elif s.get("required"):
            raise RecipeError(f"recipe {recipe['name']!r} needs param {name!r} ({s['type']})")
    return out


def program(recipe: Dict[str, Any], params: Dict[str, Any]) -> str:
    """The script that runs: `params` bound on the first line (so error line numbers stay the
    recipe's own), then the recipe's code. ASCII-only JSON, so no line terminator can sneak in."""
    return "const params = " + json.dumps(params, ensure_ascii=True, separators=(",", ":")) \
        + ";" + recipe["code"]


# ── the run cache (cg74 follow-up) ───────────────────────────────────────────────────────────
# Run records are NOT events: they live in a local, non-authoritative side table (`recipe_runs.sqlite`
# beside the memory's log, or in-process for an in-memory store). Writing one takes no event-log
# write lock and changes no memory data, so `run_script(recipe=)` stays a read; losing the file only
# makes recipes show `unrun`. Redaction / purge delete its rows exactly as they would run events.

_MEM_CACHE: Dict[int, List[Dict[str, Any]]] = {}
_CACHE_SCHEMA = ("CREATE TABLE IF NOT EXISTS recipe_run (id INTEGER PRIMARY KEY AUTOINCREMENT, "
                 "name TEXT NOT NULL, payload TEXT NOT NULL)")


def cache_path(store) -> Optional[str]:
    import os
    path = getattr(store, "db_path", None)
    if not path or path == ":memory:" or str(path).startswith("file:"):
        return None
    return os.path.join(os.path.dirname(os.path.abspath(str(path))), "recipe_runs.sqlite")


def _cache_conn(path: str):
    import sqlite3
    conn = sqlite3.connect(path, timeout=5.0)
    conn.execute(_CACHE_SCHEMA)
    return conn


def cache_runs(store) -> List[Dict[str, Any]]:
    """Every cached run, oldest first: the payload plus `event_id` (the cache row id)."""
    path = cache_path(store)
    if path is None:
        return [dict(r) for r in _MEM_CACHE.get(id(store), [])]
    import os
    if not os.path.exists(path):
        return []
    out = []
    try:
        conn = _cache_conn(path)
        try:
            for rid, pl in conn.execute("SELECT id, payload FROM recipe_run ORDER BY id"):
                try:
                    d = json.loads(pl)
                except ValueError:
                    continue
                if isinstance(d, dict):
                    d["event_id"] = int(rid)
                    out.append(d)
        finally:
            conn.close()
    except Exception:  # noqa: BLE001 - a cache: unreadable means no runs
        return []
    return out


def _cache_add(store, payload: Dict[str, Any]) -> Optional[int]:
    path = cache_path(store)
    if path is None:
        rows = _MEM_CACHE.setdefault(id(store), [])
        rid = (rows[-1]["event_id"] + 1) if rows else 1
        rows.append(dict(payload, event_id=rid))
        return rid
    conn = _cache_conn(path)
    try:
        with conn:
            cur = conn.execute("INSERT INTO recipe_run (name, payload) VALUES (?, ?)",
                               (payload["name"], json.dumps(payload, sort_keys=True)))
            return int(cur.lastrowid)
    finally:
        conn.close()


def cache_delete(store_or_path, ids: List[int]) -> None:
    """Delete cached runs by id (redaction / purge). Accepts the store or the log's db path."""
    if not ids:
        return
    if isinstance(store_or_path, str):
        import os
        path = os.path.join(os.path.dirname(os.path.abspath(store_or_path)), "recipe_runs.sqlite")
        if not os.path.exists(path):
            return
    else:
        path = cache_path(store_or_path)
        if path is None:
            gone = set(ids)
            rows = _MEM_CACHE.get(id(store_or_path), [])
            rows[:] = [r for r in rows if r["event_id"] not in gone]
            return
    conn = _cache_conn(path)
    try:
        with conn:
            for i in range(0, len(ids), 400):
                part = ids[i:i + 400]
                conn.execute(f"DELETE FROM recipe_run WHERE id IN ({','.join('?' * len(part))})",
                             part)
        conn.execute("VACUUM")
    finally:
        conn.close()


def cache_rows_for_path(db_path: str) -> List[Tuple[int, str, Dict[str, Any]]]:
    """(id, 'recipe_run', payload) for every cached run beside the log at `db_path`."""
    class _S:
        pass
    s = _S()
    s.db_path = db_path
    return [(r["event_id"], RUN, r) for r in cache_runs(s)]


# ── the log ─────────────────────────────────────────────────────────────────────────────────

def _append(store, actor: str, kind: str, payload: Dict[str, Any]) -> int:
    ev = [{"kind": kind, "payload": payload, "actor": actor}]
    lock = getattr(store, "write_lock", None)
    if lock is not None:
        with lock():
            return store.append_events(ev)[0]
    return store.append_events(ev)[0]


def _events(store) -> List[Dict[str, Any]]:
    marks = ", ".join(["%s"] * len(KINDS))
    rows = store.query(f"SELECT event_id, kind, payload FROM event_log WHERE kind IN ({marks}) "
                       "ORDER BY event_id", KINDS)
    out = []
    for r in rows:
        p = r["payload"]
        if isinstance(p, str):
            try:
                p = json.loads(p)
            except ValueError:
                continue
        if isinstance(p, dict):
            q = dict(p)
            q["event_id"] = int(r["event_id"])
            q["_kind"] = r["kind"]
            out.append(q)
    return out


def fold(store) -> Dict[str, Dict[str, Any]]:
    """{name: recipe} as of the end of the log. A recipe: name, version, code, code_sha,
    description, params, versions[{version, code_sha, at, actor, event_id, description}], saved_at,
    runs[...] (newest last, runs of every version)."""
    rec: Dict[str, Dict[str, Any]] = {}
    for e in _events(store):
        k, name = e["_kind"], e.get("name")
        if not isinstance(name, str):
            continue
        if k == SAVED:
            cur = rec.get(name)
            params = normalise_params(e.get("params") or [])
            same = cur and cur["code_sha"] == e["code_sha"] \
                and cur["description"] == (e.get("description") or "") and cur["params"] == params
            if same:
                continue
            v = (cur["version"] if cur else 0) + 1
            versions = (cur["versions"] if cur else []) + [{
                "version": v, "code_sha": e["code_sha"], "description": e.get("description") or "",
                "at": e["at"], "actor": e["actor"], "event_id": e["event_id"], "code": e["code"],
                "params": params}]
            rec[name] = {"name": name, "version": v, "code": e["code"], "code_sha": e["code_sha"],
                         "description": e.get("description") or "", "params": params,
                         "versions": versions, "runs": cur["runs"] if cur else [],
                         "saved_at": e["at"], "event_id": e["event_id"]}
        elif k == REMOVED:
            rec.pop(name, None)
    # runs come from the run cache (older logs may still hold recipe_run events: ignored). A run
    # counts for the recipe in force only if it came after its latest save / removal.
    for r in cache_runs(store):
        cur = rec.get(r.get("name"))
        if cur is not None and r.get("saved_event_id", cur["event_id"]) >= _first_event(cur):
            cur["runs"].append(r)
    return rec


def _first_event(recipe: Dict[str, Any]) -> int:
    vs = recipe.get("versions") or []
    return int(vs[0]["event_id"]) if vs else int(recipe.get("event_id") or 0)


def get(store, name: str, version: Optional[int] = None) -> Dict[str, Any]:
    rec = fold(store)
    nm = slug(name)
    if nm not in rec:
        near = [k for k in rec if nm and nm in k]
        raise RecipeError(f'no recipe "{name}"' + (f" (did you mean {', '.join(near[:4])}?)"
                          if near else "") + ". recipes() lists what is saved.", "not_found")
    r = rec[nm]
    if version is None or int(version) == r["version"]:
        return r
    for v in r["versions"]:
        if v["version"] == int(version):
            return dict(r, version=v["version"], code=v["code"], code_sha=v["code_sha"],
                        description=v["description"], params=v["params"])
    raise RecipeError(f"recipe {nm!r} has no version {version} (1..{r['version']})", "not_found")


def last_run(recipe: Dict[str, Any], ok_only: bool = True) -> Optional[Dict[str, Any]]:
    for r in reversed(recipe.get("runs") or []):
        if r.get("ok") or not ok_only:
            return r
    return None


def _current_version(store, doc_id: str) -> Optional[str]:
    if store.get_document(doc_id) is None:
        return None
    try:
        vs = store.document_versions(doc_id)
    except Exception:  # noqa: BLE001
        return None
    return vs[-1]["document_version_id"] if vs else None


# events that do not change what a recipe reads: recipe bookkeeping, built outputs, the ledger
_QUIET_KINDS = KINDS + ("output_built", "panel_saved", "panel_removed",
                                      "panel_proposed", "panel_proposal_closed")


def _quiet_kinds() -> Tuple[str, ...]:
    try:
        from ..ledger.events import LEDGER_KINDS
        return _QUIET_KINDS + tuple(LEDGER_KINDS)
    except Exception:  # noqa: BLE001
        return _QUIET_KINDS


def data_events_since(store, head: int) -> int:
    """How many events that can change what a script reads were appended after `head`."""
    quiet = _quiet_kinds()
    marks = ", ".join(["%s"] * len(quiet))
    rows = store.query(f"SELECT COUNT(*) AS n FROM event_log WHERE event_id > %s "
                       f"AND kind NOT IN ({marks})", (int(head), *quiet))
    return int(rows[0]["n"] or 0) if rows else 0


def doc_fingerprint(store, doc_id: str) -> Optional[str]:
    """A short hash of the document's LIVE figures and its tables, as projected now: a new,
    revised, superseded, retracted or re-attributed figure changes it, on the same version."""
    parts: List[Any] = []
    try:
        parts.append([list(r.values()) for r in store.query(
            "SELECT obs_id, subject_id, measure, period, basis, value, superseded_by "
            "FROM observation WHERE doc_id = %s ORDER BY obs_id", (doc_id,))])
    except Exception:  # noqa: BLE001 - a memory without the projection has no figures
        parts.append(None)
    try:
        parts.append([list(r.values()) for r in store.query(
            "SELECT sql_name, document_version_id, row_count FROM table_catalog "
            "WHERE doc_id = %s ORDER BY sql_name", (doc_id,))])
    except Exception:  # noqa: BLE001
        parts.append(None)
    return sha(parts)


def _docs_since(store, head: int) -> List[str]:
    rows = store.query("SELECT payload FROM event_log WHERE kind = %s AND event_id > %s",
                       ("document_version_created", int(head)))
    out = set()
    for r in rows:
        p = r["payload"]
        if isinstance(p, str):
            try:
                p = json.loads(p)
            except ValueError:
                continue
        if isinstance(p, dict) and isinstance(p.get("doc_id"), str):
            out.add(p["doc_id"])
    return sorted(out)


def status(store, recipe: Dict[str, Any], memo: Optional[Dict[str, Any]] = None
           ) -> Dict[str, Any]:
    """{state: fresh|stale|edited|unrun|maybe, changed[], removed[], figures_changed[],
    new_documents[], data_changes, last_run}. `memo` caches per-document lookups across calls."""
    memo = {} if memo is None else memo
    empty = {"changed": [], "removed": [], "figures_changed": [], "new_documents": []}
    run = last_run(recipe)
    if run is None:
        return {"state": "unrun", **empty, "last_run": None}
    info = {"at": run["at"], "version": run["version"], "event_id": run["event_id"]}
    if run["version"] != recipe["version"] or run["code_sha"] != recipe["code_sha"]:
        return {"state": "edited", **empty, "last_run": info}
    changed, gone, figs = [], [], []
    for s in run.get("inputs") or []:
        d = s["doc_id"]
        if ("v", d) not in memo:
            memo[("v", d)] = _current_version(store, d)
        cur = memo[("v", d)]
        if cur is None:
            gone.append(d)
        elif s.get("version_id") and cur != s["version_id"]:
            changed.append(d)
        elif s.get("fp"):
            if ("fp", d) not in memo:
                memo[("fp", d)] = doc_fingerprint(store, d)
            if memo[("fp", d)] != s["fp"]:
                figs.append(d)
    if changed or gone or figs:
        return {"state": "stale", "changed": sorted(set(changed)), "removed": sorted(set(gone)),
                "figures_changed": sorted(set(figs)), "new_documents": [], "last_run": info}
    reads = set(run.get("reads") or [])
    cut = int(run.get("inputs_total") or 0) > len(run.get("inputs") or [])
    new: List[str] = []
    n_data = 0
    if reads - POINT_READS or cut:
        head = int(run.get("head_event_id") or 0)
        n_data = data_events_since(store, head)
        if n_data:
            seen = {s["doc_id"] for s in run.get("inputs") or []}
            new = [d for d in _docs_since(store, head)
                   if store.get_document(d) is not None and d not in seen]
    out = {"state": "maybe" if n_data else "fresh", **empty, "new_documents": new[:20],
           "new_documents_total": len(new), "last_run": info}
    if n_data:
        out["data_changes"] = n_data
    if cut:
        out["inputs_cut"] = True
    return out


def summary(store, recipe: Dict[str, Any]) -> Dict[str, Any]:
    st = status(store, recipe)
    out = {"name": recipe["name"], "version": recipe["version"],
           "description": recipe["description"], "params": recipe["params"],
           "state": st["state"], "last_run": st["last_run"]}
    for k in ("changed", "removed", "figures_changed", "new_documents_total", "data_changes"):
        if st.get(k):
            out[k] = st[k]
    return out


def stale_lines(store, limit: int = 6) -> List[str]:
    out: List[str] = []
    try:
        recipes = fold(store)
    except Exception:  # noqa: BLE001
        return out
    memo: Dict[str, Any] = {}
    try:                                  # a panel inherits its recipe's state: one line, not two
        from .. import panels as _panels
        shown_in = _panels.names_by_recipe(store)
    except Exception:  # noqa: BLE001
        shown_in = {}
    for name in sorted(recipes):
        st = status(store, recipes[name], memo)
        tail = (f' It feeds the panel{"s" if len(shown_in[name]) > 1 else ""} '
                + ", ".join(f'"{p}"' for p in shown_in[name][:3]) + ".") if shown_in.get(name) else ""
        if st["state"] == "stale":
            why = []
            if st["changed"]:
                why.append(", ".join(st["changed"][:3]) + " changed")
            if st["removed"]:
                why.append(", ".join(st["removed"][:3]) + " removed")
            if st["figures_changed"]:
                why.append("the figures or tables of " + ", ".join(st["figures_changed"][:3])
                           + " changed")
            out.append(f'- recipe "{name}" is stale: ' + "; ".join(why)
                       + f" since it last ran. Re-run it: recipe(\"{name}\")." + tail)
        elif st["state"] == "maybe":
            what = (f'{st["new_documents_total"]} document(s) arrived'
                    if st.get("new_documents_total") else "the memory's data changed")
            out.append(f'- recipe "{name}" may be out of date: {what} since it last ran.' + tail)
        if len(out) >= limit:
            break
    return out


# ── writes ──────────────────────────────────────────────────────────────────────────────────

def record_save(store, actor: str, name: str, code: str, description: str,
                params: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Append a `recipe_saved` event (a no-op when the version in force is identical). Returns the
    recipe as folded."""
    nm = slug(name)
    if not NAME_RE.match(nm):
        raise RecipeError("recipe name must be letters, digits, '.', '_' or '-' (max 64)")
    if not isinstance(code, str) or not code.strip():
        raise RecipeError("code is required: the body of the run_script program")
    if len(code) > MAX_CODE:
        raise RecipeError(f"code longer than {MAX_CODE} characters")
    params = normalise_params(params)
    desc = (description or "").strip()[:500]           # compared as stored (cg74 fix M2)
    cur = fold(store).get(nm)
    if cur and cur["code_sha"] == sha(code) and cur["description"] == desc \
            and cur["params"] == params:
        return cur
    _append(store, actor, SAVED, {
        "name": nm, "code": code, "code_sha": sha(code),
        "description": desc, "params": params,
        "actor": actor or "assistant", "at": now()})
    return fold(store)[nm]


def record_remove(store, actor: str, name: str) -> None:
    nm = slug(name)
    if nm not in fold(store):
        raise RecipeError(f'no recipe "{name}"', "not_found")
    _append(store, actor, REMOVED, {"name": nm, "actor": actor or "assistant", "at": now()})


def record_run(store, actor: str, recipe: Dict[str, Any], params: Dict[str, Any],
               inputs: List[Dict[str, str]], reads: List[str], head_event_id: int,
               ok: bool, cites: int) -> Optional[int]:
    """Record a run in the RUN CACHE (not the event log), unless the previous run of this recipe says the same thing
    (version, parameters, inputs with their versions and fingerprints, reads, outcome) and no data
    changed since it: then nothing is written (cg74 fix M2) and None is returned. Never a result
    or a hash of one (cg74 fix I4)."""
    payload = {"name": recipe["name"], "version": recipe["version"], "code_sha": recipe["code_sha"],
               "params_sha": sha(params), "inputs": inputs[:MAX_INPUTS],
               "inputs_total": len(inputs), "reads": sorted(set(reads)),
               "head_event_id": int(head_event_id),
               "ok": bool(ok), "cites": int(cites), "actor": actor or "assistant", "at": now()}
    payload["saved_event_id"] = int(recipe["versions"][-1]["event_id"]) \
        if recipe.get("versions") else int(recipe.get("event_id") or 0)
    prev = recipe["runs"][-1] if recipe.get("runs") else None
    if prev and all(prev.get(k) == payload[k] for k in (
            "version", "code_sha", "params_sha", "inputs", "inputs_total", "reads", "ok")) \
            and data_events_since(store, int(prev.get("head_event_id") or 0)) == 0:
        return None
    return _cache_add(store, payload)


def head_event_id(store) -> int:
    rows = store.query("SELECT MAX(event_id) AS m FROM event_log")
    return int(rows[0]["m"] or 0) if rows else 0


def input_versions(store, doc_ids: List[str]) -> List[Dict[str, str]]:
    """{doc_id, version_id, fp} per document read (fp: `doc_fingerprint`). Every id is counted
    (the caller keeps `len` as inputs_total); the first MAX_INPUTS are described."""
    out = []
    for i, d in enumerate(dict.fromkeys(doc_ids)):
        if i >= MAX_INPUTS:
            out.append({"doc_id": d})
            continue
        v = _current_version(store, d)
        e: Dict[str, str] = {"doc_id": d, **({"version_id": v} if v else {})}
        if v:
            fp = doc_fingerprint(store, d)
            if fp:
                e["fp"] = fp
        out.append(e)
    return out


# ── redaction (cg74 fix I4) ─────────────────────────────────────────────────────────────────

WITHHELD_CODE = ('throw new Error("this recipe version was withheld: it referenced a redacted '
                 'document. Save the recipe again.");')
WITHHELD_DESC = "withheld: referenced redacted content"
_LITERAL = re.compile(r"""'((?:[^'\\\n]|\\.){4,200})'|"((?:[^"\\\n]|\\.){4,200})"|`((?:[^`\\]|\\.){4,200})`""")
_WORD = re.compile(r"[A-Za-z0-9][A-Za-z0-9.&'_-]*")


def _texts_of(p: Dict[str, Any]) -> List[str]:
    out = [str(p.get("code") or ""), str(p.get("description") or ""), str(p.get("name") or "")]
    for s in p.get("params") or []:
        if isinstance(s, dict):
            for k in ("description", "default"):
                if isinstance(s.get(k), str):
                    out.append(s[k])
    return out


def _candidates(p: Dict[str, Any]) -> List[str]:
    """Terms of a saved version that could carry a document's content: the code's string literals,
    and the names / numbers / short phrases of its description and parameter texts."""
    out: List[str] = []
    for m in _LITERAL.finditer(str(p.get("code") or "")):
        out.append(next(g for g in m.groups() if g is not None))
    prose = [t for t in _texts_of(p)[1:] if t]
    for t in prose:
        words = _WORD.findall(t)
        for i, w in enumerate(words):
            if len(w) >= 4 and (w[0].isupper() or any(c.isdigit() for c in w)):
                out.append(w)
            for n in (2, 3):
                if i + n <= len(words):
                    phrase = " ".join(words[i:i + n])
                    if len(phrase) >= 8:
                        out.append(phrase)
    return list(dict.fromkeys(x.strip() for x in out if x.strip()))


def taint_checks(doc_id: str, names: List[str], texts: List[str], quotes: List[str],
                 elsewhere: Callable[[str], bool]
                 ) -> Tuple[Callable[[Dict[str, Any]], bool], Callable[[str], bool]]:
    """(tainted(payload), name_tainted(name)): whether a saved payload's texts, or a name, name the
    redacted document, quote it, or hold a term found only in it. Shared with panels.py."""
    low_names = [n.lower() for n in names if n]
    low_quotes = [q.lower() for q in quotes if q and len(q.strip()) >= 8]
    low_texts = [t.lower() for t in texts if t]
    memo: Dict[str, bool] = {}

    def only_here(term: str) -> bool:
        t = term.lower()
        if t not in memo:
            memo[t] = any(t in x for x in low_texts) and not elsewhere(t)
        return memo[t]

    def tainted(p: Dict[str, Any]) -> bool:
        blob = "\n".join(_texts_of(p)).lower()
        if any(n in blob for n in low_names) or any(q in blob for q in low_quotes):
            return True
        return any(only_here(c) for c in _candidates(p))

    def name_tainted(name: str) -> bool:
        flat = name.replace("-", " ").replace("_", " ").replace(".", " ")
        stems = {re.sub(r"\.[a-z0-9]{1,5}$", "", n) for n in low_names}
        if any(s and (s in name or s.replace("-", " ").replace("_", " ") in flat) for s in stems):
            return True
        return any(only_here(w) for w in _WORD.findall(flat) if len(w) >= 4)

    return tainted, name_tainted


def redaction_plan(doc_id: str, names: List[str], texts: List[str], quotes: List[str],
                   elsewhere: Callable[[str], bool],
                   rows: List[Tuple[int, str, Dict[str, Any]]]
                   ) -> Tuple[List[int], Dict[int, Dict[str, Any]]]:
    """(event ids to delete, {event id: rewritten payload}) for the recipe events when `doc_id` is
    redacted. `names`: the document's id and source names; `texts`: its text (every version);
    `quotes`: the passages its figures quoted; `elsewhere(term)`: whether a SURVIVING document
    also contains the term (then it is not this document's to withhold).

    * a saved version that names the document, quotes it, or holds a term found only in it is
      QUARANTINED: code and description withheld, parameter texts dropped (names and types kept);
    * a recipe whose NAME holds such a term is renamed `withheld-<random>` in all its events;
    * runs that read the document, runs whose input list was cut, and every run of a recipe that
      lost a run or a version this way are deleted (its state is then `unrun`, not a stale older
      run's); no run keeps a `result_sha` (older payloads)."""
    import secrets
    tainted, name_tainted = taint_checks(doc_id, names, texts, quotes, elsewhere)
    delete: List[int] = []
    update: Dict[int, Dict[str, Any]] = {}
    hit: set = set()
    rename: Dict[str, str] = {}
    for eid, kind, p in rows:
        name = p.get("name")
        if not isinstance(name, str):
            continue
        if name not in rename and name_tainted(name):
            rename[name] = f"withheld-{secrets.token_hex(4)}"
        if kind == SAVED and not p.get("quarantined") and tainted(p):
            q = dict(p)
            q["code"] = WITHHELD_CODE
            q["code_sha"] = sha(f"withheld:{eid}")
            q["description"] = WITHHELD_DESC
            q["params"] = [{"name": s["name"], "type": s.get("type", "any"),
                            "required": bool(s.get("required", True))}
                           for s in p.get("params") or [] if isinstance(s, dict) and "name" in s]
            q["quarantined"] = True
            update[eid] = q
            hit.add(name)
        elif kind == RUN:
            ins = p.get("inputs") or []
            if any(isinstance(s, dict) and s.get("doc_id") == doc_id for s in ins) \
                    or int(p.get("inputs_total") or 0) > len(ins):
                delete.append(eid)
                hit.add(name)
    hit |= set(rename)
    for eid, kind, p in rows:
        name = p.get("name")
        if eid in delete or not isinstance(name, str):
            continue
        if kind == RUN and name in hit:
            delete.append(eid)
            update.pop(eid, None)
            continue
        q = update.get(eid, p)
        if kind == RUN and "result_sha" in q:
            q = {k: v for k, v in q.items() if k != "result_sha"}
        if name in rename:
            q = dict(q, name=rename[name])
        if q is not p:
            update[eid] = q
    return sorted(set(delete)), update
