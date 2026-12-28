<script lang="ts">
  import { tick, untrack } from "svelte";
  import Icon from "../components/Icon.svelte";
  import ModelsPanel from "../components/ModelsPanel.svelte";
  import ReadingPanel from "../components/ReadingPanel.svelte";
  import DirectSavePanel from "../components/DirectSavePanel.svelte";
  import EarnSwitch from "../components/EarnSwitch.svelte";
  import RereadingPanel from "../components/RereadingPanel.svelte";
  import SessionLogPanel from "../components/SessionLogPanel.svelte";
  import ProjectPanel from "../components/ProjectPanel.svelte";
  import SourcesPanel from "../components/SourcesPanel.svelte";
  import CallTranscriptionPanel from "../components/CallTranscriptionPanel.svelte";
  import NewProjectForm from "../components/NewProjectForm.svelte";
  import SampleProject from "../components/SampleProject.svelte";
  import ProjectDetails from "../components/ProjectDetails.svelte";
  import FiscalYearPanel from "../components/FiscalYearPanel.svelte";
  import SourceAuthorityPanel from "../components/SourceAuthorityPanel.svelte";
  import { conflictsShown } from "../lib/features";
  import { memory } from "../lib/stores/memory.svelte";
  import { ui, type Theme } from "../lib/stores/ui.svelte";
  import { api } from "../lib/api";
  import { bus, EVENTS } from "../lib/bus";
  import { errorMessage, isCancelled } from "../lib/errors";
  import { plainBackend, plainReady } from "../lib/health";
  import { agentBlockedReason, agentChipLabel } from "../lib/handoff";
  import ConnectAI from "../components/ConnectAI.svelte";
  import AboutPanel from "../components/AboutPanel.svelte";
  import WorldPicker from "../components/WorldPicker.svelte";
  import HealthPanel from "../components/HealthPanel.svelte";
  import UpdateNotice from "../components/UpdateNotice.svelte";
  import { compactNumber, plural } from "../lib/format";
  import { PALETTE_SIZE } from "../lib/palette";
  import { hasTauri } from "../lib/transport";
  import { settingsTarget, type Section, type Target } from "../lib/settingsAddress";
  import UsagePanel from "../components/UsagePanel.svelte";
  import { portableStore as PT, sizeLabel } from "../lib/stores/portable.svelte";
  import { archiveStore as AR } from "../lib/stores/archive.svelte";
  import { archiveBlockedReason, archivedOn, bytesText, sizeChange } from "../lib/archive";

  let exportOpen = $state<string | null>(null);

  const SECTIONS: { id: Section; label: string; icon: string }[] = [
    { id: "ai", label: "AI", icon: "cpu" },
    { id: "project", label: "Project", icon: "database" },
    { id: "calls", label: "Calls", icon: "call" },
    { id: "appearance", label: "Appearance", icon: "sun" },
    { id: "advanced", label: "Advanced", icon: "schema" },
  ];
  const target = $derived<Target>(settingsTarget(ui.route.param));
  const section = $derived<Section>(target.section);
  /** closed groups (`<details>`) the person opened or closed; an address that names one opens it.
   *  Advanced groups are built only once opened. */
  let openG = $state<Record<string, boolean>>({});
  const isOpen = (id: string) => openG[id] ?? target.open === id;
  $effect(() => {
    const t = target;
    void ui.route.param;
    untrack(() => {
      if (t.open) openG[t.open] = true;
      if (t.open || t.scroll) {
        const id = t.scroll ?? `set-${t.open}`;
        void tick().then(() => document.getElementById(id)?.scrollIntoView?.({ block: "start" }));
      }
    });
  });

  // ---- memories: rename + delete (preview first) ----
  let renaming = $state<{ name: string; value: string; busy: boolean; error: string | null } | null>(null);
  let deleting = $state<{ name: string; status: "loading" | "ready" | "deleting"; error: string | null } | null>(null);

  function startRename(name: string) {
    deleting = null;
    renaming = { name, value: name, busy: false, error: null };
  }

  async function doRename() {
    if (!renaming) return;
    const r = renaming;
    renaming = { ...r, busy: true, error: null };
    try {
      await api.renameProfile(r.name, r.value.trim());
      renaming = null;
      ui.toast("ok", `Renamed ${r.name} → ${r.value.trim()}`);
      await memory.reloadAll();
    } catch (e) {
      renaming = { ...r, busy: false, error: errorMessage(e) };
    }
  }

  async function startDelete(name: string) {
    renaming = null;
    deleting = { name, status: "loading", error: null };
    try {
      // The engine's two-step contract: without `confirm` this deletes nothing.
      await api.deleteProfile(name, false);
      if (deleting?.name === name) deleting = { ...deleting, status: "ready" };
    } catch (e) {
      if (deleting?.name === name) deleting = { ...deleting, status: "ready", error: errorMessage(e) };
    }
  }

  async function doDelete() {
    if (!deleting) return;
    const d = deleting;
    deleting = { ...d, status: "deleting", error: null };
    try {
      const res = await api.deleteProfile(d.name, true);
      deleting = null;
      ui.toast("ok", `Deleted ${d.name}`);
      await memory.reloadAll();
      if (res?.was_active) await Promise.all(bus.emit(EVENTS.MEMORY_SWITCHED, { from: d.name, to: memory.active }));
    } catch (e) {
      // Cancel in the system dialog Rust shows before the delete: back to the panel, no error.
      deleting = { ...d, status: "ready", error: isCancelled(e) ? null : errorMessage(e) };
    }
  }

  // ---- memories ----
  $effect(() => {
    const sec = section;
    // Loads run UNTRACKED: a load that reads and writes its own status inside a tracking effect re-runs
    // itself on every failure — with the engine down that is a tight loop (the 2.3 error sweep froze here).
    untrack(() => loadSection(sec));
  });
  // cg367: asked for from the project menu or the map while this page is scrolled: bring the form into view
  let newpEl = $state<HTMLElement | null>(null);
  $effect(() => {
    if (ui.newProject && newpEl) newpEl.scrollIntoView?.({ block: "nearest" });
  });
  function loadSection(section: Section) {
    if (section === "ai") {
      void memory.loadClients();
      if (memory.agentsStatus !== "loading") void memory.loadAgents();
    }
    if (section === "advanced") void refreshEngine();
    if (section === "project") void AR.load();
  }

  // ---- diagnostics ----
  let engineLog = $state<string[]>([]);
  async function refreshEngine() {
    const s = await memory.fetchEngineStatus();
    if (s) {
      memory.applyEngineStatus(s);
      engineLog = s.log ?? [];
    }
  }
  // ---- rebuild graph (CG 2.4) ----
  let rebuildArmed = $state(false);
  let rebuilding = $state(false);
  async function rebuildGraph() {
    rebuilding = true;
    try {
      const r = await api.rebuildGraph();
      ui.toast("ok", "Rebuilding the graph", `Re-reading ${r?.documents ?? "every"} document${r?.documents === 1 ? "" : "s"} with the current extraction. Progress and undo are in Activity.`);
      bus.emit(EVENTS.PROPOSALS_CHANGED);
    } catch (e) {
      ui.toast("danger", "Could not rebuild the graph", errorMessage(e));
    } finally {
      rebuilding = false;
      rebuildArmed = false;
    }
  }


