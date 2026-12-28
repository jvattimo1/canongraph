<script lang="ts">
  // ONE Health panel (cg35 + cg34). Top: what the engine's monitor (and the shell's folder watchers)
  // found, in plain language, with one safe fix per problem. Below: the graph-health report
  // (counts only — lone nodes, edges per node, parts, fill, what waits, conflicts, agent accuracy)
  // Both come from GET /api/v1/health (canongraph/health.py).
  import Icon from "./Icon.svelte";
  import { conflictsShown } from "../lib/features";
  import { clearPoll, pollTimeout } from "../lib/visibleTimer";
  import { healthStore } from "../lib/stores/health.svelte";
  import { FIX_LABEL, fixFor, fixResultText, healthApi, healthTone, needsConfirm, reportReady, type HealthFix, type HealthReport } from "../lib/health";
  import { relativeTime } from "../lib/format";

  let armed = $state<HealthFix | null>(null);

  let h = $state<HealthReport | null>(null);

  $effect(() => {
    void healthStore.refresh();
    // the graph report is best-effort: the panel says nothing rather than something wrong
    // (cg156: the engine answers the first poll within 2 s, possibly before the report exists;
    // a body without counts is "not ready", so ask again until it has them)
    let tries = 0;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let gone = false;
    const ask = () => {
      void healthApi.report().then((r) => {
        if (gone) return;
        if (reportReady(r)) h = r;
        else if (++tries < 40) timer = pollTimeout(ask, 3000);
      }).catch(() => {
        if (!gone && ++tries < 40) timer = pollTimeout(ask, 3000);
      });
    };
    ask();
    return () => {
      gone = true;
      clearPoll(timer);
    };
  });

  const tone = $derived(healthTone(healthStore.status));
  const problems = $derived(healthStore.problems);
  const pct = (v: number | null | undefined) => (typeof v === "number" ? `${Math.round(v * 1000) / 10}%` : "—");
  const n = (v: number | null | undefined) => (typeof v === "number" ? v.toLocaleString("en-US") : "—");
  const lone = $derived(
    h?.by_type ? Object.entries(h.by_type).filter(([, r]) => r.nodes >= 10).sort((a, b) => (b[1].isolated_share ?? 0) - (a[1].isolated_share ?? 0)).slice(0, 6) : [],
  );

  function run(fix: HealthFix) {
    if (needsConfirm(fix) && armed !== fix) {
      armed = fix;
      return;
    }
    armed = null;
    void healthStore.fix(fix);
  }
</script>

