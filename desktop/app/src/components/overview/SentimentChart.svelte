<script lang="ts">
  // cg375 — how many people feel each way, one horizontal bar per value with its count, in plain elements: no chart
  // library. "Not stated" is drawn quieter. When the People block is on the page too, a bar is a button that
  // filters the tree to those people (choose it again to clear).
  import AccountEmpty from "./AccountEmpty.svelte";
  import { EMPTY_WORDS, SENTIMENTS, sentimentWord, type SentimentChartData } from "../../lib/account";
  import { accountUi } from "../../lib/stores/account.svelte";

  let { data, filterable = false, onopenpeople }: { data: SentimentChartData | null | undefined; filterable?: boolean; onopenpeople?: () => void } = $props();
  // always the five values, in the engine's order, even when the engine sent fewer
  const rows = $derived(
    SENTIMENTS.map((v) => {
      const c = data?.counts?.find((x) => x.value === v);
      return { value: v, label: c?.label || sentimentWord(v), count: c?.count ?? 0 };
    }),
  );
  const total = $derived(data?.total ?? rows.reduce((a, r) => a + r.count, 0));
  const max = $derived(Math.max(1, ...rows.map((r) => r.count)));
</script>

<div class="sc" data-testid="sentiment-chart">
  {#if !data || total === 0}
    <AccountEmpty text={EMPTY_WORDS.noPeople} />
  {:else}
    <ul class="bars" aria-label="People by sentiment">
      {#each rows as r, ki (r.value + "#" + ki)}
        <li class="bar" class:quiet={r.value === "unknown"} class:on={accountUi.sentiment === r.value} data-value={r.value}>
          {#if filterable}
            <button type="button" class="row" aria-pressed={accountUi.sentiment === r.value} aria-label="{r.label}: {r.count} {r.count === 1 ? 'person' : 'people'}. Show only these people in the People tab" onclick={() => accountUi.toggleSentiment(r.value)}>
              <span class="lab">{r.label}</span><span class="track" aria-hidden="true"><span class="fill" style="width:{(r.count / max) * 100}%"></span></span><span class="num" data-testid="bar-count">{r.count}</span>
            </button>
          {:else}
            <span class="row">
              <span class="lab">{r.label}</span><span class="track" aria-hidden="true"><span class="fill" style="width:{(r.count / max) * 100}%"></span></span><span class="num" data-testid="bar-count">{r.count}</span>
            </span>
          {/if}
        </li>
      {/each}
    </ul>
    <p class="sum faint">{data.stated ?? total - (rows.find((r) => r.value === "unknown")?.count ?? 0)} of {total} {total === 1 ? "person has" : "people have"} a stated sentiment.</p>
    {#if filterable && accountUi.sentiment}
      <p class="flt" data-testid="chart-filter">The People tab shows only people who are {sentimentWord(accountUi.sentiment)}.
        {#if onopenpeople}<button type="button" class="lnk" onclick={() => onopenpeople?.()}>Open People</button>{/if}
        <button type="button" class="lnk" onclick={() => accountUi.toggleSentiment(accountUi.sentiment ?? "")}>Clear</button></p>
    {/if}
  {/if}
</div>

<style>
  .sc { display: grid; gap: 8px; min-width: 0; padding: 12px 14px; border: 1px solid var(--line); border-radius: var(--r-panel); background: var(--bg-1); }
  .bars { list-style: none; margin: 0; padding: 0; display: grid; gap: 4px; }
  .row { all: unset; box-sizing: border-box; display: grid; grid-template-columns: 84px minmax(0, 1fr) 32px; gap: 10px; align-items: center; width: 100%; padding: 3px 6px; border-radius: var(--r-small); font-size: var(--fs-12); color: var(--text-0); }
  button.row { cursor: pointer; }
  button.row:hover { background: var(--accent-soft); }
  button.row:focus-visible { outline: 2px solid var(--accent-ring); outline-offset: 1px; }
  .on .row { background: var(--accent-soft); font-weight: 600; }
  .track { display: block; height: 10px; border-radius: 5px; background: var(--bg-3); overflow: hidden; }
  .fill { display: block; height: 100%; border-radius: 5px; background: var(--accent); }
  .quiet .row { color: var(--text-2); }
  .quiet .fill { background: var(--line-strong); }
  .num { text-align: right; font-variant-numeric: tabular-nums; }
  .sum, .flt { margin: 0; font-size: var(--fs-12); }
  .faint { color: var(--text-2); }
  .flt { color: var(--text-1); }
  .lnk { border: 0; background: transparent; padding: 0; margin-left: 6px; font: inherit; color: var(--evidence-text); cursor: pointer; text-decoration: underline; }
  .lnk:focus-visible { outline: 2px solid var(--accent-ring); outline-offset: 2px; }
</style>
