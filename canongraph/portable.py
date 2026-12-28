"""Take a memory with you (CG 2.3): a portable `.canongraph` archive, and a plain export.

A `.canongraph` file is a zip:

    manifest.json        format, format_version, canongraph version, log schema version, the memory's
                         name, embedder identity, head event id, counts, and a sha256 + size for
                         every other file in the archive
    log.sqlite           the memory's event log (the truth) — copied with SQLite's online backup API,
                         so a memory in use exports a consistent snapshot
    topology.yaml        the schema cache (the log holds the schema; this is what a fresh open reads
                         before it syncs)
    assets/sha256/..     stored original files, content-addressed (their names ARE their checksums)

What is deliberately NOT in it: every derived store — `chunk_vec.sqlite` (vectors),
`embed_cache.sqlite`, `extraction_jobs.sqlite`, `extract_cache.sqlite` (cg31, the extraction model's
remembered answers), `document_sources.sqlite` (where files live on THIS
machine — private, and meaningless elsewhere), `graph.kuzu` and the engine lock. Import rebuilds the
projections from the log (the same replay every rebuild uses), so an imported memory's entities,
relationships and evidence are the exporter's, by construction.

Import is refused — with a message that says what to do — when the archive is from a NEWER log
schema or a newer archive format, when any checksum does not match, or when a member would land
outside the new memory's folder. It never overwrites an existing memory: it creates a new one.

The plain export (`export_graph`) is for people who want their data out: JSON or Markdown with every
entity, relationship and fact, each fact with its citations (document + quoted span).
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shutil
import sqlite3
import tempfile
import zipfile
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

FORMAT = "canongraph-archive"
FORMAT_VERSION = 1
SUFFIX = ".canongraph"
# Files of a memory folder that never travel: derived (rebuilt on import), machine-local, or live.
_DERIVED = ("chunk_vec.sqlite", "embed_cache.sqlite", "extraction_jobs.sqlite",
            "document_sources.sqlite", "extract_cache.sqlite", "graph.kuzu", "engine.lock",
            # cg246: what AI apps did in the project stays on this Mac: it never travels
            "question_log.sqlite", "session_log.off")
# cg332: re-reading's understanding (with the passes and judgments its earned values rest on) and its settings
REREADING_MEMBERS = ("rereading/understanding.json", "rereading/settings.json")
_MAX_MEMBER = 8 * 1024 ** 3         # one member, uncompressed
_MAX_TOTAL = 32 * 1024 ** 3          # the whole archive, uncompressed


class PortableError(ValueError):
    """A refusal a person can act on. `reason` is structural (the app branches on it)."""

    def __init__(self, message: str, reason: str):
        super().__init__(message)
        self.reason = reason


def export_dir() -> str:
    """Where exports land: CANONGRAPH_EXPORT_DIR, else ~/Downloads (created if missing)."""
    d = os.environ.get("CANONGRAPH_EXPORT_DIR") or os.path.join(os.path.expanduser("~"), "Downloads")
    os.makedirs(d, exist_ok=True)
    return d


def _unique_path(directory: str, stem: str, suffix: str) -> str:
    stamp = datetime.now().strftime("%Y-%m-%d")
    base = os.path.join(directory, f"{stem}-{stamp}")
    path, n = base + suffix, 2
    while os.path.exists(path):
        path, n = f"{base}-{n}{suffix}", n + 1
    return path


def _sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _version() -> str:
    try:
        from .cli import _version as v
        return str(v())
    except Exception:  # noqa: BLE001
        return "unknown"


def _log_facts(log_path: str) -> Dict[str, Any]:
    """Schema version, head event id and counts, read straight from a log file (read-only)."""
    con = sqlite3.connect(f"file:{log_path}?mode=ro", uri=True)
    try:
        con.row_factory = sqlite3.Row
        applied = {r[0] for r in con.execute("SELECT version FROM schema_version")}
        from .backends.log_base import _MIGRATIONS
        ahead = [v for v in applied if v > _MIGRATIONS[-1][0]]
        schema = max(ahead) if ahead else 0
        if not ahead:
            for version, _ddl in _MIGRATIONS:
                if version not in applied:
                    break
                schema = version

        def count(sql):
            try:
                return int(con.execute(sql).fetchone()[0])
            except sqlite3.Error:
                return None
        return {"schema_version": schema,
                "head_event_id": count("SELECT COALESCE(MAX(event_id), 0) FROM event_log") or 0,
                "counts": {"events": count("SELECT COUNT(*) FROM event_log"),
                           "entities": count("SELECT COUNT(*) FROM entity"),
                           "relationships": count("SELECT COUNT(*) FROM relationship"),
                           "documents": count("SELECT COUNT(*) FROM document")}}
    finally:
        con.close()


# ── export ─────────────────────────────────────────────────────────────────────────────────────

def export_archive(name: str, dest_dir: Optional[str] = None) -> Dict[str, Any]:
    """Write `<name>-<date>.canongraph` and return {path, bytes, manifest}."""
    from .profile import ProfileError, list_profiles, profile_dir, read_profile_meta
    if name not in list_profiles():
        raise ProfileError(f"there is no memory named {name!r}")
    root = profile_dir(name)
    from .sample import is_sample_dir
    if is_sample_dir(root):
        # cg265: an archive cannot carry the sample's mark (only `sample.create` writes it, so no archive
        # can make a project a sample), and an imported copy would be an unlabelled project of invented
        # facts that Reading could be switched on for. Refusing here is the simpler of the two ways out.
        raise PortableError("The sample project is invented data made to be tried and deleted, so it "
                            "cannot be exported. Make a project of your own to export.", reason="sample")
    log_src = os.path.join(root, "log.sqlite")
    if not os.path.exists(log_src):
        raise PortableError(f"memory {name!r} has no log yet — add something to it first",
                            reason="empty_memory")
    dest_dir = dest_dir or export_dir()
    out_path = _unique_path(dest_dir, name, SUFFIX)
    with tempfile.TemporaryDirectory(prefix="cg-export-") as tmp:
        snap = os.path.join(tmp, "log.sqlite")
        src = sqlite3.connect(f"file:{log_src}?mode=ro", uri=True)
        dst = sqlite3.connect(snap)
        try:
            src.backup(dst)          # the online backup API: a consistent snapshot of a live DB
        finally:
            dst.close()
            src.close()
        facts = _log_facts(snap)
        members: Dict[str, str] = {"log.sqlite": snap}
        topo = os.path.join(root, "topology.yaml")
        if os.path.exists(topo):
            members["topology.yaml"] = topo
        for rr in REREADING_MEMBERS:                  # cg332: what re-reading earned travels with the project
            p = os.path.join(root, *rr.split("/"))
            if os.path.isfile(p):
                members[rr] = p
        assets_root = os.path.join(root, "assets", "sha256")
        if os.path.isdir(assets_root):
            for shard in sorted(os.listdir(assets_root)):
                sd = os.path.join(assets_root, shard)
                if not os.path.isdir(sd):
                    continue
                for f in sorted(os.listdir(sd)):
                    if re.fullmatch(r"[0-9a-f]{64}", f):
                        members[f"assets/sha256/{shard}/{f}"] = os.path.join(sd, f)
        files = {arc: {"sha256": _sha256_file(p), "bytes": os.path.getsize(p)}
                 for arc, p in members.items()}
        meta = read_profile_meta(root)
        manifest = {
            "format": FORMAT, "format_version": FORMAT_VERSION,
            "canongraph_version": _version(),
            "created_at": datetime.now(timezone.utc).isoformat(),
            "memory": name,
            "embedder": meta.get("embedder"),
            "omitted": list(_DERIVED) + ["projections inside log.sqlite are rebuilt on import"],
            **facts, "files": files,
        }
        partial = out_path + ".partial"
        with zipfile.ZipFile(partial, "w", compression=zipfile.ZIP_DEFLATED, allowZip64=True) as z:
            z.writestr("manifest.json", json.dumps(manifest, indent=2, sort_keys=True))
            for arc, p in members.items():
                z.write(p, arc)
        os.replace(partial, out_path)
    try:
        os.chmod(out_path, 0o600)    # it is the whole memory — owner-only, like the memory itself
    except OSError:
        pass
    return {"path": out_path, "bytes": os.path.getsize(out_path), "manifest": manifest}


# ── import ─────────────────────────────────────────────────────────────────────────────────────

def read_manifest(path: str) -> Dict[str, Any]:
    """Open an archive and return its manifest — checks the format, not the contents."""
    if not isinstance(path, str) or not path.endswith(SUFFIX):
        raise PortableError("choose a .canongraph file (a memory exported from CanonGraph)",
                            reason="not_an_archive")
    if not os.path.isfile(path):
        raise PortableError(f"no file at {path}", reason="not_found")
    try:
        with zipfile.ZipFile(path) as z:
            manifest = json.loads(z.read("manifest.json"))
    except (zipfile.BadZipFile, KeyError, ValueError) as e:
        raise PortableError(f"this is not a readable CanonGraph archive ({e})",
                            reason="not_an_archive")
    if not isinstance(manifest, dict) or manifest.get("format") != FORMAT:
        raise PortableError("this is not a CanonGraph archive", reason="not_an_archive")
    return manifest


def _check_compatible(manifest: Dict[str, Any]) -> None:
    from .backends.log_base import SCHEMA_VERSION
    fv = manifest.get("format_version")
    if not isinstance(fv, int) or fv > FORMAT_VERSION:
        raise PortableError(
            f"this archive was made by a newer CanonGraph ({manifest.get('canongraph_version')}, "
            f"archive format {fv}); update CanonGraph to import it", reason="newer_format")
    sv = manifest.get("schema_version")
    if not isinstance(sv, int) or sv > SCHEMA_VERSION:
        raise PortableError(
            f"this memory was written by a newer CanonGraph ({manifest.get('canongraph_version')}, "
            f"log schema v{sv}; this one reads up to v{SCHEMA_VERSION}). Update CanonGraph, then "
            f"import it again — nothing was changed.", reason="newer_schema")


def inspect_archive(path: str) -> Dict[str, Any]:
    """What the app shows before importing: the manifest's summary and whether it can import."""
    m = read_manifest(path)
    out = {"path": path, "memory": m.get("memory"), "created_at": m.get("created_at"),
           "canongraph_version": m.get("canongraph_version"),
           "schema_version": m.get("schema_version"), "counts": m.get("counts") or {},
           "bytes": os.path.getsize(path), "importable": True, "problem": None}
    try:
        _check_compatible(m)
    except PortableError as e:
        out.update(importable=False, problem=str(e), reason=e.reason)
    from .profile import list_profiles
    out["suggested_name"] = _free_name(str(m.get("memory") or "imported"), list_profiles())
    return out


