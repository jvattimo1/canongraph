<script lang="ts">
  // cg171 — a note: the person's own text, marked as theirs. Edited in place while editing the page.
  import type { Block } from "../../lib/overviewLayout";
  let { block, editing, onsave }: { block: Block; editing: boolean; onsave: (t: string) => void } = $props();
  let text = $state("");
  $effect(() => {
    text = block.text ?? "";
  });
</script>

<div class="note" data-testid="note-block">
  {#if editing}
    <label class="sr" for="note-{block.id}">Your note</label>
    <textarea id="note-{block.id}" rows="4" bind:value={text} onblur={() => text !== (block.text ?? "") && onsave(text)} placeholder="Write a note for yourself"></textarea>
  {:else if block.text}
    <p>{block.text}</p>
  {:else}
    <p class="faint">An empty note. Choose Edit page to write in it.</p>
  {/if}
</div>

<style>
  .note { padding: 14px 16px; border: 1px solid var(--line); border-left: 3px solid var(--text-2); border-radius: var(--r-panel); background: var(--bg-1); }
  p { margin: 0; font-size: var(--fs-13); line-height: 1.55; color: var(--text-0); white-space: pre-wrap; overflow-wrap: anywhere; }
  textarea { width: 100%; resize: vertical; padding: 8px 10px; border: 1px solid var(--line-strong); border-radius: var(--r-control); background: var(--bg-1); color: var(--text-0); font: inherit; font-size: var(--fs-13); box-sizing: border-box; }
  .sr { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); }
</style>
