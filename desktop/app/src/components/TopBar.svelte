<script lang="ts">
  import Icon from "./Icon.svelte";
  import { memory } from "../lib/stores/memory.svelte";
  import { ui } from "../lib/stores/ui.svelte";
  import { importer } from "../lib/stores/importer.svelte";
  import { folderImport } from "../lib/stores/folderImport.svelte";
  import { compactNumber } from "../lib/format";
  import { hasTauri } from "../lib/transport";
  import { pictureMode } from "../lib/pictureMode";
  import { modelsStore } from "../lib/stores/models.svelte";
  import { llmPill } from "../lib/modelsView";
  import SampleBadge from "./tutorial/SampleBadge.svelte";
  import { healthStore } from "../lib/stores/health.svelte";
  import { statusChip } from "../lib/statusChip";
  import { screenTitle } from "../lib/places";
  import { recorder } from "../lib/stores/recorder.svelte";
  import { clockText, recIndicatorVisible } from "../lib/recorder";

  const pill = $derived(llmPill(modelsStore.llm));

  let open = $state(false);
  let menu: HTMLDivElement | undefined = $state();

  // 2.3: Import is a small menu — files, or whole folders (⌘O)
  let impOpen = $state(false);
  let impMenu: HTMLDivElement | undefined = $state();

  function onWindowClick(e: MouseEvent) {
    if (open && menu && !menu.contains(e.target as Node)) open = false;
    if (impOpen && impMenu && !impMenu.contains(e.target as Node)) impOpen = false;
  }
  function addFiles() {
    impOpen = false;
    if (hasTauri()) void importer.chooseFiles();
    else ui.go("library");
  }
  function addFolder() {
    impOpen = false;
    void folderImport.pickFolder();
  }

  async function pick(name: string) {
    open = false;
    await memory.switchMemory(name);
  }

  // cg153: ONE status chip in place of the engine pill, the health dot and the local-model pill.
  // The hover text keeps every line those marks showed; a click opens the matching detail.
  const chip = $derived(
    statusChip({
      engineStopped: memory.engineStopped,
      engineReachable: memory.engineReachable,
      memoryInUse: !!memory.memoryInUse,
      engineBusy: memory.busyWaiting || memory.engineBusy,
      health: healthStore.status,
      healthProblem: healthStore.problems[0]?.title ?? null,
      healthProblems: healthStore.problems.length,
      llm: pill,
      stages: importer.stages,
      queue: { running: importer.running, done: importer.progress.done, total: importer.progress.total, extracting: importer.extracting },
    }),
  );
  const chipTitle = $derived(
    [chip.reason ? `${chip.text}: ${chip.reason}` : chip.text, ...chip.lines, modelsStore.llm?.detail ?? ""].filter(Boolean).join("\n"),
  );
  function openChip() {
    if (chip.target === "imports" && (importer.current.length || importer.background.length)) importer.trayOpen = true;
    else if (chip.target === "models") ui.go("settings", "models");
    else ui.go("settings", "diagnostics");
  }
</script>

<svelte:window onclick={onWindowClick} />