def _free_name(want: str, taken: List[str]) -> str:
    base = re.sub(r"[^A-Za-z0-9._-]+", "-", want).strip("-.") or "imported"
    if base not in taken:
        return base
    n = 2
    while f"{base}-{n}" in taken:
        n += 1
    return f"{base}-{n}"


def _safe_member(arc: str) -> bool:
    if arc.startswith("/") or "\\" in arc or any(p in ("", ".", "..") for p in arc.split("/")):
        return False
    return arc in ("log.sqlite", "topology.yaml") + REREADING_MEMBERS or bool(
        re.fullmatch(r"assets/sha256/[0-9a-f]{2}/[0-9a-f]{64}", arc))


def _unearn_imported(staging: str) -> None:
    """cg334: what re-reading noted arrives as annotations only. An archive is a file anyone can write: its
    passes, "Right" clicks and field records would make labels count at once on this Mac. They are dropped; a
    "Not right" (it only ever stops a value) is kept. A file that does not read as the understanding is dropped."""
    p = os.path.join(staging, "rereading", "understanding.json")
    if not os.path.isfile(p):
        return
    try:
        with open(p, encoding="utf-8") as f:
            u = json.load(f)
    except (OSError, ValueError):
        u = None
    if not isinstance(u, dict):
        os.remove(p)
        return
    t = u.get("trust") if isinstance(u.get("trust"), dict) else {}
    wrong = t.get("wrong") if isinstance(t.get("wrong"), dict) else {}
    u["trust"] = {"seen": {}, "right": {}, "judged": {},
                  "wrong": {str(k): str(v) for k, v in wrong.items() if isinstance(v, (str, int, float))}}
    meta = u.get("meta") if isinstance(u.get("meta"), dict) else {}
    for fields in meta.values():                 # a run id would count as one pass: none came from this Mac
        if isinstance(fields, dict):
            for rec in fields.values():
                if isinstance(rec, dict):
                    rec.pop("run", None)
    with open(p, "w", encoding="utf-8") as f:
        json.dump(u, f)


