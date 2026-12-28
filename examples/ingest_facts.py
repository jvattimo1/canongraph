#!/usr/bin/env python3
"""Reference connector: POST a few structured facts into CanonGraph.

A COPYABLE STARTING POINT, not a framework. It shows the event shape that
`/api/v1/ingest` expects: entities and a relationship between them, sent as one
atomic batch. Adapt `build_events()` to your own topology's entity types and
relationship keys (see `get_topology` / `/api/v1/topology`).

  * Standard library only (urllib + json) — no `pip install`.
  * Config from the environment:
        CG_BASE_URL     (default http://127.0.0.1:8000)
        CG_AUTH_TOKEN   (required unless --dry-run)   ← never hard-code a token
  * `--dry-run` prints the exact JSON body and POSTs nothing.
  * Clear errors for a bad token / unreachable server.

Run:

    CG_TRANSPORT=http CG_AUTH_TOKEN=... canongraph serve      # in one shell
    export CG_AUTH_TOKEN=...
    python examples/ingest_facts.py --dry-run                 # preview the body
    python examples/ingest_facts.py                           # actually ingest

The sample facts below use the `person` / `organization` / `member_of` types from the
default topology, so this runs against a fresh `canongraph init` as-is.
"""
import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from typing import Callable, Dict, List

DEFAULT_BASE_URL = "http://127.0.0.1:8000"


class ConnectorError(Exception):
    """A user-facing failure (bad token, unreachable server, HTTP error) with a clean message."""


def build_events() -> List[Dict]:
    """Return a tiny, self-contained batch: two entities and one relationship between them.

    This is the shape `/api/v1/ingest` (and the `ingest` MCP tool) expect. An entity carries
    `entity_type` + `entity_key` + `payload.properties`; a relationship carries `rel_key` plus
    its `from_*` / `to_*` endpoints, which must reference entities (here, ones in this same
    batch). Swap these for your own topology's types."""
    return [
        {"kind": "entity", "entity_type": "person", "entity_key": "Ada Lovelace",
         "payload": {"properties": {"name": "Ada Lovelace", "role": "Engineer"}}},
        {"kind": "entity", "entity_type": "organization", "entity_key": "Analytical Engines",
         "payload": {"properties": {"name": "Analytical Engines", "kind": "company"}}},
        {"kind": "relationship", "payload": {
            "rel_key": "member_of",
            "from_type": "person", "from_key": "Ada Lovelace",
            "to_type": "organization", "to_key": "Analytical Engines",
            "properties": {}}},
    ]


def post_json(url: str, token: str, body: Dict,
              opener: Callable = urllib.request.urlopen) -> Dict:
    """POST `body` as JSON with `Authorization: Bearer <token>` and return the parsed response.

    `opener` is injectable so this is unit-testable without a live server. Translates common
    failures into a `ConnectorError` with an actionable message."""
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


def run(base_url: str, token: str, dry_run: bool,
        sender: Callable = post_json, out: Callable = print) -> Dict:
    """Build the sample events and POST them as one `/api/v1/ingest` batch.

    When `dry_run` is true, prints the JSON body and calls `sender` zero times. `sender` is
    injectable for testing; the CLI passes the real `post_json`. Returns a summary dict."""
    url = base_url.rstrip("/") + "/api/v1/ingest"
    events = build_events()
    body = {"events": events}
    if dry_run:
        out(f"[dry-run] POST {url}")
        out(json.dumps(body, indent=2))
        out(f"[dry-run] {len(events)} event(s) would be sent; nothing was posted.")
        return {"would_send": len(events), "sent": 0}
    result = sender(url, token, body)
    out(f"ingested {len(events)} event(s): {result}")
    return {"would_send": len(events), "sent": len(events)}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="POST a few structured facts (entities + a relationship) into CanonGraph.",
        epilog="Config from env: CG_BASE_URL (default %s), CG_AUTH_TOKEN (required unless "
               "--dry-run)." % DEFAULT_BASE_URL)
    parser.add_argument("--dry-run", action="store_true",
                        help="print the JSON body and POST nothing")
    parser.add_argument("--base-url", default=os.getenv("CG_BASE_URL", DEFAULT_BASE_URL),
                        help="server base URL (default: $CG_BASE_URL or %s)" % DEFAULT_BASE_URL)
    args = parser.parse_args(argv)

    token = os.getenv("CG_AUTH_TOKEN")
    if not token and not args.dry_run:
        print("error: CG_AUTH_TOKEN is not set. Export it (never hard-code it), or use "
              "--dry-run to preview without sending.", file=sys.stderr)
        return 2
    try:
        run(args.base_url, token or "", dry_run=args.dry_run)
    except ConnectorError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
