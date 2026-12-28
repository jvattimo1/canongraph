<script lang="ts">
  // cg171 — one block of a tab: its title, what it is (the mark), and in edit mode the controls to
  // move it (drag the grip, or the Up and Down buttons, or Alt+Up and Alt+Down on the grip), set it
  // full or half width, hide it or remove it. Every control is a real button with a name.
  import type { Snippet } from "svelte";
  import Icon from "../Icon.svelte";
  import Guard from "../Guard.svelte";
  import { overviewStore } from "../../lib/stores/overview.svelte";
  import MarkLabel from "./MarkLabel.svelte";
  import DirectMark from "./DirectMark.svelte";
  import type { DirectMark as DirectMarkT } from "../../lib/direct";
  import { blockMark, type Mark } from "../../lib/overview";
  import type { Block } from "../../lib/overviewLayout";

  interface Props {
    block: Block;
    title: string;
    mark: Mark;
    editing: boolean;
    first: boolean;
    last: boolean;
    /** the app's own block can be hidden; one that was added is removed */
    removable: boolean;
    onmove: (d: -1 | 1) => void;
    onwidth: (w: "full" | "half") => void;
    onhide: () => void;
    onremove: () => void;
    ondrop: (fromId: string) => void;
    /** cg328: an AI app added it without asking: its mark replaces "Yours" */
    direct?: DirectMarkT | null;
    onundo?: () => void;
    actions?: Snippet;
    children: Snippet;
  }
  let { block, title, mark, editing, first, last, removable, onmove, onwidth, onhide, onremove, ondrop, direct = null, onundo, actions, children }: Props = $props();
  let over = $state(false);

  function gripKey(e: KeyboardEvent) {
    if (e.altKey && (e.key === "ArrowUp" || e.key === "ArrowDown")) {
      e.preventDefault();
      onmove(e.key === "ArrowUp" ? -1 : 1);
    }
  }
</script>

<!-- svelte-ignore a11y_no_static_element_interactions -->
<section
  class="blk"
  class:half={block.width === "half"}
  class:editing
  class:over
  data-block={block.id}
  aria-label={title}
  ondragover={(e) => { if (editing) { e.preventDefault(); over = true; } }}
  ondragleave={() => (over = false)}
  ondrop={(e) => { over = false; const id = e.dataTransfer?.getData("text/x-overview-block"); if (editing && id && id !== block.id) { e.preventDefault(); ondrop(id); } }}
>
  <header class="bh">
    {#if editing}
      <button type="button" class="grip" draggable="true" aria-label="Move {title}: drag, or press Alt and the Up or Down arrow" title="Drag to move" onkeydown={gripKey} ondragstart={(e) => e.dataTransfer?.setData("text/x-overview-block", block.id)}><Icon name="grip" size={14} /></button>
    {/if}
    <h2 class="eyebrow">{title}</h2>
    {#if direct}<DirectMark mark={direct} onundo={() => onundo?.()} />{:else if blockMark(mark)}<MarkLabel {mark} />{/if}
    <span class="sp"></span>
    {#if actions}{@render actions()}{/if}
    {#if editing}
      <span class="tools" role="group" aria-label="Edit {title}">
        <button type="button" class="btn btn--ghost btn--sm btn--icon" disabled={first} aria-label="Move {title} up" title="Move up" onclick={() => onmove(-1)}><Icon name="chevron-up" size={13} /></button>
        <button type="button" class="btn btn--ghost btn--sm btn--icon" disabled={last} aria-label="Move {title} down" title="Move down" onclick={() => onmove(1)}><Icon name="chevron-down" size={13} /></button>
        <button type="button" class="btn btn--ghost btn--sm" aria-pressed={block.width === "half"} aria-label="{block.width === 'half' ? 'Make ' + title + ' full width' : 'Make ' + title + ' half width'}" onclick={() => onwidth(block.width === "half" ? "full" : "half")}><Icon name="columns" size={13} />{block.width === "half" ? "Half width" : "Full width"}</button>
        {#if removable}
          <button type="button" class="btn btn--ghost btn--sm" aria-label="Remove {title}" onclick={onremove}><Icon name="trash" size={13} />Remove</button>
        {:else}
          <button type="button" class="btn btn--ghost btn--sm" aria-label="Hide {title}" onclick={onhide}><Icon name="eye-off" size={13} />Hide</button>
        {/if}
      </span>
    {/if}
  </header>
  <div class="bb">
    <Guard label="This block" reload={() => overviewStore.load()}>
      {@render children()}
    </Guard>
  </div>
</section>

<style>
  .blk { grid-column: span 2; display: grid; gap: 8px; align-content: start; min-width: 0; border-radius: var(--r-panel); }
  .blk.half { grid-column: span 1; }
  .blk.editing { padding: 8px; border: 1px dashed var(--line-strong); }
  .blk.over { border-color: var(--accent); background: var(--accent-softer); }
  .bh { display: flex; align-items: center; gap: 10px; min-width: 0; flex-wrap: wrap; }
  .eyebrow { margin: 0; padding-left: 2px; font-size: var(--fs-11); font-weight: 650; letter-spacing: 0.08em; text-transform: uppercase; color: var(--text-1); }
  .sp { flex: 1 1 auto; }
  .tools { display: inline-flex; gap: 2px; flex-wrap: wrap; }
  .grip { display: grid; place-items: center; width: 24px; height: 24px; border: 0; background: transparent; color: var(--text-2); cursor: grab; border-radius: var(--r-small); }
  .grip:hover { background: var(--bg-3); color: var(--text-0); }
  .grip:focus-visible { outline: 2px solid var(--accent-ring); }
  .bb { min-width: 0; }
  @container (max-width: 760px) { .blk, .blk.half { grid-column: span 2; } }
</style>
