<script lang="ts">
  import { conflictsStore } from "../lib/stores/conflicts.svelte";
  import { conflictsShown } from "../lib/features";
  import Icon from "./Icon.svelte";
  import { CALL_REFUSED_LINE, IMPORT_ANYWAY_LABEL, IMPORTED_ANYWAY_LINE, backgroundText, callRefused, folderProgress, importer, insideFraction, insideText, notOpenedText, notReadText, outcomeOf, outcomeText, stageText, type ImportItem } from "../lib/stores/importer.svelte";
  import { memory } from "../lib/stores/memory.svelte";
  import { ui } from "../lib/stores/ui.svelte";
  import { plural } from "../lib/format";
  import { summaryLines } from "../lib/importSummary";

  let collapsed = $state(false);

  const findings = $derived(
    importer.current.reduce((n, it) => {
      const o = outcomeOf(it);
      return n + (o.kind === "indexed" && o.findings ? o.findings : 0);
    }, 0),
  );
  const running = $derived(importer.running);
  const extracting = $derived(importer.extracting);
  const total = $derived(importer.current.length);
  // cg189: other projects still being added to, apart from the rows of the project on screen
  const background = $derived(importer.background);
  const done = $derived(total - running);
  // cg29: the engine's two stages — searchable first, extracted later — and the owner's pause
  const added = $derived(importer.documentsAdded);
  const stages = $derived(stageText(importer.stages, added));
  // cg70: several folders imported together get one progress line each
  const perFolder = $derived(importer.folders.length > 1 ? folderProgress(importer.current, importer.folders) : []);

  // the finished import's summary stays until it is dismissed, even after the rows are cleared
  const summary = $derived(importer.summary);
  const summaryText = $derived(summary ? summaryLines(summary) : []);
  const MAX_NAMES = 200;

  function tone(it: ImportItem): string {
    const o = outcomeOf(it);
    if (it.retrying) return "busy"; // waiting for the engine's own retry: not a failure yet
    return o.kind === "indexed" ? "ok" : o.kind === "skipped" ? "warn" : o.kind === "not-added" ? "danger" : o.kind === "unchanged" ? "neutral" : o.kind === "extracting" ? "extracting" : "busy";
  }
</script>

