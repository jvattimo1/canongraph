# CanonGraph: what comes next

CanonGraph is a free, open-source (MIT), local-first macOS app with an MCP/REST server for agents. This
is what is being built or is next, and the gaps engineering could close; not a promise. Contributions
are welcome ([CONTRIBUTING.md](CONTRIBUTING.md)). What does not work today:
[LIMITATIONS.md](LIMITATIONS.md).

## Next

- **Complete answers.** Help AI apps say when an answer may be missing a document, and when the
  documents hold no answer.
- **What changed since.** One view of what moved between two dates, from document versions.
- **A faster first search** on large projects.
- **Windows**, with the same features as the Mac app.
- **Engine memory on large projects** (in progress). A project of about 1,500 documents still
  needs about 6 GB while open; the aim is far less.
- **An analysis workspace.** An open-ended place to ask, keep and revisit analyses over a project.

## Known gaps

- **Valid-time `as_of` queries.** `as_of` is transaction time ("what the log knew by then").
- **Cross-project search by name** (`profile=`) is keyword-only; linked projects are the exception.
- **Cross-project routing of captured facts (not yet shipped).** Capture files into the active
  project and never into another silently.
- **Conflicts** are being reworked; expect false alarms.
- **Team use** is for a trusted group: no permissions inside a project, and sync is signed additive
  replication, not a merge of concurrent edits.

## Not planned
- PyPI: discontinued. The app is the distribution ([docs/RELEASING.md](docs/RELEASING.md)).
