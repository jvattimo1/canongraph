<script lang="ts">
  // cg225 — older versions that hold figures their latest version does not: one closed line under
  // Key documents ("2 older versions hold figures their latest version does not: this page reads
  // the latest only") and, opened, each pair with a count. A count and two names, never a figure:
  // the page shows nothing from a version it did not read.
  import Icon from "../Icon.svelte";
  import { ui } from "../../lib/stores/ui.svelte";
  import { library } from "../../lib/stores/library.svelte";
  import { docShort, olderVersionRow, olderVersionsLine, type OlderVersion } from "../../lib/overview";
  let { versions }: { versions: OlderVersion[] } = $props();
  function open(id: string) {
    ui.go("library", id);
    void library.openDetail(id);
  }
</script>

<details class="older" data-testid="older-versions">
  <summary data-testid="older-versions-line">{olderVersionsLine(versions)}</summary>
  <ul role="list">
    {#each versions as v, ki (v.doc_id + "\u0000" + v.latest_id + "#" + ki)}
      <li>
        <span class="ic" aria-hidden="true"><Icon name="file" size={13} /></span>
        <button type="button" class="nm" title={v.document} onclick={() => open(v.doc_id)}>{docShort(v.document)}</button>
        <span class="tx">{olderVersionRow(v)}</span>
        <button type="button" class="nm" title={v.latest} onclick={() => open(v.latest_id)}>{docShort(v.latest)}</button>
        <span class="tx">does not</span>
      </li>
    {/each}
  </ul>
</details>

<style>
  .older { margin-top: 8px; font-size: var(--fs-12); color: var(--text-1); }
  summary { cursor: pointer; color: var(--text-2); }
  summary:focus-visible { outline: 2px solid var(--accent-ring); outline-offset: 2px; }
  ul { list-style: none; margin: 6px 0 0; padding: 0; display: grid; gap: 4px; }
  li { display: flex; align-items: center; gap: 6px; min-width: 0; flex-wrap: wrap; }
  .ic { color: var(--text-2); display: grid; }
  .tx { color: var(--text-2); white-space: nowrap; }
  .nm { all: unset; cursor: pointer; min-width: 0; max-width: 100%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: var(--text-0); }
  .nm:hover { color: var(--accent); }
  .nm:focus-visible { outline: 2px solid var(--accent-ring); outline-offset: 2px; }
</style>
