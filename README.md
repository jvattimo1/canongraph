<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/canongraph-logo-dark.svg">
    <img src="assets/canongraph-logo.svg" alt="CanonGraph" width="380">
  </picture>
</p>

<h3 align="center">One connected memory for your files and calls, shared by every AI app you use.</h3>

<p align="center">
CanonGraph is a free, open-source Mac app. It reads your documents, spreadsheets, e-mail and calls, links them
into a knowledge graph, and gives the LLMs and AI apps you use one place to work from.
</p>

| **~60% fewer tokens** | **~40% less time** | **96% recall** | **15,000+ tests** |
|:---:|:---:|:---:|:---:|
| when an agent gathers from several file stores, and ~30% fewer with every file in one folder | than an LLM working from the original files | in the top five results of our search benchmark, with 60 files or 6,000 | run against the engine and the app |

<p align="center">
  <img src="docs/images/overview.png" alt="The Overview of a sample project: headline numbers, key documents and a timeline, each value linked to its source" width="900">
</p>

[How it works](#how-it-works) · [Everything you get](#everything-you-get) · [Install](#install) ·
[Connect your AI](#connect-your-ai) · [Workflows](#workflows) · [Performance](#performance) ·
[Privacy](#privacy) · [Developers](#for-developers)

## How it works

CanonGraph is a complete **GraphRAG** system that runs on your Mac. RAG (retrieval-augmented generation) means
an AI looks things up in your material before it answers. The graph adds how things connect: which people,
companies, systems and contracts appear where, and which document replaced which.

<p align="center">
  <img src="docs/images/how-it-works.png" alt="CanonGraph as six layers, from the bottom: your files and calls, unpacking, memory, graph, recall and your AI apps" width="640">
</p>

Your files and calls go in at the bottom, and your AI apps work from the top. Here is what each layer holds:

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/architecture-dark.svg">
    <img src="docs/images/architecture-light.svg" alt="Architecture: files are unpacked into passages, tables and transcripts, stored in memory, linked in a graph, searched by recall and used from your AI apps" width="900">
  </picture>
</p>

1. **Your files and calls.** Drop in a folder, watch one, or record a call. Your AI app can also bring in pages and calls
   from the tools it's connected to, such as Notion, Teams or Otter. Your originals are never changed.
2. **Unpacking.** Each file is split into passages, tables and transcripts that remember their page, cell or minute.
3. **Memory.** Everything is indexed by word and by meaning, and new versions are kept beside old ones.
4. **Graph.** The people, companies, products and contracts inside are linked to the passages that mention them.
5. **Recall.** Three kinds of search work together, the best passages come first, and sums are run as code.
6. **Your AI apps.** They ask, and get back passages with their sources. What you decide is there next time, in any of them.

While you're away, changed files in watched folders are read again. If you switch on re-reading, CanonGraph also goes
back over what's new when the app is idle: it links files and calls that belong together, updates its understanding of
the project and notes open questions. This is what we call dreaming, and you can undo any of it.

<p align="center">
  <img src="docs/images/graph-map.png" alt="The graph of a sample project: companies, people, places and the documents that mention them" width="900">
</p>

## Everything you get

All of it is free, with no account and no paid tier.

### Bring in almost anything

| Kind | Formats |
|---|---|
| Documents | PDF, Word (`.docx`, `.doc`), Pages, RTF, Markdown, plain text |
| Spreadsheets and data | Excel (`.xlsx`, `.xlsm`, `.xlsb`, `.xls`), Numbers, CSV, TSV, JSON, YAML, XML |
| Presentations | PowerPoint (`.pptx`, `.ppt`), Keynote |
| E-mail | `.eml` and Outlook `.msg`, with their attachments |
| Scans and photos | Scanned PDFs, PNG, JPEG, HEIC, TIFF, read with text recognition on your Mac |
| Calls | Audio and video (`.m4a`, `.mp3`, `.wav`, `.mp4`, `.mov`), transcripts (`.vtt`, `.srt`, Teams, Otter and others) |
| Whole folders | Drag in a folder or a zip |

### Record, transcribe and summarize calls

The call notes other tools charge a monthly subscription for:

- **Record any call** from your Mac, with no bot joining the meeting, or drop in a recording
- **Transcribe on your Mac**, in 25 European languages, with a separate label for each speaker
- **Recognise people** from one call to the next once you have named them
- **Get a summary** with decisions, actions, figures and open questions, each linked to the minute it was said
- **See what happened since the last call**, and get a one-page brief before the next one
- **Bring in calls from other tools**, such as Notion, Fireflies, Otter or Teams, through your AI app
- **Ask across calls and documents together**

<p align="center">
  <img src="docs/images/calls.png" alt="The Calls page: a sample call with its summary, actions and transcript" width="900">
</p>

### Stay up to date by itself

- **Watched folders.** Point it at a folder, including one synced by Google Drive, Dropbox or iCloud Drive.
  New and changed files are added on their own, and moved files are followed.
- **An Inbox folder** for each project: drop a file there from Finder.
- **Versions.** Drafts, finals and copies of one document are grouped, so the older one doesn't pass for the current one.
- **What changed.** See new documents, and figures that moved from one version to the next, with both sources.
- **Re-reading, or "dreaming".** When the app is idle, it goes back over what is new together with what it already
  knows. It links related documents and calls, updates its understanding of the project and notes open questions.
  You can see and undo every change. It is part of Reading, which you turn on for each project.

### Remember across sessions and AI apps

- Save a decision in one AI app and pick it up in another
- See which AI app asked what, and which documents it read
- Correct a value once and the correction is kept
- Link projects so one can draw on another, or keep them fully apart

<p align="center">
  <img src="docs/images/projects.png" alt="The Projects map: sample projects, with lines between the ones that are linked" width="900">
</p>

### Turn it into finished work

- **Templates.** Start from a finished PowerPoint, Word, Excel, HTML or text file. CanonGraph shows what your project
  can fill, and your AI app makes a new version in the same look, with its figures cited.
- **Overview.** A live page for each project: headline numbers, key documents, people, systems, vendors and a timeline.
- **Panels.** Ask your AI app for a table, chart, list, checklist or timeline, and keep it on the page. It updates with your documents.
- **Exact maths.** Counts, sums and joins over spreadsheets run as code and come back with their cells.

<p align="center">
  <img src="docs/images/templates.png" alt="The Templates page: a sample deck, and the parts the project can fill" width="900">
</p>

## Install

You need a Mac with Apple silicon (M1 or later), macOS 13.3 or later and 16 GB of memory.

1. Click **Download for Mac** on the [download page](https://canongraph.net/download/) (about 1.1 GB, with the search models inside).
2. Open the download and drag CanonGraph into Applications.
3. Open CanonGraph, make a project and drag in a folder. Or choose **Try the sample project** to look around first.

[Your first 15 minutes](docs/FIRST-RUN.md) goes through each step. Updates arrive in the app. A Windows version is coming.

## Connect your AI

Open **Settings, then AI**, find **AI apps that can use this project** and click **Connect**. Then start a new session in that app.

| You work in | How it connects |
|---|---|
| **Warp**, Terminal or iTerm | Connect Claude Code or Codex, then run `claude` or `codex` in any tab |
| **Claude Code** | One click. Also adds CanonGraph's skills and starts each session with what is new |
| **Claude Desktop** | One click |
| **Codex** | One click |
| **Cursor** | One click |
| **Warp's own agent**, or another MCP app | Paste the settings below |

```json
{
  "mcpServers": {
    "canongraph": {
      "command": "/Users/YOU/Library/Application Support/CanonGraph/bin/canongraph-mcp",
      "args": ["serve"]
    }
  }
}
```

In Warp, paste this into **MCP servers**, in its agent settings. The AI app follows the project you have open in
CanonGraph. AI apps that run only in a web browser can't reach it.

## Workflows

**In the terminal.** Start your AI tool and work as you normally would:

```text
> What changed in this project since Monday?
> Compare the two IT cost plans and show me what moved, with the cells.
> Fill my board-update deck from this project and cite every figure.
> Remember that we agreed to use the audited 2025 figures.
```

**For a live project.** Watch the shared folder. As drafts and data arrive they are read, linked and
compared with what came before. Ask what changed before you start the day.

**Around a call.** Open the brief, record the call, and get the summary with its actions. Then ask how what
was said fits the contract.

**For a deliverable.** Give it last quarter's deck, check what can be filled, and let your AI app make the new one.
Read it through before you send it.

**Across projects.** Link past work to a new project, and ask how you handled the same problem last time.

## Performance

| | |
|---|---|
| **Far fewer tokens** | About 60% fewer when an agent gathers from several file stores, and about 30% fewer than an LLM working from the original files in one folder, because your AI app reads what matters and not every file |
| **Much faster** | About 40% less time overall than an LLM working from the original files |
| **Holds up in long chats** | Answers stay as accurate late in a long chat as at the start |
| **96% recall** | In our search benchmark, the source that answers the question is in the top five results 96% of the time, with 60 files or 6,000 |
| **Bigger than a context window** | Only the passages that matter come back, the same ones each time you ask, and they're still there after the chat ends |
| **Ready for agents** | Scheduled tasks and agent loops work from the same project, with files, calls and notes in one place |
| **Built for better answers** | Sources to check, sums run as code, and current versions told apart from old ones |
| **Large projects** | Used on a real project of about 1,500 documents |
| **Tested extensively** | More than 15,000 automated tests, a repeatable search benchmark and side-by-side runs on real work |

Time and tokens were measured on a large real project, and answers were about as accurate. The 40% and 30% compare with
the same LLM working from the original files in one folder. The 60% is for unattended jobs, compared with the same LLM
using local stand-ins for file connectors, so live connectors may differ. One LLM was measured; others may differ too. The search benchmark uses small, clean files made for it.
You can run the [search benchmark](benchmarks/README.md) yourself.

## Privacy

- Your files, the graph, the search index, recordings and transcripts stay on your Mac, in `~/.canongraph`.
- Your AI app receives the passages it asks for, and may send them to its provider.
- Features that use a model, such as Reading and written call summaries, say who receives the text before you agree.
  You can choose a model that runs on your Mac.
- The app sends an anonymous "app opened" count with no content. You can switch it off.

More: [privacy](legal/PRIVACY.md) and [every network connection the app can make](legal/NETWORK_INVENTORY.md).

## Good to know

- Call recording is new and off until you turn it on. Turning on transcription downloads about 530 MB once. Tell people when you record.
- Written call summaries and Reading use an AI plan you already have, or a model on your Mac. A built-in summary needs neither.
- It runs on Macs with Apple silicon. Windows is planned.
- AI can be wrong. Open the source before you rely on a figure. [What doesn't work yet](LIMITATIONS.md).

# For developers

Connect any MCP client, call the HTTP API, add a panel or change the engine. Start with the
[developer guide](docs/DEVELOPER-GUIDE.md).

| Part | What it is |
|---|---|
| Store | An append-only event log in SQLite, one per project. The index, graph and Overview are rebuilt from it. |
| Readers | More than 30 file types. Each passage keeps its page, slide, cell or minute. |
| Search | Keyword, meaning and graph search combined, then re-ranked by a model on your Mac. |
| Connector | A local MCP server with seven tools: `search`, `read`, `map`, `run_script`, `what_changed`, `remember`, `manage`. |
| Desktop app | Tauri 2 (Rust) and Svelte 5, with the Python engine bundled beside it. |

[Technical reference](docs/TECHNICAL.md) · [Conventions for people and AI coding agents](AGENTS.md) · [Roadmap](ROADMAP.md)

## Build from source

You need the Xcode command line tools (`xcode-select --install`),
[uv](https://docs.astral.sh/uv/), Python 3.13, Node 22 with npm, Rust 1.77 or later and the Tauri
CLI (`cargo install tauri-cli --version "^2"`). The build bundles the search and extraction models
from your local Hugging Face cache, so fetch them once:

```bash
uv venv --python 3.13 .venv && VIRTUAL_ENV=.venv uv pip install -e ".[onnx,pdf,docs,calls]"

.venv/bin/canongraph warmup
.venv/bin/python -c "import canongraph.onnx_embed as e; e.OnnxEmbedder().embed(['x'])"
.venv/bin/python -c "import canongraph.onnx_rerank as r; r.cross_encoder()"

# GLiNER2 is exported to ONNX once, in a throwaway venv that has torch:
uv venv /tmp/cg-export && VIRTUAL_ENV=/tmp/cg-export uv pip install ".[spotter,onnx]" onnx
/tmp/cg-export/bin/python scripts/export_gliner2_onnx.py \
    --out ~/.cache/huggingface/canongraph-onnx/gliner2-base-v1
```

Then build and install:

```bash
./desktop/build.sh              # incremental; --full rebuilds everything, --no-install skips ~/Applications
./desktop/build.sh --dmg        # also builds the installer disk image
```

The app is signed ad hoc unless `CG_SIGN_IDENTITY` names a Developer ID. Details:
[docs/TECHNICAL.md](docs/TECHNICAL.md).

## Run the tests

```bash
.venv/bin/python -m pytest -q          # the engine suite; no external services, long: run the files you touch
cd desktop/app && npm ci && npm test   # the page
cd desktop/src-tauri && cargo test --locked   # the shell; needs llama/ and engine/ staged
```

## Feedback

In the app, open **Help**, then **Send feedback**. Or write to canongraphai@gmail.com, or post in
[Discussions](https://github.com/jvattimo1/canongraph/discussions). Please leave out client names and real documents.

## Contributing and security

Contributions are welcome: see [CONTRIBUTING.md](CONTRIBUTING.md). Never put real documents or personal data in an
issue, a test or a commit. To report a security problem privately, see [SECURITY.md](SECURITY.md).

## Licence

MIT, see [LICENSE](LICENSE) and [NOTICE](NOTICE). Third-party components keep their own licences:
[legal/THIRD_PARTY_NOTICES.md](legal/THIRD_PARTY_NOTICES.md). The CanonGraph name and logos are not covered by the MIT licence.
Screenshots show sample projects.
