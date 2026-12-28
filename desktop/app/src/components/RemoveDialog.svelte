<script lang="ts">
  // Two clicks, and the second one names what it destroys. The engine's caveat is shown verbatim.
  import Icon from "./Icon.svelte";
  import { library } from "../lib/stores/library.svelte";
  import { ui } from "../lib/stores/ui.svelte";
  import { docDisplayName, plural } from "../lib/format";

  const r = $derived(library.removal);
  const doc = $derived(r ? library.docs.find((d) => d.doc_id === r.docId) : null);
  const n = $derived(r?.preview?.will_retract_count ?? 0);
  const k = $derived(r?.preview?.will_keep_count ?? 0);

  async function confirm() {
    const name = doc ? docDisplayName(doc) : r?.docId;
    const ok = await library.confirmRemoval();
    if (ok) {
      ui.toast("ok", `Removed ${name}`, n ? `${plural(n, "fact")} that only it supported went with it.` : undefined);
      if (ui.route.screen === "library" && ui.route.param) ui.go("library");
    }
  }
  function onKey(e: KeyboardEvent) {
    if (e.key === "Escape" && r) library.cancelRemoval();
  }
</script>

<svelte:window onkeydown={onKey} />

{#if r}
  <div class="scrim" role="presentation" onclick={() => library.cancelRemoval()}></div>
  <div class="dialog" role="alertdialog" aria-modal="true" aria-labelledby="rm-title">
    <div class="icon"><Icon name="trash" size={18} /></div>
    <h2 id="rm-title">Remove {doc ? docDisplayName(doc) : r.docId}?</h2>
    {#if r.status === "loading"}
      <div class="sk"><span class="skeleton" style="height:14px;width:80%"></span><span class="skeleton" style="height:14px;width:60%"></span></div>
    {:else if r.preview}
      <p class="line">
        {n === 0 ? "The document and its text go. No facts in the graph depend only on it." : `The document goes, and so do ${plural(n, "fact")} that only it supports:`}
      </p>
      {#if n}
        <ul class="facts">
          {#each r.preview.will_retract as f}<li class="selectable">{f}</li>{/each}
        </ul>
      {/if}
      {#if k}<p class="line faint">{plural(k, "fact")} stay — another document cites {k === 1 ? "it" : "them"} too.</p>{/if}
      {#if r.preview.caveat}<p class="caveat">{r.preview.caveat}</p>{/if}
    {/if}
    {#if r.error}<p class="err">{r.error}</p>{/if}
    <div class="actions">
      <button type="button" class="btn btn--ghost" onclick={() => library.cancelRemoval()}>Cancel</button>
      <button type="button" class="btn btn--danger" disabled={r.status === "loading" || r.status === "removing"} onclick={confirm}>
        {#if r.status === "removing"}<span class="spinner"></span> Removing…{:else if r.status === "error" && !r.preview}Check again{:else}{n ? `Remove document and ${plural(n, "fact")}` : "Remove document"}{/if}
      </button>
    </div>
  </div>
{/if}

<style>
  .scrim {
    position: fixed;
    inset: 0;
    background: var(--bg-scrim);
    z-index: 85;
  }
  .dialog {
    position: fixed;
    top: 50%;
    left: 50%;
    transform: translate(-50%, -50%);
    width: min(480px, calc(100vw - 48px));
    max-height: calc(100vh - 80px);
    overflow: auto;
    z-index: 86;
    padding: 24px;
    background: var(--bg-1);
    border: 1px solid var(--line-strong);
    border-radius: calc(14px * var(--radius-scale));
    box-shadow: var(--shadow-3);
    animation: pop-in-center var(--dur-4) var(--ease-spring) both;
  }
  .icon {
    width: 38px;
    height: 38px;
    border-radius: calc(10px * var(--radius-scale));
    display: grid;
    place-items: center;
    color: var(--danger);
    background: var(--danger-soft);
    margin-bottom: 14px;
  }
  h2 {
    font-size: var(--fs-15);
    font-weight: 600;
    word-break: break-word;
  }
  .sk {
    display: grid;
    gap: 8px;
    margin-top: 12px;
  }
  .line {
    margin-top: 10px;
    color: var(--text-1);
  }
  .facts {
    margin-top: 8px;
    max-height: 180px;
    overflow: auto;
    padding: 8px 12px;
    border-radius: calc(8px * var(--radius-scale));
    background: var(--bg-0);
    border: 1px solid var(--line);
    font-size: var(--fs-12);
    color: var(--text-1);
    display: grid;
    gap: 3px;
  }
  .caveat {
    margin-top: 10px;
    font-size: var(--fs-12);
    color: var(--text-2);
  }
  .err {
    margin-top: 10px;
    color: var(--danger);
  }
  .actions {
    display: flex;
    justify-content: flex-end;
    gap: 8px;
    margin-top: 20px;
  }
</style>