{#if (importer.trayOpen && (total || background.length)) || summary}
  <section class="tray" class:collapsed aria-label="Import tray" aria-live="polite">
    <header class="head">
      <div class="title">
        {#if !total && summary && !background.length}
          <span class="ok-ring"><Icon name="check" size={12} stroke={2.2} /></span>
          <span>Import finished</span>
        {:else if !total}
          <span class="spinner"></span>
          <span>Adding in the background</span>
        {:else if running}
          <span class="spinner"></span>
          <span>Importing <span class="mono num">{done.toLocaleString()}</span> of <span class="mono num">{total.toLocaleString()}</span>{#if added} · <span class="mono num" data-testid="added-so-far">{added.toLocaleString()}</span> documents added so far{/if}</span>
        {:else if extracting}
          <span class="spinner"></span>
          <span>Finding items in <span class="mono num">{extracting}</span> of <span class="mono num">{total}</span></span>
        {:else}
          <span class="ok-ring"><Icon name="check" size={12} stroke={2.2} /></span>
          <span>{plural(total, "file")} processed</span>
        {/if}
        {#if total}<span class="into">into <b>{memory.active}</b></span>{/if}
      </div>
      <div class="head-actions">
        <button type="button" class="btn btn--ghost btn--sm btn--icon" onclick={() => (collapsed = !collapsed)} aria-label={collapsed ? "Expand" : "Collapse"}>
          <Icon name={collapsed ? "arrow-up" : "chevron-down"} size={14} />
        </button>
        {#if !running}
          <button type="button" class="btn btn--ghost btn--sm btn--icon" onclick={() => { importer.clearFinished(); importer.dismissSummary(); }} aria-label="Close">
            <Icon name="x" size={14} />
          </button>
        {/if}
      </div>
    </header>
    {#if background.length}
      <ul class="elsewhere" aria-label="Adding to other projects">
        {#each background as b, ki (b.memory + "#" + ki)}
          <li class="mono" data-waiting={b.waitingFor ? "true" : undefined}>{backgroundText(b)}</li>
        {/each}
      </ul>
    {/if}
    {#if summary && !running}
      <section class="summary" data-testid="import-summary" aria-label="What the import did">
        <ul class="sum-lines">
          {#each summaryText as l (l.key)}<li data-line={l.key}>{l.text}</li>{/each}
        </ul>
        {#each summary.failures as g, gi (g.label + "#" + gi)}
          <details class="sum-group" data-testid="summary-failures">
            <summary>{g.count.toLocaleString()} not added: {g.label}</summary>
            <ul>
              {#each g.files.slice(0, MAX_NAMES) as name, ni (name + "#" + ni)}<li>{name}</li>{/each}
            </ul>
            {#if g.count > Math.min(g.files.length, MAX_NAMES)}<p class="more">and {(g.count - Math.min(g.files.length, MAX_NAMES)).toLocaleString()} more</p>{/if}
          </details>
        {/each}
        <button type="button" class="btn btn--ghost btn--sm" data-testid="dismiss-summary" onclick={() => importer.dismissSummary()}>Dismiss</button>
      </section>
    {/if}
    {#if importer.cloudNote}
      <p class="cloud" data-testid="cloud-note">{importer.cloudNote}</p>
    {/if}
    <div class="bar" class:working={!running && extracting} style:--p={total ? (done - extracting * 0.5) / total : 0}></div>
    {#if stages}
      <div class="stages">
        <span class="mono">{stages}</span>
        {#if importer.extractionPaused}<span class="paused">extraction paused</span>{/if}
        {#if extracting || importer.extractionPaused}
          <button type="button" class="btn btn--ghost btn--sm" disabled={importer.pausing} onclick={() => importer.setExtractionPaused(!importer.extractionPaused)}>
            {importer.extractionPaused ? "Resume extraction" : "Pause extraction"}
          </button>
        {/if}
      </div>
    {/if}

    {#if perFolder.length > 1}
      <ul class="folders" aria-label="Progress by folder">
        {#each perFolder as f, ki (f.path + "#" + ki)}
          <li>
            <span class="f-name mono truncate" title={f.path}>{f.display}</span>
            <span class="f-n mono num">{f.done}/{f.total}{#if f.failed} · {f.failed} not added{/if}</span>
            <span class="f-bar" role="progressbar" aria-valuemin="0" aria-valuemax={f.total} aria-valuenow={f.done} aria-label={`Importing ${f.display}`}><span style:width="{Math.round((f.done / f.total) * 100)}%"></span></span>
          </li>
        {/each}
      </ul>
    {/if}

    {#if !collapsed}
      <ul class="rows">
        {#each importer.current as it (it.id)}
          {@const o = outcomeOf(it)}
          {@const inside = insideText(it)}
          {@const frac = insideFraction(it)}
          <li class="row {tone(it)}">
            <span class="state">
              {#if o.kind === "reading" || (o.kind === "extracting" && o.state === "running")}<span class="spinner"></span>
              {:else if o.kind === "extracting"}<span class="queued-dot"></span>
              {:else if o.kind === "queued"}<span class="queued-dot"></span>
              {:else if o.kind === "indexed"}<Icon name="check" size={13} stroke={2.2} />
              {:else if o.kind === "skipped"}<Icon name="alert" size={13} />
              {:else if o.kind === "unchanged"}<Icon name="dot" size={13} />
              {:else}<Icon name="x" size={13} stroke={2} />{/if}
            </span>
            <div class="body">
              <div class="name truncate" title={it.path}>{it.name}</div>
              <div class="detail" data-testid="row-detail">{inside ?? outcomeText(o)}</div>
              {#if frac != null}
                <span class="in-bar" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow={Math.round(frac * 100)} aria-label="Files read inside {it.name}"><span style:width="{Math.round(frac * 100)}%"></span></span>
              {/if}
              {#if it.inside?.finished && it.inside.not_opened?.length}
                <details class="not-opened" data-testid="not-opened">
                  <summary>{it.inside.not_added.toLocaleString()} not opened</summary>
                  <ul>
                    {#each it.inside.not_opened as f, ki (f.name + "#" + ki)}<li>{notOpenedText(f)}</li>{/each}
                  </ul>
                  {#if it.inside.not_added > it.inside.not_opened.length}<p class="more">and {(it.inside.not_added - it.inside.not_opened.length).toLocaleString()} more</p>{/if}
                </details>
              {/if}
              {#if notReadText(it)}<p class="refused" data-testid="not-all-read">{notReadText(it)}</p>{/if}
              {#if callRefused(it)}
                {@const st = importer.anyway[it.id]}
                {#if st === "done"}
                  <p class="refused" data-testid="imported-anyway">{IMPORTED_ANYWAY_LINE}</p>
                {:else}
                  <p class="refused" data-testid="call-refused">{CALL_REFUSED_LINE}</p>
                  {#if typeof st === "object"}<p class="refused" role="alert">{st.error}</p>{/if}
                  <button type="button" class="btn btn--ghost btn--sm" data-testid="import-anyway" disabled={st === "busy"} onclick={() => void importer.importAnyway(it)}>{IMPORT_ANYWAY_LABEL}</button>
                {/if}
              {/if}
              {#if conflictsShown() && it.consistency && it.result?.doc_id}
                {@const docId = it.result.doc_id}
                <button type="button" class="disagree" onclick={() => conflictsStore.showForDocument(docId)}>
                  <Icon name="split" size={11} />{it.name} disagrees with {it.consistency.disagrees} thing{it.consistency.disagrees === 1 ? "" : "s"} you know{#if it.consistency.updated ?? it.consistency.changes} · {it.consistency.updated ?? it.consistency.changes} updated{/if}<Icon name="arrow-right" size={11} />
                </button>
              {/if}
            </div>
          </li>
        {/each}
      </ul>
      <footer class="foot">
        <button type="button" class="btn btn--ghost btn--sm" onclick={() => ui.go("library")}>Open Library</button>
        {#if importer.retryable}
          <button type="button" class="btn btn--ghost btn--sm" onclick={() => importer.retryFailed()}>Retry {plural(importer.retryable, "failed file")}</button>
        {/if}
        {#if importer.finished.length}
          <button type="button" class="btn btn--ghost btn--sm clear" onclick={() => importer.clearFinished()}>Clear finished</button>
        {/if}
      </footer>
    {/if}
  </section>
{/if}

<style>
  .in-bar { display: block; height: 2px; margin-top: 4px; border-radius: 1px; background: var(--line); overflow: hidden; }
  .in-bar > span { display: block; height: 100%; background: var(--accent, currentColor); transition: width var(--dur-2, 200ms) var(--ease, ease); }
  .not-opened { margin-top: 4px; font-size: var(--fs-12); color: var(--text-2); }
  .not-opened summary { cursor: pointer; }
  .refused { margin: 4px 0; font-size: var(--fs-12); color: var(--text-2); }
  .not-opened ul { margin: 4px 0 0; padding-left: 16px; max-height: 120px; overflow: auto; }
  .not-opened .more { margin: 2px 0 0; }
  .summary { padding: 8px 14px; font-size: var(--fs-12); border-bottom: 1px solid var(--line); overflow-y: auto; max-height: 220px; }
  .sum-lines { list-style: none; margin: 0 0 6px; padding: 0; display: flex; flex-direction: column; gap: 2px; overflow-wrap: anywhere; }
  .sum-group { margin: 2px 0; color: var(--text-2); overflow-wrap: anywhere; }
  .sum-group summary { cursor: pointer; }
  .sum-group ul { margin: 4px 0 0; padding-left: 16px; max-height: 120px; overflow: auto; }
  .sum-group .more { margin: 2px 0 0; }
  .cloud { margin: 0; padding: 6px 14px; font-size: var(--fs-12); color: var(--text-2); overflow-wrap: anywhere; border-bottom: 1px solid var(--line); }
  .elsewhere { list-style: none; margin: 0; padding: 6px 14px; display: flex; flex-direction: column; gap: 2px; font-size: 12px; color: var(--text-2, inherit); border-bottom: 1px solid var(--border, transparent); }

  .tray {
    position: fixed;
    right: 18px;
    bottom: 18px;
    width: 380px;
    max-width: calc(100vw - 36px);
    max-height: min(460px, 70vh);
    display: flex;
    flex-direction: column;
    z-index: 60;
    background: var(--bg-2);
    border: 1px solid var(--line-strong);
    border-radius: calc(12px * var(--radius-scale));
    box-shadow: var(--shadow-3);
    overflow: hidden;
    animation: slide var(--dur-3) var(--ease);
  }
  @keyframes slide {
    from {
      opacity: 0;
      transform: translateY(16px);
    }
  }
  .head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: 10px 8px 10px 14px;
  }
  .title {
    display: flex;
    align-items: center;
    gap: 9px;
    font-weight: 550;
    min-width: 0;
  }
  .into {
    color: var(--text-2);
    font-weight: 400;
    font-size: var(--fs-12);
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .into b {
    color: var(--text-1);
    font-weight: 500;
  }
  .ok-ring {
    width: 18px;
    height: 18px;
    border-radius: 50%;
    display: grid;
    place-items: center;
    color: var(--ok);
    background: var(--ok-soft);
  }
  .head-actions {
    display: flex;
    gap: 2px;
  }
  .bar {
    height: 2px;
    background: var(--line);
    position: relative;
  }
  .bar::after {
    content: "";
    position: absolute;
    inset: 0 auto 0 0;
    width: calc(var(--p) * 100%);
    background: var(--accent);
    box-shadow: 0 0 10px var(--accent);
    transition: width var(--dur-3) var(--ease);
  }
  .bar.working::after {
    background: var(--info);
    box-shadow: 0 0 10px var(--info);
  }
  .stages {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 8px;
    padding: 6px 14px;
    font-size: var(--fs-12);
    color: var(--text-2);
    border-bottom: 1px solid var(--line);
    min-width: 0;
    overflow-wrap: anywhere;
  }
  .stages .paused {
    color: var(--warn);
  }
  .stages .btn {
    margin-left: auto;
  }
  .folders {
    list-style: none;
    margin: 0;
    padding: 8px 14px;
    display: grid;
    gap: 8px;
    border-bottom: 1px solid var(--line);
    max-height: 140px;
    overflow: auto;
  }
  .folders li {
    display: grid;
    grid-template-columns: minmax(0, 1fr) auto;
    gap: 2px 10px;
    font-size: var(--fs-12);
  }
  .f-n {
    color: var(--text-2);
  }
  .f-bar {
    grid-column: 1 / -1;
    height: 3px;
    border-radius: 2px;
    background: var(--bg-3);
    overflow: hidden;
  }
  .f-bar > span {
    display: block;
    height: 100%;
    background: var(--accent);
    transition: width 0.4s ease;
  }
  .rows {
    overflow-x: hidden;
    overflow-y: auto;
    padding: 6px;
    min-width: 0;
  }
  .row {
    display: flex;
    min-width: 0;
    gap: 10px;
    padding: 8px;
    border-radius: calc(8px * var(--radius-scale));
    animation: fade-up var(--dur-2) var(--ease);
  }
  .row:hover {
    background: var(--bg-3);
  }
  .state {
    width: 18px;
    height: 18px;
    flex: none;
    display: grid;
    place-items: center;
    margin-top: 1px;
    border-radius: 50%;
  }
  .row.ok .state {
    color: var(--ok);
    background: var(--ok-soft);
  }
  .row.extracting .state {
    color: var(--info);
    background: var(--info-soft);
  }
  .row.extracting .detail {
    color: var(--info);
  }
  .row.warn .state {
    color: var(--warn);
    background: var(--warn-soft);
  }
  .row.danger .state {
    color: var(--danger);
    background: var(--danger-soft);
  }
  .row.neutral .state {
    color: var(--text-2);
    background: var(--bg-3);
  }
  .queued-dot {
    width: 6px;
    height: 6px;
    border-radius: 50%;
    border: 1.5px solid var(--text-3);
  }
  .body {
    min-width: 0;
    flex: 1;
  }
  .name {
    font-weight: 500;
  }
  .detail {
    font-size: var(--fs-12);
    color: var(--text-2);
    line-height: 1.45;
    min-width: 0;
    overflow-wrap: anywhere;
  }
  .row.warn .detail {
    color: var(--warn);
  }
  .row.danger .detail {
    color: var(--danger);
  }
  .foot {
    display: flex;
    flex-wrap: wrap;          /* wide themes (monospace) and long labels wrap, never run off the edge */
    align-items: center;
    gap: 6px;
    padding: 10px 12px;
    border-top: 1px solid var(--line);
  }
  .foot .btn {
    white-space: nowrap;
  }
  .clear {
    margin-left: auto;
  }
  .disagree {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    max-width: 100%;
    min-width: 0;
    overflow-wrap: anywhere;
    margin-top: 3px;
    font-size: var(--fs-12);
    color: var(--warn);
    text-align: left;
  }
  .disagree:hover {
    text-decoration: underline;
  }
</style>
