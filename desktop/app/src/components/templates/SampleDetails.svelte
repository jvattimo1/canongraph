<script lang="ts">
  // The sample's technical structure (field markers, layouts, styles, cells), closed until asked for.
  import { templatesStore as T } from "../../lib/stores/templates.svelte";
  import { kindLabel } from "../../lib/templates";
</script>

<details class="det" data-testid="sample-details" ontoggle={(e) => { if (e.currentTarget.open && T.selected && T.structureStatus === "idle") void T.open(T.selected); }}>
  <summary>Details</summary>
  <div class="in">
    {#if T.structureStatus === "error"}
      <p class="err" role="alert">This sample's details could not be read. {T.structureError}</p>
      <button type="button" class="btn btn--sm" onclick={() => T.selected && void T.open(T.selected)}>Try again</button>
    {:else if T.structure}
      {@const s = T.structure}
      {#if s.description}<p>{s.description}</p>{/if}
      <p class="faint">{[kindLabel(s.kind), ...s.facts.map((f) => `${f.label}: ${f.value}`), ...s.tags].join(" · ")}</p>
      {#if s.fields.length}
        <h4>Field markers</h4>
        <div class="fields">{#each s.fields as f, i (f + "#" + i)}<span class="chip mono">{`{{${f}}}`}</span>{/each}</div>
      {:else}<p class="faint">No field markers: this is used as a finished sample.</p>{/if}
      {#each s.groups as g, i (g.title + "#" + i)}
        <h4>{g.title} <span class="faint">{g.count}</span></h4>
        <ul>{#each g.items as it, j (j)}<li><span>{it.label}</span><span class="faint">{it.detail}</span></li>{/each}</ul>
      {/each}
    {:else}<span class="skeleton" style="height:60px"></span>{/if}
  </div>
</details>

<style>
  .det { border-top: 1px solid var(--line); padding-top: 14px; }
  summary { cursor: pointer; font-size: var(--fs-12); color: var(--text-1); width: fit-content; }
  .in { display: grid; gap: 8px; padding-top: 10px; font-size: var(--fs-12); line-height: 1.5; justify-items: start; }
  p, h4 { margin: 0; overflow-wrap: anywhere; }
  h4 { font-size: var(--fs-12); font-weight: 600; color: var(--text-0); padding-top: 6px; }
  .err { color: var(--danger); }
  .fields { display: flex; flex-wrap: wrap; gap: 6px; }
  ul { list-style: none; margin: 0; padding: 0; display: grid; gap: 4px; width: 100%; }
  li { display: grid; grid-template-columns: minmax(100px, 220px) minmax(0, 1fr); gap: 12px; overflow-wrap: anywhere; }
  li span { min-width: 0; }
</style>