</script>

<div class="settings">
  <nav class="nav" aria-label="Settings sections">
    <div class="label nav-title">Settings</div>
    {#each SECTIONS as s (s.id)}
      <button type="button" class:on={section === s.id} aria-current={section === s.id ? "page" : undefined} onclick={() => ui.go("settings", s.id)}>
        <Icon name={s.icon} size={15} />{s.label}
      </button>
    {/each}
  </nav>

  <div class="content">
    {#if section === "ai"}
      <h1>AI</h1>
      <p class="lead sec" data-testid="sec-ai">Choose which AI helps with <b>{memory.active}</b> and what it may do. Nothing is sent to an AI until you have read what it receives and agreed.</p>

      <h2>Which AI works on this project</h2>
      <ReadingPanel part="choice" />

      <h2>What it does</h2>
      <div class="doing" data-testid="ai-does">
        <div class="dorow dorow--col" data-testid="ai-does-reading"><ReadingPanel part="does" /></div>
        <div class="dorow dorow--col" data-testid="ai-does-rereading"><RereadingPanel part="does" /></div>
        <div class="dorow dorow--col" data-testid="ai-does-direct"><DirectSavePanel /></div>
        <div class="dorow" data-testid="ai-does-summaries">
          <div><b>Write call summaries</b><span>Who writes the summary of each recorded call is chosen under Calls.</span></div>
          <button type="button" class="btn btn--sm" data-testid="ai-summaries-link" onclick={() => ui.go("settings", "summaries")}>Choose in Calls</button>
        </div>
      </div>

      <details class="more" id="set-limits" data-testid="ai-limits" open={isOpen("limits")} ontoggle={(e) => (openG.limits = (e.currentTarget as HTMLDetailsElement).open)}>
        <summary>Limits</summary>
        <p class="hint">How much an AI may read in a day, and what it has done.</p>
        <ReadingPanel part="limits" />
        <RereadingPanel part="limits" />
      </details>

      <h2 id="set-ai-apps">AI apps that can use this project</h2>
      <p class="lead small">Let the AI tools you already use read and write <b>{memory.active}</b> — with the same citations{conflictsShown() ? " and the same Conflicts" : ""}.</p>
      {#if memory.clientsError}<p class="err">{memory.clientsError}</p>{/if}
      <ConnectAI />
    {:else if section === "project"}
      <div class="h1row">
        <h1>Project</h1>
        <button type="button" class="btn btn--sm" class:btn--primary={!ui.newProject} aria-expanded={ui.newProject} onclick={() => (ui.newProject = !ui.newProject)} data-testid="new-project"><Icon name="plus" size={12} /> New project</button>
      </div>
      <p class="lead sec" data-testid="sec-project">This project's details, the folders it watches, and all your projects. Each project is kept separate, on this Mac.</p>
      {#if ui.newProject}
        <!-- cg367: the form used to sit under every other panel of this page; a person had to scroll to find it -->
        <div class="newp" bind:this={newpEl} data-testid="new-project-form">
          <NewProjectForm />
          <SampleProject />
          <button type="button" class="btn btn--ghost btn--sm" onclick={() => (ui.newProject = false)}>Close</button>
        </div>
      {/if}
      <ProjectDetails />
      <ProjectPanel />
      <FiscalYearPanel />
      <div id="set-sources" data-testid="project-sources"><SourcesPanel bare /></div>
      <EarnSwitch />

      <h2>All projects</h2>
      <div class="cards">
        {#each memory.memories as m (m.name)}
          {@const active = m.name === memory.active}
          <div class="mem" class:active>
            <div class="mem-top">
              <span class="mdot" class:on={active}></span>
              <b class="truncate">{m.name}</b>
              {#if active}<span class="chip chip--accent tiny">active</span>{/if}
            </div>
            <div class="mem-stats mono num">
              {#if m.entities == null}<span class="warn" title={m.error}>unreadable</span>
              {:else}<span><b>{compactNumber(m.entities)}</b> items</span><span><b>{compactNumber(m.relationships)}</b> relations</span><span><b>{compactNumber(m.documents)}</b> docs</span>{/if}
            </div>
            <div class="mem-actions">
              {#if !active}<button type="button" class="btn btn--sm" disabled={!!memory.switching} onclick={() => memory.switchMemory(m.name)}>{memory.switching === m.name ? "Switching…" : "Switch"}</button>{/if}
              <button type="button" class="btn btn--ghost btn--sm" class:on={exportOpen === m.name} onclick={() => (exportOpen = exportOpen === m.name ? null : m.name)}>Export</button>
              <button type="button" class="btn btn--ghost btn--sm" disabled={m.name === "default"} title={m.name === "default" ? "The default project keeps its name" : ""} onclick={() => startRename(m.name)}>Rename</button>
              {#if !active}
                {@const why = archiveBlockedReason(m.name, memory.active, AR.running)}
                <button type="button" class="btn btn--ghost btn--sm" data-testid="archive-btn" disabled={!!why} title={why ?? "Pack this project into one compressed file and take it off your list"} onclick={() => AR.startPreview(m.name)}>Archive</button>
              {:else}
                <button type="button" class="btn btn--ghost btn--sm" data-testid="archive-btn" disabled title="Open another project first">Archive</button>
              {/if}
              <button type="button" class="btn btn--ghost btn--sm" disabled={m.name === "default"} title={m.name === "default" ? "The default project cannot be deleted (it re-creates itself)" : ""} onclick={() => startDelete(m.name)}>Delete</button>
            </div>
            {#if exportOpen === m.name}
              {@const done = PT.exported[m.name]}
              {@const busy = PT.exporting?.name === m.name ? PT.exporting.kind : null}
              <div class="mem-exp">
                <div class="exp-row">
                  <div class="exp-t"><b>Archive</b><span>The whole project in one <span class="mono">.canongraph</span> file — to move it to another Mac, keep a backup, or import it as a copy.</span></div>
                  <button type="button" class="btn btn--sm btn--primary" disabled={!!PT.exporting} onclick={() => PT.exportMemory(m.name, "archive")}>{busy === "archive" ? "Exporting…" : "Export archive"}</button>
                </div>
                <div class="exp-row">
                  <div class="exp-t"><b>Readable copy</b><span>{active ? "Every item, relationship and fact with its quoted source — Markdown to read, JSON for other tools." : "Switch to this project to export a readable copy."}</span></div>
                  <div class="row">
                    <button type="button" class="btn btn--sm" disabled={!active || !!PT.exporting} onclick={() => PT.exportMemory(m.name, "markdown")}>{busy === "markdown" ? "Writing…" : "Markdown"}</button>
                    <button type="button" class="btn btn--sm" disabled={!active || !!PT.exporting} onclick={() => PT.exportMemory(m.name, "json")}>{busy === "json" ? "Writing…" : "JSON"}</button>
                  </div>
                </div>
                {#if done}
                  <div class="exp-done" role="status">
                    <Icon name="check" size={13} stroke={2.2} />
                    <span>Saved {sizeLabel(done.bytes)} to <span class="mono selectable">{done.path}</span></span>
                    <button type="button" class="btn btn--ghost btn--sm" onclick={() => PT.copy(done.path, "Path copied")}><Icon name="copy" size={12} />Copy path</button>
                  </div>
                {/if}
                {#if PT.exportError[m.name]}<p class="err">{PT.exportError[m.name]}</p>{/if}
              </div>
            {/if}
            {#if AR.preview?.name === m.name}
              <div class="mem-del" data-testid="archive-preview">
                {#if AR.preview.status === "loading"}
                  <span class="skeleton" style="height:40px;display:block"></span>
                {:else if AR.preview.data}
                  {@const pv = AR.preview.data}
                  <p class="dl-t">Archive <b>{pv.name}</b>?</p>
                  <p class="dl-s">{bytesText(pv.bytes)} in {pv.files.toLocaleString()} files{#if pv.documents != null}, {pv.documents.toLocaleString()} documents{/if}. The whole folder is packed into one compressed file and checked against the folder; only then is the folder removed. While archived the project is not on your list and no AI app can see it. You can restore it here with one click.</p>
                  <div class="row">
                    <button type="button" class="btn btn--primary btn--sm" disabled={AR.preview.status === "starting"} onclick={() => AR.confirm()}>{AR.preview.status === "starting" ? "Starting…" : "Archive…"}</button>
                    <button type="button" class="btn btn--ghost btn--sm" onclick={() => (AR.preview = null)}>Cancel</button>
                  </div>
                {:else}
                  <button type="button" class="btn btn--ghost btn--sm" onclick={() => (AR.preview = null)}>Close</button>
                {/if}
                {#if AR.preview.error}<p class="err" data-testid="archive-refusal">{AR.preview.error}</p>{/if}
              </div>
            {/if}
            {#if renaming?.name === m.name}
              <form class="mem-edit" onsubmit={(e) => { e.preventDefault(); void doRename(); }}>
                <input class="input sm" bind:value={renaming.value} aria-label="New name" />
                <button type="submit" class="btn btn--primary btn--sm" disabled={renaming.busy || !renaming.value.trim() || renaming.value.trim() === m.name}>{renaming.busy ? "Renaming…" : "Rename"}</button>
                <button type="button" class="btn btn--ghost btn--sm" onclick={() => (renaming = null)}>Cancel</button>
                {#if renaming.error}<p class="err">{renaming.error}</p>{/if}
              </form>
            {/if}
            {#if deleting?.name === m.name}
              <div class="mem-del">
                {#if deleting.status === "loading"}
                  <span class="skeleton" style="height:40px;display:block"></span>
                {:else}
                  <p class="dl-t">Permanently delete <b>{m.name}</b>?</p>
                  <p class="dl-s">
                    {#if m.entities != null}{compactNumber(m.entities)} items, {compactNumber(m.relationships)} relations and {compactNumber(m.documents)} documents go with it{:else}Everything in it goes{/if} — its log, graph, schema history and stored files. This cannot be undone.{#if active} You are using it now; CanonGraph moves to another project.{/if}
                  </p>
                  <div class="row">
                    <button type="button" class="btn btn--danger btn--sm" disabled={deleting.status === "deleting"} onclick={doDelete}>{deleting.status === "deleting" ? "Deleting…" : "Delete forever…"}</button>
                    <button type="button" class="btn btn--ghost btn--sm" onclick={() => (deleting = null)}>Cancel</button>
                  </div>
                  {#if deleting.error}<p class="err">{deleting.error}</p>{/if}
                {/if}
              </div>
            {/if}
          </div>
        {/each}
      </div>
      {#if memory.switchError}<p class="err">{memory.switchError}</p>{/if}
      {#if AR.rows.length}
        <h2>Archived</h2>
        <p class="hint">Packed into one file on this Mac and off your list: they are not opened, scanned or shown to AI apps. Restore puts one back under its old name.</p>
        <div class="cards" data-testid="archived-group">
          {#each AR.rows as r (r.id)}
            <div class="mem">
              <div class="mem-top"><Icon name="package" size={14} /><b class="truncate">{r.name}</b><span class="faint tiny">archived {archivedOn(r)}</span></div>
              <div class="mem-stats mono num">
                <span>{sizeChange(r)}</span>{#if r.documents != null}<span><b>{compactNumber(r.documents)}</b> docs</span>{/if}{#if r.calls}<span><b>{compactNumber(r.calls)}</b> calls</span>{/if}
              </div>
              <div class="mem-actions">
                <button type="button" class="btn btn--sm" data-testid="restore-btn" disabled={AR.running} onclick={() => AR.restore(r.id)}>Restore</button>
                <button type="button" class="btn btn--ghost btn--sm" disabled={AR.running} onclick={() => (AR.deleting = { id: r.id, busy: false, error: null })}>Delete archive</button>
              </div>
              {#if AR.deleting?.id === r.id}
                <div class="mem-del">
                  <p class="dl-t">Permanently delete the archive of <b>{r.name}</b>?</p>
                  <p class="dl-s">The archived project is erased for good. This cannot be undone.</p>
                  <div class="row">
                    <button type="button" class="btn btn--danger btn--sm" disabled={AR.deleting.busy} onclick={() => AR.deleteArchive(r.id)}>{AR.deleting.busy ? "Deleting…" : "Delete forever…"}</button>
                    <button type="button" class="btn btn--ghost btn--sm" onclick={() => (AR.deleting = null)}>Cancel</button>
                  </div>
                  {#if AR.deleting.error}<p class="err">{AR.deleting.error}</p>{/if}
                </div>
              {/if}
            </div>
          {/each}
        </div>
      {/if}
      {#if AR.error}<p class="err">{AR.error}</p>{/if}

      <h2>Import a project</h2>
      <p class="hint">Bring in a <span class="mono">.canongraph</span> archive exported from CanonGraph — it becomes a new project next to your others; nothing is overwritten. You can also drop the file onto the window.</p>
      <div class="imp">
        {#if PT.importStatus === "idle" || PT.importStatus === "choosing"}
          <button type="button" class="btn btn--sm" disabled={PT.importStatus === "choosing"} onclick={() => PT.chooseArchive()}><Icon name="download" size={13} />{PT.importStatus === "choosing" ? "Choosing…" : "Choose an archive…"}</button>
        {:else if PT.importStatus === "inspecting"}
          <span class="skeleton" style="height:64px;display:block"></span>
        {:else if PT.info}
          {@const i = PT.info}
          <div class="imp-card">
            <div class="imp-top"><Icon name="package" size={15} /><b class="truncate">{i.memory ?? "project"}</b><span class="faint mono">{sizeLabel(i.bytes)}</span></div>
            <div class="mem-stats mono num">
              <span><b>{compactNumber(i.counts.entities ?? 0)}</b> items</span><span><b>{compactNumber(i.counts.relationships ?? 0)}</b> relations</span><span><b>{compactNumber(i.counts.documents ?? 0)}</b> docs</span>
            </div>
            <p class="faint imp-meta">Exported {i.created_at ? new Date(i.created_at).toLocaleString() : "—"} by CanonGraph {i.canongraph_version ?? "?"}</p>
            {#if PT.importStatus === "done" && PT.imported}
              <p class="okline"><Icon name="check" size={13} stroke={2.2} /> Imported as <b>{PT.imported.imported}</b>{PT.imported.note ? ` — ${PT.imported.note}` : ""}</p>
              <div class="row">
                {#if memory.active !== PT.imported.imported}<button type="button" class="btn btn--primary btn--sm" disabled={!!memory.switching} onclick={() => memory.switchMemory(PT.imported!.imported)}>Switch to it</button>{/if}
                <button type="button" class="btn btn--ghost btn--sm" onclick={() => PT.resetImport()}>Done</button>
              </div>
            {:else if !i.importable}
              <p class="err">{i.problem}</p>
              <button type="button" class="btn btn--ghost btn--sm" onclick={() => PT.resetImport()}>Close</button>
            {:else}
              <form class="row" onsubmit={(e) => { e.preventDefault(); void PT.importNow(); }}>
                <label class="field imp-name"><span class="label">New project name</span><input class="input sm" bind:value={PT.importName} aria-label="Name for the imported project" /></label>
                <button type="submit" class="btn btn--primary btn--sm" disabled={PT.importStatus === "importing" || !PT.importName.trim()}>{PT.importStatus === "importing" ? "Importing…" : "Import"}</button>
                <button type="button" class="btn btn--ghost btn--sm" disabled={PT.importStatus === "importing"} onclick={() => PT.resetImport()}>Cancel</button>
              </form>
              {#if PT.importStatus === "importing"}<p class="faint">Checking every file against its checksum, then rebuilding the graph and search index…</p>{/if}
            {/if}
          </div>
        {/if}
        {#if PT.importError}<p class="err">{PT.importError}</p>{/if}
      </div>
      {#if conflictsShown()}
        <details class="more" id="set-more" data-testid="project-more" open={isOpen("more")} ontoggle={(e) => (openG.more = (e.currentTarget as HTMLDetailsElement).open)}>
          <summary>More</summary>
          <SourceAuthorityPanel />
        </details>
      {/if}
    {:else if section === "calls"}
      <CallTranscriptionPanel />
    {:else if section === "appearance"}
      <h1>Appearance</h1>
      <p class="lead sec" data-testid="sec-appearance">How CanonGraph looks and moves.</p>
      <h2>Theme</h2>
      <div class="seg" role="radiogroup" aria-label="Theme">
        {#each [["dark", "Dark", "moon"], ["light", "Light", "sun"], ["system", "System", "monitor"]] as [id, label, icon] (id)}
          <button type="button" role="radio" aria-checked={ui.theme === id} class:on={ui.theme === id} onclick={() => ui.setTheme(id as Theme)}><Icon name={icon} size={14} />{label}</button>
        {/each}
      </div>
      <h2>Motion</h2>
      <label class="toggle">
        <input type="checkbox" checked={ui.reducedMotion} onchange={(e) => ui.setReducedMotion((e.target as HTMLInputElement).checked)} />
        <span class="switch"></span>
        <span><b>Reduce motion</b><span class="faint">No pulses, sweeps or animated camera. Also follows your system setting.</span></span>
      </label>
      <details class="more" id="set-appearance-more" data-testid="appearance-more" open={isOpen("appearance")} ontoggle={(e) => (openG.appearance = (e.currentTarget as HTMLDetailsElement).open)}>
        <summary>More</summary>
        <h2>World</h2>
        <WorldPicker />
        <h2>Entity palette</h2>
      <div class="palette">
        {#each Array(PALETTE_SIZE) as _, i (i)}<span class="swatch" style:background="var(--type-{i})"></span>{/each}
      </div>
      <p class="hint">Ten hues, assigned to types deterministically — the same type is the same colour in every project. Each world brings its own family.</p>
      </details>
    {:else}
      <h1>Advanced</h1>
      <p class="lead sec" data-testid="sec-advanced">Everything else: models, record keeping, your privacy choices and the tools for when something goes wrong. Each group opens on its own.</p>
      <details class="grp" id="set-models" data-testid="adv-models" open={isOpen("models")} ontoggle={(e) => (openG.models = (e.currentTarget as HTMLDetailsElement).open)}>
        <summary><b>Models</b><span>The models on this Mac that read, search and answer, and the local model.</span></summary>
        {#if isOpen("models")}
          <div class="gbody">
            <ModelsPanel bare />
          </div>
        {/if}
      </details>
      <details class="grp" id="set-command" data-testid="adv-command" open={isOpen("command")} ontoggle={(e) => (openG.command = (e.currentTarget as HTMLDetailsElement).open)}>
        <summary><b>Your own reading command</b><span>Run a program of your own instead of one of the listed AIs.</span></summary>
        {#if isOpen("command")}
          <div class="gbody">
            <ReadingPanel part="command" />
          </div>
        {/if}
      </details>
      <details class="grp" id="set-session" data-testid="adv-session" open={isOpen("session")} ontoggle={(e) => (openG.session = (e.currentTarget as HTMLDetailsElement).open)}>
        <summary><b>Record of what AI apps do</b><span>A log of what AI apps read and write in this project.</span></summary>
        {#if isOpen("session")}
          <div class="gbody">
            <SessionLogPanel bare />
          </div>
        {/if}
      </details>
      <details class="grp" id="set-pack" data-testid="adv-pack" open={isOpen("pack")} ontoggle={(e) => (openG.pack = (e.currentTarget as HTMLDetailsElement).open)}>
        <summary><b>Context pack</b><span>Make a cited Markdown brief of this project to take anywhere.</span></summary>
        {#if isOpen("pack")}
          <div class="gbody">
                  <div class="cp-card">
                    <span class="cp-ic"><Icon name="package" size={16} /></span>
                    <div class="cp-t"><b>Take this project anywhere</b><span>Pick a question or topic and get a cited Markdown brief — paste it into ChatGPT, a doc or an email, or open it straight in Claude Code.</span></div>
                    <button type="button" class="btn btn--sm" onclick={() => { ui.contextPackSeed = ""; ui.contextPackOpen = true; }}>Make a context pack</button>
                  </div>
          </div>
        {/if}
      </details>
      <details class="grp" id="set-agents" data-testid="adv-agents" open={isOpen("agents")} ontoggle={(e) => (openG.agents = (e.currentTarget as HTMLDetailsElement).open)}>
        <summary><b>Agents that can build the graph</b><span>Which AI tools on this Mac can be handed a document to read.</span></summary>
        {#if isOpen("agents")}
          <div class="gbody">
                  <div class="rows">
                    {#each memory.agents as a (a.id)}
                      {@const blocked = agentBlockedReason(a)}
                      <div class="mrow">
                        <span class="sdot {blocked ? 'idle' : 'ok'}"></span>
                        <div class="m-main"><b>{a.name}</b><span>{blocked ?? "Ready — Library can hand it a document."}</span></div>
                        <span class="chip tiny {blocked ? '' : 'chip--ok'}">{blocked ? agentChipLabel(a) : "ready"}</span>
                      </div>
                    {:else}
                      <span class="skeleton" style="height:52px"></span>
                    {/each}
                  </div>
          </div>
        {/if}
      </details>
      <details class="grp" id="set-schema" data-testid="adv-schema" open={isOpen("schema")} ontoggle={(e) => (openG.schema = (e.currentTarget as HTMLDetailsElement).open)}>
        <summary><b>Schema</b><span>The kinds of things this project tracks; inspect or undo changes.</span></summary>
        {#if isOpen("schema")}
          <div class="gbody">
                  <p class="faint" data-testid="advanced-schema">Schema — the project's types are managed automatically; open the schema to inspect or undo changes.</p>
                  <button type="button" class="btn btn--sm" data-testid="open-schema" onclick={() => ui.go("schema")}>
                    <Icon name="schema" size={13} /> Open the schema
                  </button>
          </div>
        {/if}
      </details>
      <details class="grp" id="set-account" data-testid="adv-account" open={isOpen("account")} ontoggle={(e) => (openG.account = (e.currentTarget as HTMLDetailsElement).open)}>
        <summary><b>Privacy</b><span>No account is needed. One anonymous count, which you can switch off.</span></summary>
        {#if isOpen("account")}
          <div class="gbody">
            <UsagePanel />
          </div>
        {/if}
      </details>
      <details class="grp" id="set-health" data-testid="adv-health" open={isOpen("health")} ontoggle={(e) => (openG.health = (e.currentTarget as HTMLDetailsElement).open)}>
        <summary><b>Health and updates</b><span>Whether everything is running, and updates to CanonGraph.</span></summary>
        {#if isOpen("health")}
          <div class="gbody">
                  <div class="diag">
                    <div class="kv"><span>Engine</span><b class:okc={memory.engine?.status === "running"} class:bad={memory.engine?.status === "stopped"}>{memory.engine?.status ?? (hasTauri() ? "unknown" : "mock")}</b></div>
                    <div class="kv"><span>Version</span><b class="mono">{memory.status?.version ?? "—"}</b></div>
                    <div class="kv"><span>Runs</span><b>{plainBackend(memory.status?.profile?.backend)}</b></div>
                    <div class="kv"><span>Ready to use</span><b>{plainReady(memory.status?.ready, !!memory.status)}</b></div>
                    {#if memory.status?.token_savings_session}
                      <div class="kv"><span>This session</span><b>{compactNumber(memory.status.token_savings_session.saved_tokens)} tokens saved over {memory.status.token_savings_session.recalls} recalls</b></div>
                    {/if}
                  </div>
            <h2 id="health">Health</h2>
                  <HealthPanel />
            <h2>Updates</h2>
                  <UpdateNotice variant="settings" />
          </div>
        {/if}
      </details>
      <details class="grp" id="set-readiness" data-testid="adv-readiness" open={isOpen("readiness")} ontoggle={(e) => (openG.readiness = (e.currentTarget as HTMLDetailsElement).open)}>
        <summary><b>Readiness</b><span>What is ready to use on this Mac.</span></summary>
        {#if isOpen("readiness")}
          <div class="gbody">
                  {#if memory.status?.readiness}
                    <h2>Readiness</h2>
                    <div class="checks">
                      {#each Object.entries(memory.status.readiness) as [k, v] (k)}
                        <span class="check mono" class:good={v === true} class:badc={v === false}>{#if v === true}<Icon name="check" size={11} stroke={2.2} />{:else if v === false}<Icon name="x" size={11} />{/if}{k}{#if typeof v === "string"}: {v}{/if}</span>
                      {/each}
                    </div>
                  {/if}
          </div>
        {/if}
      </details>
      <details class="grp" id="set-share" data-testid="adv-share" open={isOpen("share")} ontoggle={(e) => (openG.share = (e.currentTarget as HTMLDetailsElement).open)}>
        <summary><b>Share diagnostics</b><span>Build a report to share with someone helping you; nothing is sent.</span></summary>
        {#if isOpen("share")}
          <div class="gbody">
                  <p class="hint">Builds a report of versions, your Mac's tier, counts, extraction and model status, recent errors and the engine's output. Names, file paths and document text are replaced with placeholders. You see it before anything is copied, and nothing is sent anywhere.</p>
                  {#if PT.diagStatus === "ready" && PT.diag}
                    <div class="diag-bundle">
                      <div class="db-head">
                        <span><Icon name="shield" size={13} /> {PT.diag.redactions} item{PT.diag.redactions === 1 ? "" : "s"} replaced with placeholders — read it before you share it.</span>
                      </div>
                      <textarea class="log mono db-text" readonly rows="16" aria-label="Diagnostics report">{PT.diag.text}</textarea>
                      <div class="diag-actions">
                        <button type="button" class="btn btn--primary btn--sm" onclick={() => PT.copy(PT.diag!.text, "Diagnostics copied")}><Icon name="copy" size={13} /> Copy to clipboard</button>
                        <button type="button" class="btn btn--ghost btn--sm" onclick={() => PT.buildDiagnostics()}><Icon name="refresh" size={13} /> Rebuild</button>
                        <button type="button" class="btn btn--ghost btn--sm" onclick={() => { PT.diag = null; PT.diagStatus = "idle"; }}>Close</button>
                      </div>
                    </div>
                  {:else}
                    <button type="button" class="btn btn--sm" disabled={PT.diagStatus === "building"} onclick={() => PT.buildDiagnostics()}><Icon name="copy" size={13} /> {PT.diagStatus === "building" ? "Building…" : "Copy diagnostics…"}</button>
                  {/if}
                  {#if PT.diagError}<p class="err">Could not build the report — {PT.diagError}</p>{/if}
          </div>
        {/if}
      </details>
      <details class="grp" id="set-output" data-testid="adv-output" open={isOpen("output")} ontoggle={(e) => (openG.output = (e.currentTarget as HTMLDetailsElement).open)}>
        <summary><b>Engine output</b><span>The latest output of the background engine.</span></summary>
        {#if isOpen("output")}
          <div class="gbody">
                  <pre class="log mono">{engineLog.length ? engineLog.join("\n") : "(no output captured)"}</pre>
                  <div class="diag-actions">
                    <button type="button" class="btn btn--sm" onclick={refreshEngine}><Icon name="refresh" size={13} /> Refresh</button>
                    {#if memory.engineStopped || memory.engineReachable === false}
                      <button type="button" class="btn btn--sm" disabled={memory.restarting} onclick={() => memory.restartEngine()}><Icon name="power" size={13} /> {memory.restarting ? "Restarting…" : "Restart engine"}</button>
                    {/if}
                  </div>
          </div>
        {/if}
      </details>
      <details class="grp" id="set-rebuild" data-testid="adv-rebuild" open={isOpen("rebuild")} ontoggle={(e) => (openG.rebuild = (e.currentTarget as HTMLDetailsElement).open)}>
        <summary><b>Rebuild graph</b><span>Read every document again with the current extraction.</span></summary>
        {#if isOpen("rebuild")}
          <div class="gbody">
                  <p class="hint">Re-reads every document with the current extraction — tables become connected rows, prose relations are found again — then sets aside the machine-made facts it no longer finds. Confirmed facts, your edits and rejected findings are kept; everything it changes can be undone from Activity.</p>
                  {#if rebuildArmed}
                    <div class="confirm">
                      <span>Re-read every document in this project?</span>
                      <button type="button" class="btn btn--sm" disabled={rebuilding} onclick={rebuildGraph}>{rebuilding ? "Starting…" : "Rebuild graph"}</button>
                      <button type="button" class="btn btn--ghost btn--sm" onclick={() => (rebuildArmed = false)}>Cancel</button>
                    </div>
                  {:else}
                    <button type="button" class="btn btn--sm" onclick={() => (rebuildArmed = true)}><Icon name="refresh" size={13} /> Rebuild graph…</button>
                  {/if}
          </div>
        {/if}
      </details>
      <details class="grp" id="set-about" data-testid="adv-about" open={isOpen("about")} ontoggle={(e) => (openG.about = (e.currentTarget as HTMLDetailsElement).open)}>
        <summary><b>About</b><span>Version, updates, licences and acknowledgements.</span></summary>
        {#if isOpen("about")}
          <div class="gbody">
            <AboutPanel bare />
          </div>
        {/if}
      </details>
    {/if}
  </div>
</div>

<style>
  .mem-exp {
    display: grid;
    gap: 10px;
    margin-top: 10px;
    padding-top: 10px;
    border-top: 1px solid var(--line);
  }
  .exp-row {
    display: flex;
    gap: 12px;
    align-items: center;
    justify-content: space-between;
    flex-wrap: wrap;
  }
  .exp-t {
    display: grid;
    gap: 2px;
    flex: 1;
    min-width: 200px;
  }
  .exp-t span {
    color: var(--text-1);
    font-size: var(--fs-12);
  }
  .exp-done {
    display: grid;
    grid-template-columns: auto 1fr;
    align-items: start;
    gap: 4px 8px;
    color: var(--ok, var(--accent));
    font-size: var(--fs-12);
  }
  .exp-done .btn {
    grid-column: 2;
    justify-self: start;
  }
  .exp-done .mono {
    color: var(--text-0);
    word-break: break-all;
  }
  .imp {
    display: grid;
    gap: 8px;
    max-width: 560px;
  }
  .imp-card {
    display: grid;
    gap: 8px;
    padding: 14px 16px;
    border-radius: calc(12px * var(--radius-scale));
    border: 1px solid var(--line);
    background: var(--bg-1);
  }
  .imp-top {
    display: flex;
    align-items: center;
    gap: 8px;
  }
  .imp-top .faint {
    margin-left: auto;
  }
  .imp-meta {
    margin: 0;
    font-size: var(--fs-12);
  }
  .imp-card form.row {
    align-items: end;
  }
  .imp-name {
    flex: 1;
    min-width: 180px;
  }
  .okline {
    margin: 0;
    display: flex;
    gap: 6px;
    align-items: center;
  }
  .diag-bundle {
    display: grid;
    gap: 8px;
  }
  .db-head span {
    display: inline-flex;
    gap: 6px;
    align-items: center;
  }
  .db-head {
    font-size: var(--fs-12);
    color: var(--text-1);
  }
  .db-text {
    width: 100%;
    resize: vertical;
    min-height: 220px;
  }
  .cp-card {
    display: flex;
    align-items: center;
    gap: 14px;
    padding: 14px 16px;
    border-radius: calc(12px * var(--radius-scale));
    border: 1px solid var(--line);
    background: var(--bg-1);
  }
  .cp-ic {
    width: 34px;
    height: 34px;
    border-radius: calc(9px * var(--radius-scale));
    display: grid;
    place-items: center;
    background: var(--accent-soft);
    color: var(--accent);
    flex: none;
  }
  .cp-t {
    display: grid;
    gap: 2px;
    flex: 1;
    font-size: var(--fs-12);
    color: var(--text-1);
    line-height: 1.5;
  }
  .cp-t b {
    color: var(--text-0);
    font-size: var(--fs-13);
  }
  .settings {
    position: absolute;
    inset: 0;
    display: grid;
    grid-template-columns: 220px 1fr;
  }
  .nav {
    padding: 22px 12px;
    border-right: 1px solid var(--line);
    display: flex;
    flex-direction: column;
    gap: 2px;
  }
  .nav-title {
    padding: 0 10px 10px;
  }
  .nav button {
    display: flex;
    align-items: center;
    gap: 10px;
    height: 34px;
    padding: 0 10px;
    border-radius: calc(8px * var(--radius-scale));
    color: var(--text-1);
    text-align: left;
  }
  .nav button:hover {
    background: var(--bg-2);
    color: var(--text-0);
  }
  .nav button.on {
    background: var(--bg-3);
    color: var(--text-0);
  }
  .nav button.on :global(.icon) {
    color: var(--accent);
  }
  .content {
    overflow: auto;
    padding: 30px 44px 60px;
    max-width: 880px;
    animation: fade-up var(--dur-2) var(--ease);
  }
  h1 {
    font-size: var(--fs-24);
    font-weight: 600;
    letter-spacing: -0.02em;
  }
  h2 {
    font-size: var(--fs-13);
    font-weight: 600;
    margin: 30px 0 12px;
  }
  .lead {
    margin-top: 6px;
    color: var(--text-1);
  }
  .h1row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
  }
  .newp {
    margin: 14px 0 6px;
    padding: 2px 16px 16px;
    border-radius: calc(12px * var(--radius-scale));
    background: var(--bg-1);
    border: 1px solid var(--accent-ring);
  }
  .cards {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(250px, 1fr));
    gap: 10px;
    margin-top: 20px;
  }
  .mem {
    padding: 14px;
    border-radius: calc(12px * var(--radius-scale));
    background: var(--bg-1);
    border: 1px solid var(--line);
  }
  .mem.active {
    border-color: var(--accent-ring);
    box-shadow: 0 0 0 1px var(--accent-softer), 0 8px 30px var(--accent-softer);
  }
  .mem-top {
    display: flex;
    align-items: center;
    gap: 8px;
    min-width: 0;
  }
  .mdot {
    width: 8px;
    height: 8px;
    border-radius: 50%;
    background: var(--text-3);
    flex: none;
  }
  .mdot.on {
    background: var(--ok);
    box-shadow: 0 0 8px var(--ok);
  }
  .tiny {
    height: 18px;
    padding: 0 7px;
    font-size: 10.5px;
  }
  .mem-edit {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
    margin-top: 10px;
  }
  .mem-edit .input {
    flex: 1;
    min-width: 120px;
  }
  .input.sm {
    height: 26px;
    font-size: var(--fs-12);
    padding: 0 8px;
  }
  .mem-del {
    margin-top: 10px;
    padding: 10px;
    border-radius: calc(9px * var(--radius-scale));
    background: var(--danger-soft);
    display: grid;
    gap: 8px;
  }
  .dl-t {
    display: block;
    line-height: 1.5;
    color: var(--danger);
    font-size: var(--fs-12);
  }
  .dl-t b {
    color: var(--text-0);
  }
  .dl-s {
    font-size: var(--fs-12);
    color: var(--text-1);
    line-height: 1.5;
  }
  .row {
    display: flex;
    gap: 6px;
  }
  .mem-stats {
    display: flex;
    gap: 12px;
    margin-top: 10px;
    font-size: var(--fs-11);
    color: var(--text-2);
  }
  .mem-stats span {
    display: flex;
    flex-direction: column;
  }
  .mem-stats b {
    color: var(--text-0);
    font-weight: 600;
  }
  .mem-actions {
    display: flex;
    flex-wrap: wrap;      /* cg366: five buttons did not fit a narrow card and ran out of it */
    gap: 4px;
    margin-top: 12px;
  }
  .warn {
    color: var(--warn);
  }
  .err {
    margin-top: 10px;
    color: var(--danger);
    font-size: var(--fs-12);
  }
  .field {
    display: grid;
    gap: 6px;
    max-width: 340px;
  }
  .hint {
    font-size: var(--fs-12);
    color: var(--text-2);
    margin-top: 10px;
  }
  .rows {
    display: grid;
    gap: 6px;
    margin-top: 12px;
  }
  .mrow {
    display: flex;
    align-items: center;
    gap: 14px;
    padding: 12px 14px;
    border-radius: calc(10px * var(--radius-scale));
    background: var(--bg-1);
    border: 1px solid var(--line);
    min-width: 0;
  }
  .m-main {
    flex: 1;
    min-width: 0;
    display: flex;
    flex-direction: column;
  }
  .m-main span {
    font-size: var(--fs-12);
    color: var(--text-2);
  }
  .sdot {
    width: 8px;
    height: 8px;
    border-radius: 50%;
    flex: none;
    background: var(--text-3);
  }
  .sdot.ok {
    background: var(--ok);
    box-shadow: 0 0 8px var(--ok);
  }
  .seg {
    display: inline-flex;
    gap: 2px;
    padding: 3px;
    border-radius: calc(10px * var(--radius-scale));
    background: var(--bg-1);
    border: 1px solid var(--line);
  }
  .seg button {
    display: flex;
    align-items: center;
    gap: 8px;
    height: 30px;
    padding: 0 14px;
    border-radius: calc(7px * var(--radius-scale));
    color: var(--text-1);
  }
  .seg button.on {
    background: var(--bg-3);
    color: var(--text-0);
    box-shadow: var(--shadow-1);
  }
  .toggle {
    display: flex;
    align-items: flex-start;
    gap: 12px;
    cursor: pointer;
  }
  .toggle > span:last-child {
    display: flex;
    flex-direction: column;
  }
  .toggle .faint {
    font-size: var(--fs-12);
  }
  .toggle input {
    position: absolute;
    opacity: 0;
  }
  .switch {
    width: 30px;
    height: 17px;
    border-radius: var(--r-chip);
    background: var(--bg-4);
    position: relative;
    flex: none;
    margin-top: 2px;
    transition: background var(--dur-1) var(--ease);
  }
  .switch::after {
    content: "";
    position: absolute;
    top: 2px;
    left: 2px;
    width: 13px;
    height: 13px;
    border-radius: 50%;
    background: var(--text-1);
    transition: transform var(--dur-2) var(--ease);
  }
  .toggle input:checked + .switch {
    background: var(--accent);
  }
  .toggle input:checked + .switch::after {
    transform: translateX(13px);
    background: var(--text-on-accent);
  }
  .palette {
    display: flex;
    gap: 8px;
  }
  .swatch {
    width: 28px;
    height: 28px;
    border-radius: calc(8px * var(--radius-scale));
  }
  .diag {
    display: grid;
    gap: 1px;
    margin-top: 18px;
    border-radius: calc(12px * var(--radius-scale));
    overflow: hidden;
    border: 1px solid var(--line);
    background: var(--line);
  }
  .kv {
    display: flex;
    justify-content: space-between;
    padding: 11px 14px;
    background: var(--bg-1);
    font-size: var(--fs-13);
  }
  .kv span {
    color: var(--text-2);
  }
  .kv b {
    font-weight: 500;
  }
  .okc {
    color: var(--ok);
  }
  .bad {
    color: var(--danger);
  }
  .checks {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
  }
  .check {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    padding: 3px 9px;
    border-radius: var(--r-chip);
    font-size: var(--fs-11);
    color: var(--text-1);
    background: var(--bg-2);
    border: 1px solid var(--line);
  }
  .check.good {
    color: var(--ok);
  }
  .check.badc {
    color: var(--danger);
  }
  .log {
    margin: 0;
    max-height: 240px;
    overflow: auto;
    padding: 14px;
    font-size: var(--fs-11);
    line-height: 1.7;
    color: var(--text-1);
    background: var(--bg-0);
    border: 1px solid var(--line);
    border-radius: calc(10px * var(--radius-scale));
    white-space: pre-wrap;
    user-select: text;
  }
  .diag-actions {
    display: flex;
    gap: 6px;
    margin-top: 10px;
  }
  .confirm {
    display: flex;
    align-items: center;
    gap: 8px;
    margin-top: 10px;
    padding: 10px 12px;
    border-radius: calc(10px * var(--radius-scale));
    background: var(--danger-soft);
    font-size: var(--fs-12);
  }
  .confirm span {
    flex: 1;
    color: var(--text-0);
  }
  .grp {
    margin-top: 10px;
    border: 1px solid var(--line);
    border-radius: calc(12px * var(--radius-scale));
    background: var(--bg-1);
  }
  .grp > summary {
    display: flex;
    flex-direction: column;
    gap: 2px;
    padding: 12px 14px;
    cursor: pointer;
  }
  .grp > summary span {
    font-size: var(--fs-12);
    color: var(--text-2);
  }
  .gbody {
    padding: 0 14px 14px;
  }
  .gbody :global(h2:first-child) {
    margin-top: 4px;
  }
  .more {
    margin-top: 28px;
  }
  .more > summary {
    cursor: pointer;
    font-size: var(--fs-13);
    font-weight: 600;
  }
  .more[open] > summary {
    margin-bottom: 4px;
  }
  .doing {
    display: grid;
    gap: 6px;
    margin-top: 12px;
  }
  .dorow {
    display: flex;
    align-items: center;
    gap: 14px;
    padding: 12px 14px;
    border-radius: calc(10px * var(--radius-scale));
    background: var(--bg-1);
    border: 1px solid var(--line);
  }
  .dorow--col {
    flex-direction: column;
    align-items: stretch;
    gap: 4px;
  }
  .dorow > div {
    flex: 1;
    display: grid;
    gap: 2px;
    font-size: var(--fs-12);
    color: var(--text-1);
  }
  .dorow b {
    color: var(--text-0);
    font-size: var(--fs-13);
  }
  .lead.sec {
    margin-bottom: 4px;
  }
</style>
