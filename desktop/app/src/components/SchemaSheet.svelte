<script lang="ts">
  // The preview sheet every schema verb goes through: what changes, how much it touches (counts +
  // samples), what to watch out for, then Apply — with the preview's fingerprint. A stale apply
  // (the memory moved meanwhile) lands back here with the NEW counts and says so.
  import Icon from "./Icon.svelte";
  import { schemaStore as S } from "../lib/stores/schema.svelte";
  import { ui } from "../lib/stores/ui.svelte";
  import { plural } from "../lib/format";

  const p = $derived(S.pending);

  async function apply() {
    const title = p?.title;
    const res = await S.apply();
    if (res) ui.toast("ok", title ?? "Schema updated", `Change #${res.change_ids.join(", #")} — undo it any time from History.`);
  }

  function onKey(e: KeyboardEvent) {
    if (!p) return;
    if (e.key === "Escape") S.cancel();
    if (e.key === "Enter" && (e.metaKey || e.ctrlKey) && p.status === "ready") void apply();
  }

  const IMPACT: [keyof NonNullable<NonNullable<typeof p>["preview"]>["impact"], string][] = [
    ["entities", "entities"],
    ["edges", "edges"],
    ["properties", "values"],
    ["proposals_pending", "pending findings"],
    ["evidence", "citations"],
  ];
</script>

<svelte:window onkeydown={onKey} />

