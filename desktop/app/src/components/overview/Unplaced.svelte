<script lang="ts">
  // cg375 — one quiet line when corrections of the person's no longer match a row (the engine counts them).
  import { unplacedLine } from "../../lib/account";
  let { n }: { n?: number | null } = $props();
  const line = $derived(unplacedLine(n));
</script>

{#if line}<p class="unp" data-testid="unplaced-corrections">{line}</p>{/if}

<style>
  .unp { margin: 0; padding: 6px 14px; font-size: var(--fs-12); color: var(--text-2); border-top: 1px solid var(--line); background: var(--bg-2); }
</style>
