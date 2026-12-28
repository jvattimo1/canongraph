<script lang="ts">
  import Icon from "./Icon.svelte";
  import { ui, type Screen } from "../lib/stores/ui.svelte";
  import { placeOf } from "../lib/places";
  import { memory } from "../lib/stores/memory.svelte";
  import { graph } from "../lib/stores/graph.svelte";
  import { library } from "../lib/stores/library.svelte";
  import { ask } from "../lib/stores/ask.svelte";
  import { importer } from "../lib/stores/importer.svelte";
  import { fuzzyScore } from "../lib/fuzzy";
  import { conflictsShown } from "../lib/features";
  import { typeColorRef, typeLabel } from "../lib/palette";
  import { docDisplayName } from "../lib/format";
  import { hasTauri } from "../lib/transport";
  import { graphPrefs, type LayoutMode } from "../lib/stores/graphprefs.svelte";
  import { WORLDS, WORLD_ORDER } from "../lib/worlds";

  // Recent: the last things run from here (per install), shown first when the field is empty.
  const RECENT_KEY = "cg.palette.recent";
  function readRecent(): { id: string; label: string; icon: string; group: string }[] {
    try {
      return JSON.parse(localStorage.getItem(RECENT_KEY) || "[]");
    } catch {
      return [];
    }
  }
  let recent = $state(readRecent());
  function remember(it: { id: string; label: string; icon: string; group: string }) {
    if (it.id === "ask") return;
    recent = [{ id: it.id, label: it.label, icon: it.icon, group: it.group }, ...recent.filter((r) => r.id !== it.id)].slice(0, 6);
    try {
      localStorage.setItem(RECENT_KEY, JSON.stringify(recent));
    } catch {
      /* preference only */
    }
  }
  function runItem(it: Item) {
    remember(it);
    close();
    it.run();
  }

  interface Item {
    id: string;
    group: string;
    label: string;
    hint?: string;
    icon: string;
    color?: string;
    run: () => void;
  }

  let q = $state("");
  let active = $state(0);
  let input: HTMLInputElement | undefined = $state();
  let list: HTMLDivElement | undefined = $state();

  // cg153: named as the rail names them; `also` keeps the old names findable (Graph, Activity, Library)
  const NAV: { s: Screen; label: string; icon: string; also?: string }[] = [
    { s: "library", label: "Documents", icon: "library", also: "library files" },
    { s: "ask", label: "Ask", icon: "ask" },
    { s: "findings", label: "Findings", icon: "graph", also: "things to look at open questions actions" },
    { s: "conflicts", label: "Conflicts", icon: "split", also: "findings" },
    { s: "graph", label: "Links", icon: "graph", also: "findings graph" },
    { s: "activity", label: "History", icon: "activity", also: "findings activity undo" },
    { s: "templates", label: "Templates", icon: "layers", also: "outputs" },
    { s: "panels", label: "Panels", icon: "sliders", also: "outputs" },
    { s: "calls", label: "Calls", icon: "call" },
    { s: "projects", label: "Projects", icon: "map", also: "project map link group kind status" },
    { s: "settings", label: "Settings", icon: "settings" },
  ];

  function close() {
    ui.paletteOpen = false;
    q = "";
    active = 0;
  }

  const items = $derived.by(() => {
    const out: (Item & { score: number })[] = [];
    const query = q.trim();
    // recents are resolved against the live items below, so they still run (stale ones drop out)
    const recentIds = !query ? recent.map((r) => r.id) : [];
    const push = (it: Item, text: string, boost = 0) => {
      const s = fuzzyScore(query, text);
      if (s > 0) out.push({ ...it, score: s + boost });
    };
    if (query) {
      out.push({
        id: "ask",
        group: "Ask",
        label: `Ask “${query}”`,
        hint: "search this project",
        icon: "ask",
        score: 1000,
        run: () => {
          ui.go("ask");
          void ask.ask(query);
        },
      });
    }
    for (const n of NAV) {
      if (n.s === "conflicts" && !conflictsShown()) continue;
      const place = placeOf(n.s);
      const hint = place && place.tabs.length > 1 ? place.label : undefined;
      push({ id: "nav-" + n.s, group: "Go to", label: n.label, hint, icon: n.icon, run: () => ui.go(n.s) }, [n.label, hint, n.also].filter(Boolean).join(" "), 20);
    }
    push({ id: "import", group: "Actions", label: "Import files…", icon: "upload", run: () => (hasTauri() ? importer.chooseFiles() : ui.go("library")) }, "import files add documents");
    push({ id: "theme", group: "Actions", label: ui.effectiveTheme === "dark" ? "Switch to light theme" : "Switch to dark theme", icon: ui.effectiveTheme === "dark" ? "sun" : "moon", run: () => ui.setTheme(ui.effectiveTheme === "dark" ? "light" : "dark") }, "theme dark light appearance");
    if (query) for (const id of WORLD_ORDER) {
      const w = WORLDS[id];
      push({ id: "world-" + id, group: "Worlds", label: `World: ${w.label}`, hint: graphPrefs.prefs.world === id ? "current" : w.eyebrow, icon: "sparkle", run: () => { graphPrefs.set("world", id); ui.go("graph"); } }, `world theme look ${w.label} ${id}`, -4);
    }
    if (query) for (const [l, label] of [["force", "Force"], ["clusters", "Clusters"], ["radial", "Radial by type"], ["timeline", "Timeline"]] as [LayoutMode, string][]) {
      push({ id: "layout-" + l, group: "Worlds", label: `Layout: ${label}`, hint: graphPrefs.prefs.layout === l ? "current" : undefined, icon: "graph", run: () => { graphPrefs.set("layout", l); ui.go("graph"); } }, `layout arrange ${label}`, -6);
    }
    push({ id: "shortcuts", group: "Actions", label: "Keyboard shortcuts", hint: "?", icon: "keyboard", run: () => (ui.shortcutsOpen = true) }, "keyboard shortcuts keys help");
    if (conflictsShown()) push({ id: "conflicts-next", group: "Actions", label: "See where documents disagree", icon: "split", run: () => ui.go("conflicts") }, "conflicts disagree disagreements verify check differ");
    push({ id: "context-pack", group: "Actions", label: "Make a context pack…", hint: "a cited brief to copy", icon: "package", run: () => (ui.contextPackOpen = true) }, "context pack export brief markdown share");
    for (const m of memory.memories) {
      if (m.name === memory.active) continue;
      push({ id: "mem-" + m.name, group: "Switch project", label: m.name, hint: m.entities != null ? `${m.entities} items` : "", icon: "database", run: () => void memory.switchMemory(m.name) }, "project " + m.name);
    }
    if (query.length >= 2) {
      let n = 0;
      for (const node of graph.nodes) {
        if (node.type === "document") continue;
        const s = fuzzyScore(query, node.label);
        if (s >= 40) {
          out.push({
            id: "ent-" + node.id,
            group: "Items",
            label: node.label,
            hint: typeLabel(node.type),
            icon: "dot",
            color: typeColorRef(node.type),
            score: s - 5,
            run: () => {
              ui.go("graph");
              graph.select(node.id);
            },
          });
          if (++n > 40) break;
        }
      }
      for (const d of library.docs) {
        const name = docDisplayName(d);
        const s = fuzzyScore(query, name);
        if (s >= 40) {
          out.push({ id: "doc-" + d.doc_id, group: "Documents", label: name, hint: `${d.chunk_count ?? "?"} passages`, icon: "file", score: s - 8, run: () => ui.go("library", d.doc_id) });
        }
      }
    }
    if (!query && recentIds.length) {
      const byId = new Map(out.map((it) => [it.id, it]));
      recentIds.forEach((id, i) => {
        const it = byId.get(id);
        if (it) out.push({ ...it, id: "recent-" + id, group: "Recent", score: 10000 - i });
      });
    }
    out.sort((a, b) => b.score - a.score);
    // keep groups contiguous, in the order their best item ranks
    const order: string[] = [];
    for (const it of out) if (!order.includes(it.group)) order.push(it.group);
    return order.flatMap((g) => out.filter((it) => it.group === g).slice(0, g === "Items" ? 8 : 6));
  });

  $effect(() => {
    if (ui.paletteOpen) queueMicrotask(() => input?.focus());
  });

  $effect(() => {
    void q;
    active = 0;
  });

  function onKey(e: KeyboardEvent) {
    if (e.key === "Escape") {
      e.preventDefault();
      close();
    } else if (e.key === "ArrowDown") {
      e.preventDefault();
      active = Math.min(items.length - 1, active + 1);
      scroll();
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      active = Math.max(0, active - 1);
      scroll();
    } else if (e.key === "Enter") {
      e.preventDefault();
      const it = items[active];
      if (it) runItem(it);
    }
  }

  function scroll() {
    queueMicrotask(() => list?.querySelector(".row.active")?.scrollIntoView({ block: "nearest" }));
  }
