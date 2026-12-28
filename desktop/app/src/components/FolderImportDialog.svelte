<script lang="ts">
  // 2.3: the summary shown BEFORE a folder import is queued (folderImport store).
  import Icon from "./Icon.svelte";
  import { folderImport as F, planHeadline, largeNotice, cutNotice } from "../lib/stores/folderImport.svelte";
  import { memory } from "../lib/stores/memory.svelte";

  const plan = $derived(F.plan);
  const large = $derived(plan ? largeNotice(plan) : null);
  const cut = $derived(plan ? cutNotice(plan) : null);
  const leftTotal = $derived(F.rest.reduce((n, r) => n + r.left, 0));

  function onKey(e: KeyboardEvent) {
    if (!F.open) return;
    if (e.key === "Escape") F.close();
    if (e.key === "Enter" && F.status === "ready" && plan?.files.length && !(e.target instanceof HTMLInputElement)) {
      e.preventDefault();
      void F.confirm();
    }
  }
</script>

<svelte:window onkeydown={onKey} />

{#if F.open}
  <div class="scrim" role="presentation" onclick={(e) => e.target === e.currentTarget && F.close()}>
    <div class="dialog fid" role="dialog" aria-modal="true" aria-labelledby="fid-title">
      <div class="icon"><Icon name="folder" size={18} /></div>
      {#if F.status === "partial"}
        <h2 id="fid-title" data-testid="fid-partial">{F.imported.toLocaleString()} file{F.imported === 1 ? "" : "s"} started — {leftTotal.toLocaleString()} more {leftTotal === 1 ? "is" : "are"} still in {F.rest.length === 1 ? F.rest[0].display : "those folders"}</h2>
        <p class="line faint">One step takes in at most a set number of files so the list stays manageable. Nothing was lost: the rest is waiting. Files already imported are skipped if you drop the folder again.</p>
        {#if F.error}<p class="err">{F.error}</p>{/if}
        <div class="actions">
          <button type="button" class="btn btn--ghost" onclick={() => F.close()}>Not now</button>
          <button type="button" class="btn btn--primary" onclick={() => F.importRest()}>Import the rest ({leftTotal.toLocaleString()})</button>
        </div>
      {:else if F.status === "scanning" || !plan}
        <h2 id="fid-title">Looking inside…</h2>
        {#if F.error}<p class="err">{F.error}</p>{:else}<div class="sk"><span class="skeleton" style="height:14px;width:70%"></span><span class="skeleton" style="height:14px;width:50%"></span></div>{/if}
        <div class="actions"><button type="button" class="btn btn--ghost" onclick={() => F.close()}>Cancel</button></div>
      {:else}
        <h2 id="fid-title">{plan.files.length ? planHeadline(plan) : "Nothing to import here"}</h2>
        <p class="into faint">Into <b>{memory.active ?? "default"}</b></p>
        {#if plan.folders.length > 1}
          <ul class="rows">
            {#each plan.folders as f, ki (f.path + "#" + ki)}
              <li><span class="mono truncate">{f.display}</span><span class="num">{f.files.length}</span></li>
            {/each}
          </ul>
        {/if}
        {#if plan.unsupported || plan.skipped}
          <p class="line faint">
            Skipped {[plan.unsupported ? `${plan.unsupported} in formats CanonGraph cannot read` : "", plan.skipped ? `${plan.skipped} hidden, temporary or build files` : ""].filter(Boolean).join(" and ")} — the same rules a watched folder uses.
          </p>
        {/if}
        {#if large}
          <p class="caveat" data-testid="fid-large"><Icon name="clock" size={13} /> {large}</p>
        {/if}
        {#if cut}
          <p class="caveat" data-testid="fid-cut"><Icon name="alert" size={13} /> {cut}</p>
        {/if}
        {#each plan.refused as r, ki (r.path + "#" + ki)}
          <p class="err"><span class="mono">{r.path.replace(/^\/Users\/[^/]+/, "~")}</span> — {r.reason}</p>
        {/each}
        {#if plan.folders.length}
          <label class="sync">
            <input type="checkbox" bind:checked={F.keepInSync} />
            <span><b>Keep {plan.folders.length === 1 ? "this folder" : "these folders"} in sync</b><span class="faint">Watch for new and changed files and add them on their own. Stop any time in Settings → Sources.</span></span>
          </label>
        {/if}
        <div class="actions">
          <button type="button" class="btn btn--ghost" onclick={() => F.close()}>Cancel</button>
          <button type="button" class="btn btn--primary" disabled={F.status !== "ready" || (!plan.files.length && !F.keepInSync)} onclick={() => F.confirm()}>
            {#if F.status === "importing"}<span class="spinner"></span> Starting…{:else if plan.files.length}Import {plan.files.length.toLocaleString()}{:else}Watch it{/if}
          </button>
        </div>
      {/if}
    </div>
  </div>
{/if}

<style>
  .scrim {
    position: fixed;
    inset: 0;
    z-index: 60;
    background: var(--bg-scrim);
    display: grid;
    place-items: center;
  }
  .fid {
    width: min(520px, calc(100vw - 32px));
    display: grid;
    gap: 10px;
    padding: 22px 24px;
    border-radius: calc(14px * var(--radius-scale));
    border: 1px solid var(--line);
    background: var(--bg-1);
    box-shadow: var(--shadow-3);
  }
  .icon {
    width: 36px;
    height: 36px;
    border-radius: calc(10px * var(--radius-scale));
    display: grid;
    place-items: center;
    background: var(--accent-soft);
    color: var(--accent);
  }
  h2 {
    margin: 0;
    font-size: var(--fs-16, 16px);
    line-height: 1.35;
  }
  .into,
  .line {
    margin: 0;
    font-size: var(--fs-12);
  }
  .rows {
    list-style: none;
    margin: 0;
    padding: 0;
    display: grid;
    gap: 4px;
    max-height: 160px;
    overflow: auto;
  }
  .rows li {
    display: flex;
    justify-content: space-between;
    gap: 12px;
    font-size: var(--fs-12);
  }
  .caveat {
    margin: 0;
    display: flex;
    gap: 6px;
    align-items: flex-start;
    font-size: var(--fs-12);
    color: var(--warn, var(--text-1));
  }
  .err {
    margin: 0;
    color: var(--danger);
    font-size: var(--fs-12);
  }
  .sync {
    display: flex;
    gap: 10px;
    align-items: flex-start;
    padding: 10px 12px;
    border-radius: calc(10px * var(--radius-scale));
    border: 1px solid var(--line);
    cursor: pointer;
  }
  .sync > span {
    display: grid;
    gap: 2px;
  }
  .sync .faint {
    font-size: var(--fs-12);
  }
  .sk {
    display: grid;
    gap: 8px;
  }
  .actions {
    display: flex;
    justify-content: flex-end;
    gap: 8px;
    margin-top: 4px;
  }
</style>
