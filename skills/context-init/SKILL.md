---
name: context-init
description: Set up or extend the user's CanonGraph memory. Interview them about their world, draft a topology (entity types, how they're identified, how they relate), confirm it, and install it with the CanonGraph memory tools. Use when a user wants to start remembering things, set up their memory, or add a new kind of thing to track.
---

# Set up (or extend) the user's CanonGraph memory

> **Tool surface.** The verbs named below (`ingest`, `resolve`, `extend`, `schema`, ...) are separate tools on the lean and full surfaces. On the default slim surface the same verbs, with the same arguments, are actions of one tool: `manage(action="extend", args={...})`, `manage(action="create_profile", args={...})`, `manage(action="setup_apply", args={...})`. `manage(action="help")` lists the actions and `manage(action="help", topic=<action>)` shows one action's arguments. Counting and listing reads go through `run_script` on slim. Destructive actions keep their confirmations. Removing data (`redact`, `retract`, `merge`, `purge`, `delete_profile`) needs the user's own yes: CanonGraph asks them through the client before it runs. If the tool answers that it cannot ask them, tell the user what you want removed and why, and let them do it in the CanonGraph app; never try another route. For a quick note without this skill, use `remember`.

> **A memory never needs a designed schema (cg80).** Every memory starts from the same
> universal core — person, organization, document, figure, date / event, contract, risk / issue,
> decision, call, project — and grows automatically from its documents (packs, products, new
> types: undoable, never a question). To START remembering, create the memory on that core
> (`setup_apply create_simple {name}`, or `create_profile {name}`) and import documents; do NOT
> interview for a topology. Use this interview only when the person explicitly asks to design or
> change the kinds of thing their memory tracks.

Your job is to turn the way the user thinks about their world into a **topology** —
the schema CanonGraph uses to remember things — and install it. You are the brain;
CanonGraph's MCP tools (`create_profile`, `extend`, `get_topology`, …) are the deterministic
mechanic you call.

Work through the flow below. Keep it conversational: ask a few focused questions,
show a draft, refine, then install. Do not dump a wall of questions.

## 0. Preflight — are the memory tools here? (do this FIRST, every time)

CanonGraph runs inside the **CanonGraph desktop app**. The app installs this integration into
Claude Code, and the memory server is the app's own engine — there is nothing to install with
pip or uv, and no `canongraph` on your PATH. Call the **`memory_status`** MCP tool:

1. **There is no `memory_status` tool** (no CanonGraph memory tools in this session) → **STOP.**
   Do not improvise, do not fall back to remembering things in your own context. Tell the user,
   on its own line: *Open CanonGraph → Settings → AI → Connect Claude Code*, then start a new Claude Code session. (No app yet? It is a free
   download from github.com/jvattimo1/canongraph/releases.)
2. **It answers** → continue. It need not report a ready memory yet; a fresh install may have
   only the default one.

