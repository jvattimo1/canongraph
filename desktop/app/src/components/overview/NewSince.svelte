<script lang="ts">
  // cg171 — the Briefing's lines as a compact strip: one Arrived line, any confirmed disagreement
  // (the existing line component), and "I'm caught up". The Briefing's own store and words.
  import Icon from "../Icon.svelte";
  import BriefingLine from "../BriefingLine.svelte";
  import { briefingStore as B } from "../../lib/stores/briefing.svelte";
  import { sectionsOf, visibleBriefing, type Side } from "../../lib/briefing";
  import { library } from "../../lib/stores/library.svelte";
  import { ask } from "../../lib/stores/ask.svelte";
  import { ui } from "../../lib/stores/ui.svelte";

  const b = $derived(visibleBriefing(B.shown));
  const secs = $derived(b ? sectionsOf(b) : []);
  const arrived = $derived(secs.find((s) => s.key === "arrived")?.lines.slice(0, 1) ?? []);
  const dis = $derived(secs.find((s) => s.key === "disagrees")?.lines.slice(0, 2) ?? []);
  const rest = $derived((secs.find((s) => s.key === "disagrees")?.lines.length ?? 0) - dis.length);
  function openSource(s: Side) {
    ui.go("library", s.doc_id);
    void library.openDetail(s.doc_id, s.char_start ?? undefined, s.char_end ?? undefined);
  }
  function askAbout(q: string) {
    ask.query = q;
    ui.go("ask");
    ui.focusAsk++;
  }
</script>

<div class="ns" data-testid="new-since">
  {#if arrived.length || dis.length}
    <ul class="lines" role="list">
      {#each [...arrived, ...dis] as l (l.line.id)}
        <BriefingLine item={l} onopen={openSource} onsee={() => ui.go("library")} onask={askAbout} />
      {/each}
    </ul>
    <div class="foot">
      {#if rest > 0}<button type="button" class="more" onclick={() => ui.go("briefing")}>and {rest} more <Icon name="arrow-right" size={12} /> Briefing</button>{/if}
      <span class="sp"></span>
      {#if B.undo}
        <span class="undo" role="status">Marked as read. <button type="button" class="btn btn--sm" onclick={() => void B.undoCaughtUp()}><Icon name="undo" size={12} />Undo</button></span>
      {:else if B.count > 0}
        <button type="button" class="btn btn--sm" disabled={B.busyId === "caught-up"} onclick={() => void B.caughtUp()} data-testid="caught-up"><Icon name="check" size={13} />I'm caught up</button>
      {/if}
    </div>
  {:else}
    <p class="quiet" data-testid="nothing-new-strip">
      {#if B.undo}<span role="status">Marked as read. <button type="button" class="btn btn--sm" onclick={() => void B.undoCaughtUp()}><Icon name="undo" size={12} />Undo</button></span>{:else}Nothing new since you last looked.{/if}
    </p>
  {/if}
</div>

<style>
  .ns { display: grid; gap: 8px; min-width: 0; }
  .lines { list-style: none; margin: 0; padding: 0; border: 1px solid var(--line); border-radius: var(--r-panel); background: var(--bg-1); min-width: 0; }
  .lines :global(.bl:first-child) { border-top-left-radius: var(--r-panel); border-top-right-radius: var(--r-panel); }
  .lines :global(.bl:last-child) { border-bottom-left-radius: var(--r-panel); border-bottom-right-radius: var(--r-panel); }
  .foot { display: flex; align-items: center; gap: 10px; }
  .sp { flex: 1; }
  .more { font-size: var(--fs-13); color: var(--text-1); display: inline-flex; gap: 6px; align-items: center; }
  .more:hover { color: var(--accent); }
  .undo, .quiet { margin: 0; font-size: var(--fs-13); color: var(--text-1); display: inline-flex; gap: 10px; align-items: center; }
</style>
