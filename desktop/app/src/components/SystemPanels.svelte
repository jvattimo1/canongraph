<script lang="ts">
  // The two full-window states the app must never misdescribe:
  //   * the engine STOPPED — its own output and the one action that fixes it;
  //   * the memory is HELD by another process — the engine is healthy; restarting it can never
  //     release someone else's lock, so this panel names the real remedy and offers a way out.
  import Icon from "./Icon.svelte";
  import { memory } from "../lib/stores/memory.svelte";
  import { importer } from "../lib/stores/importer.svelte";
  import { importLine, WAIT_BODY, WAIT_TITLE } from "../lib/calm";

  const line = $derived(importer.importing ? importLine(importer.progress.done, importer.progress.total) : null);

  const wired = $derived(memory.clients.filter((c) => c.wired));
  const others = $derived(memory.memories.filter((m) => m.name && m.name !== memory.memoryInUse?.profile));
  let note = $state<string | null>(null);

  async function retry() {
    note = "Checking…";
    await memory.retryMemory();
    note = memory.memoryInUse ? "Still in use." : null;
  }
</script>

{#if memory.engineStopped}
  <div class="overlay" role="alertdialog" aria-labelledby="down-title" aria-describedby="down-detail">
    <div class="panel">
      <div class="icon danger"><Icon name="power" size={20} /></div>
      <h2 id="down-title">The CanonGraph engine has stopped</h2>
      <p id="down-detail" class="detail">{memory.engine?.detail || "The engine is no longer running."}</p>
      <p class="why">Your project is safe on disk. Restarting starts a fresh engine on a new port.</p>
      <div class="actions">
        <button type="button" class="btn btn--primary" onclick={() => memory.restartEngine()} disabled={memory.restarting}>
          {#if memory.restarting}<span class="spinner"></span> Restarting…{:else}<Icon name="refresh" size={14} /> Restart engine{/if}
        </button>
        {#if memory.restartError}<span class="err">{memory.restartError}</span>{/if}
      </div>
      <div class="label log-title">Engine output</div>
      <pre class="log mono">{(memory.engine?.log ?? []).length ? memory.engine!.log!.join("\n") : "(the engine printed nothing before it stopped)"}</pre>
    </div>
  </div>
{:else if memory.memoryInUse}
  <div class="overlay" role="alertdialog" aria-labelledby="busy-title" aria-describedby="busy-detail">
    <div class="panel">
      <div class="icon warn"><Icon name="database" size={20} /></div>
      <h2 id="busy-title">This project is open somewhere else</h2>
      <p id="busy-detail" class="detail">
        {memory.memoryInUse.profile
          ? `“${memory.memoryInUse.profile}” is currently held by another CanonGraph process.`
          : "This project is currently held by another CanonGraph process."}
      </p>
      <p class="why">
        A project allows one writer at a time, so nothing can be corrupted by two programs writing at once. The project
        is fine — it is simply in use.
      </p>
      {#if wired.length}
        <div class="label sub">Configured to use CanonGraph</div>
        <p class="hint">Any of these could be holding it. Quitting the one that is — or just its CanonGraph connection — releases the project.</p>
        <ul class="chips">
          {#each wired as c, ki (c.client + "#" + ki)}<li class="chip"><Icon name="plug" size={12} />{c.client}</li>{/each}
        </ul>
      {/if}
      {#if others.length}
        <div class="label sub">Or open a different project</div>
        <ul class="chips">
          {#each others as m (m.name)}
            <li>
              <button type="button" class="btn btn--sm" disabled={!!memory.switching} onclick={() => memory.switchMemory(m.name)}>{m.name}</button>
            </li>
          {/each}
        </ul>
      {/if}
      <div class="actions">
        <button type="button" class="btn btn--primary" onclick={retry} disabled={memory.retrying}>
          {#if memory.retrying}<span class="spinner"></span>{:else}<Icon name="refresh" size={14} />{/if} Try again
        </button>
        {#if note}<span class="note">{note}</span>{/if}
        {#if memory.switchError}<span class="err">{memory.switchError}</span>{/if}
      </div>
    </div>
  </div>
{:else if memory.engineBusy && !memory.status}
  <div class="overlay" role="status" aria-live="polite">
    <div class="panel">
      <div class="icon warn"><Icon name="history" size={20} /></div>
      <h2>{WAIT_TITLE}</h2>
      {#if line}<p class="detail">{line}</p>{/if}
      <p class="why">{WAIT_BODY} CanonGraph asks again by itself.</p>
      <div class="actions">
        <button type="button" class="btn" onclick={() => memory.retryBusy()}><Icon name="refresh" size={14} /> Try again</button>
      </div>
    </div>
  </div>
{:else if memory.engineStarting}
  <div class="overlay" role="status" aria-live="polite" data-testid="engine-starting">
    <div class="panel">
      <div class="icon warn"><span class="spinner"></span></div>
      <h2>Starting the engine…</h2>
      <p class="why">This can take a little while the first time. CanonGraph keeps asking by itself.</p>
    </div>
  </div>
{:else if memory.engineReachable === false && memory.bootError}
  <div class="overlay" role="alert">
    <div class="panel">
      <div class="icon danger"><Icon name="alert" size={20} /></div>
      {#if (memory.bootErrorStatus ?? 0) >= 500}
        <h2>The CanonGraph engine hit an error</h2>
        <p class="detail">{memory.bootError}</p>
        <p class="why">It is running but could not open this project. Try again. Your project on disk is not changed.</p>
      {:else}
        <h2>Could not reach the CanonGraph engine</h2>
        <p class="detail">{memory.bootError}</p>
        <p class="why">If this keeps happening, the engine may have failed to start. Restarting it usually fixes that.</p>
      {/if}
      <div class="actions">
        <button type="button" class="btn" onclick={() => memory.loadRail()}><Icon name="refresh" size={14} /> Try again</button>
        {#if (memory.bootErrorStatus ?? 0) < 500}
          <button type="button" class="btn btn--primary" onclick={() => memory.restartEngine()} disabled={memory.restarting}>
            <Icon name="power" size={14} /> Restart engine
          </button>
        {/if}
      </div>
    </div>
  </div>
{/if}

<style>
  .overlay {
    position: fixed;
    inset: 0;
    z-index: 100;
    display: grid;
    place-items: center;
    padding: 24px;
    background: var(--bg-scrim);
    backdrop-filter: blur(10px);
  }
  .panel {
    width: min(560px, 100%);
    padding: 28px;
    background: var(--bg-1);
    border: 1px solid var(--line-strong);
    border-radius: calc(14px * var(--radius-scale));
    box-shadow: var(--shadow-3);
    animation: fade-up var(--dur-3) var(--ease);
  }
  .icon {
    width: 40px;
    height: 40px;
    border-radius: calc(10px * var(--radius-scale));
    display: grid;
    place-items: center;
    margin-bottom: 16px;
  }
  .icon.danger {
    color: var(--danger);
    background: var(--danger-soft);
  }
  .icon.warn {
    color: var(--warn);
    background: var(--warn-soft);
  }
  h2 {
    font-size: var(--fs-18);
    font-weight: 600;
    letter-spacing: -0.01em;
  }
  .detail {
    margin-top: 8px;
    color: var(--text-0);
  }
  .why,
  .hint {
    margin-top: 8px;
    color: var(--text-1);
  }
  .sub {
    margin-top: 20px;
  }
  .chips {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
    margin-top: 8px;
  }
  .actions {
    display: flex;
    align-items: center;
    gap: 12px;
    margin-top: 22px;
  }
  .note {
    color: var(--text-2);
  }
  .err {
    color: var(--danger);
    font-size: var(--fs-12);
  }
  .log-title {
    margin-top: 22px;
  }
  .log {
    margin: 8px 0 0;
    max-height: 200px;
    overflow: auto;
    padding: 12px;
    font-size: var(--fs-11);
    line-height: 1.6;
    color: var(--text-1);
    background: var(--bg-0);
    border: 1px solid var(--line);
    border-radius: var(--r-control);
    white-space: pre-wrap;
  }
</style>
