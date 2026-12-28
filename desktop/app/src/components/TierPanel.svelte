<script lang="ts">
  // Settings → AI, Track C: what this Mac is, which tier it should run and why, whether heavy
  // background work is running or paused, and — behind a disclosure — the experimental overnight
  // runtime (Colibri). Downloads and "use this model" go through the same modelsStore as the
  // catalog below; this panel only adds the tier layer.
  import { untrack } from "svelte";
  import Icon from "./Icon.svelte";
  import { modelsStore as M } from "../lib/stores/models.svelte";
  import { tiersStore as T } from "../lib/stores/tiers.svelte";
  import { chipLine, effectiveTier, memoryNeeded, powerLine, roundGB, scheduleView, speedLabel, tierCards, usesLabel } from "../lib/tiers";
  import { gb, pct } from "../lib/modelsView";

  $effect(() => {
    untrack(() => void T.load());
  });

  const cards = $derived(tierCards(M.list));
  const main = $derived(cards.filter((c) => !c.tier.experimental));
  const night = $derived(cards.find((c) => c.tier.experimental) ?? null);
  const rec = $derived(M.list?.recommendation ?? null);
  const chosen = $derived(M.list?.tier_override ?? null);
  const current = $derived(effectiveTier(M.list));
  const sched = $derived(scheduleView(M.llm, T.hw));
  const tierLabel = (id: string | null | undefined) => cards.find((c) => c.tier.id === id)?.tier.label ?? id ?? "—";
</script>

