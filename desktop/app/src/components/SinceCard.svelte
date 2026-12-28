<script lang="ts">
  // cg70 — "Since you were last here": what arrived in this memory while the person was away, in four
  // numbers and the few lines that matter most, with a way into each. Engine sentences show as text.
  import { untrack } from "svelte";
  import Icon from "./Icon.svelte";
  import { since } from "../lib/stores/since.svelte";
  import { memory } from "../lib/stores/memory.svelte";
  import { ui } from "../lib/stores/ui.svelte";
  import { plural } from "../lib/format";
  import { sinceHeadline, sinceTotals } from "../lib/since";
  import { shownLines, type ChangeSet } from "../lib/whatChanged";

  $effect(() => {
    const active = memory.active;
    untrack(() => {
      since.start();
      if (active && since.status === "idle") void since.load();
    });
  });

  const d = $derived(since.digest);
  const t = $derived(sinceTotals(d));
  const lines = $derived(d ? shownLines(d as ChangeSet, 3) : []);
  const stale = $derived(d?.stale_outputs ?? []);
</script>

{#if since.show && d}
  <section class="since" aria-label="Since you were last here">
    <div class="head">
      <Icon name="sunrise" size={14} />
      <b>Since you were last here</b>
      <button type="button" class="btn btn--sm btn--ghost got" onclick={() => since.dismiss()}>Got it</button>
    </div>
    <p class="line">{sinceHeadline(d)}</p>
    {#if lines.length}
      <ul class="lines">
        {#each lines as l, i (i)}<li>{l.text}</li>{/each}
      </ul>
    {/if}
    {#if stale.length}
      <ul class="lines stale">
        {#each stale.slice(0, 3) as o, ki (o.file + "#" + ki)}
          <li><Icon name="alert" size={11} /> {o.file} is out of date — {plural(o.changed + o.removed, "source")} changed since it was built.</li>
        {/each}
      </ul>
    {/if}
    <div class="go">
      {#if t.documents || t.figures}<button type="button" class="btn btn--sm" onclick={() => ui.go("activity")}>See what changed</button>{/if}
      {#if t.conflicts}<button type="button" class="btn btn--sm" onclick={() => ui.go("conflicts")}>Review {plural(t.conflicts, "conflict")}</button>{/if}
      {#if t.stale}<button type="button" class="btn btn--sm" onclick={() => ui.go("templates", "outputs")}>Open made files</button>{/if}
    </div>
  </section>
{/if}

<style>
  .since { width: 100%; max-width: 640px; text-align: left; border: 1px solid var(--line); border-radius: var(--r-panel); background: var(--bg-1); padding: 12px 14px; display: grid; gap: 8px; }
  .head { display: flex; align-items: center; gap: 8px; font-size: var(--fs-13); color: var(--text-0); }
  .got { margin-left: auto; }
  .line { margin: 0; font-size: var(--fs-13); color: var(--text-0); }
  .lines { list-style: none; margin: 0; padding: 0; display: grid; gap: 4px; font-size: var(--fs-12); color: var(--text-1); line-height: 1.45; overflow-wrap: anywhere; }
  .stale { color: var(--warn); }
  .go { display: flex; gap: 6px; flex-wrap: wrap; }
</style>