def import_archive(path: str, name: Optional[str] = None) -> Dict[str, Any]:
    """Create a NEW memory from an archive. Verifies every checksum before anything lands, writes
    into a staging folder and only then moves it into place, and rebuilds the projections."""
    from .profile import (validate_new_profile_name, canongraph_home, list_profiles, profile_dir,
                          write_profile_meta)
    manifest = read_manifest(path)
    _check_compatible(manifest)
    taken = list_profiles()
    name = (name or "").strip() or _free_name(str(manifest.get("memory") or "imported"), taken)
    validate_new_profile_name(name)                    # cg290: also for the name the archive carries
    if name in taken or os.path.exists(profile_dir(name)):
        raise PortableError(f"a memory named {name!r} already exists — pick another name",
                            reason="name_taken")
    files = manifest.get("files")
    if not isinstance(files, dict) or "log.sqlite" not in files:
        raise PortableError("the archive has no event log", reason="corrupt")
    home = canongraph_home()
    os.makedirs(home, exist_ok=True)
    staging = tempfile.mkdtemp(prefix=f".import-{name}-", dir=home)
    try:
        total = 0
        with zipfile.ZipFile(path) as z:
            names = set(z.namelist()) - {"manifest.json"}
            extra = names - set(files)
            if extra:
                raise PortableError(f"the archive holds files its manifest does not list "
                                    f"({sorted(extra)[:3]})", reason="corrupt")
            for arc, info in files.items():
                if not _safe_member(arc):
                    raise PortableError(f"refusing an unsafe path in the archive: {arc!r}",
                                        reason="unsafe_path")
                if arc not in names:
                    raise PortableError(f"the archive is missing {arc}", reason="corrupt")
                zi = z.getinfo(arc)
                total += zi.file_size
                if zi.file_size > _MAX_MEMBER or total > _MAX_TOTAL:
                    raise PortableError("the archive is too large to import", reason="too_large")
                dest = os.path.join(staging, *arc.split("/"))
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                h = hashlib.sha256()
                with z.open(zi) as src, open(dest, "wb") as out:
                    for block in iter(lambda: src.read(1 << 20), b""):
                        h.update(block)
                        out.write(block)
                if h.hexdigest() != (info or {}).get("sha256"):
                    raise PortableError(f"{arc} does not match its checksum — the archive is "
                                        f"damaged; nothing was imported", reason="checksum")
        # The imported log was projected on ANOTHER machine: zero the graph watermark so the first
        # open re-projects everything (vectors, keyword index, mentions) from the log.
        con = sqlite3.connect(os.path.join(staging, "log.sqlite"))
        try:
            con.execute("UPDATE projection_state SET last_projected_event_id=0")
            con.commit()
        except sqlite3.Error:
            pass
        finally:
            con.close()
        _unearn_imported(staging)
        if not os.path.exists(os.path.join(staging, "topology.yaml")):
            from .profile import _bundled_default_topology_to
            _bundled_default_topology_to(os.path.join(staging, "topology.yaml"))
        write_profile_meta(staging, {"name": name, "backend": "embedded",
                                     "embedder": manifest.get("embedder"),
                                     "migration": {"status": "committed"},
                                     "imported_from": {"memory": manifest.get("memory"),
                                                       "created_at": manifest.get("created_at"),
                                                       "canongraph_version":
                                                           manifest.get("canongraph_version")}})
        os.replace(staging, profile_dir(name))
        staging = None
    finally:
        if staging and os.path.isdir(staging):
            shutil.rmtree(staging, ignore_errors=True)
    try:
        os.chmod(profile_dir(name), 0o700)
    except OSError:
        pass
    rebuilt, note = _rebuild(name)
    return {"imported": name, "from": manifest.get("memory"), "rebuilt": rebuilt, "note": note,
            "counts": _log_facts(os.path.join(profile_dir(name), "log.sqlite"))["counts"],
            "manifest_counts": manifest.get("counts") or {}}


