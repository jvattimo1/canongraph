<script lang="ts">
  // An evidence quote: the cited span in amber, inside the sentences around it.
  import { quotes } from "../lib/stores/quotes.svelte";
  interface Props {
    docId: string;
    start: number;
    end: number;
    compact?: boolean;
  }
  let { docId, start, end, compact = false }: Props = $props();
  $effect(() => {
    quotes.ensure(docId, start, end);
  });
  const q = $derived(quotes.get(docId, start, end));
</script>

<blockquote class="quote" class:compact>
  {#if !q || q.status === "loading"}
    <span class="skeleton line"></span>
    <span class="skeleton line short"></span>
  {:else if q.status === "error"}
    <span class="faint">Could not load the quote — {q.error}</span>
  {:else if !q.text}
    <span class="faint">The cited span is empty in the current document text.</span>
  {:else}
    {q.text.slice(0, q.start)}<mark>{q.text.slice(q.start, q.end)}</mark>{q.text.slice(q.end)}
  {/if}
</blockquote>

<style>
  .quote.compact {
    padding: 8px 12px;
    font-size: var(--fs-12);
  }
  .line {
    display: block;
    height: 10px;
    margin: 5px 0;
  }
  .line.short {
    width: 60%;
  }
</style>