{#if M.list?.tiers}
  <section class="tiers" aria-label="Model tiers">
    <!-- ── this Mac ─────────────────────────────────────────────────────────────── -->
    <div class="hw">
      <div class="hw-icon"><Icon name="cpu" size={15} /></div>
      {#if T.hw}
        <div class="hw-t">
          <b>{chipLine(T.hw.chip)}</b>
          <span class="mono small">
            {roundGB(T.hw.total_ram_bytes)} memory · {gb(T.hw.available_ram_bytes)} free now · GPU can use ~{roundGB(T.hw.gpu_budget_bytes)} · {roundGB(T.hw.free_disk_bytes)} free disk · {powerLine(T.hw.power)}{T.hw.power.thermal === "throttled" ? " · running hot" : ""}
          </span>
        </div>
      {:else if T.hwError}
        <div class="hw-t"><b>This Mac</b><span class="small faint">Could not read the hardware — {T.hwError}</span></div>
      {:else}
        <span class="skeleton" style="height:34px;flex:1"></span>
      {/if}
    </div>

    <!-- ── the recommendation ───────────────────────────────────────────────────── -->
    {#if rec}
      <div class="rec">
        <div class="rec-t">
          <span class="eyebrow">Recommended tier</span>
          <b>{tierLabel(rec.tier)}</b>
          <p>{rec.why}</p>
          {#if chosen && chosen !== rec.tier}
            <p class="override"><Icon name="info" size={12} /> You chose <b>{tierLabel(chosen)}</b> instead.
              <button type="button" class="linkbtn" disabled={T.busy} onclick={() => T.chooseTier(null)}>Use the recommendation</button></p>
          {/if}
        </div>
        <div class="sched" class:paused={!!sched.paused} role="status">
          <span class="sdot"></span>
          <div>
            <b>{sched.headline}</b>
            <span>{sched.detail}</span>
          </div>
        </div>
      </div>
    {/if}

    <!-- ── the tiers ────────────────────────────────────────────────────────────── -->
    <div class="tgrid">
      {#each main as c (c.tier.id)}
        <article class="tcard" class:current={current === c.tier.id} class:nofit={c.fits === false}>
          <header>
            <b>{c.tier.label}</b>
            {#if c.recommended}<span class="chip chip--accent tiny">recommended</span>{/if}
            {#if c.chosen}<span class="chip chip--info tiny">your choice</span>{/if}
          </header>
          <p class="tsum">{c.tier.summary}</p>
          {#if c.lead}
            <dl>
              <dt>Model</dt><dd>{c.lead.display_name}</dd>
              <dt>RAM</dt><dd>~{gb(memoryNeeded(c.lead))} free to start</dd>
              <dt>Disk</dt><dd>{gb(c.lead.size_bytes)}</dd>
              <dt>Speed</dt><dd>{speedLabel(c.lead.speed_class)}</dd>
              <dt>Used for</dt><dd>{usesLabel(c.lead.uses)}</dd>
            </dl>
            {#if c.lead.summary}<p class="lsum">{c.lead.summary}</p>{/if}
          {/if}
          <div class="tact">
            {#if c.fits === false}
              <span class="small warn"><Icon name="alert" size={12} /> Needs more memory than this Mac has.</span>
            {:else if current === c.tier.id}
              <span class="small faint">{c.chosen ? "Chosen" : "In effect"}</span>
            {:else}
              <button type="button" class="btn btn--ghost btn--sm" disabled={T.busy} onclick={() => T.chooseTier(c.tier.id)}>Use {c.tier.label}</button>
            {/if}
          </div>
        </article>
      {/each}
    </div>
    {#if T.error}<p class="err small">{T.error}</p>{/if}

    <!-- ── experimental: the overnight runtime ──────────────────────────────────── -->
    {#if night}
      <details class="exp">
        <summary><Icon name="chevron-right" size={12} /> Experimental — {night.tier.label} (Colibri)</summary>
        <div class="exp-body">
          <p class="small">{night.tier.summary} It is a second runtime with no speed guarantee; it is never used for answers.</p>
          <label class="check">
            <input type="checkbox" checked={T.experimental} onchange={(e) => T.setExperimental((e.target as HTMLInputElement).checked)} />
            <span>Enable experimental runtimes</span>
          </label>
          <div class="rt mono small">
            {#if T.colibri}
              Colibri {T.colibri.version} ({T.colibri.license}) — {T.colibri.installed ? `installed${T.colibri.openmp ? " with OpenMP" : ", OpenMP missing"}` : "not installed"} ·
              {T.colibri.python3 ? `Python: ${T.colibri.python3}` : "needs Python 3.10+ (macOS ships 3.9)"}
            {:else}
              Colibri runtime status unavailable in this build.
            {/if}
            {#if T.colibri && !T.colibri.installed}
              <button type="button" class="btn btn--sm" disabled={!T.experimental || T.busy} onclick={() => T.installColibri()}>Install runtime (2.4 MB, sha-verified)</button>
            {/if}
          </div>
          <div class="nlist">
            {#each night.models as m (m.id)}
              {@const p = M.progress[m.id]}
              <div class="nrow">
                <div class="nname">
                  <b>{m.display_name}</b>
                  <span class="mono small faint">{[m.params, m.quant, m.license].filter(Boolean).join(" · ")}</span>
                  <span class="small">{m.summary}</span>
                  <span class="mono small">disk {gb(m.size_bytes)} · RAM ~{gb(memoryNeeded(m))} · {speedLabel(m.speed_class)} · {usesLabel(m.uses)}</span>
                </div>
                <div class="nact">
                  {#if p && (p.state === "downloading" || p.state === "verifying")}
                    <span class="mono small">{Math.round(pct(p.received, p.total) * 100)}%</span>
                    <button type="button" class="btn btn--ghost btn--sm" onclick={() => M.cancel(m.id)}>Cancel</button>
                  {:else if m.json_schema === false && m.state === "installed"}
                    <span class="small warn" title="Colibri's engine for this model refuses response_format; every CanonGraph job needs it."><Icon name="alert" size={12} /> Blocked: no JSON-schema output</span>
                  {:else if m.state === "installed"}
                    <button type="button" class="btn btn--sm" disabled={!T.experimental || !T.colibri?.installed || !!sched.paused || M.llmBusy} title={sched.paused ? `Paused — ${sched.paused}` : ""} onclick={() => M.setRunning(true, m.id)}>Run overnight</button>
                  {:else}
                    <button type="button" class="btn btn--ghost btn--sm" disabled={!T.experimental} onclick={() => M.download(m.id)}>Download {gb(m.size_bytes)}</button>
                  {/if}
                </div>
              </div>
              {#if M.rowError[m.id]}<p class="err small">{M.rowError[m.id]}</p>{/if}
            {/each}
          </div>
        </div>
      </details>
    {/if}
  </section>
{/if}

<style>
  .tiers {
    display: flex;
    flex-direction: column;
    gap: 12px;
    margin-top: 14px;
  }
  .small {
    font-size: var(--fs-12);
  }
  .err {
    color: var(--danger);
  }
  .warn {
    color: var(--warn);
    display: inline-flex;
    gap: 5px;
    align-items: center;
  }
  .hw {
    display: flex;
    gap: 12px;
    align-items: center;
    padding: 12px 14px;
    border-radius: calc(12px * var(--radius-scale));
    border: 1px solid var(--line);
    background: var(--bg-1);
  }
  .hw-icon {
    width: 30px;
    height: 30px;
    border-radius: calc(8px * var(--radius-scale));
    display: grid;
    place-items: center;
    flex: none;
    color: var(--text-1);
    background: var(--bg-2, var(--bg-1));
    border: 1px solid var(--line);
  }
  .hw-t {
    display: flex;
    flex-direction: column;
    gap: 3px;
    min-width: 0;
  }
  .hw-t b {
    font-size: var(--fs-13);
    font-weight: 600;
  }
  .hw-t span {
    color: var(--text-1);
  }
  .rec {
    display: grid;
    grid-template-columns: 1.3fr 1fr;
    gap: 12px;
  }
  .rec-t {
    padding: 14px 16px;
    border-radius: calc(12px * var(--radius-scale));
    border: 1px solid var(--accent-ring);
    background: linear-gradient(90deg, var(--accent-softer), transparent 80%);
    display: flex;
    flex-direction: column;
    gap: 4px;
  }
  .eyebrow {
    font-family: var(--font-mono);
    font-size: var(--fs-11);
    text-transform: uppercase;
    letter-spacing: 0.08em;
    color: var(--text-2);
  }
  .rec-t > b {
    font-size: var(--fs-16, 16px);
    font-weight: 600;
  }
  .rec-t p {
    font-size: var(--fs-12);
    color: var(--text-1);
    line-height: 1.5;
  }
  .override {
    display: flex;
    gap: 6px;
    align-items: center;
    flex-wrap: wrap;
  }
  .linkbtn {
    background: none;
    border: 0;
    padding: 0;
    color: var(--accent);
    cursor: pointer;
    font: inherit;
  }
  .sched {
    display: flex;
    gap: 10px;
    padding: 14px 16px;
    border-radius: calc(12px * var(--radius-scale));
    border: 1px solid var(--line);
    background: var(--bg-1);
    font-size: var(--fs-12);
    line-height: 1.5;
  }
  .sched div {
    display: flex;
    flex-direction: column;
    gap: 3px;
    color: var(--text-1);
  }
  .sched b {
    color: var(--text-0);
    font-size: var(--fs-13);
  }
  .sdot {
    width: 8px;
    height: 8px;
    border-radius: 50%;
    margin-top: 6px;
    flex: none;
    background: var(--ok);
  }
  .sched.paused {
    border-color: var(--line-strong);
    background: var(--warn-soft);
  }
  .sched.paused .sdot {
    background: var(--warn);
  }
  .tgrid {
    display: grid;
    grid-template-columns: repeat(3, 1fr);
    gap: 12px;
  }
  .tcard {
    padding: 14px 16px;
    border-radius: calc(12px * var(--radius-scale));
    border: 1px solid var(--line);
    background: var(--bg-1);
    display: flex;
    flex-direction: column;
    gap: 8px;
  }
  .tcard.current {
    border-color: var(--accent-ring);
  }
  .tcard.nofit {
    opacity: 0.75;
  }
  .tcard header {
    display: flex;
    gap: 6px;
    align-items: center;
  }
  .tcard header b {
    font-size: var(--fs-13);
    font-weight: 600;
  }
  .tsum,
  .lsum {
    font-size: var(--fs-12);
    color: var(--text-1);
    line-height: 1.5;
  }
  .lsum {
    color: var(--text-2);
  }
  dl {
    display: grid;
    grid-template-columns: auto 1fr;
    gap: 3px 10px;
    font-size: var(--fs-12);
    margin: 0;
  }
  dt {
    color: var(--text-2);
  }
  dd {
    margin: 0;
    color: var(--text-0);
  }
  .tact {
    margin-top: auto;
    display: flex;
    align-items: center;
    min-height: 28px;
  }
  .exp {
    border: 1px dashed var(--line-strong);
    border-radius: calc(12px * var(--radius-scale));
    padding: 10px 14px;
  }
  .exp summary {
    cursor: pointer;
    font-size: var(--fs-12);
    font-weight: 600;
    display: flex;
    gap: 6px;
    align-items: center;
    list-style: none;
  }
  .exp[open] summary :global(svg) {
    transform: rotate(90deg);
  }
  .exp-body {
    display: flex;
    flex-direction: column;
    gap: 10px;
    margin-top: 10px;
  }
  .check {
    display: flex;
    gap: 8px;
    align-items: center;
    font-size: var(--fs-12);
  }
  .rt {
    display: flex;
    gap: 10px;
    align-items: center;
    flex-wrap: wrap;
    color: var(--text-1);
  }
  .nlist {
    display: flex;
    flex-direction: column;
    gap: 8px;
  }
  .nrow {
    display: flex;
    gap: 12px;
    align-items: center;
    padding: 10px 12px;
    border-radius: calc(10px * var(--radius-scale));
    background: var(--bg-1);
    border: 1px solid var(--line);
  }
  .nname {
    flex: 1;
    display: flex;
    flex-direction: column;
    gap: 2px;
    min-width: 0;
  }
  .nact {
    display: flex;
    gap: 8px;
    align-items: center;
  }
  @media (max-width: 900px) {
    .rec,
    .tgrid {
      grid-template-columns: 1fr;
    }
  }
</style>
