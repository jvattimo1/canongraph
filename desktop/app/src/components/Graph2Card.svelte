<script lang="ts">
  // Graph 2.0 E2 — on Home, for a data room built before 4.0:
  //   offered   "Upgrade this memory to Graph 2.0" — what changes, Upgrade / Later
  //   working   a copy first, the schema switch, then the tables (progress)
  //   upgraded  "This memory is on Graph 2.0 · Undo migration" for until you hide it or undo it
  // Everything runs in the engine's background worker; reading the memory never waits on it.
  import Icon from "./Icon.svelte";
  import { graph2 } from "../lib/stores/graph2.svelte";
  import { g2ProgressText, previewText, showUndoRow, undoWarning } from "../lib/graph2";

  $effect(() => {
    graph2.start();
  });

  const st = $derived(graph2.st);
  const working = $derived(graph2.working);
  const show = $derived(!!st && !graph2.later && (st.offer || working || showUndoRow(st)));
  let confirmUndo = $state(false);
  const unfinished = $derived(st?.run?.state === "failed" || st?.run?.state === "interrupted");
  const warning = $derived(undoWarning(st));
</script>

{#if show && st}
  <section class="g2" aria-label="Graph 2.0 upgrade">
    {#if working}
      <div class="row">
        <span class="spinner" aria-hidden="true"></span>
        <b>{g2ProgressText(st) || "Working…"}</b>
      </div>
      <p class="faint small">You can keep using this project — search and the graph answer as usual while this runs in the background.</p>
    {:else if st.offer}
      <div class="row">
        <Icon name="sparkle" size={15} />
        <b>Upgrade this project to Graph 2.0</b>
        <span class="push"></span>
        <button type="button" class="btn btn--sm" disabled={graph2.busy !== null} onclick={() => void graph2.run("migrate")}>Upgrade</button>
        <button type="button" class="btn btn--ghost btn--sm" onclick={() => graph2.dismiss()}>Later</button>
      </div>
      <p class="faint small">It looks like a data room ({st.data_room_documents} of {st.documents} documents). Graph 2.0 keeps the companies, people and products with their figures and links, and turns spreadsheet rows into exact, cited records.{#if previewText(graph2.preview)} {previewText(graph2.preview)}.{/if} A copy of the project is saved first, and you can undo it in one click.</p>
    {:else if st.migrated}
      <div class="row">
        <Icon name="check" size={15} />
        <span>{unfinished ? "This project was switched to Graph 2.0 but the upgrade did not finish." : "This project is on Graph 2.0."}</span>
        <span class="push"></span>
        {#if confirmUndo}
          <span class="small">Restore the previous schema and graph?{warning ? ` ${warning}` : ""}</span>
          <button type="button" class="btn btn--sm" disabled={graph2.busy !== null} onclick={() => { confirmUndo = false; void graph2.run("undo"); }}>Undo migration</button>
          <button type="button" class="btn btn--ghost btn--sm" onclick={() => (confirmUndo = false)}>Keep</button>
        {:else}
          <button type="button" class="btn btn--ghost btn--sm" onclick={() => (confirmUndo = true)}>Undo migration</button>
          <button type="button" class="btn btn--ghost btn--sm" onclick={() => graph2.dismiss()}>Hide</button>
        {/if}
      </div>
    {/if}
    {#if unfinished && !working && st.run}
      <p class="warn small"><Icon name="alert" size={12} /> The upgrade did not finish{st.run.error ? `: ${st.run.error}` : ""} — your backup is at {st.run.backup ?? "—"}. Nothing was lost{st.migrated ? "; Undo migration puts everything back" : ""}. To restore the copy by hand, put its files back in the project's folder.</p>
    {/if}
    {#if graph2.error}<p class="warn small">{graph2.error}</p>{/if}
  </section>
{/if}

<style>
  .g2 { border: 1px solid var(--line); border-radius: var(--r-panel); padding: 10px 12px; background: var(--bg-1); margin: 8px 0; display: grid; gap: 6px; }
  .row { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; min-width: 0; }
  .push { margin-left: auto; }
  .small { font-size: 12px; margin: 0; }
  .warn { color: var(--warn); }
  .spinner { width: 13px; height: 13px; border-radius: 50%; border: 2px solid var(--line); border-top-color: var(--accent); animation: spin 0.8s linear infinite; }
  @keyframes spin { to { transform: rotate(360deg); } }
</style>