def _rebuild(name: str):
    """Replay the imported log into fresh projections now, through the engine's own bundle for
    that memory. If this process cannot (a different embedder is loaded), the first open of the
    memory does it instead — its watermark is zero, so the open re-projects everything."""
    from . import server as S
    try:
        with S._bind_profile(name):
            s = S._store()
            with s.write_lock():
                S._projector().rebuild_from_log(floor=S._demote_floor())
        return True, None
    except Exception as e:  # noqa: BLE001
        return False, (f"The search index is rebuilt the first time you open this memory "
                       f"({type(e).__name__}: {e}).")


# ── plain export ─────────────────────────────────────────────────────────────────────────────

def graph_dump(store) -> Dict[str, Any]:
    """Every entity, relationship and document id, with each fact's citations (doc + quote)."""
    from .display import display_name
    ents = store.current_entities()
    rels = store.current_relationships()
    docs = store.current_documents()
    text = {d["doc_id"]: d.get("text") or "" for d in docs}
    names = {e["entity_id"]: display_name(e) for e in ents}

    def cite(rows):
        out = []
        for r in rows:
            doc, a, b = r.get("doc_id"), r.get("char_start"), r.get("char_end")
            c = {"doc_id": doc}
            if isinstance(a, int) and isinstance(b, int) and doc in text and 0 <= a <= b:
                c.update(char_start=a, char_end=b, quote=text[doc][a:b])
            out.append(c)
        return out

    edge_ev = store.assertion_evidence_for_edges(
        [(r["rel_key"], r["from_entity_id"], r["to_entity_id"]) for r in rels])
    return {
        "entities": [{"id": e["entity_id"], "type": e["entity_type"], "name": names[e["entity_id"]],
                      "properties": e.get("properties") or {},
                      "citations": cite(store.assertion_evidence_for_entity(e["entity_id"]))}
                     for e in ents],
        "relationships": [{"type": r["rel_key"], "from": r["from_entity_id"],
                           "from_name": names.get(r["from_entity_id"]), "to": r["to_entity_id"],
                           "to_name": names.get(r["to_entity_id"]),
                           "properties": r.get("properties") or {},
                           "citations": cite(edge_ev.get(
                               (r["rel_key"], r["from_entity_id"], r["to_entity_id"]), []))}
                          for r in rels],
        "documents": [{"doc_id": d["doc_id"], "source": d.get("source")} for d in docs],
    }


