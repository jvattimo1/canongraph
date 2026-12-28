<script lang="ts">
  import Guard from "./components/Guard.svelte";
  import { reloadScreen } from "./lib/boundary";
  import { onMount } from "svelte";
  import { healthStore } from "./lib/stores/health.svelte";
  import Rail from "./components/Rail.svelte";
  import TopBar from "./components/TopBar.svelte";
  import PlaceTabs from "./components/PlaceTabs.svelte";
  import CommandPalette from "./components/CommandPalette.svelte";
  import ImportTray from "./components/ImportTray.svelte";
  import ArchiveTray from "./components/ArchiveTray.svelte";
  import { archiveStore } from "./lib/stores/archive.svelte";
  import FolderImportDialog from "./components/FolderImportDialog.svelte";
  import { folderImport } from "./lib/stores/folderImport.svelte";
  import DropOverlay from "./components/DropOverlay.svelte";
  import SystemPanels from "./components/SystemPanels.svelte";
  import Toasts from "./components/Toasts.svelte";
  import HandoffDialog from "./components/HandoffDialog.svelte";
  import RemoveDialog from "./components/RemoveDialog.svelte";
  import Ask from "./screens/Ask.svelte";
  import Activity from "./screens/Activity.svelte";
  import Moment from "./components/Moment.svelte";
  import Shortcuts from "./components/Shortcuts.svelte";
  import FirstBloom from "./components/FirstBloom.svelte";
  import Tutorial from "./components/tutorial/Tutorial.svelte";
  import SkinBackdrop from "./components/SkinBackdrop.svelte";
  import TableViewer from "./components/TableViewer.svelte";
  import ContextPack from "./components/ContextPack.svelte";
  import UpdateNotice from "./components/UpdateNotice.svelte";
  import UsageNotice from "./components/UsageNotice.svelte";
  import { tablesStore } from "./lib/stores/tables.svelte";
  import Library from "./screens/Library.svelte";
  import Projects from "./screens/Projects.svelte";
  import Calls from "./screens/Calls.svelte";
  import Templates from "./screens/Templates.svelte";
  import GraphScreen from "./screens/Graph.svelte";
  import Schema from "./screens/Schema.svelte";
  import Conflicts from "./screens/Conflicts.svelte";
  import { conflictsShown } from "./lib/features";
  import Findings from "./screens/Findings.svelte";
  import Briefing from "./screens/Briefing.svelte";
  import Overview from "./screens/Overview.svelte";
  import { openingScreen } from "./lib/briefing";
  import { bus, EVENTS } from "./lib/bus";
  import Settings from "./screens/Settings.svelte";
  import { initTransport, transport } from "./lib/transport";
  import { ui, type Screen } from "./lib/stores/ui.svelte";
  import { autopilotStore } from "./lib/stores/autopilot.svelte";
  import { memory } from "./lib/stores/memory.svelte";
  import { importer } from "./lib/stores/importer.svelte";
  import { library } from "./lib/stores/library.svelte";
  import { graph } from "./lib/stores/graph.svelte";
  import { modelsStore } from "./lib/stores/models.svelte";
  import { changesStore } from "./lib/stores/changes.svelte";
  import { callsStore } from "./lib/stores/calls.svelte";
  import { recorder } from "./lib/stores/recorder.svelte";
  import { graphPrefs } from "./lib/stores/graphprefs.svelte";

  // graph settings (world, layout, …) are per memory: load them whenever the memory changes
  $effect(() => {
    void memory.active;
    graphPrefs.sync();
  });

  let ready = $state(false);

  // screen shortcuts (unchanged by cg153's places; a place's tab strip shows where each one lands)
  const KEYS: Record<string, Screen> = { "1": "ask", "2": "activity", "3": "library", "4": "graph", "7": "conflicts", "8": "calls", "9": "templates", "6": "panels", "0": "projects", ",": "settings" };

  function inField(t: EventTarget | null): boolean {
    const el = t as HTMLElement | null;
    return !!el && (el.tagName === "INPUT" || el.tagName === "TEXTAREA" || el.tagName === "SELECT" || el.isContentEditable);
  }

  function onKey(e: KeyboardEvent) {
    const mod = e.metaKey || e.ctrlKey;
    if (mod && e.key.toLowerCase() === "k") {
      e.preventDefault();
      ui.paletteOpen = !ui.paletteOpen;
      return;
    }
    if (mod && !e.shiftKey && e.key.toLowerCase() === "o") {
      // 2.3: ⌘O — import a folder
      e.preventDefault();
      void folderImport.pickFolder();
      return;
    }
    // ⌘7 is the Conflicts screen: no shortcut while that feature is switched off (lib/features.ts)
    if (mod && KEYS[e.key] && !(KEYS[e.key] === "conflicts" && !conflictsShown())) {
      e.preventDefault();
      ui.go(KEYS[e.key]);
      return;
    }
    if (e.key === "?" && !mod && !inField(e.target) && !ui.paletteOpen) {
      e.preventDefault();
      ui.shortcutsOpen = !ui.shortcutsOpen;
      return;
    }
    if (e.key === "/" && !mod && !inField(e.target) && !ui.paletteOpen) {
      e.preventDefault();
      if (ui.route.screen !== "ask") ui.go("ask");
      ui.focusAsk++;
    }
  }

  // Browser preview only: HTML5 drags carry no filesystem paths, so the mock uses file NAMES.
  // Inside Tauri the webview intercepts OS drags itself and none of these fire.
  function htmlDrag(e: DragEvent) {
    if (!e.dataTransfer?.types?.includes("Files")) return;
    if (transport().kind !== "mock") {
      // Inside Tauri the native handler normally owns drops and these never fire. When one does,
      // the page holds a file the native drop could not name (a promised Outlook attachment, a
      // browser download): stage its bytes, but only if the native drop came up empty.
      if (e.type !== "drop" || !e.dataTransfer.files.length) return;
      const files = Array.from(e.dataTransfer.files);
      e.preventDefault();
      setTimeout(() => {
        if (Date.now() - importer.lastEmptyDropAt < 3000) void importer.stageFiles(files);
      }, 400);
      return;
    }
    e.preventDefault();
    if (e.type === "dragover") importer.handleDragPayload({ type: "over" }, true);
    if (e.type === "dragleave" && (e.relatedTarget === null)) importer.handleDragPayload({ type: "leave" }, true);
    if (e.type === "drop") {
      const names = Array.from(e.dataTransfer.files).map((f) => `/Users/demo/Desktop/${f.name}`);
      importer.handleDragPayload({ type: "drop", paths: names }, true);
    }
  }

  onMount(async () => {
    ui.applyTheme();
    graphPrefs.applySkin();
    ui.syncFromHash();
    window.addEventListener("hashchange", () => ui.syncFromHash());
    matchMedia("(prefers-color-scheme: light)").addEventListener("change", () => ui.applyTheme());
    const t = await initTransport();
    void archiveStore.load();          // cg259: a job started before a reload is still running
    // Drag-and-drop ANYWHERE: subscribed once, for the life of the window.
    t.onDragDrop((payload) => importer.handleDragPayload(payload, !memory.memoryInUse && memory.engineReachable !== false && !memory.engineStopped));
    ready = true;
    modelsStore.wire();
    void modelsStore.loadLlm();
    await memory.boot();
    // cg160: with no screen in the address, a project with documents opens on its Briefing, an
    // empty one on Documents; switching project does the same.
    if (!/^#\/[a-z]/.test(location.hash)) ui.go(openingScreen(memory.activeRow?.documents), null, true);
    bus.on(EVENTS.MEMORY_SWITCHED, () => ui.go(openingScreen(memory.activeRow?.documents), null, true));
    if (memory.engineReachable && !memory.memoryInUse) {
      void library.load();
      void graph.load();
      void autopilotStore.load();
      void tablesStore.load();
    }
    // Incremental refresh: other writers (an agent over MCP, background extraction) show up on
    // their own. Cheap polling with idle backoff.
    changesStore.start();
    // s8: the calls list is read when a What changed citation is clicked or the Calls screen opens, not at launch
    // calls2b: the recorder listens app-wide (indicator, shortcut, menu-bar stop, calendar offer)
    if (memory.engineReachable && !memory.memoryInUse) recorder.start();
    // cg35: the engine's health snapshot (computed on its own timer) — every 60 s
    healthStore.start();
  });
</script>

<svelte:window onkeydown={onKey} ondragover={htmlDrag} ondragleave={htmlDrag} ondrop={htmlDrag} />

<SkinBackdrop />
<div class="shell">
  <Guard label="The side bar" reload={() => memory.loadRail()} resetKey={memory.active ?? ""}><Rail /></Guard>
  <div class="main">
    <Guard label="The top bar" reload={() => memory.loadRail()} resetKey={memory.active ?? ""}><TopBar /></Guard>
    <Guard label="The tabs" resetKey={ui.route.screen}><PlaceTabs /></Guard>
    <main class="screen" id="main">
      {#if ready}
        <!-- cg48: a screen that throws while drawing used to leave the PREVIOUS screen's body on
             show under the new screen's name. The boundary says so instead, and keys on the route
             so leaving the broken screen recovers. -->
        {#key ui.route.screen}
          <Guard label="This screen" reload={() => reloadScreen(ui.route.screen)} resetKey={memory.active ?? ""}>
            {#if ui.route.screen === "overview"}<Overview />
            {:else if ui.route.screen === "findings"}<Findings />
            {:else if ui.route.screen === "briefing"}<Briefing />
            {:else if ui.route.screen === "ask"}<Ask />
            {:else if ui.route.screen === "activity"}<Activity />
            {:else if ui.route.screen === "projects"}<Projects />
            {:else if ui.route.screen === "library"}<Library />
            {:else if ui.route.screen === "calls"}<Calls />
            {:else if ui.route.screen === "templates"}<Templates />
            {:else if ui.route.screen === "graph"}<GraphScreen />
            {:else if ui.route.screen === "conflicts" && conflictsShown()}<Conflicts />
            {:else if ui.route.screen === "schema"}<Schema />
            {:else if ui.route.screen === "settings"}<Settings />{/if}
          </Guard>
        {/key}
      {/if}
    </main>
  </div>
</div>


<Guard label="The command palette" float><CommandPalette /></Guard>
<Guard label="The import tray" float><ImportTray /></Guard>
<Guard label="The archive tray" float><ArchiveTray /></Guard>
<Guard label="The folder import dialog" float><FolderImportDialog /></Guard>
<Guard label="The drop overlay" float><DropOverlay /></Guard>
<Guard label="The handoff dialog" float><HandoffDialog /></Guard>
<Guard label="The remove dialog" float><RemoveDialog /></Guard>
<Guard label="The table viewer" float><TableViewer /></Guard>
<Guard label="The context pack" float><ContextPack /></Guard>
<Guard label="The toasts" float><Toasts /></Guard>
<Guard label="The update notice" float><UpdateNotice /></Guard>
<Guard label="The usage notice" float><UsageNotice /></Guard>
<Guard label="The moment" float><Moment /></Guard>
<Guard label="The shortcuts" float><Shortcuts /></Guard>
<Guard label="The first bloom" float><FirstBloom /></Guard>
<Guard label="The tutorial" float><Tutorial /></Guard>
<Guard label="The system panels" float><SystemPanels /></Guard>

<style>
  .shell {
    display: flex;
    height: 100vh;
    width: 100vw;
    overflow: hidden;
    /* transparent: the skin's ground and its ambient layer (SkinBackdrop) show between panels */
    background: transparent;
  }
  .main {
    flex: 1;
    display: flex;
    flex-direction: column;
    min-width: 0;
  }
  .screen {
    flex: 1;
    min-height: 0;
    position: relative;
    overflow: hidden;
  }
</style>
