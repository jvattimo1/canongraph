<script lang="ts">
  // cg171 — the headline numbers. The number is the largest thing in a tile; its source is one hover
  // or click away; a number two key documents state differently shows the other under it.
  import FactButton from "./FactButton.svelte";
  import { docShort, moreInSources, NOT_STATED, STILL_READING, tileOthers, type Tile } from "../../lib/overview";
  import { peek } from "../../lib/stores/peek.svelte";
  let { tiles, building = false, ongo }: { tiles: Tile[]; building?: boolean; ongo?: (tab: string) => void } = $props();
  const meta = (t: Tile) => [t.fact?.unit && t.fact.unit !== "%" ? t.fact.unit : null, t.fact?.period].filter(Boolean).join(" · ");
</script>

<ul class="tiles" role="list">
  {#each tiles as t (t.key)}
    <li class="tile" data-testid="tile" data-key={t.key}>
      <span class="lbl">{t.label}</span>
      {#if t.fact}
        <span class="val" class:words={t.fact.words} data-testid={t.fact.words ? "tile-words" : null}><FactButton fact={t.fact} text={t.fact.unit === "%" ? t.fact.value + "%" : t.fact.value} size="tile" name={t.label} /></span>
        <span class="meta">{meta(t)}{#if t.detail}{meta(t) ? " · " : ""}{t.detail}{/if}</span>
        {#if t.fact.note}<span class="note" data-testid="tile-note" title={t.fact.note}>{t.fact.note}</span>{/if}
        {#if t.fact.also?.length}
          {@const o = tileOthers(t.fact)}
          <span class="also" data-testid="tile-also">{#if o.first}<FactButton fact={t.fact} alt={o.first} size="line" name="{t.label}, other document" text={o.first.value + (t.fact.unit === "%" ? "%" : "")} /> <span class="d" title={o.first.source.document}>in {docShort(o.first.source.document)}</span>{/if}{#if o.more > 0}<button type="button" class="more" data-testid="tile-more" aria-haspopup="dialog" onclick={(e) => peek.toggle(t.fact!, e.currentTarget as HTMLElement)}>{moreInSources(o.more)}</button>{/if}</span>
        {/if}
        {#if t.fact.corrected_by?.length}<span class="was" data-testid="tile-corrected-by">{t.fact.corrected_by[0].value} corrected by <span title={t.fact.corrected_by[0].by}>{docShort(t.fact.corrected_by[0].by)}</span></span>{/if}
        {#if t.fact.corrected}<span class="was">Yours · was {t.fact.corrected.original.value}</span>{/if}
      {:else if t.value}
        <span class="val">{#if t.goto && ongo}<button type="button" class="go" data-testid="tile-go" aria-label="{t.label}: {t.value}. Open the {t.goto} tab" onclick={() => ongo(t.goto!)}>{t.value}</button>{:else}{t.value}{/if}</span>
        {#if t.detail}<span class="meta">{t.detail}</span>{/if}
      {:else if t.pending || building}
        <span class="ns">{STILL_READING}</span>
      {:else}
        <span class="ns" title={NOT_STATED}>{NOT_STATED}</span>
      {/if}
    </li>
  {/each}
</ul>

<style>
  .tiles { list-style: none; margin: 0; padding: 0; display: grid; grid-template-columns: repeat(auto-fit, minmax(176px, 1fr)); gap: 10px; }
  .tile { display: grid; align-content: start; gap: 4px; padding: 14px 16px; border: 1px solid var(--line); border-radius: var(--r-panel); background: var(--bg-1); min-width: 0; }
  .lbl { font-size: var(--fs-12); color: var(--text-1); font-weight: 500; }
  .val { min-width: 0; margin-top: 2px; font-size: 28px; line-height: 1.1; letter-spacing: -0.02em; color: var(--text-0); font-variant-numeric: tabular-nums; }
  .val.words { font-size: var(--fs-13); line-height: 1.3; letter-spacing: 0; color: var(--text-1); font-style: italic; }
  .note { font-size: var(--fs-11); color: var(--text-2); overflow-wrap: anywhere; }
  .go { all: unset; cursor: pointer; border-bottom: 1px dashed var(--text-2); }
  .go:focus-visible { outline: 2px solid var(--accent-ring); outline-offset: 2px; }
  .meta { font-size: var(--fs-12); color: var(--text-2); overflow-wrap: anywhere; }
  .also { font-size: var(--fs-12); color: var(--text-1); display: flex; flex-wrap: wrap; gap: 4px; align-items: baseline; }
  .more { all: unset; cursor: pointer; font-size: var(--fs-11); color: var(--text-2); border-bottom: 1px dashed var(--text-2); }
  .more:hover { color: var(--accent); }
  .more:focus-visible { outline: 2px solid var(--accent-ring); outline-offset: 2px; }
  .d { color: var(--text-2); font-size: var(--fs-11); }
  .was { font-size: var(--fs-11); color: var(--text-2); }
  .ns { font-size: var(--fs-12); color: var(--text-2); font-style: italic; margin-top: 6px; }
</style>
