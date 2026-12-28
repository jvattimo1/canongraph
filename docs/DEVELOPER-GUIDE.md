# Developer guide

Build on CanonGraph: connect your own tools to a project's documents, add data from code, add a view to
the app, or change the engine itself.

In the app the unit of work is a **project**. In code, commands and routes the same thing is called a
**profile** or a **memory**.

## Choose where to start

| You want to | Use | Section |
|---|---|---|
| Let an AI app or agent read a project | The connector (MCP) | [Connect an MCP client](#connect-an-mcp-client) |
| Get exact counts and totals | `run_script` | [Compute with run_script](#compute-with-run_script) |
| Search or add documents from a program | The HTTP API | [Call the HTTP API](#call-the-http-api) |
| Show a table or chart in the app | A panel | [Add a panel](#add-a-panel) |
| Teach it the words of your field | A topology file | [Describe your field](#describe-your-field) |
| Read a new file type, or fix the engine | The source | [Find your way in the code](#find-your-way-in-the-code) |

## Set up

You need Python 3.13. The app itself needs an Apple silicon Mac; the engine and its commands also run on
Linux, without text recognition for scans.

```bash
git clone https://github.com/jvattimo1/canongraph.git
cd canongraph
python3.13 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev,onnx,pdf,docs,calls]"
```

**Work in a separate folder.** The commands and the app share `~/.canongraph`. Point `CANONGRAPH_HOME`
somewhere else while you develop, so your real projects are never touched:

```bash
export CANONGRAPH_HOME="$HOME/cg-dev"
canongraph init --name guide
```

Make two small files and add them:

```bash
cat > supplier-review.md <<'EOF'
# Supplier review

Alder Freight pays Birch Hosting EUR 42,000 a year. The contract ends on 30 June 2027.
EOF

cat > vendors.csv <<'EOF'
vendor,annual_eur
Birch Hosting,42000
Cedar Telecom,18500
Elm Software,27300
EOF

canongraph ingest-file supplier-review.md --profile guide
canongraph ingest-file vendors.csv --profile guide
```

Files are read only from inside your home folder. Set `CG_INGEST_ROOTS` to allow another place.

## Connect an MCP client

Claude Desktop, Claude Code, Codex and Cursor connect with one click in the app, under **Settings, then
AI**. Claude Code and Codex then work in any terminal, including Warp. Any other client that can start a local MCP server over stdio needs a command and its arguments:

```json
{
  "mcpServers": {
    "canongraph": {
      "command": "/path/to/canongraph/.venv/bin/canongraph",
      "args": ["serve", "--profile", "guide"],
      "env": { "CANONGRAPH_HOME": "/path/to/cg-dev" }
    }
  }
}
```

`canongraph config --profile guide` prints a starting point for this. With the app installed, use its
launcher as the command instead, written out as a full path, with `"args": ["serve"]`:
`~/Library/Application Support/CanonGraph/bin/canongraph-mcp`.

The client gets seven tools:

| Tool | What it does | Main arguments |
|---|---|---|
| `search` | One line per result: document, place and a snippet | `query`, `k`, `expand` |
| `read` | A document, page, slide, cell range or minute of a call | `doc`, `at`, `cursor` |
| `map` | How people, companies and documents are connected | `entity`, `other` |
| `run_script` | Runs a short read-only program and returns its result | `code`, or `recipe` and `params` |
| `what_changed` | What newly added documents changed | `since` |
| `remember` | Saves a note for later sessions | `text`, `title` |
| `manage` | Everything else, including writing | `action`, `args` |

`manage(action="help")` lists every action, and `manage(action="help", topic="ingest_document")` explains one.

**The pattern that works:** `search` to find the place, `read` to see it in full, then cite the document
and its place. `map` tells you where to look; it is not evidence.

From Python, with the official `mcp` package:

```python
import asyncio
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

# stdio servers do not inherit your whole environment, so pass the folder explicitly
SERVER = StdioServerParameters(
    command="/path/to/canongraph/.venv/bin/canongraph",
    args=["serve", "--profile", "guide"],
    env={"CANONGRAPH_HOME": "/path/to/cg-dev"},
)

async def main():
    async with stdio_client(SERVER) as (reader, writer):
        async with ClientSession(reader, writer) as session:
            await session.initialize()
            reply = await session.call_tool(
                "search", {"query": "When does the hosting contract end?", "k": 3}
            )
            print(reply.content[0].text)

asyncio.run(main())
```

## Compute with run_script

An AI model should not add up a column in its head. `run_script` runs a short JavaScript program next to
the data and returns the result with the cells it came from:

```js
const { tables } = await cg.tables({ op: "list", doc_id: "vendors.csv" });
return await cg.tables({
  op: "aggregate",
  table: tables[0].table,
  metrics: ["sum:annual_eur"],
});
```

This returns 87800 and cites the three cells behind it.

| Function | Use it for |
|---|---|
| `cg.search`, `cg.read`, `cg.grep` | Finding and reading text |
| `cg.tables`, `cg.sql` | Rows, sums and joins over spreadsheets |
| `cg.figures` | Figures with their period, unit and source |
| `cg.query` | Counts and lists over documents and facts |

`read(doc="@api")` returns the full TypeScript definitions. Programs run in a sandbox with no files,
network or timers, for up to about 5 seconds of processor time. The sandbox needs macOS; elsewhere the
tool is switched off.

## Call the HTTP API

Start the server with a token. It refuses to start without one, and listens only on your own computer
unless you change `CG_HOST`.

```bash
export CG_AUTH_TOKEN="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
CG_TRANSPORT=http canongraph serve --profile guide
```

In another terminal, with the same token:

```bash
curl http://127.0.0.1:8000/api/v1/search \
  -H "Authorization: Bearer $CG_AUTH_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"query": "When does the hosting contract end?", "k": 3}'
```

Each item in `passages` has its `text`, its `doc_id`, and a `locator` that says where in the document it is.

| Method and path | What it does |
|---|---|
| `GET /api/v1/health` | Reports whether the engine is well |
| `POST /api/v1/search` | Searches the project |
| `GET /api/v1/documents` | Lists the documents |
| `POST /api/v1/ingest_document` | Adds a document's text |
| `POST /api/v1/ingest` | Adds facts: things and how they relate |

A missing or wrong token gets a 401. For several people, set `CG_TOKENS` in place of the single token,
for example `alice:TOKEN_A:writer,bob:TOKEN_B:reader`. The roles are `reader`, `writer` and `admin`. Set
`CG_READ_ONLY=1` to refuse every write.

The API can still change between versions. Pin the version you build against.

### Add documents from another system

A connector is any program that calls the API. Send the text with a stable `doc_id`: sending the same id
again adds a new version of that document, not a second copy.

```bash
curl http://127.0.0.1:8000/api/v1/ingest_document \
  -H "Authorization: Bearer $CG_AUTH_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"doc_id": "wiki/onboarding", "source": "Team wiki", "text": "New suppliers are approved by the operations lead."}'
```

Two small programs to copy are in [`examples/`](../examples/README.md): one sends a folder of text files, the
other sends facts. Both can show what they would send with `--dry-run`. Spreadsheets, PDFs and Office files
should go in as files, through the app or `canongraph ingest-file`, so that their pages and cells are kept.

## Add a panel

A panel is a saved table, chart, list, number, timeline or checklist in the app. It is worked out again
from the documents each time it opens. It is data, not code: it names a saved script and how to draw the result.

1. **Write the script** and try it with `run_script`. Return one object per row, and keep `doc_id` and
   `locator` in each so every row has its source:

   ```js
   const { tables } = await cg.tables({ op: "list", doc_id: "vendors.csv" });
   const r = await cg.tables({ op: "read", table: tables[0].table });
   return r.rows.map((row) => ({
     vendor: row.values.vendor,
     annual_eur: row.values.annual_eur,
     doc_id: "vendors.csv",
     locator: row.citations[0].cell,
   }));
   ```

2. **Save it** with `manage(action="recipe_save")`, giving a `name`, the `code` and a `description`.
3. **Propose the panel** with `manage(action="panel_save")` and these arguments:

   ```json
   {
     "name": "spend-by-vendor",
     "title": "Spend by vendor",
     "recipe": "spend-by-vendor",
     "display": { "type": "chart", "options": { "kind": "bar", "x": "vendor", "y": ["annual_eur"] } }
   }
   ```

4. **The person approves it**, in their AI app or on the Overview in CanonGraph. A program cannot approve its own panel.

With Claude Code you can simply ask for a panel: the `extend` skill follows these steps.

## Describe your field

A topology is a YAML file that names the kinds of things worth finding, such as organizations, contracts and
systems, and how they relate. The descriptions matter: the reader uses them to decide what to look for.

```yaml
vertical: suppliers

entities:
  - key: organization
    label: Organization
    description: A company that buys or sells a service.
    properties: [name, headquarters]
    resolution_keys: [name]
  - key: contract
    label: Contract
    description: A signed agreement with a supplier.
    properties: [title, end_date]
    resolution_keys: [title]

relationships:
  - key: supplied_by
    rel_type: SUPPLIED_BY
    label: Supplied by
    from: contract
    to: organization
```

`resolution_keys` say what makes two mentions the same thing, so choose a property that doesn't change.
Check the file with `canongraph validate suppliers.yaml`. Working examples are in `topologies/`.

## Find your way in the code

Every change to a project is added to an event log and never edited in place. Everything else, such as the
search index and the Overview, is worked out from that log and can be rebuilt.

```mermaid
flowchart LR
  F["Files and calls"] --> R["Readers"]
  R --> L[("Event log")]
  L --> P["Search index, tables, connections"]
  P --> M["Connector (MCP)"]
  P --> H["HTTP API"]
  M --> A["AI apps"]
  H --> D["Desktop app"]
```

| To change | Look in | Tests to start with |
|---|---|---|
| How a file type is read | `canongraph/extract/` | `tests/test_extract_*.py` |
| Spreadsheet tables and sums | `canongraph/tabular/` | `grep -l tabular tests/*.py` lists them |
| The seven tools | `canongraph/slim.py` | `tests/test_mcp_write_gates.py` |
| The functions in `run_script` | `canongraph/codemode/` | `tests/test_codemode*.py` |
| HTTP routes | `canongraph/server_rest.py` | `tests/test_rest_write_gates.py` |
| Templates | `canongraph/templates/` | `tests/test_templates_*.py` |
| Calls and transcripts | `canongraph/calls/` | `tests/test_calls_*.py` |
| The screens | `desktop/app/src/` | `npm test` in `desktop/app` |
| The Mac shell and recorder | `desktop/src-tauri/src/` | `cargo test --locked` |

**Rules that keep it trustworthy**

- Every fact keeps its source. Don't add a figure without a document and a place in it.
- Every write checks the caller's role where it runs. A new write route without that check fails the tests.
- A new route the app calls must be listed in `desktop/src-tauri/allowed_routes.txt`.
- Nothing new may send text off the computer without the person agreeing first. If network behaviour
  changes, update `legal/NETWORK_INVENTORY.md`.
- Never use real documents, names or addresses in code, tests or issues.

## Run the app and the tests

See every screen with sample data, without building the engine:

```bash
cd desktop/app
npm ci
npm run dev
```

Run the tests that cover your change, then the wider set before you open a pull request:

```bash
python -m pytest -q tests/test_extract_registry.py   # one file
python -m pytest -q                                  # the whole engine suite; long
cd desktop/app && npm test                           # the screens
```

If you change search, run the benchmark before and after, on the same computer:

```bash
python benchmarks/run.py --fetch-models   # first time only
python benchmarks/run.py
```

Building the full app takes more tools. The steps are under "Build from source" in the
[README](../README.md#build-from-source).

## When something goes wrong

| What you see | What to do |
|---|---|
| `unauthorized` (401) | Use the same `CG_AUTH_TOKEN` in both terminals |
| "only ingests files inside…" | Move the file into your home folder, or set `CG_INGEST_ROOTS` |
| An empty project | Check `CANONGRAPH_HOME` and `--profile`; the client may be opening another one |
| No `run_script` tool | It needs the macOS sandbox |
| Anything else | Run `canongraph doctor` |

## Go further

- [Technical reference](TECHNICAL.md): how each part works
- [Contributing](../CONTRIBUTING.md): how changes are proposed and reviewed
- [Limitations](../LIMITATIONS.md): what doesn't work yet
- [Security](../SECURITY.md): how to report a problem privately