Anything else — a tool that errors, a memory that won't open — send the user to
**CanonGraph → Settings → Advanced** (engine status, version, the engine's own log).

Prefer the MCP tools. When a step genuinely needs the command line, it is the app's launcher —
always call it by its full, quoted path (it is not on PATH):

```bash
"$HOME/Library/Application Support/CanonGraph/bin/canongraph" <command>
```

## 1. Explain what's happening (briefly)

Tell the user, in one or two sentences: we're about to define the *shape* of what you'll
remember for them — the kinds of things (entity types), how each one is uniquely identified,
and how they relate. Once it's installed, they just talk to you and you'll remember the
salient facts.

## 2. Interview them (plain English)

Find out, with a few focused questions:

- **What kinds of things** do you want me to remember? (people, projects, clients, meetings,
  papers, decisions, companies, deals, books…)
- **What uniquely identifies each one?** A name? an email? an id? a codename? (This becomes
  the `resolution_keys` — the identity that dedupes re-mentions of the same thing.)
- **What do you want to know about each** (a few properties per thing)?
- **How do they relate?** (a person *works at* a company; a meeting *is about* a project;
  a decision *affects* a project…)
- **What questions** will you ask me most? (These become named queries.)

Prefer **broad-but-shallow**: a handful of entity types the user can grow later with
`extend`, not an exhaustive up-front ontology. Never invent domain the user didn't describe.

## 3. Draft a topology spec (YAML)

Write a draft to a temp file (e.g. `/tmp/cg-topology.yaml`). The shape:

```yaml
vertical: personal            # a short name for this world
entities:
  - key: person               # lowercase machine key
    label: Person             # graph node label
    properties: [name, email, role]
    resolution_keys: [email]  # identity: same email => same person (minimal + stable)
  - key: project
    label: Project
    properties: [name, status, started]
    resolution_keys: [name]
  - key: metric               # numeric facts need property_types
    label: Metric
    properties: [name, value, unit, period]
    resolution_keys: [name, period]
    property_types: {value: DOUBLE}
relationships:
  - key: works_on
    rel_type: WORKS_ON
    from: person
    to: project
    properties: [role]        # optional edge properties
  - key: mentions
    rel_type: MENTIONS
    from: project
    to: person
queries:
  - id: people_on_project
    description: "Who works on a given project"
    params: [project]
    cypher: |
      MATCH (p:Person)-[:WORKS_ON]->(pr:Project {name: $project})
      RETURN p.name AS person
```

Rules for a good draft:

- **`resolution_keys` are identity** — keep them minimal and stable (an email, an id, a
  codename). If a thing has no natural id, use `name`. Composite identity (e.g. a metric
  keyed by `[name, period]`) is fine.
- **Every entity type should carry a `name` property** even when its identity key is
  something else (email, ticket id, codename): `name` is the plain-language display name
  shown everywhere (search, describe, the viewer). Identity may be machine-y; the name a
  human sees never should be.
- Declare a `property_types: {field: DOUBLE}` for any numeric property.
- **When the user describes a property as having a fixed set of options** ("a deal is either
  sourced, diligence, or closed"), declare it as `enums: {stage: [sourced, diligence, closed]}`
  so free text snaps to the controlled set on write. Enums go on ordinary properties only —
  never on a `resolution_keys` or `references` property (identity and concept nodes have their
  own normalization; the validator rejects it).
- Add **2–3 genuinely useful named queries** in the topology's own query language (Cypher),
  based on the questions the user said they'll ask.

**Show the draft to the user in plain terms** ("I'll track people by email, projects by name,
and a works-on link between them; and I can answer 'who's on project X'"). Refine until they
approve. The install step validates the spec and refuses with the exact errors — fix the draft
and retry; nothing is half-installed.

## 4. Install it

**If a setup wizard is running** (you got here from `/setup`, or the report from `setup_apply`
with action `status` shows `state.phase` = `in-progress`): don't install directly — SUBMIT the draft into the wizard so the
user reviews it visually before its identity locks:

`setup_apply` with action `submit_draft` and args `{"yaml": "<the topology YAML>"}`.

The wizard's topology surface renders the draft (entity cards, locked resolution keys, the
relationship diagram, any blockers). Iterate with `request_revision` / `submit_draft` (the
surface shows the diff); when it is approved and clean, `approve_draft` with `{"name":
"<profile>"}` creates the memory. Then skip to step 6. Otherwise, install directly:

**New memory** — `create_profile` with `name` and `from_spec_yaml` (the YAML text), then
`use_profile` with that name to make it the active memory. A memory you have just created here and that is still empty is opened without asking the user. Any other switch asks the user to allow it (once per session by default); if your app cannot ask, they open it in CanonGraph themselves. (Use a short name, e.g. the user's
name or `default`. The CanonGraph app shows the new memory in its switcher at once.)

**Extending an existing memory** — add new entity/relationship types or properties. Extend is
**additive-only** (it never drops or renames), and it rebuilds the graph from the immutable
log under the new schema. Always preview first:

1. `extend` with `topology` = the YAML and `dry_run: true` — shows what WOULD be added;
2. `extend` with the same `topology` — apply.

For extend, the spec you pass is the **full new topology** (current + additions — read the
current one with `get_topology`), and it must be a superset of it. If the dry run reports it
isn't additive, you're trying to remove/rename something — revise the draft.

## 5. The wiring is the app's job

Claude Code is already connected (that is how these tools exist). To give the same memory to
Claude Desktop, Cursor or Codex, the user presses **Connect** next to that client in
**CanonGraph → Settings → AI** — the app writes the client's config, pointing at its own
launcher, with a backup. Don't hand-edit client configs.

## 6. Confirm + teach usage

Run a readiness check and show what you built: `memory_status` (the active memory, ready or
not, its counts) and `get_topology` (the types you just installed). An empty memory at first is
expected.

Then teach the user how to use it, in their words:

- **"Just talk to me."** As we work, I'll remember salient facts into your graph (that's the
  `capture` skill) — decisions, who's who, how things relate.
- **Ask me** "what do you know about X?" and I'll pull from the graph and any documents.
- **"Why do you believe that?"** — I'll show an entity, its relationships and its *provenance*
  (who added it, from what source) with `describe_entity`; the app's Graph screen shows the same.
- **"Forget that document"** — `redact` permanently forgets a specific document.
- Want to track a **new kind of thing** later? Just tell me and I'll run this extend flow.

Also disclose auto-capture in one plain line, e.g.: *"I'll also automatically remember each
session as searchable memory when it ends — an extractive record of the substantive turns, not
an AI summary. Turn it off anytime — just ask me (`setup_apply set_capture {auto: false}`), or remove the
integration in CanonGraph → Settings → AI."*

## Guidance

- Broad-but-shallow beats exhaustive: give the user a topology they can grow.
- Never invent domain the user didn't describe.
- Keep `resolution_keys` minimal and stable — they are identity, and changing them later is a
  bigger migration than adding a property.
