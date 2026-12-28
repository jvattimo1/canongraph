#!/usr/bin/env python3
"""Reference connector: ingest a folder of text/Markdown files into CanonGraph.

This is a COPYABLE STARTING POINT, not a framework. A "connector" in CanonGraph is
just anything that calls the REST API — there is no plugin system to learn. This
script walks a folder, reads each `.md` / `.txt` file, and POSTs it to
`/api/v1/ingest_document` so `search` can retrieve its passages.

  * Standard library only (urllib + json) — runs with a bare Python, no `pip install`.
  * Reads its config from the environment:
        CG_BASE_URL     (default http://127.0.0.1:8000)
        CG_AUTH_TOKEN   (required unless --dry-run)   ← never hard-code a token
  * `--dry-run` prints exactly what it WOULD send and POSTs nothing.
  * Clear errors: a bad token and an unreachable server each get a plain message.
  * Skips anything that isn't `.md` / `.txt` (binary/other files are ignored).

Start the server first:

    CG_TRANSPORT=http CG_AUTH_TOKEN=... canongraph serve

Then, from another shell:

    export CG_AUTH_TOKEN=...
    python examples/ingest_folder.py ./my-notes
    python examples/ingest_folder.py ./my-notes --dry-run     # preview, sends nothing

Each file becomes one document: `doc_id` is its path relative to the folder (so a
re-run UPDATES the same document rather than duplicating it), and `source` is the
filename. Copy this file and adapt the discovery / payload logic to your own data.
"""
import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable, Dict, List

# Only these extensions are treated as ingestible text. Everything else is skipped.
TEXT_SUFFIXES = {".md", ".txt"}
DEFAULT_BASE_URL = "http://127.0.0.1:8000"


class ConnectorError(Exception):
    """A user-facing failure (bad token, unreachable server, HTTP error) with a clean message."""


def iter_text_files(root: Path) -> List[Path]:
    """Return the `.md` / `.txt` files under `root` (recursively), sorted for a stable order."""
    root = Path(root)
    return sorted(p for p in root.rglob("*")
                  if p.is_file() and p.suffix.lower() in TEXT_SUFFIXES)


def build_payload(path: Path, root: Path) -> Dict:
    """Build the `/api/v1/ingest_document` body for one file: `doc_id` is the path relative to
    `root` (POSIX-normalized so it is stable across OSes), `source` is the filename, `text` is
    the file's contents."""
    path, root = Path(path), Path(root)
    rel = path.relative_to(root).as_posix()
    return {"doc_id": rel, "text": path.read_text(encoding="utf-8", errors="replace"),
            "source": path.name}


def post_json(url: str, token: str, body: Dict,
              opener: Callable = urllib.request.urlopen) -> Dict:
    """POST `body` as JSON with `Authorization: Bearer <token>` and return the parsed response.

    `opener` is injectable purely so this is unit-testable without a live server; production
    callers use the default (`urllib.request.urlopen`). Translates the common failures into a
    `ConnectorError` carrying a message a human can act on."""
    data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST", headers={
        "Content-Type": "application/json",
        "Authorization": f"Bearer {token}"})
    try:
        with opener(req, timeout=30) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            raise ConnectorError(
                f"auth failed (HTTP {e.code}) — check CG_AUTH_TOKEN matches the token the "
                f"server was started with.") from e
        detail = ""
        try:
            detail = e.read().decode("utf-8", errors="replace")
        except Exception:
            pass
        raise ConnectorError(f"server returned HTTP {e.code}: {detail or e.reason}") from e
    except urllib.error.URLError as e:
        raise ConnectorError(
            f"cannot reach the server at {url}: {e.reason} — is it running? Start it with "
            f"`CG_TRANSPORT=http CG_AUTH_TOKEN=... canongraph serve`.") from e


def run(root, base_url: str, token: str, dry_run: bool,
        sender: Callable = post_json, out: Callable = print) -> Dict:
    """Discover text files under `root` and POST each to `/api/v1/ingest_document`.

    When `dry_run` is true, prints what WOULD be sent and calls `sender` zero times. `sender`
    is injectable for testing; the CLI passes the real `post_json`. Returns a summary dict."""
    root = Path(root)
    url = base_url.rstrip("/") + "/api/v1/ingest_document"
    files = iter_text_files(root)
    if not files:
        out(f"No .md/.txt files found under {root}")
        return {"would_send": 0, "sent": 0}
    if dry_run:
        for f in files:
            payload = build_payload(f, root)
            out(f"[dry-run] POST {url}  doc_id={payload['doc_id']!r} "
                f"source={payload['source']!r} ({len(payload['text'])} chars)")
        out(f"[dry-run] {len(files)} document(s) would be sent; nothing was posted.")
        return {"would_send": len(files), "sent": 0}
    sent = 0
    for f in files:
        payload = build_payload(f, root)
        result = sender(url, token, payload)
        chunks = result.get("chunks_indexed") if isinstance(result, dict) else None
        out(f"ingested doc_id={payload['doc_id']!r} "
            + (f"({chunks} chunks)" if chunks is not None else ""))
        sent += 1
    out(f"Done: {sent} document(s) ingested.")
    return {"would_send": len(files), "sent": sent}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Ingest a folder of .md/.txt files into CanonGraph via the REST API.",
        epilog="Config from env: CG_BASE_URL (default %s), CG_AUTH_TOKEN (required unless "
               "--dry-run)." % DEFAULT_BASE_URL)
    parser.add_argument("folder", help="folder to walk for .md/.txt files")
    parser.add_argument("--dry-run", action="store_true",
                        help="print what would be sent and POST nothing")
    parser.add_argument("--base-url", default=os.getenv("CG_BASE_URL", DEFAULT_BASE_URL),
                        help="server base URL (default: $CG_BASE_URL or %s)" % DEFAULT_BASE_URL)
    args = parser.parse_args(argv)

    root = Path(args.folder)
    if not root.is_dir():
        print(f"error: {args.folder!r} is not a directory", file=sys.stderr)
        return 2
    token = os.getenv("CG_AUTH_TOKEN")
    if not token and not args.dry_run:
        print("error: CG_AUTH_TOKEN is not set. Export it (never hard-code it), or use "
              "--dry-run to preview without sending.", file=sys.stderr)
        return 2
    try:
        run(root, args.base_url, token or "", dry_run=args.dry_run)
    except ConnectorError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
