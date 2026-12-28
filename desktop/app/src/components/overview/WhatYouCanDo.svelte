<script lang="ts">
  // cg324 — "What you can do here": four short lines, each a working control. A quiet strip at the top of the Overview
  // (put away with "Hide this", back from the page's menu), and the empty state of a page of your own.
  import Icon from "../Icon.svelte";
  import { AI_REQUEST, STRIP_COMPACT_LABELS, STRIP_HIDE_LABEL, STRIP_TITLE, visibleLines, type StripAction } from "../../lib/workspaceStrip";

  let { variant = "strip", changeOn, onact, onhide }: { variant?: "strip" | "empty"; changeOn: boolean; onact: (a: StripAction) => void; onhide?: () => void } = $props();
  const lines = $derived(visibleLines(changeOn));
  let copied = $state(false);
  async function act(a: StripAction) {
    if (a === "ai") {
      try {
        await navigator.clipboard.writeText(AI_REQUEST);
        copied = true;
        setTimeout(() => (copied = false), 2500);
      } catch {
        copied = false;
      }
    }
    onact(a);
  }
</script>

<section class="wy" class:empty={variant === "empty"} aria-label={STRIP_TITLE} data-testid={variant === "empty" ? "what-empty" : "what-strip"}>
  {#if variant === "empty"}
    <header>
      <h2><Icon name="info" size={14} />Nothing on this page yet. You can:</h2>
    </header>
    <ul>
      {#each lines as l (l.id)}
        <li data-line={l.id}>
          <span class="t">{l.text}</span>
          <span class="c">
            {#each l.controls as c, ki (c.action + "#" + ki)}
              <button type="button" class="btn btn--sm" disabled={!!l.disabled[c.action]} title={l.disabled[c.action] ?? undefined} onclick={() => void act(c.action)} data-action={c.action}>{c.action === "ai" && copied ? "Copied" : c.label}</button>
            {/each}
          </span>
        </li>
      {/each}
    </ul>
  {:else}
    <div class="row">
      <h2><Icon name="info" size={14} />{STRIP_TITLE}</h2>
      <span class="c">
        {#each lines as l (l.id)}
          {#each l.controls as c, ki (c.action + "#" + ki)}
            <button type="button" class="btn btn--sm" disabled={!!l.disabled[c.action]} title={l.disabled[c.action] ?? undefined} onclick={() => void act(c.action)} data-action={c.action}>{c.action === "ai" && copied ? "Copied" : STRIP_COMPACT_LABELS[c.action]}</button>
          {/each}
        {/each}
      </span>
      {#if onhide}<button type="button" class="btn btn--sm btn--ghost hide" onclick={onhide} data-testid="what-hide">{STRIP_HIDE_LABEL}</button>{/if}
    </div>
  {/if}
  {#if copied}<p class="faint small" role="status">Copied. Paste it into your AI app; what it builds waits here for your yes.</p>{/if}
</section>

<style>
  .wy { display: grid; gap: 6px; padding: 8px 12px; border: 1px solid var(--line); border-radius: var(--r-panel); background: var(--bg-1); }
  .wy.empty { grid-column: span 2; padding: 16px 18px; }
  header { display: flex; justify-content: space-between; align-items: center; gap: 8px; }
  .row { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 10px; }
  .row .hide { margin-left: auto; }
  h2 { margin: 0; display: inline-flex; gap: 6px; align-items: center; font-size: var(--fs-13); font-weight: 600; color: var(--text-1); }
  ul { list-style: none; margin: 0; padding: 0; display: grid; gap: 4px; }
  li { display: flex; gap: 10px; align-items: center; justify-content: space-between; flex-wrap: wrap; font-size: var(--fs-13); color: var(--text-1); }
  .c { display: inline-flex; gap: 6px; flex-wrap: wrap; }
  .small { margin: 0; font-size: var(--fs-12); }
</style>
