<script lang="ts">
  // "watched from ~/Projects/X" (or "source missing") under a Library row. Renders nothing for a
  // document that was dropped by hand.
  import { sourcesStore } from "../lib/stores/sources.svelte";
  import { sourceBadge } from "../lib/watch";

  let { docId }: { docId: string } = $props();

  $effect(() => {
    sourcesStore.ensure();
  });

  const badge = $derived(sourceBadge(sourcesStore.byDoc[docId], sourcesStore.home));
</script>

{#if badge}
  <span class="chip tiny {badge.tone === 'warn' ? 'chip--warn' : 'chip--info'} watched truncate" title={badge.title}>{badge.text}</span>
{/if}

<style>
  .watched {
    max-width: 240px;
  }
  .tiny {
    height: 17px;
    padding: 0 6px;
    font-size: 10.5px;
  }
</style>
