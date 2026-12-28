<script lang="ts">
  // cg297: the connections re-reading made for one document or call: what it is to the other, why, and the
  // words from each side. Shows nothing when there are none.
  import { rereading, type RereadLink } from "../lib/api";
  import { ui } from "../lib/stores/ui.svelte";

  let { docId }: { docId: string } = $props();
  let links = $state<RereadLink[]>([]);

  $effect(() => {
    const id = docId;
    rereading.links(id).then((r) => { if (id === docId) links = r.links; }).catch(() => { links = []; });
  });
  const other = (l: RereadLink) => (l.a.doc === docId ? l.b : l.a);
  const mine = (l: RereadLink) => (l.a.doc === docId ? l.a : l.b);
  const phrase = (l: RereadLink) => (l.a.doc === docId ? l.words : `is the other side of "${l.words}"`);
</script>

{#if links.length}
  <section class="conn" aria-label="Connections" data-testid="connections">
    <h4>Connections</h4>
    <ul>
      {#each links as l (l.id)}
        <li data-testid="connection">
          <p>This {phrase(l)} <button type="button" class="link" onclick={() => ui.go("library", other(l).doc)} data-testid="connection-open">{other(l).name}</button>. {l.why}</p>
          <p class="faint">This: &ldquo;{mine(l).quote}&rdquo;</p>
          <p class="faint">That: &ldquo;{other(l).quote}&rdquo;</p>
        </li>
      {/each}
    </ul>
  </section>
{/if}

<style>
  .conn { margin-top: 12px; font-size: var(--fs-13); }
  h4 { margin: 0 0 6px; }
  ul { margin: 0; padding: 0; list-style: none; display: grid; gap: 8px; }
  p { margin: 2px 0; overflow-wrap: anywhere; }
</style>