<header class="topbar">
  <div class="left">
    <div class="switcher" bind:this={menu}>
      <button
        type="button"
        class="mem"
        aria-haspopup="listbox"
        aria-expanded={open}
        onclick={(e) => {
          e.stopPropagation();
          open = !open;
        }}
      >
        <span class="mem-dot" class:busy={!!memory.switching}></span>
        <span class="mem-name truncate">{memory.switching ? `Switching to ${memory.switching}…` : (memory.active ?? "No project")}</span>
        {#if memory.activeRow?.entities != null && !memory.switching}
          <span class="mem-count mono num">{compactNumber(memory.activeRow.entities)}</span>
        {/if}
        <Icon name="chevron-down" size={14} />
      </button>
      {#if open}
        <div class="menu glass" role="listbox" aria-label="Projects">
          <div class="label menu-label">Projects</div>
          {#each memory.memories.filter((m) => m.status !== "closed" || m.name === memory.active) as m (m.name)}
            <button
              type="button"
              role="option"
              aria-selected={m.name === memory.active}
              class="opt"
              class:current={m.name === memory.active}
              disabled={!!memory.switching}
              onclick={() => pick(m.name)}
            >
              <span class="opt-dot"></span>
              <span class="opt-name truncate">{m.name}</span>
              <span class="opt-meta mono num">
                {#if m.entities == null}unreadable{:else}{compactNumber(m.entities)} · {compactNumber(m.documents)} docs{/if}
              </span>
              {#if m.name === memory.active}<Icon name="check" size={14} />{/if}
            </button>
          {/each}
          <div class="hairline menu-sep"></div>
          <button type="button" class="opt" onclick={() => { open = false; ui.go("projects"); }} data-testid="open-project-map">
            <Icon name="layers" size={14} />
            <span class="opt-name">Project map…</span>
          </button>
          <button type="button" class="opt" onclick={() => { open = false; ui.startNewProject(); }} data-testid="menu-new-project">
            <Icon name="plus" size={14} />
            <span class="opt-name">New project…</span>
          </button>
        </div>
      {/if}
    </div>
    <button type="button" class="map-btn" title="Arrange and link your projects" onclick={() => ui.go("projects")} aria-label="Project map" data-testid="topbar-project-map"><Icon name="layers" size={14} /></button>
    <span class="crumb-sep">/</span>
    <span class="crumb">{screenTitle(ui.route.screen)}</span>
    <SampleBadge />
    {#if recIndicatorVisible(recorder.status.phase, ui.route.screen)}
      <!-- calls2b: the in-app recording indicator on every screen except Calls (its own badge shows there) -->
      <button type="button" class="rec-ind" class:paused={recorder.status.phase === "paused"} data-testid="rec-indicator"
        title="A call is being recorded on this Mac — open it" onclick={() => { ui.go("calls"); recorder.openPanel(); }}>
        <span class="rec-dot" aria-hidden="true"></span>
        <span class="sr-only">{recorder.status.phase === "paused" ? "Recording paused" : "Recording"}</span>
        <span class="mono">{clockText(recorder.status.elapsed_s)}</span>
      </button>
    {/if}
    {#if memory.switchError}
      <span class="switch-error" role="alert">{memory.switchError}
        <button type="button" class="btn btn--ghost btn--sm" onclick={() => (memory.switchError = null)} aria-label="Dismiss"><Icon name="x" size={12} /></button>
      </span>
    {/if}
  </div>

  <button type="button" class="palette-btn" aria-label="Search, ask, or jump to" aria-keyshortcuts="Meta+K" onclick={() => (ui.paletteOpen = true)}>
    <Icon name="search" size={14} />
    <span>Search, ask, or jump to…</span>
    <span class="kbd">⌘K</span>
  </button>

  <div class="right">
    {#if !hasTauri() && !pictureMode()}
      <span class="mock mono" title="No Tauri shell detected — this preview runs against local fixtures, not a real engine.">Preview · mock engine</span>
    {/if}
    <div class="imp" bind:this={impMenu} data-drop="import" data-tour="import">
      <button type="button" class="btn btn--ghost btn--sm imp-btn" aria-label="Import" class:hot={importer.dragging} aria-haspopup="menu" aria-expanded={impOpen} onclick={() => (impOpen = !impOpen)} title="Import files or folders — or drop a folder here">
        <Icon name="upload" size={14} /> <span class="imp-word">Import</span>
      </button>
      {#if impOpen}
        <div class="menu imp-menu glass" role="menu" aria-label="Import">
          <button type="button" role="menuitem" class="opt" onclick={addFiles}><Icon name="file" size={14} /><span class="opt-name">Add files…</span></button>
          <button type="button" role="menuitem" class="opt" onclick={addFolder}><Icon name="folder" size={14} /><span class="opt-name">Add a folder…</span><span class="kbd">⌘O</span></button>
        </div>
      {/if}
    </div>
    <button type="button" class="chip kind-{chip.kind}" aria-label={chip.reason ? `${chip.text}: ${chip.reason}` : chip.text} data-testid="status-chip" title={chipTitle} onclick={openChip}>
      <span class="chip-dot"></span>
      <span class="chip-text">{chip.text}</span>
      {#if chip.reason}<span class="chip-reason">· {chip.reason}</span>{/if}
    </button>
  </div>
</header>

<style>
  .topbar {
    height: var(--topbar-h);
    flex: none;
    display: grid;
    grid-template-columns: 1fr minmax(260px, 420px) 1fr;
    align-items: center;
    gap: 16px;
    padding: 0 14px 0 12px;
    border-bottom: 1px solid var(--line);
    background: var(--chrome-bg);
    position: relative;
    z-index: 25;
    -webkit-app-region: drag;
  }
  .topbar :global(button),
  .menu {
    -webkit-app-region: no-drag;
  }
  .left {
    display: flex;
    align-items: center;
    gap: 8px;
    min-width: 0;
  }
  .switcher {
    position: relative;
    flex: 0 1 auto;
    min-width: 0;
  }
  .map-btn { display: inline-flex; align-items: center; justify-content: center; width: 28px; height: 28px; border-radius: 8px; border: 1px solid var(--line); background: transparent; color: var(--text-1); cursor: pointer; }
  .map-btn:hover { color: var(--text-0); border-color: var(--line-hover); }
  .map-btn:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
  .mem {
    display: flex;
    align-items: center;
    gap: 8px;
    height: 30px;
    padding: 0 8px 0 10px;
    border-radius: var(--r-control);
    color: var(--text-0);
    font-weight: 550;
    min-width: 0;
    max-width: min(280px, 100%);
    transition: background var(--dur-1) var(--ease);
  }
  .mem:hover,
  .mem[aria-expanded="true"] {
    background: var(--bg-2);
  }
  .mem-dot,
  .opt-dot {
    width: 7px;
    height: 7px;
    border-radius: 50%;
    background: var(--ok);
    box-shadow: 0 0 8px var(--ok);
    flex: none;
  }
  .mem-dot.busy {
    background: var(--info);
    box-shadow: 0 0 8px var(--info);
    animation: breathe 1s var(--ease) infinite alternate;
  }
  @keyframes breathe {
    to {
      opacity: 0.3;
    }
  }
  .mem-count {
    font-size: var(--fs-11);
    color: var(--text-2);
    padding: 1px 6px;
    border-radius: var(--r-chip);
    background: var(--bg-2);
  }
  .crumb-sep {
    color: var(--text-3);
  }
  .crumb {
    color: var(--text-1);
    font-weight: 500;
    white-space: nowrap;
  }
  .switch-error {
    display: flex;
    align-items: center;
    gap: 4px;
    margin-left: 8px;
    padding: 2px 4px 2px 10px;
    font-size: var(--fs-12);
    color: var(--warn);
    background: var(--warn-soft);
    border-radius: var(--r-chip);
    min-width: 0;
    overflow: hidden;
    white-space: nowrap;
    text-overflow: ellipsis;
  }
  .menu {
    position: absolute;
    top: calc(100% + 6px);
    left: 0;
    width: 320px;
    padding: 6px;
    z-index: 50;
    animation: fade-up var(--dur-1) var(--ease);
  }
  .imp {
    position: relative;
  }
  .imp .hot {
    outline: 1px dashed var(--accent);
    color: var(--accent);
  }
  .imp-menu {
    left: auto;
    right: 0;
    width: 220px;
  }
  .imp-menu .opt-name {
    flex: 1;
  }
  .menu-label {
    padding: 6px 8px 4px;
  }
  .menu-sep {
    margin: 6px 0;
  }
  .opt {
    display: flex;
    align-items: center;
    gap: 10px;
    width: 100%;
    height: 34px;
    padding: 0 8px;
    border-radius: calc(7px * var(--radius-scale));
    color: var(--text-1);
    text-align: left;
  }
  .opt:hover:not(:disabled) {
    background: var(--bg-3);
    color: var(--text-0);
  }
  .opt.current {
    color: var(--text-0);
  }
  .opt .opt-dot {
    background: var(--text-3);
    box-shadow: none;
  }
  .opt.current .opt-dot {
    background: var(--ok);
    box-shadow: 0 0 8px var(--ok);
  }
  .opt-name {
    flex: 1;
  }
  .opt-meta {
    font-size: var(--fs-11);
    color: var(--text-2);
  }
  .palette-btn {
    display: flex;
    align-items: center;
    gap: 10px;
    height: 30px;
    padding: 0 6px 0 12px;
    border-radius: var(--r-control);
    background: var(--bg-1);
    border: 1px solid var(--line);
    color: var(--text-2);
    font-size: var(--fs-13);
    transition:
      border-color var(--dur-1) var(--ease),
      background var(--dur-1) var(--ease);
  }
  .palette-btn span:nth-child(2) {
    flex: 1;
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    text-align: left;
  }
  .palette-btn:hover {
    border-color: var(--line-strong);
    background: var(--bg-2);
    color: var(--text-1);
  }
  .right {
    display: flex;
    align-items: center;
    justify-content: flex-end;
    gap: 6px;
  }
  .mock {
    font-size: 10px;
    letter-spacing: 0.08em;
    text-transform: uppercase;
    color: var(--text-2);
    padding: 3px 8px;
    border: 1px dashed var(--line-strong);
    border-radius: var(--r-chip);
    white-space: nowrap;
  }
  .chip {
    display: flex;
    align-items: center;
    gap: 7px;
    height: 26px;
    max-width: 340px;
    padding: 0 10px;
    border-radius: var(--r-chip);
    border: 1px solid var(--line);
    font-size: var(--fs-12);
    color: var(--text-1);
    white-space: nowrap;
    min-width: 0;
    transition: background var(--dur-1) var(--ease), border-color var(--dur-1) var(--ease);
  }
  .chip:hover {
    background: var(--bg-2);
    border-color: var(--line-strong);
  }
  .chip-dot {
    flex: none;
    width: 7px;
    height: 7px;
    border-radius: 50%;
    background: var(--ok);
    box-shadow: 0 0 6px var(--ok);
  }
  .kind-working .chip-dot {
    background: var(--info);
    box-shadow: none;
    animation: breathe 0.9s var(--ease) infinite alternate;
  }
  .kind-attention {
    color: var(--warn);
    border-color: var(--warn-soft);
  }
  .kind-attention .chip-dot {
    background: var(--warn);
    box-shadow: 0 0 6px var(--warn);
  }
  .chip-text {
    font-weight: 550;
  }
  .chip-reason {
    overflow: hidden;
    text-overflow: ellipsis;
    min-width: 0;
  }
  @media (max-width: 1280px) {
    .chip-reason {
      display: none;
    }
  }
  /* cg380: a narrow window. The project's name and search always stay; the rest gives way in steps, each button
     keeping its name for a screen reader and its hover text. */
  @media (max-width: 1080px) {
    .topbar {
      grid-template-columns: minmax(0, 1.2fr) minmax(150px, 1fr) auto;
      gap: 10px;
    }
    .crumb,
    .crumb-sep,
    .mem-count {
      display: none;
    }
    .mem {
      max-width: 100%;
    }
    .switcher {
      flex: 0 1 auto;
      min-width: 84px;
    }
    .map-btn {
      flex: none;
    }
  }
  @media (max-width: 820px) {
    .palette-btn .kbd,
    .imp-word,
    .mock {
      display: none;
    }
    .chip {
      padding: 0 8px;
    }
  }
  @media (max-width: 600px) {
    .map-btn,
    .chip-text {
      display: none;
    }
    .topbar {
      grid-template-columns: minmax(0, 1.2fr) minmax(96px, 1fr) auto;
    }
  }
  .rec-ind { flex: none; white-space: nowrap; display: inline-flex; align-items: center; gap: 5px; margin-left: 2px; padding: 1px 7px; line-height: 18px; border-radius: 999px; border: 1px solid var(--danger); background: color-mix(in srgb, var(--danger) 12%, transparent); color: var(--danger); font-size: var(--fs-12); font-weight: 600; cursor: pointer; }
  .rec-ind.paused { border-color: var(--line); color: var(--text-1); background: transparent; }
  .rec-dot { width: 8px; height: 8px; border-radius: 50%; background: currentColor; animation: recpulse 1.4s ease-in-out infinite; }
  .rec-ind.paused .rec-dot { animation: none; }
  .sr-only { position: absolute; width: 1px; height: 1px; overflow: hidden; clip: rect(0 0 0 0); white-space: nowrap; }
  @keyframes recpulse { 50% { opacity: 0.3; } }
</style>
