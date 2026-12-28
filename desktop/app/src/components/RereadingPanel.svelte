<script module lang="ts">
  // Settings > AI > Re-reading, the second stage of Reading. It keeps notes on how documents and calls
  // connect and what the project understands so far. Same provider and agreement as Reading; every change
  // can be undone from the Overview.
  //
  // One state, two places (cg307): the switch and its agreement sit on the AI screen (`part="does"`), the
  // numbers and the run history under "Limits" (`part="limits"`). `part="all"` is everything in one place.
  import { rereading, type RereadingStatus } from "../lib/api";
  import { errorMessage } from "../lib/errors";

  const S = $state({ st: null as RereadingStatus | null, error: null as string | null, busy: false });

  /** For tests that render the page without a browser: put a status in the shared state. */
  export function seedRereadingForTest(st: RereadingStatus | null) { S.st = st; }

  async function load() {
    try { S.st = await rereading.status(); S.error = null; } catch (e) { S.error = errorMessage(e); }
  }
  async function save(body: Parameters<typeof rereading.set>[0]) {
    S.busy = true;
    try { S.st = await rereading.set(body); S.error = null; } catch (e) { S.error = errorMessage(e); await load(); }
    S.busy = false;
  }
  async function now() {
    S.busy = true;
    try {
      const r = await rereading.run();
      S.error = r.started ? null : (r.note ?? "It cannot run right now.");
      await load();
    } catch (e) { S.error = errorMessage(e); }
    S.busy = false;
  }
  const num = (e: Event) => Number((e.currentTarget as HTMLInputElement).value);
</script>

<script lang="ts">
  import { untrack } from "svelte";
  import { memory } from "../lib/stores/memory.svelte";

  let { part = "all" }: { part?: "all" | "does" | "limits" } = $props();
  const leader = $derived(part !== "limits");
  const all = $derived(part === "all");

  const st = $derived(S.st);
  const error = $derived(S.error);
  const busy = $derived(S.busy);

  $effect(() => { if (leader) { void memory.active; untrack(() => void load()); } });
  $effect(() => () => { if (untrack(() => leader)) { S.st = null; S.error = null; S.busy = false; } });
</script>

<section class="rr" data-testid={part === "limits" ? "rereading-limits" : "rereading-panel"}>
  {#if part !== "limits"}<h3>Re-reading</h3>{/if}
  {#if st}
    {#if part !== "limits"}
    <p class="faint">{st.disclosure}</p>
    {#if st.calls_kept_note}<p class="faint" data-testid="rereading-calls-kept">{st.calls_kept_note}</p>{/if}
    {#if !st.available}
      <p class="faint" data-testid="rereading-why">{st.why_not}</p>
    {:else if !st.agreed && st.agreement}
      <p data-testid="rereading-agreement">{st.agreement.text}</p>
      <div class="row">
        <button type="button" class="btn btn--sm" disabled={busy} onclick={() => void save({ agree: st?.agreement?.version })} data-testid="rereading-agree">I agree</button>
        <span class="faint">Until you agree, re-reading sends nothing. Reading of documents goes on as before.</span>
      </div>
    {:else}
      <label class="row"><input type="checkbox" checked={st.on} disabled={busy} onchange={(e) => void save({ on: e.currentTarget.checked })} data-testid="rereading-on" /> Re-read this project after it changes</label>
    {/if}
    {/if}
    {#if st.available && (st.agreed || !st.agreement)}
      {#if all || part === "limits"}
      <div class="row">
        <label>Calls a run <input type="number" min="1" max="20" value={st.per_run} onchange={(e) => void save({ per_run: num(e) })} data-testid="rereading-per-run" /></label>
        <label>Calls a day <input type="number" min="1" max="200" value={st.per_day} onchange={(e) => void save({ per_day: num(e) })} data-testid="rereading-per-day" /></label>
        <span class="faint">{st.today} used today</span>
      </div>
      {/if}
      {#if part !== "limits"}
      <div class="row">
        <button type="button" class="btn btn--sm" disabled={busy || st.running} onclick={() => void now()} data-testid="rereading-now">Re-read now</button>
        <span class="faint">{st.running ? "Re-reading is running." : st.now.note}</span>
      </div>
      {/if}
    {/if}
    {#if st.runs.length && part !== "does"}
      <h4>Recent runs</h4>
      <ul class="runs" data-testid="rereading-runs">
        {#each st.runs.slice(0, 20) as r (r.id)}
          <li>{r.at.slice(0, 16).replace("T", " ")}: {r.calls} {r.calls === 1 ? "call" : "calls"}, {r.made} {r.made === 1 ? "change" : "changes"}{r.dropped ? `, ${r.dropped} not kept` : ""}{r.failed ? `. ${r.failed}` : ""}</li>
        {/each}
      </ul>
    {/if}
  {/if}
  {#if error}<p class="err" role="alert">{error}</p>{/if}
</section>

<style>
  .rr { display: grid; gap: 8px; margin-top: 16px; }
  .row { display: flex; gap: 12px; align-items: center; flex-wrap: wrap; font-size: var(--fs-13); }
  .runs { margin: 0; padding-left: 18px; font-size: var(--fs-12); }
  h3, h4 { margin: 0; }
  input[type="number"] { width: 64px; }
  .err { color: var(--danger); }
</style>
