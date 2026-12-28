<script lang="ts">
  // cg328 — Settings → AI: may an AI app add to this project's pages without asking? Only additions CanonGraph can
  // check itself (every figure cited to a quote found in your documents, nothing already there changed) are saved at once;
  // each is marked as the app's and undone in one click. The choice for every project, and this project's own.
  import { untrack } from "svelte";
  import { overviewApi } from "../lib/stores/overview.svelte";
  import { DIRECT_CHOICES, DIRECT_TITLE, SWITCH_CHOICES, SWITCH_TITLE, projectChoice, type DirectChoice, type DirectSettings, type SwitchChoice } from "../lib/direct";
  import { errorMessage } from "../lib/errors";
  import { memory } from "../lib/stores/memory.svelte";

  let s = $state<DirectSettings | null>(null);
  let error = $state<string | null>(null);
  let busy = $state(false);

  async function load() {
    try {
      s = await overviewApi.directGet();
      error = null;
    } catch (e) {
      error = errorMessage(e);
    }
  }
  $effect(() => {
    void memory.active;
    untrack(() => void load());
  });

  async function set(body: { all?: DirectChoice; project?: DirectChoice | null; switch?: SwitchChoice }) {
    busy = true;
    try {
      s = await overviewApi.directSet(body);
      error = null;
    } catch (e) {
      error = errorMessage(e);
    } finally {
      busy = false;
    }
  }
</script>

<div class="dsp" data-testid="direct-panel">
  <p class="t"><b>{DIRECT_TITLE}</b></p>
  {#if s}
    <fieldset class="grp" disabled={busy}>
      <legend class="faint">For {memory.active}</legend>
      {#each DIRECT_CHOICES as c (c.id)}
        <label class="opt">
          <input type="radio" name="direct-project" value={c.id} checked={projectChoice(s) === c.id}
            onchange={() => void set({ project: c.id === "follow" ? null : (c.id as DirectChoice) })} data-testid="direct-project-{c.id}" />
          <span><b>{c.label}</b>{#if c.id === "follow"}&nbsp;<span class="faint">(now: {s.all === "ask" ? "always ask" : "when CanonGraph can check it"})</span>{/if}<span class="hint">{c.hint}</span></span>
        </label>
      {/each}
    </fieldset>
    <label class="all">
      <span class="faint">For every project:</span>
      <select class="input sm" value={s.all} disabled={busy} onchange={(e) => void set({ all: (e.currentTarget as HTMLSelectElement).value as DirectChoice })} data-testid="direct-all" aria-label="The choice for every project">
        <option value="ask">Always ask me</option>
        <option value="checked">When CanonGraph can check it</option>
      </select>
    </label>
    <p class="hint">At most {s.daily} a day for this project; more wait for your approval.</p>
    <label class="all" data-testid="switch-row">
      <span>{SWITCH_TITLE}</span>
      <select class="input sm" value={s.switch ?? "session"} disabled={busy} onchange={(e) => void set({ switch: (e.currentTarget as HTMLSelectElement).value as SwitchChoice })} data-testid="switch-choice" aria-label={SWITCH_TITLE}>
        {#each SWITCH_CHOICES as c (c.id)}<option value={c.id}>{c.label}</option>{/each}
      </select>
    </label>
  {:else if !error}
    <span class="skeleton" style="height:40px;display:block"></span>
  {/if}
  {#if error}<p class="err" role="alert">{error}</p>{/if}
</div>

<style>
  .dsp { display: grid; gap: 10px; }
  .t { margin: 0; }
  .grp { border: 0; padding: 0; margin: 0; display: grid; gap: 8px; }
  .opt { display: flex; gap: 8px; align-items: flex-start; }
  .opt .hint { display: block; font-size: var(--fs-12); color: var(--text-2); font-weight: 400; }
  .all { display: flex; gap: 8px; align-items: center; }
  .hint { margin: 0; font-size: var(--fs-12); color: var(--text-2); }
  .err { margin: 0; color: var(--danger); font-size: var(--fs-12); }
</style>
