# Example connectors

Two small, **runnable** reference scripts that get data into CanonGraph over its REST
API. They are **starting points to copy and adapt — not a framework**. There is no
plugin system to learn: a "connector" in CanonGraph is simply *anything that calls the
API*. These two just show the shapes.

Both are **standard-library only** (`urllib` + `json`) — they run with a bare Python, no
`pip install`, no dependencies.

| Script | What it does |
|---|---|
| [`ingest_folder.py`](ingest_folder.py) | Walk a folder, read each `.md`/`.txt` file, and POST it to `/api/v1/ingest_document` (one document per file; `doc_id` = path relative to the folder, `source` = filename). |
| [`ingest_facts.py`](ingest_facts.py) | POST a couple of structured facts (two entities + a relationship) to `/api/v1/ingest`, illustrating the event shape. |

## Run them

**1. Start the server over HTTP with a token:**

```bash
export CG_AUTH_TOKEN="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
CG_TRANSPORT=http canongraph serve
```

**2. In another shell, point the scripts at it and run:**

```bash
export CG_AUTH_TOKEN=...            # the same token you started the server with
export CG_BASE_URL=http://127.0.0.1:8000   # optional; this is the default

# Preview first — prints exactly what WOULD be sent, POSTs nothing:
python examples/ingest_folder.py ./my-notes --dry-run
python examples/ingest_facts.py --dry-run

# Then actually ingest:
python examples/ingest_folder.py ./my-notes
python examples/ingest_facts.py
```

## Config & conventions (shared by both)

- **`CG_BASE_URL`** — server base URL. Default `http://127.0.0.1:8000`.
- **`CG_AUTH_TOKEN`** — bearer token, **read from the environment only**. Never hard-code
  a token; nothing here writes a secret to disk.
- **`--dry-run`** — prints what would be sent and makes **no** network call.
- **Clear errors** — a wrong token and an unreachable server each produce a plain,
  actionable message instead of a stack trace.

These scripts only **read local files** and **POST to the server you configure**. That's
all a connector is. For the two ways data gets into CanonGraph (LLM-driven vs.
programmatic), see the **"Getting data in"** section of the top-level [README](../README.md).
