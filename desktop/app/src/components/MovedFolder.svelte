<script lang="ts">
  // A watched folder that vanished: say where it went (if the shell found it) and offer to point
  // the same watch at it. Text only; every path is rendered with textContent semantics.
  import { confirmSentence, movedOffer, type MovedCandidate, type NeedsConfirm } from "../lib/watch";

  let { candidates, home = null, busy = false, error = null, searchError = null, confirm = null,
    onreconnect, onpick, onagain, onforce, oncancel }: {
    /** null while the shell is still looking. */
    candidates: MovedCandidate[] | null;
    home?: string | null;
    busy?: boolean;
    error?: string | null;
    /** The search itself failed (not "found nothing"). */
    searchError?: string | null;
    /** A folder picked by hand that holds too few of the watch's files. */
    confirm?: NeedsConfirm | null;
    onreconnect: (path: string) => void;
    onpick: () => void;
    onagain: () => void;
    onforce: () => void;
    oncancel: () => void;
  } = $props();

  const offer = $derived(candidates ? movedOffer(candidates, home) : null);
</script>

{#if confirm}
  <div class="moved" data-testid="moved-confirm">
    <span class="sentence">{confirmSentence(confirm)}</span>
    <button type="button" class="btn btn--sm" disabled={busy} onclick={onforce}>Reconnect anyway</button>
    <button type="button" class="btn btn--sm" disabled={busy} onclick={oncancel}>Cancel</button>
    {#if error}<p class="err" role="alert">{error}</p>{/if}
  </div>
{:else if searchError}
  <div class="moved" data-testid="moved-search-error">
    <span class="sentence">CanonGraph could not look for this folder just now: {searchError}</span>
    <button type="button" class="btn btn--sm" disabled={busy} onclick={onagain}>Look again</button>
    <button type="button" class="linkish" disabled={busy} onclick={onpick}>Choose folder…</button>
    {#if error}<p class="err" role="alert">{error}</p>{/if}
  </div>
{:else if offer}
  <div class="moved" data-testid="moved-folder" data-mode={offer.mode}>
    <span class="sentence">{offer.sentence}</span>
    {#if offer.mode === "one"}
      <span class="found">{offer.places[0].found}</span>
      <button type="button" class="btn btn--primary btn--sm" disabled={busy} onclick={() => onreconnect(offer.places[0].path)}>Reconnect</button>
      <button type="button" class="linkish" disabled={busy} onclick={onagain}>Look again</button>
      <button type="button" class="linkish" disabled={busy} onclick={onpick}>Choose folder…</button>
    {:else if offer.mode === "several"}
      <ul class="places">
        {#each offer.places as p, i (p.path + "#" + i)}
          <li>
            <span class="mono truncate" title={p.path}>{p.shown}</span>
            <span class="found">{p.found}</span>
            <button type="button" class={i === 0 ? "btn btn--primary btn--sm" : "btn btn--sm"} disabled={busy} onclick={() => onreconnect(p.path)}>Reconnect</button>
          </li>
        {/each}
      </ul>
      <button type="button" class="linkish" disabled={busy} onclick={onagain}>Look again</button>
      <button type="button" class="linkish" disabled={busy} onclick={onpick}>Choose folder…</button>
    {:else}
      <button type="button" class="btn btn--sm" disabled={busy} onclick={onpick}>Choose folder…</button>
      <button type="button" class="linkish" disabled={busy} onclick={onagain}>Look again</button>
    {/if}
    {#if error}<p class="err" role="alert">{error}</p>{/if}
  </div>
{/if}

<style>
  .moved {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 8px;
    padding: 10px 14px;
    border-radius: var(--r-panel);
    background: var(--bg-1);
    border: 1px solid var(--line);
    font-size: var(--fs-12);
    color: var(--text-1);
  }
  .sentence {
    flex: 1;
    min-width: 200px;
    overflow-wrap: anywhere;
  }
  .places {
    list-style: none;
    display: grid;
    gap: 6px;
    width: 100%;
  }
  .places li {
    display: flex;
    align-items: center;
    gap: 8px;
    min-width: 0;
  }
  .places li .mono {
    flex: 1;
    min-width: 0;
  }
  .found {
    color: var(--text-2);
    white-space: nowrap;
  }
  .linkish {
    background: none;
    border: 0;
    padding: 0;
    color: var(--text-2);
    font: inherit;
    text-decoration: underline;
    cursor: pointer;
  }
  .linkish:disabled {
    opacity: 0.5;
    cursor: default;
  }
  .err {
    width: 100%;
    color: var(--danger);
    margin: 0;
  }
</style>