<section class="health" aria-label="Health">
  <div class="head">
    <span class="dot {tone ?? 'idle'}" aria-hidden="true"></span>
    <b>
      {#if healthStore.status == null || healthStore.status === "starting"}Checking…
      {:else if !problems.length}All clear
      {:else}{problems.length} thing{problems.length === 1 ? "" : "s"} to look at{/if}
    </b>
    {#if healthStore.snap?.checked_at}
      <span class="faint">checked {relativeTime(healthStore.snap.checked_at)}</span>
    {/if}
    <button type="button" class="btn btn--ghost btn--sm" onclick={() => healthStore.refresh()}><Icon name="refresh" size={13} /> Check now</button>
  </div>
  {#if healthStore.error}
    <p class="err">Could not read the engine's health — {healthStore.error}</p>
  {/if}
  {#if problems.length}
    <ul class="problems">
      {#each problems as p (p.key)}
        {@const fix = fixFor(p)}
        {@const st = fix ? healthStore.fixes[fix] : undefined}
        <li class="problem lvl-{p.level}">
          <Icon name={p.level === "alert" ? "alert" : "info"} size={14} />
          <div class="body">
            <b>{p.title}</b>
            {#if p.detail}<span class="detail">{p.detail}</span>{/if}
            {#if fix}
              <div class="actions">
                {#if armed === fix}
                  <span class="confirm-text">This rewrites the database file and can take a few minutes. Continue?</span>
                  <button type="button" class="btn btn--primary btn--sm" onclick={() => run(fix)}>{FIX_LABEL[fix]}</button>
                  <button type="button" class="btn btn--ghost btn--sm" onclick={() => (armed = null)}>Cancel</button>
                {:else}
                  <button type="button" class="btn btn--sm" disabled={st?.state === "running"} onclick={() => run(fix)}>
                    {st?.state === "running" ? "Working…" : FIX_LABEL[fix]}
                  </button>
                {/if}
                {#if st?.state === "done"}
                  <span class="result ok">{fixResultText(fix, st.result as never)}</span>
                {:else if st?.state === "error"}
                  <span class="result bad">Did not work — {st.error}</span>
                {/if}
              </div>
            {/if}
          </div>
        </li>
      {/each}
    </ul>
  {:else if healthStore.status === "ok"}
    <p class="hint">The database, imports, workers, watched folders, memory use and models all look normal.</p>
  {/if}
  <h3 class="gh">Graph</h3>
  {#if !h}
    <span class="skeleton" style="height:80px;display:block"></span>
  {:else}
    <dl class="hp">
      <div><dt>Nodes · edges</dt><dd class="mono">{n(h.nodes)} · {n(h.edges)}</dd></div>
      <div><dt>Lone nodes</dt><dd class="mono">{pct(h.lone_share ?? h.isolated_share)}</dd></div>
      {#if h.lone_share != null}<div><dt>Lone, entity links only</dt><dd class="mono">{pct(h.isolated_share)}</dd></div>{/if}
      <div><dt>Edges per node</dt><dd class="mono">{typeof h.edges_per_node === "number" ? h.edges_per_node.toFixed(2) : "—"}</dd></div>
      <div><dt>Connected parts · largest</dt><dd class="mono">{n(h.components)} · {pct(h.largest_component_share)}</dd></div>
      <div><dt>Nodes with properties</dt><dd class="mono">{pct(h.property_fill)}</dd></div>
      <div><dt>Set aside</dt><dd class="mono">{n(h.set_aside)}</dd></div>
      {#if conflictsShown()}<div><dt>Open conflicts</dt><dd class="mono">{n(h.conflicts?.open ?? null)}</dd></div>{/if}
    </dl>
    {#if lone.length}
      <p class="faint small">Lone nodes by type: {lone.map(([t, r]) => `${t} ${pct(r.isolated_share)}`).join(" · ")}</p>
    {/if}
  {/if}
</section>

<style>
  .health {
    display: flex;
    flex-direction: column;
    gap: 8px;
  }
  .head {
    display: flex;
    align-items: center;
    gap: 8px;
  }
  .head .btn {
    margin-left: auto;
  }
  .dot {
    width: 9px;
    height: 9px;
    border-radius: 50%;
    background: var(--text-3);
    flex: none;
  }
  .dot.ok {
    background: var(--ok);
  }
  .dot.warn {
    background: var(--warn);
  }
  .dot.danger {
    background: var(--danger);
  }
  .faint {
    color: var(--text-2);
    font-size: var(--fs-12);
  }
  .problems {
    list-style: none;
    margin: 0;
    padding: 0;
    display: flex;
    flex-direction: column;
    gap: 6px;
  }
  .problem {
    display: flex;
    gap: 10px;
    padding: 10px 12px;
    border-radius: var(--r-control);
    border: 1px solid var(--line);
    background: var(--bg-1);
  }
  .problem.lvl-warn {
    border-color: var(--warn-soft);
    color: var(--text-0);
  }
  .problem.lvl-alert {
    border-color: var(--danger);
    background: var(--danger-soft);
  }
  .problem :global(svg) {
    flex: none;
    margin-top: 2px;
  }
  .lvl-warn :global(svg) {
    color: var(--warn);
  }
  .lvl-alert :global(svg) {
    color: var(--danger);
  }
  .body {
    display: flex;
    flex-direction: column;
    gap: 3px;
    min-width: 0;
  }
  .detail {
    color: var(--text-1);
    font-size: var(--fs-13);
  }
  .actions {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 8px;
    margin-top: 4px;
  }
  .confirm-text {
    font-size: var(--fs-12);
    color: var(--text-1);
  }
  .result {
    font-size: var(--fs-12);
  }
  .result.ok {
    color: var(--ok);
  }
  .result.bad,
  .err {
    color: var(--danger);
  }
  .hint {
    color: var(--text-2);
    font-size: var(--fs-13);
    margin: 0;
  }

  .hp { display: grid; grid-template-columns: repeat(auto-fill, minmax(170px, 1fr)); gap: 8px 16px; margin: 6px 0; }
  .hp div { display: grid; gap: 2px; }
  .hp dt { font-size: 12px; color: var(--text-2); }
  .hp dd { margin: 0; }
  .small { font-size: 12px; }
  .gh { margin: 10px 0 0; font-size: var(--fs-13); color: var(--text-1); }
</style>
