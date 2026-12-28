<script lang="ts">
  // cg332: what re-reading noted about one document (kind, about, period, status, purpose). A note is an annotation until
  // it has earned the right to change how the document is used; then the line says what it changes and why, with
  // "Not right", which takes the effect back at once. An annotation that has not earned has a quiet "Right".
  import { rereading, type RereadNote } from "../lib/api";
  import { errorMessage } from "../lib/errors";
  import { becauseLine, FIELD_WORDS, notYetLine } from "../lib/rereadNotes";

  let { docId }: { docId: string } = $props();
  let notes = $state<RereadNote[]>([]);
  let error = $state<string | null>(null);
  let busy = $state(false);

  $effect(() => {
    const id = docId;
    rereading.notes(id).then((r) => { if (id === docId) notes = r.notes; }).catch(() => { notes = []; });
  });

  async function judge(n: RereadNote, verdict: "right" | "not-right") {
    busy = true;
    try { notes = (await rereading.judge(docId, n.field, verdict)).notes; error = null; } catch (e) { error = errorMessage(e); }
    busy = false;
  }
</script>

{#if notes.length}
  <section class="notes" aria-label="What re-reading noted" data-testid="doc-notes">
    <h4>Noted by re-reading</h4>
    <ul>
      {#each notes as n, ki (n.field + "#" + ki)}
        <li data-testid="doc-note" data-earned={n.earned ? "yes" : "no"}>
          <p><b>{FIELD_WORDS[n.field] ?? n.field}:</b> <span data-testid="doc-note-value">{n.value}</span>
            {#if n.earned && !n.applied}<span class="faint" data-testid="doc-note-off"> (shown only: the switch in Settings is off)</span>{/if}
          </p>
          {#if becauseLine(n)}
            <p class="faint" data-testid="doc-note-because">{becauseLine(n)} ·
              <button type="button" class="link" disabled={busy} onclick={() => void judge(n, "not-right")} data-testid="doc-note-notright">Not right</button></p>
          {:else if !n.earned}
            <p class="faint" data-testid="doc-note-notyet">{notYetLine(n)}
              <button type="button" class="link" disabled={busy} onclick={() => void judge(n, "right")} data-testid="doc-note-right">Right</button>
              <button type="button" class="link" disabled={busy} onclick={() => void judge(n, "not-right")} data-testid="doc-note-notright">Not right</button></p>
          {:else}
            <p class="faint"><button type="button" class="link" disabled={busy} onclick={() => void judge(n, "not-right")} data-testid="doc-note-notright">Not right</button></p>
          {/if}
        </li>
      {/each}
    </ul>
    {#if error}<p class="err" role="alert">{error}</p>{/if}
  </section>
{/if}

<style>
  .notes { margin-top: 12px; font-size: var(--fs-13); }
  h4 { margin: 0 0 6px; }
  ul { margin: 0; padding: 0; list-style: none; display: grid; gap: 6px; }
  p { margin: 2px 0; overflow-wrap: anywhere; }
  .err { color: var(--danger); }
</style>
