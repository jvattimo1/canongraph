<script lang="ts">
  // cg309 — "Change this page": one text box. The person says what the page should show; the project's
  // Reading provider drafts a proposal, shown as the approval card above the page. Nothing changes until
  // they approve it. The words are set as text; nothing here is HTML.
  import { CHANGE_AGREE_CANCEL, CHANGE_CONTINUE, CHANGE_EXAMPLES, CHANGE_MAX, CHANGE_QUESTION, CHANGE_SEND, CHANGE_WAITING, changeDisclosure } from "../../lib/overviewChange";
  import type { OverviewStore } from "../../lib/stores/overview.svelte";
  let { S }: { S: OverviewStore } = $props();
  const working = $derived(S.change.state === "working");
</script>

<section class="change" aria-label="Change this page" data-testid="change-page">
  <form onsubmit={(e) => { e.preventDefault(); void S.submitChange(); }}>
    <label class="q" for="change-text">{CHANGE_QUESTION}</label>
    <textarea id="change-text" rows="2" maxlength={CHANGE_MAX + 100} bind:value={S.change.text} disabled={working} data-testid="change-text"></textarea>
    <ul class="ex" data-testid="change-examples">
      {#each CHANGE_EXAMPLES as ex (ex)}<li><button type="button" class="ex-b" disabled={working} onclick={() => (S.change.text = ex)}>{ex}</button></li>{/each}
    </ul>
    <p class="who" data-testid="change-who">{changeDisclosure(S.data?.header.change_to)}</p>
    {#if S.change.agreeing && S.data?.header.change_agreement}
      <div class="agree" role="group" aria-label="What this sends" data-testid="change-agreement">
        <p class="agree-t" data-testid="change-agreement-text">{S.data.header.change_agreement.text}</p>
        <div class="btns">
          <button type="button" class="btn btn--sm btn--primary" onclick={() => void S.continueChange()} data-testid="change-continue">{CHANGE_CONTINUE}</button>
          <button type="button" class="btn btn--sm btn--ghost" onclick={() => S.declineChange()} data-testid="change-agree-cancel">{CHANGE_AGREE_CANCEL}</button>
        </div>
      </div>
    {/if}
    {#if working}
      <p class="wait" role="status" aria-live="polite" data-testid="change-waiting">{CHANGE_WAITING}</p>
    {/if}
    {#if S.change.error}
      <p class="err" role="alert" data-testid="change-error">{S.change.error}</p>
    {/if}
    <div class="btns">
      {#if working}
        <button type="button" class="btn btn--sm" onclick={() => void S.cancelChange()} data-testid="change-cancel">Cancel</button>
      {:else if !S.change.agreeing}
        <button type="submit" class="btn btn--sm btn--primary" data-testid="change-send">{CHANGE_SEND}</button>
        <button type="button" class="btn btn--sm btn--ghost" onclick={() => S.closeChange()} data-testid="change-close">Close</button>
      {/if}
    </div>
  </form>
</section>

<style>
  .change { margin: 0 0 14px; padding: 14px 16px; border: 1px solid var(--line); border-radius: var(--r-panel); background: var(--bg-1); }
  form { display: grid; gap: 8px; }
  .q { font-size: var(--fs-13); font-weight: 600; color: var(--text-0); }
  textarea { width: 100%; resize: vertical; padding: 8px 10px; border: 1px solid var(--line-strong); border-radius: var(--r-control); background: var(--bg-1); color: var(--text-0); font: inherit; font-size: var(--fs-13); box-sizing: border-box; }
  .ex { list-style: none; margin: 0; padding: 0; display: flex; flex-wrap: wrap; gap: 6px; }
  .ex-b { border: 1px solid var(--line); background: var(--bg-0); color: var(--text-1); border-radius: var(--r-control); padding: 3px 8px; font: inherit; font-size: var(--fs-12); cursor: pointer; text-align: left; }
  .ex-b:hover:not(:disabled) { border-color: var(--line-strong); color: var(--text-0); }
  .who { margin: 0; font-size: var(--fs-12); color: var(--text-1); }
  .agree { display: grid; gap: 8px; padding: 10px 12px; border: 1px solid var(--line-strong); border-radius: var(--r-control); background: var(--bg-0); }
  .agree-t { margin: 0; font-size: var(--fs-13); color: var(--text-0); }
  .wait, .err { margin: 0; font-size: var(--fs-12); }
  .wait { color: var(--text-1); }
  .err { color: var(--danger, var(--text-0)); }
  .btns { display: flex; gap: 8px; }
</style>
