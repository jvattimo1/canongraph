# CanonGraph 2.0 — Desktop App Design Brief

> **History.** This is the brief the app was first built from. The principles and the visual language
> still hold; the list of screens and routes does not (there is no Review queue, for one). For the app as
> it is today, see [ARCHITECTURE.md](ARCHITECTURE.md) and [TECHNICAL.md](../TECHNICAL.md).

The app is the product: **drop documents in → they become a searchable, cited memory and a graph that
grows out of them → ask it anything and see the answer light up the graph.** Local-first (documents never leave the Mac). *Updated 2026-12-23: the app needs no account; it sends one anonymous, switchable "app opened" count (`desktop/src-tauri/src/usage.rs`).*

This brief is the contract for the new UI (`desktop/app/`, Svelte 5 + Vite + TypeScript). It replaces
the vanilla `desktop/ui/` tab by tab; when a screen is ported, the old one is deleted.

---

## 1. Principles

1. **Evidence is the brand.** Every fact, edge and answer sentence can show the exact quote it came
   from. Amber is reserved for evidence. If something has no evidence, say so plainly.
2. **Calm by default, alive on interaction.** Dark, quiet surfaces; motion and glow only where the
   user's attention already is (focus, hover, the answer being traced).
3. **One signature interaction: Ask → lit subgraph.** It must be delightful and fast.
4. **Never lie about state.** Engine down, model loading, extraction skipped, memory busy — each has
   an explicit, calm, actionable surface. No silent empties.
5. **Keyboard-first, mouse-friendly.** ⌘K palette everywhere; J/K/A/R in Review; `/` focuses Ask.

## 2. Information architecture

Left icon rail (56px, labels on hover) + top bar with the memory switcher and ⌘K.

| Screen | Purpose | Key engine routes (all `POST|GET /api/v1/...` via `CG.call`) |
|---|---|---|
| **Ask** (home) | Question box; answer = ranked cited passages (and later a synthesized answer); live graph pane beside it lighting cited entities | `POST search {query, top_k, rerank:true}` → `passages[] {text, doc_id, chunk_id, score, mentions[], citation{page,heading_path,char_start,char_end}}`; `GET neighbors/{id}` |
| **Library** | Drop zone + import tray; document list (name, type, pages, chunks, findings count, added); document detail with text + findings + remove (with preview) | `POST ingest_file {path}`; `GET documents`; `GET document/{doc_id}`; `GET documents/{id}/removal_preview`; `POST documents/{id}/forget {cascade}`; `POST documents/request_extraction` |
| **Graph** | Full-bleed WebGL graph; per-type filters; community hulls; search-to-focus; node dossier drawer with evidence, history, actions | `GET viewdata`; `GET entity/{id_or_name}`; `GET neighbors/{id}` |
| **Review** | Keyboard triage inbox of proposals; evidence quote in context; contradiction rows two-sided; bulk accept only of visible, filtered set | `GET proposals?status=pending&limit=&offset=&origin=`; `POST proposals/accept {ids}`; `POST proposals/reject {ids, reason}`; `POST proposals/clear` |
| **Schema** | Types + relations with live counts; descriptions; (Phase 4) rename / retire / promote with impact preview; "propose a schema from my documents" | `GET topology` (now); schema verbs arrive in Phase 4 — build the screen read-only first behind an `api.schema.*` module with typed stubs |
| **Settings** | Memories (create/switch/rename/delete), Models (status/download — Phase 5), Connections (Claude Code / Codex / Claude Desktop wiring), Appearance (theme, reduced motion), Diagnostics (engine log) | `GET profiles`, `POST profiles`, `POST use_profile`, `GET templates`, `GET clients`, `GET agents`, `GET memory_status` |

Global: drag a file/folder **anywhere** → import tray slides up (per-file status: queued → reading →
indexed → N findings / "extraction skipped: <reason>" / unchanged). Tauri events for drag-drop are
already granted (`core:event:allow-listen`); file picking and folder expansion use the Rust commands
`cg_pick_files`, `cg_expand_paths`.

Remove the fake "GitHub / Drive — soon" connectors.

## 3. Visual language

Dark-first. A light theme exists and is correct, but dark is the hero.

**Color tokens** (CSS custom properties; no hex outside `tokens.css`):
- `--bg-0 #07090d` (window) · `--bg-1 #0c0f15` (surface) · `--bg-2 #121620` (raised) · `--bg-3 #1a1f2b` (hover)
- `--line rgba(255,255,255,0.07)` hairlines · `--line-strong rgba(255,255,255,0.12)`
- `--text-0 #e8ecf3` · `--text-1 #a7b0c0` · `--text-2 #6b7486`
- **Accent (brand) `--accent #4de2ff`** — primary actions, focus rings, active nav, graph highlight
- **Evidence `--evidence #ffb547`** — quotes, citation markers, selected-evidence state. Never used for anything else.
- Status (desaturated, never the accent): ok `#5fd49a`, warn `#e6b85c`, danger `#ff6b7a`, info `#8aa4ff`
- Entity-type palette: 10 perceptually-spaced hues at equal lightness, assigned deterministically by type key hash; legible on `--bg-0`.