def graph_markdown(dump: Dict[str, Any], memory: str) -> str:
    lines = [f"# {memory}", "",
             f"{len(dump['entities'])} entities · {len(dump['relationships'])} relationships · "
             f"{len(dump['documents'])} documents — exported "
             f"{datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}", ""]
    rels_of: Dict[str, List[Dict]] = {}
    for r in dump["relationships"]:
        rels_of.setdefault(r["from"], []).append(r)
    by_type: Dict[str, List[Dict]] = {}
    for e in dump["entities"]:
        by_type.setdefault(e["type"], []).append(e)

    def cites(cs):
        return [f"  - > “{c['quote'].strip()}” — *{c['doc_id']}*" if c.get("quote")
                else f"  - *{c['doc_id']}*" for c in cs]
    for t in sorted(by_type):
        lines += [f"## {t}", ""]
        for e in sorted(by_type[t], key=lambda x: str(x["name"]).lower()):
            lines += [f"### {e['name']}", ""]
            for k, v in sorted(e["properties"].items()):
                if k != "name":
                    lines.append(f"- **{k}:** {v}")
            for r in rels_of.get(e["id"], []):
                lines.append(f"- {r['type'].replace('_', ' ')} → {r['to_name']}")
                lines += cites(r["citations"])
            if e["citations"]:
                lines.append("- Sources:")
                lines += cites(e["citations"])
            lines.append("")
    lines += ["## Documents", ""] + [f"- {d['doc_id']}" for d in dump["documents"]] + [""]
    return "\n".join(lines)


