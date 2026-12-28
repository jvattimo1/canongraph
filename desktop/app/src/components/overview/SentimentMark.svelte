<script lang="ts">
  // cg375 — a person's sentiment: a small mark and the WORD, never colour alone. "Not stated" is quieter.
  import { sentimentOf, sentimentWord } from "../../lib/account";
  let { value, quiet = false }: { value: string; quiet?: boolean } = $props();
  const v = $derived(sentimentOf(value));
</script>

<span class="sm" class:quiet={quiet || v === "unknown"} data-sentiment={v} data-testid="sentiment-mark"><span class="dot dot--{v}" aria-hidden="true"></span><span class="w">{sentimentWord(value)}</span></span>

<style>
  .sm { display: inline-flex; align-items: center; gap: 5px; font-size: var(--fs-12); color: var(--text-1); white-space: nowrap; }
  .sm.quiet { color: var(--text-2); }
  .dot { width: 8px; height: 8px; border-radius: 50%; border: 1.5px solid var(--text-2); background: transparent; flex: none; }
  .dot--positive { background: var(--ok); border-color: var(--ok); }
  .dot--negative { background: var(--danger); border-color: var(--danger); }
  .dot--neutral { border-color: var(--text-1); }
  .dot--mixed { background: linear-gradient(90deg, var(--warn) 50%, transparent 50%); border-color: var(--warn); }
  .dot--unknown { border-style: dotted; }
</style>