{#if p}
  <div class="scrim" role="presentation" onclick={() => S.cancel()}></div>
  <div class="sheet" role="dialog" aria-modal="true" aria-labelledby="sheet-title">
    <header>
      <div>
        <div class="label">Preview · nothing has changed yet</div>
        <h2 id="sheet-title">{p.title}</h2>
      </div>
      <button type="button" class="btn btn--ghost btn--sm btn--icon" onclick={() => S.cancel()} aria-label="Close"><Icon name="x" size={14} /></button>
    </header>

    <div class="body">
      {#if p.stale}
        <div class="stale"><Icon name="refresh" size={14} /> The project changed while you were looking. These are the new counts — apply again to confirm them.</div>
      {/if}

      {#if p.status === "previewing"}
        <div class="sk"><span class="skeleton" style="height:18px;width:70%"></span><span class="skeleton" style="height:72px"></span><span class="skeleton" style="height:40px"></span></div>
      {:else if p.status === "error" && !p.preview}
        <div class="err"><Icon name="alert" size={14} /><span>{p.error}</span></div>
      {:else if p.preview}
        {@const pv = p.preview}
        <ul class="changes">
          {#each pv.changes as c, ki (c + "#" + ki)}<li><span class="op mono">~</span>{c}</li>{/each}
        </ul>

        <div class="label sec">Impact</div>
        <div class="impact">
          {#each IMPACT as [k, label] (k)}
            {@const n = Number(pv.impact?.[k] ?? 0)}
            <div class="cell" class:zero={!n}><b class="mono num">{n.toLocaleString()}</b><span>{label}</span></div>
          {/each}
        </div>
        {#if pv.impact?.relationship_types?.length}
          <p class="small faint">Relations touched: <span class="mono">{pv.impact.relationship_types.join(", ")}</span></p>
        {/if}
        {#if pv.impact?.samples?.length}
          <div class="label sec">Examples</div>
          <div class="samples">{#each pv.impact.samples as s, ki (s + "#" + ki)}<span class="chip">{s}</span>{/each}</div>
        {/if}

        {#if pv.warnings?.length}
          <div class="label sec">Watch out</div>
          <ul class="warnings">
            {#each pv.warnings as w, ki (w + "#" + ki)}<li><Icon name="alert" size={13} /><span>{w}</span></li>{/each}
          </ul>
        {:else}
          <p class="ok small"><Icon name="check" size={12} /> No warnings. {pv.impact?.entities || pv.impact?.edges ? `Existing data (${plural(pv.impact.entities + pv.impact.edges, "item")}) is carried across.` : "Nothing existing is touched."}</p>
        {/if}
        {#if p.status === "error"}<div class="err"><Icon name="alert" size={14} /><span>{p.error}</span></div>{/if}
      {/if}
    </div>

    <footer>
      <span class="fp mono" title="The preview's fingerprint — Apply is refused if the project changed since.">{p.preview?.preview_fingerprint ?? ""}</span>
      <button type="button" class="btn btn--ghost" onclick={() => S.cancel()}>Cancel</button>
      <button type="button" class="btn btn--primary" disabled={p.status !== "ready"} onclick={apply}>
        {#if p.status === "applying"}<span class="spinner"></span> Applying…{:else}Apply <span class="kbd">⌘↵</span>{/if}
      </button>
    </footer>
  </div>
{/if}

<style>
  .scrim {
    position: fixed;
    inset: 0;
    background: var(--bg-scrim);
    z-index: 85;
    animation: fade var(--dur-1) var(--ease);
  }
  @keyframes fade {
    from {
      opacity: 0;
    }
  }
  .sheet {
    position: fixed;
    top: 12px;
    right: 12px;
    bottom: 12px;
    width: min(460px, calc(100vw - 24px));
    display: flex;
    flex-direction: column;
    z-index: 86;
    background: var(--bg-1);
    border: 1px solid var(--line-strong);
    border-radius: calc(14px * var(--radius-scale));
    box-shadow: var(--shadow-3);
    animation: slide var(--dur-3) var(--ease);
  }
  @keyframes slide {
    from {
      opacity: 0;
      transform: translateX(16px);
    }
  }
  header {
    display: flex;
    justify-content: space-between;
    align-items: flex-start;
    padding: 18px 14px 14px 20px;
    border-bottom: 1px solid var(--line);
  }
  h2 {
    margin-top: 4px;
    font-size: var(--fs-18);
    font-weight: 600;
    letter-spacing: -0.01em;
  }
  .body {
    flex: 1;
    overflow: auto;
    padding: 18px 20px;
  }
  .sk {
    display: grid;
    gap: 12px;
  }
  .stale {
    display: flex;
    gap: 8px;
    align-items: flex-start;
    margin-bottom: 14px;
    padding: 10px 12px;
    border-radius: calc(9px * var(--radius-scale));
    color: var(--info);
    background: var(--info-soft);
    font-size: var(--fs-12);
  }
  .changes {
    display: grid;
    gap: 6px;
  }
  .changes li {
    display: flex;
    gap: 10px;
    padding: 9px 12px;
    border-radius: calc(9px * var(--radius-scale));
    background: var(--bg-2);
    border: 1px solid var(--line);
    font-weight: 500;
  }
  .op {
    color: var(--info);
  }
  .sec {
    margin: 20px 0 8px;
  }
  .impact {
    display: grid;
    grid-template-columns: repeat(5, 1fr);
    gap: 1px;
    border-radius: calc(10px * var(--radius-scale));
    overflow: hidden;
    background: var(--line);
    border: 1px solid var(--line);
  }
  .cell {
    display: flex;
    flex-direction: column;
    gap: 2px;
    padding: 10px;
    background: var(--bg-2);
  }
  .cell b {
    font-size: var(--fs-18);
    font-weight: 600;
  }
  .cell span {
    font-size: 10.5px;
    color: var(--text-2);
  }
  .cell.zero b {
    color: var(--text-3);
  }
  .small {
    font-size: var(--fs-12);
    margin-top: 8px;
  }
  .samples {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
  }
  .warnings {
    display: grid;
    gap: 6px;
  }
  .warnings li {
    display: flex;
    gap: 8px;
    align-items: flex-start;
    padding: 9px 12px;
    border-radius: calc(9px * var(--radius-scale));
    color: var(--warn);
    background: var(--warn-soft);
    font-size: var(--fs-12);
    line-height: 1.5;
  }
  .ok {
    display: flex;
    gap: 6px;
    align-items: center;
    margin-top: 18px;
    color: var(--ok);
  }
  .err {
    display: flex;
    gap: 8px;
    margin-top: 14px;
    padding: 10px 12px;
    border-radius: calc(9px * var(--radius-scale));
    color: var(--danger);
    background: var(--danger-soft);
    font-size: var(--fs-12);
  }
  footer {
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 12px 16px;
    border-top: 1px solid var(--line);
  }
  .fp {
    margin-right: auto;
    font-size: 10.5px;
    color: var(--text-3);
  }
</style>
