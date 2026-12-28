<script lang="ts">
  // Activity: what this memory has done for you in the last 30 days. Local numbers, no hours saved.
  import { onDestroy } from "svelte";
  import { bus, EVENTS } from "../lib/bus";
  import { compact, msText, savedText, sentText, toolLine, trendBars, usageApi, usageEmptyText, type Usage } from "../lib/usage";
  import { reading } from "../lib/api";
  import { recApi } from "../lib/recorder";

  let usage = $state<Usage | null>(null);
  async function load() {
    try {
      usage = await usageApi.get(30);
    } catch {
      usage = null;                 // an older engine has no usage route: no card, no error
    }
  }
  // What left this Mac, per feature: the engine's own one-line record (canongraph/consent.py), the
  // same line the Reading and Call settings show. Empty when the engine cannot say.
  let offMac = $state<{ what: string; line: string }[]>([]);
  async function loadSent() {
    const rows: { what: string; line: string }[] = [];
    const [r, c] = await Promise.all([reading.status().catch(() => null), recApi.settings().catch(() => null)]);
    if (r?.sent_line) rows.push({ what: "Reading", line: r.sent_line });
    if (c?.sent_line) rows.push({ what: "Call summaries", line: c.sent_line });
    offMac = rows;
  }
  void load();
  void loadSent();
  const off = bus.on(EVENTS.MEMORY_SWITCHED, () => { void load(); void loadSent(); });
  onDestroy(() => off?.());
  const bars = $derived(usage ? trendBars(usage.trend) : []);
  const tools = $derived(usage ? toolLine(usage.tools) : "");
</script>

{#if usage && !usage.questions}
  <section class="usage quiet" aria-label="Your use of this project, last 30 days" data-testid="usage-empty">
    <p>{usageEmptyText(usage)}</p>
    {@render sentRows()}
  </section>
{:else if usage}
  <section class="usage" aria-label="Your use of this project, last 30 days" data-testid="usage">
    <div class="stat"><b>{compact(usage.questions)}</b><span>questions asked</span></div>
    <div class="stat"><b>{msText(usage.response_ms?.typical)}</b><span>typical response</span></div>
    <div class="stat" title="Replies not sent because an earlier answer stood. Estimated: characters over four."><b>{savedText(usage)}</b><span>tokens saved</span></div>
    <div class="stat"><b>{compact(usage.coverage.documents)}</b><span>documents covered</span></div>
    <div class="bars" role="img" aria-label="Questions per day, last 30 days">
      {#each bars as h, i (i)}<i style={`height:${Math.max(h, 3)}%`} class:idle={!h}></i>{/each}
    </div>
    <div class="lines">
      {#if sentText(usage)}<p data-testid="usage-sent">{sentText(usage)}</p>{/if}
      {#if tools}<p data-testid="usage-tools">Your AI tools: {tools.charAt(0).toLowerCase() + tools.slice(1)}.</p>{/if}
      {@render sentRows()}
    </div>
  </section>
{/if}

{#snippet sentRows()}
  {#each offMac as r, ki (r.what + "#" + ki)}<p class="off" data-testid="usage-offmac">{r.what}: {r.line}</p>{/each}
{/snippet}

<style>
  .usage { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 12px; padding: 12px 14px; margin-bottom: 14px; border: 1px solid var(--line); border-radius: var(--r-panel); background: var(--bg-1); }
  .usage.quiet { display: block; }
  .usage.quiet p { margin: 0; font-size: var(--fs-12); color: var(--text-2); }
  .stat { display: grid; gap: 2px; min-width: 0; }
  .stat b { font-size: var(--fs-16, 16px); font-weight: 550; color: var(--text-1); }
  .stat span { font-size: var(--fs-12); color: var(--text-2); }
  .bars { grid-column: 1 / -1; display: flex; align-items: flex-end; gap: 2px; height: 36px; }
  .bars i { flex: 1; min-width: 2px; background: var(--accent, var(--text-2)); border-radius: 1px; }
  .bars i.idle { opacity: .25; }
  .lines { grid-column: 1 / -1; display: grid; gap: 2px; }
  .lines p, .off { margin: 0; font-size: var(--fs-12); color: var(--text-2); }
  .quiet .off { margin-top: 4px; }
  @media (max-width: 640px) { .usage { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
</style>
