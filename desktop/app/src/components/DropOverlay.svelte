<script lang="ts">
  import Icon from "./Icon.svelte";
  import { importer } from "../lib/stores/importer.svelte";
  import { memory } from "../lib/stores/memory.svelte";
  import { ui } from "../lib/stores/ui.svelte";
  const forTemplates = $derived(ui.route.screen === "templates");
</script>

{#if importer.dragging}
  <div class="drop" aria-hidden="true">
    <div class="frame"></div>
    <div class="card">
      <div class="orb"><Icon name="upload" size={26} stroke={1.8} /></div>
      {#if forTemplates}
        <div class="t">Drop to add to your <b>templates</b></div>
        <div class="s">Decks, Word documents, spreadsheets, Markdown or text. A copy is kept in your template library — not in any project.</div>
      {:else}
        <div class="t">Drop to add to <b>{memory.active ?? "this project"}</b></div>
        <div class="s">CanonGraph keeps its own copy on this Mac; nothing is uploaded. Hidden files are always skipped.</div>
      {/if}
    </div>
  </div>
{/if}

<style>
  .drop {
    position: fixed;
    inset: 0;
    z-index: 95;
    display: grid;
    place-items: center;
    background: var(--bg-scrim);
    backdrop-filter: blur(6px);
    animation: fade var(--dur-1) var(--ease);
    pointer-events: none;
  }
  @keyframes fade {
    from {
      opacity: 0;
    }
  }
  .frame {
    position: absolute;
    inset: 14px;
    border: 1.5px dashed var(--accent-ring);
    border-radius: calc(16px * var(--radius-scale));
    box-shadow: inset 0 0 80px var(--accent-softer);
  }
  .card {
    text-align: center;
    max-width: 420px;
    animation: rise var(--dur-3) var(--ease);
  }
  @keyframes rise {
    from {
      transform: translateY(10px) scale(0.98);
      opacity: 0;
    }
  }
  .orb {
    width: 64px;
    height: 64px;
    margin: 0 auto 18px;
    border-radius: 50%;
    display: grid;
    place-items: center;
    color: var(--accent);
    background: var(--accent-soft);
    box-shadow: var(--glow-focus);
  }
  .t {
    font-size: var(--fs-24);
    font-weight: 600;
    letter-spacing: -0.01em;
  }
  .t b {
    color: var(--accent);
    font-weight: 600;
  }
  .s {
    margin-top: 8px;
    color: var(--text-1);
  }
</style>