def export_graph(name: str, fmt: str, store, dest_dir: Optional[str] = None) -> Dict[str, Any]:
    """Write `<name>-<date>.json` or `.md` (the active memory's store is passed in)."""
    if fmt not in ("json", "markdown"):
        raise PortableError("format must be 'json' or 'markdown'", reason="bad_format")
    dump = graph_dump(store)
    dest_dir = dest_dir or export_dir()
    path = _unique_path(dest_dir, name, ".json" if fmt == "json" else ".md")
    body = (json.dumps({"memory": name, **dump}, indent=2, ensure_ascii=False) if fmt == "json"
            else graph_markdown(dump, name))
    with io.open(path, "w", encoding="utf-8") as f:
        f.write(body)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return {"path": path, "bytes": os.path.getsize(path), "format": fmt,
            "counts": {"entities": len(dump["entities"]),
                       "relationships": len(dump["relationships"]),
                       "documents": len(dump["documents"])}}


# ── REST ────────────────────────────────────────────────────────────────────────────────────

def routes():
    import asyncio
    from starlette.responses import JSONResponse
    from starlette.routing import Route

    def _S():
        from . import server as S
        return S

    def _refusal(e: Exception):
        S = _S()
        from .profile import ProfileError
        if isinstance(e, PortableError):
            return S._RestError(400, str(e), reason=e.reason)
        if isinstance(e, ProfileError):
            return S._RestError(400, str(e))
        return e

    async def rest_export(request):
        """POST /v1/profiles/export {name?} — the archive lands in ~/Downloads (memory admin: it is
        the whole memory, written to disk)."""
        S = _S()
        S._memory_admin_gate("export a memory")
        body = await S._rest_body(request) if await request.body() else {}
        name = body.get("name") or S._resolved().name
        try:
            return JSONResponse(await asyncio.to_thread(export_archive, str(name)))
        except Exception as e:  # noqa: BLE001
            raise _refusal(e)

    async def rest_inspect(request):
        """GET /v1/profiles/import/inspect?path= — what an archive holds, before importing."""
        S = _S()
        S._memory_admin_gate("import a memory")
        try:
            return JSONResponse(await asyncio.to_thread(
                inspect_archive, request.query_params.get("path") or ""))
        except Exception as e:  # noqa: BLE001
            raise _refusal(e)

    async def rest_import(request):
        """POST /v1/profiles/import {path, name?} — a NEW memory from an archive."""
        S = _S()
        S._memory_admin_gate("import a memory")
        body = await S._rest_body(request)
        path = S._require_str(body, "path")
        name = body.get("name")
        if name is not None and not isinstance(name, str):
            raise S._RestError(400, "'name' must be a string")
        try:
            return JSONResponse(await asyncio.to_thread(import_archive, path, name))
        except Exception as e:  # noqa: BLE001
            raise _refusal(e)

    async def rest_export_graph(request):
        """POST /v1/export/graph {format: json|markdown} — the active memory, readable anywhere."""
        S = _S()
        S._memory_admin_gate("export a memory")
        body = await S._rest_body(request)
        fmt = body.get("format") or "markdown"
        try:
            return JSONResponse(await asyncio.to_thread(
                lambda: export_graph(S._resolved().name, str(fmt), S._store())))
        except Exception as e:  # noqa: BLE001
            raise _refusal(e)

    return [
        Route("/v1/profiles/export", rest_export, methods=["POST"]),
        Route("/v1/profiles/import/inspect", rest_inspect, methods=["GET"]),
        Route("/v1/profiles/import", rest_import, methods=["POST"]),
        Route("/v1/export/graph", rest_export_graph, methods=["POST"]),
    ]
