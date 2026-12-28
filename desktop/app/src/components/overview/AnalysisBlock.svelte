<script lang="ts">
  // cg171 — an analysis written on request from the facts ("AI opportunities and risks"): the app's
  // view. Each point lists the facts it rests on; a click jumps to the fact. Edit, Keep, Discard.
  import Icon from "../Icon.svelte";
  import type { Analysis, AnalysisPoint } from "../../lib/overview";

  interface Props {
    analysis: Analysis;
    labels: Map<string, string>;
    onjump: (factId: string) => void;
    onkeep: () => void;
    ondiscard: () => void;
    onsave: (points: AnalysisPoint[]) => void;
  }
  let { analysis, labels, onjump, onkeep, ondiscard, onsave }: Props = $props();
  let editing = $state(false);
  let draft = $state<AnalysisPoint[]>([]);
  function startEdit() {
    draft = analysis.points.map((p) => ({ ...p }));
    editing = true;
  }
  function save() {
    onsave(draft);
    editing = false;
  }
  const groups = $derived([
    { kind: "opportunity" as const, title: "Opportunities", pts: analysis.points.filter((p) => p.kind === "opportunity") },
    { kind: "risk" as const, title: "Risks", pts: analysis.points.filter((p) => p.kind === "risk") },
  ]);
</script>

<div class="an" data-testid="analysis-block" data-state={analysis.state}>
  {#if analysis.state === "working"}
    <p class="st" role="status" aria-live="polite"><span class="spin" aria-hidden="true"></span><span><b>Writing from the facts on this page…</b> It is saved here when it is ready.</span></p>
  {:else}
    <div class="top">
      <span class="badge" data-testid="analysis-state">{analysis.state === "kept" ? "Kept" : "Draft: keep it or discard it"}</span>
      <span class="sp"></span>
      {#if editing}
        <button type="button" class="btn btn--sm btn--primary" onclick={save}>Save</button>
        <button type="button" class="btn btn--sm btn--ghost" onclick={() => (editing = false)}>Cancel</button>
      {:else}
        <button type="button" class="btn btn--sm" onclick={startEdit}><Icon name="edit" size={12} />Edit</button>
        {#if analysis.state !== "kept"}<button type="button" class="btn btn--sm btn--primary" onclick={onkeep}><Icon name="check" size={12} />Keep</button>{/if}
        <button type="button" class="btn btn--sm btn--ghost" onclick={ondiscard}><Icon name="trash" size={12} />Discard</button>
      {/if}
    </div>
    <div class="cols">
      {#each groups as g (g.kind)}
        {#if g.pts.length}
          <section class="grp" aria-label={g.title}>
            <h3><Icon name={g.kind === "opportunity" ? "arrow-up" : "alert"} size={12} />{g.title}</h3>
            <ul role="list">
              {#each g.pts as p (p.id)}
                {@const i = draft.findIndex((d) => d.id === p.id)}
                <li class="pt" data-testid="analysis-point">
                  {#if editing && i >= 0}
                    <input class="e-t" type="text" aria-label="Title" bind:value={draft[i].title} />
                    <textarea class="e-x" rows="3" aria-label="Text" bind:value={draft[i].text}></textarea>
                  {:else}
                    <b class="t">{p.title}</b>
                    <p class="x">{p.text}</p>
                  {/if}
                  <p class="rest"><span class="rl">Rests on</span>
                    {#each p.rests_on as id, ki (id + "#" + ki)}
                      {#if labels.get(id)}<button type="button" class="chip" onclick={() => onjump(id)} title="Go to this fact">{labels.get(id)}</button>{/if}
                    {/each}
                  </p>
                </li>
              {/each}
            </ul>
          </section>
        {/if}
      {/each}
    </div>
  {/if}
</div>

<style>
  .an { display: grid; gap: 12px; padding: 14px 16px; border: 1px solid var(--line); border-radius: var(--r-panel); background: var(--bg-1); min-width: 0; }
  .top { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }
  .sp { flex: 1 1 auto; }
  .badge { font-size: var(--fs-12); font-weight: 600; color: var(--text-1); }
  .st { margin: 0; display: flex; gap: 10px; align-items: center; font-size: var(--fs-13); color: var(--text-1); }
  .st b { color: var(--text-0); font-weight: 600; }
  .cols { display: grid; grid-template-columns: repeat(auto-fit, minmax(300px, 1fr)); gap: 18px; }
  h3 { margin: 0 0 8px; display: flex; gap: 6px; align-items: center; font-size: var(--fs-12); font-weight: 650; color: var(--text-1); }
  ul { list-style: none; margin: 0; padding: 0; display: grid; gap: 14px; }
  .pt { display: grid; gap: 4px; }
  .t { font-size: var(--fs-13); color: var(--text-0); }
  .x { margin: 0; font-size: var(--fs-13); line-height: 1.5; color: var(--text-1); overflow-wrap: anywhere; }
  .rest { margin: 2px 0 0; display: flex; flex-wrap: wrap; gap: 4px 6px; align-items: baseline; }
  .rl { font-size: var(--fs-11); color: var(--text-2); }
  .chip { max-width: 100%; border: 1px solid var(--line-strong); background: var(--bg-2); color: var(--text-1); border-radius: var(--r-chip); padding: 1px 9px; font-size: var(--fs-11); cursor: pointer; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .chip:hover { border-color: var(--accent); color: var(--text-0); }
  .chip:focus-visible { outline: 2px solid var(--accent-ring); }
  .e-t, .e-x { width: 100%; box-sizing: border-box; padding: 6px 9px; border: 1px solid var(--line-strong); border-radius: var(--r-control); background: var(--bg-1); color: var(--text-0); font: inherit; font-size: var(--fs-13); }
  .spin { flex: none; width: 12px; height: 12px; border-radius: 50%; border: 2px solid var(--line-strong); border-top-color: var(--accent); animation: spin 1.1s linear infinite; }
  @keyframes spin { to { transform: rotate(360deg); } }
  :global([data-reduced-motion="true"]) .spin { animation: none; }
</style>
