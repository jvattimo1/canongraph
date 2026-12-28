<script lang="ts">
  // cg171 — one value with its source one hover or click away. Hover or focus shows the source;
  // click pins it (Correct and Undo live there). `alt` draws another key document's value for the
  // same fact. A fact the person corrected carries the word "Yours" and a pencil.
  import Icon from "../Icon.svelte";
  import { altFact, factText, sourceLabel, type Alt, type Fact } from "../../lib/overview";
  import { peek } from "../../lib/stores/peek.svelte";

  interface Props {
    fact: Fact;
    text?: string;
    alt?: Alt;
    /** class for the size the host wants (tile, cell, line) */
    size?: "tile" | "cell" | "line";
    /** the screen-reader label's lead: "Revenue FY25" */
    name?: string;
  }
  let { fact, text, alt, size = "cell", name = "" }: Props = $props();
  const f = $derived(alt ? altFact(fact, alt) : fact);
  const shown = $derived(text ?? f.value);
  const yours = $derived(!alt && !!fact.corrected);
  let el = $state<HTMLButtonElement | null>(null);
</script>

<button
  type="button"
  bind:this={el}
  class="fv {size}"
  class:yours
  data-fact={alt ? undefined : fact.id}
  aria-label="{name ? name + ': ' : ''}{factText({ ...f, value: shown })}. Source: {sourceLabel(f.source)}{yours ? '. Corrected by you' : ''}. Show the source"
  aria-haspopup="dialog"
  onmouseenter={() => el && peek.show(f, el)}
  onmouseleave={() => peek.hideSoon()}
  onfocus={() => el && peek.show(f, el)}
  onblur={() => peek.hideSoon()}
  onclick={() => el && peek.toggle(f, el)}
>
  <span class="v">{shown}</span>{#if yours}<span class="y" title="Corrected by you"><Icon name="edit" size={10} /><span class="sr">Yours</span></span>{/if}
</button>

<style>
  .fv { display: inline-flex; align-items: baseline; gap: 5px; padding: 1px 3px; margin: -1px -3px; border-radius: var(--r-small); color: var(--text-0); font-weight: 600; font-variant-numeric: tabular-nums; text-align: inherit; border: 0; background: transparent; cursor: pointer; max-width: 100%; }
  .fv:hover { background: var(--accent-soft); }
  .fv:focus-visible { outline: 2px solid var(--accent-ring); outline-offset: 1px; }
  .v { overflow-wrap: anywhere; }
  .tile { font-size: 28px; line-height: 1.1; letter-spacing: -0.02em; }
  .cell { font-size: var(--fs-15); }
  .line { font-size: var(--fs-13); }
  .yours .v { text-decoration: underline dotted var(--text-2); text-underline-offset: 4px; }
  .y { display: inline-flex; align-items: center; color: var(--text-2); }
  .sr { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); }
</style>