</script>

{#if ui.paletteOpen}
  <div class="scrim" role="presentation" onclick={close}></div>
  <div class="palette glass" role="dialog" aria-modal="true" aria-label="Command palette">
    <div class="field">
      <Icon name="search" size={16} />
      <input
        bind:this={input}
        bind:value={q}
        onkeydown={onKey}
        placeholder="Ask a question, find an entity, jump anywhere…"
        aria-label="Command"
        aria-controls="palette-list"
        spellcheck="false"
        autocomplete="off"
      />
      <span class="kbd">esc</span>
    </div>
    <div class="list" id="palette-list" role="listbox" bind:this={list}>
      {#each items as it, i (it.id)}
        {#if i === 0 || items[i - 1].group !== it.group}
          <div class="label group">{it.group}</div>
        {/if}
        <button
          type="button"
          role="option"
          aria-selected={i === active}
          class="row"
          class:active={i === active}
          onmouseenter={() => (active = i)}
          onclick={() => runItem(it)}
        >
          <span class="ico" style:color={it.color ?? null}>
            {#if it.icon === "dot"}<span class="swatch"></span>{:else}<Icon name={it.icon} size={15} />{/if}
          </span>
          <span class="row-label truncate">{it.label}</span>
          {#if it.hint}<span class="row-hint">{it.hint}</span>{/if}
          {#if i === active}<Icon name="corner-down-left" size={13} class="enter" />{/if}
        </button>
      {:else}
        <div class="empty">Nothing matches “{q}”.</div>
      {/each}
    </div>
    <div class="foot mono">
      <span><span class="kbd">↑</span><span class="kbd">↓</span> navigate</span>
      <span><span class="kbd">↵</span> open</span>
      <span><span class="kbd">?</span> shortcuts</span>
      <span class="foot-right">CanonGraph</span>
    </div>
  </div>
{/if}

<style>
  .scrim {
    position: fixed;
    inset: 0;
    background: var(--bg-scrim);
    z-index: 90;
    animation: fade var(--dur-1) var(--ease);
  }
  @keyframes fade {
    from {
      opacity: 0;
    }
  }
  .palette {
    position: fixed;
    top: 14vh;
    left: 50%;
    width: min(640px, calc(100vw - 48px));
    transform: translateX(-50%);
    z-index: 91;
    overflow: hidden;
    animation: pop var(--dur-2) var(--ease);
  }
  @keyframes pop {
    from {
      opacity: 0;
      transform: translate(-50%, -6px) scale(0.985);
    }
  }
  .field {
    display: flex;
    align-items: center;
    gap: 12px;
    height: 54px;
    padding: 0 16px;
    color: var(--text-2);
    border-bottom: 1px solid var(--line);
  }
  .field input {
    flex: 1;
    background: none;
    border: 0;
    font-size: var(--fs-15);
    color: var(--text-0);
  }
  .field input::placeholder {
    color: var(--text-2);
  }
  .list {
    max-height: 380px;
    overflow: auto;
    padding: 6px;
  }
  .group {
    padding: 10px 10px 4px;
  }
  .row {
    display: flex;
    align-items: center;
    gap: 12px;
    width: 100%;
    height: 38px;
    padding: 0 10px;
    border-radius: calc(8px * var(--radius-scale));
    text-align: left;
    color: var(--text-1);
  }
  .row.active {
    background: var(--bg-3);
    color: var(--text-0);
  }
  .ico {
    width: 18px;
    display: grid;
    place-items: center;
    color: var(--text-2);
  }
  .row.active .ico {
    color: var(--accent);
  }
  .swatch {
    width: 9px;
    height: 9px;
    border-radius: 50%;
    background: currentColor;
    box-shadow: 0 0 8px currentColor;
  }
  .row-label {
    flex: 1;
  }
  .row-hint {
    font-size: var(--fs-12);
    color: var(--text-2);
  }
  .row :global(.enter) {
    color: var(--text-2);
  }
  .empty {
    padding: 28px;
    text-align: center;
    color: var(--text-2);
  }
  .foot {
    display: flex;
    gap: 16px;
    align-items: center;
    padding: 8px 14px;
    border-top: 1px solid var(--line);
    font-size: var(--fs-11);
    color: var(--text-2);
  }
  .foot span {
    display: flex;
    gap: 4px;
    align-items: center;
  }
  .foot-right {
    margin-left: auto;
    letter-spacing: 0.08em;
    text-transform: uppercase;
  }
</style>