**Type:** Geist Sans for UI, Geist Mono for ids, counts and small caps labels (bundled woff2 — CSP is
`self` only; install `geist` from npm and copy the font files). Scale: 11 / 12 / 13 (base) / 15 / 18 /
24 / 32. Tabular numerals for counts. Mono uppercase 11px with 0.08em tracking for section labels.

**Depth:** three elevations. Flat pages are opaque. **Glass only for panels floating over the graph
canvas** (`backdrop-filter: blur(16px) saturate(140%)`, `--bg-1` at 72%). Soft accent glow
(`0 0 0 1px accent/40%, 0 0 24px accent/18%`) only on focus/active. Radius 10px panels, 8px controls,
999px chips.

**Motion:** 160–240ms, `cubic-bezier(.2,.8,.2,1)`. Signature flourish: when an answer lands, cited
nodes pulse once and edges between them draw a light sweep. Everything respects
`prefers-reduced-motion` (no pulses, instant transitions).

**Texture:** a very subtle radial vignette and a 1px grid (4% opacity) behind the graph only.

## 4. The graph

- **sigma.js v3 + graphology**, WebGL. ForceAtlas2 layout in a web worker (`graphology-layout-forceatlas2/worker`), stopped once settled; positions cached per memory in localStorage so reopening is instant.
- Node size = degree (sqrt), color = type palette, label on hover/zoom threshold (sigma renders labels on canvas — labels never enter the DOM; keep that property).
- **Communities**: Louvain (`graphology-communities-louvain`) → soft convex-hull tints behind clusters; zoomed-out view shows community labels = top-degree member names.
- **Focus + context**: selecting a node lights it and its 1–2 hop neighborhood; everything else fades to 8% opacity. Esc clears.
- **Filters**: per-type toggle chips with counts; "hide isolated nodes"; min-degree slider.
- **Dossier drawer** (glass, right): name, type, properties, **evidence list with the quote in context (amber highlight)** and a link to open the document at that span, relationships grouped by type, history, actions (Phase 4: retract / merge / alias / distrust).
- Scale target: smooth at 5k nodes / 20k edges on an M-series Mac.

## 5. Ask → lit subgraph

Layout: answer column (left, ~46%) + persistent graph pane (right). Question box at top, large (18px),
`/` to focus, ⌘↵ to submit.

- Results are **numbered citation cards**: quote (amber marker on the matched span), document name,
  page / heading path, score bar. Hover card [n] → its mentioned entities pulse in the graph pane.
- The graph pane shows the union of the cards' mentioned entities + 1 hop, with the rest dimmed. Click
  a node → dossier drawer.
- Empty state teaches: three example questions generated from the memory's own top entities.
- Phase 5 adds a synthesized answer above the cards (local model), each sentence carrying `[n]`
  markers that map to the cards. Build the component so that block can be inserted without redesign.

## 6. Review

Two-pane inbox. Left: list (type icon, label, doc name, confidence meter, salience badge, reconcile
verdict: new / enriches / disagrees / known). Right: the finding with its **evidence quote in
paragraph context**, what accepting will change (mini diff: "adds node X", "adds edge X → Y", "sets
role = CEO"), and a mini graph preview. Keys: J/K move, A accept, R reject, E edit, Shift+A accept all
**visible filtered** (count shown in the button; D13 — never a bulk decision the user can't see).
Contradictions render two-sided (old vs new with both quotes).

## 7. Engineering rules

- `desktop/app/` = Vite + Svelte 5 (runes) + TypeScript strict. Output to `desktop/app/dist`; Tauri
  `frontendDist` points there once the app reaches parity (keep `desktop/ui` until then).
- One typed API module `src/lib/api.ts` wrapping `window.__TAURI__.core.invoke("cg_call", {path, body, method})`
  (read `desktop/ui/app.js` for the exact contract incl. the 409 memory-busy handling). A dev mode
  with a mock transport (fixtures) so every screen can be built and screenshot in a browser without the engine.
- Stores: Svelte 5 runes classes per domain (`memory`, `library`, `review`, `graph`, `ask`), plus the
  invalidation bus semantics of the old `app.js` (ingest → library, review, graph refetch).
- **Security invariants (tests enforce):** no `{@html}`; no inline event handler attributes; no
  external URLs (fonts and libs bundled); CSP stays `self`; all hex colors live in `tokens.css`.
- Tests: vitest for stores/pure functions; Playwright (or vitest browser) smoke on the mock transport
  that screenshots each screen. Keep it lean.
- Accessibility: focus-visible rings, ARIA roles on the rail/tabs/listbox, contrast ≥ 4.5:1 for text.
