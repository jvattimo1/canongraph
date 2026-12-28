<script lang="ts">
  // cg201 — documents about another company, set aside: one closed line per company under Key
  // documents ("3 documents are about Alder Mobility, not Larch: not used on this page"), the list
  // of them, and per document "This is about <subject>". Nothing from them appears anywhere else.
  import Icon from "../Icon.svelte";
  import { overviewStore as S } from "../../lib/stores/overview.svelte";
  import { ui } from "../../lib/stores/ui.svelte";
  import { library } from "../../lib/stores/library.svelte";
  import { docShort, setAsideLine, type OtherCompany, type Subject } from "../../lib/overview";
  let { companies, subject }: { companies: OtherCompany[]; subject: Subject | null | undefined } = $props();
  function open(id: string) {
    ui.go("library", id);
    void library.openDetail(id);
  }
</script>

{#each companies as c, ki (c.name + "#" + ki)}
  <details class="aside" data-testid="set-aside">
    <summary data-testid="set-aside-line">{setAsideLine(c, subject)}</summary>
    <ul role="list">
      {#each c.documents as d, ki (d.doc_id + "#" + ki)}
        <li>
          <span class="ic" aria-hidden="true"><Icon name="file" size={13} /></span>
          <button type="button" class="nm" title={d.name} onclick={() => open(d.doc_id)}>{docShort(d.name)}</button>
          {#if subject}
            <button type="button" class="btn btn--ghost btn--sm" data-testid="this-is-about" onclick={() => void S.markAbout(d.doc_id, "subject")}>{#if c.compares || c.market}Use it anyway{:else}This is about {subject.name}{/if}</button>
          {/if}
        </li>
      {/each}
    </ul>
  </details>
{/each}

<style>
  .aside { margin-top: 8px; font-size: var(--fs-12); color: var(--text-1); }
  summary { cursor: pointer; color: var(--text-2); }
  summary:focus-visible { outline: 2px solid var(--accent-ring); outline-offset: 2px; }
  ul { list-style: none; margin: 6px 0 0; padding: 0; display: grid; gap: 4px; }
  li { display: flex; align-items: center; gap: 8px; min-width: 0; }
  .ic { color: var(--text-2); display: grid; }
  .nm { all: unset; cursor: pointer; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: var(--text-0); }
  .nm:hover { color: var(--accent); }
  .nm:focus-visible { outline: 2px solid var(--accent-ring); outline-offset: 2px; }
</style>
