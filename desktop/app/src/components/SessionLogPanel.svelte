<script lang="ts">
  // Settings → Connect your AI: whether this project keeps a record of what AI apps do in it, how big
  // it is, and one button to clear it. The record is on this Mac only; clearing it leaves saved answers
  // and notes alone. The native dialog (not this page) asks before the clear goes through.
  import { untrack } from "svelte";
  import { errorMessage } from "../lib/errors";
  import { sessionsApi, sizeLine, type LogStatus } from "../lib/sessions";
  import { memory } from "../lib/stores/memory.svelte";

  let st = $state<LogStatus | null>(null);
  let busy = $state(false);
  let error = $state<string | null>(null);
  let note = $state<string | null>(null);

  async function load() {
    try { st = await sessionsApi.status(); error = null; } catch { st = null; }
  }
  $effect(() => {
    void memory.active;
    untrack(() => void load());
  });
  async function setOn(on: boolean) {
    busy = true;
    try { st = await sessionsApi.switch(on); error = null; } catch (e) { error = errorMessage(e); } finally { busy = false; }
  }
  async function clear() {
    busy = true;
    note = null;
    try {
      const r = await sessionsApi.clear();
      st = r;
      note = "Cleared.";
      error = null;
    } catch (e) {
      error = errorMessage(e);       // Cancel in the dialog arrives here as a refusal; nothing was cleared
    } finally {
      busy = false;
    }
  }
  let { bare = false }: { bare?: boolean } = $props();
</script>

{#if st}
  {#if !bare}<h2>Record of what AI apps do</h2>{/if}
  <div class="card" data-testid="session-log-panel">
    <label class="sw">
      <input type="checkbox" checked={st.on} disabled={busy || st.env_off} onchange={(e) => void setOn(e.currentTarget.checked)} />
      <span>Keep a record of what AI apps do in this project</span>
    </label>
    <p class="faint">What each app asked and which documents and pages it read or wrote, never the text of the documents. It stays on this Mac, in this project's folder, and is not exported.{st.env_off ? " It is switched off for this engine by the environment." : ""}</p>
    <p data-testid="session-log-size">{sizeLine(st)}</p>
    <button type="button" class="btn btn--sm btn--danger" disabled={busy || !st.calls} onclick={() => void clear()}>Clear this project's session log</button>
    {#if note}<span class="faint"> {note}</span>{/if}
    {#if error}<p class="err">{error}</p>{/if}
  </div>
{/if}

<style>
  .card { padding: 12px 14px; border: 1px solid var(--border); border-radius: 12px; background: var(--bg-2); display: grid; gap: 8px; }
  .sw { display: flex; gap: 8px; align-items: center; }
  .faint { color: var(--text-2); font-size: var(--fs-12); margin: 0; }
  .err { color: var(--danger); margin: 0; }
</style>
