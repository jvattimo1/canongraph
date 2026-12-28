<script lang="ts">
  // "Made from this project": the files built from samples in the open project, newest first. One whose
  // documents changed since is marked out of date.
  import Icon from "../Icon.svelte";
  import { templatesStore as T } from "../../lib/stores/templates.svelte";
  import { builtText, keptLine, kindIcon, needsLook, outputsSummary, staleReason } from "../../lib/templates";
  import { plural } from "../../lib/format";

  let { onagain }: { onagain: (sample: string) => void } = $props();
  const FIRST = 5;
  let all = $state(false);
  const has = $derived(new Set(T.templates.map((t) => t.name)));
</script>

{#if T.outputsStatus === "error"}
  <div class="bad" role="alert"><p>The list of files could not be loaded. {T.outputsError}</p><button type="button" class="btn btn--sm" onclick={() => void T.loadOutputs()}>Try again</button></div>
{:else if T.outputsStatus !== "loaded" && !T.outputs.length}
  <span class="skeleton" style="height:52px"></span>
{:else if !T.outputs.length}
  <p class="faint none" data-testid="made-empty">Nothing yet. Files you create appear here, with the documents they were made from.</p>
{:else}
  <p class="faint none">{outputsSummary({ count: T.outputs.length, stale: T.staleCount })}</p>
  <ul>
    {#each all ? T.outputs : T.outputs.slice(0, FIRST) as o, i (o.file + "#" + i)}
      <li class="out">
        <span class="ic"><Icon name={kindIcon(o.kind)} size={16} /></span>
        <div class="body">
          <div class="top">
            <span class="file" title={o.file}>{o.file}</span>
            {#if o.stale}<span class="chip chip--warn">Out of date</span>{/if}
            {#if needsLook(o)}<span class="chip" title={o.valid ? "It still holds something about the sample’s old subject that CanonGraph cannot change." : "Something was left empty or did not fit, or a source did not check out, when it was made."}>Needs a look</span>{/if}
          </div>
          <p class="faint">{[o.template === "panel" ? "From a saved panel" : `From ${o.template}`, builtText(o.built_at), o.citations ? plural(o.citations, "citation") : ""].filter(Boolean).join(" · ")}</p>
          {#if o.stale}<p class="why">{staleReason(o)}.</p>{/if}
          {#if o.sources.length}
            <p class="faint src">Made from {o.sources.slice(0, 3).map((s) => s.name).join(", ")}{#if o.sources.length > 3}{" "}and {plural(o.sources.length - 3, "other")}{/if}</p>
          {/if}
          {#if keptLine(o)}<p class="faint" data-testid="kept-line">{keptLine(o)}</p>{/if}
          {#if !o.exists}<p class="faint">The file is no longer where it was saved.</p>{/if}
          {#if o.earlier?.length}
            <details class="before" data-testid="earlier">
              <summary>{plural(o.earlier.length, "earlier version")}</summary>
              <ul>
                {#each o.earlier as e, n (e.file + "#" + n)}
                  <li><span class="faint" title={e.file}>{e.file}{e.built_at ? ` · ${builtText(e.built_at)}` : ""}</span>
                    <button type="button" class="link" disabled={!e.exists || T.opening === e.file} aria-label="Open {e.file}" onclick={() => void T.openOutput(e.file, false)}>{e.exists ? "Open" : "No longer there"}</button></li>
                {/each}
              </ul>
            </details>
          {/if}
        </div>
        <div class="act">
          {#if o.stale && has.has(o.template)}<button type="button" class="btn btn--sm" onclick={() => onagain(o.template)}>Make again</button>{/if}
          <button type="button" class="btn btn--sm" disabled={!o.exists || T.opening === o.file} aria-label="Open {o.file}" onclick={() => void T.openOutput(o.file, false)}>Open</button>
          <button type="button" class="btn btn--sm btn--ghost" disabled={!o.exists || T.opening === o.file} aria-label="Show {o.file} in Finder" onclick={() => void T.openOutput(o.file, true)}>Show in Finder</button>
        </div>
      </li>
    {/each}
  </ul>
  {#if T.outputs.length > FIRST}<button type="button" class="link" aria-expanded={all} onclick={() => (all = !all)}>{all ? "Show fewer" : `Show all ${T.outputs.length}`}</button>{/if}
{/if}

<style>
  p { margin: 0; font-size: var(--fs-12); line-height: 1.5; overflow-wrap: anywhere; }
  .none { font-size: var(--fs-13); }
  ul { list-style: none; margin: 0; padding: 0; }
  .out { display: flex; gap: 12px; align-items: flex-start; padding: 12px 0; border-top: 1px solid var(--line); }
  .ic { flex: none; color: var(--text-2); padding-top: 1px; }
  .body { display: grid; gap: 2px; min-width: 0; flex: 1; }
  .top { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; min-width: 0; }
  .file { font-size: var(--fs-13); font-weight: 600; color: var(--text-0); overflow-wrap: anywhere; }
  .why { color: var(--warn); }
  .before { font-size: var(--fs-12); }
  .before summary { cursor: pointer; width: fit-content; color: var(--text-1); }
  .before li { display: flex; gap: 10px; align-items: baseline; padding: 3px 0; }
  .before li span { min-width: 0; overflow-wrap: anywhere; }
  .act { display: flex; gap: 6px; flex: none; }
  .bad { display: flex; gap: 12px; align-items: center; justify-content: space-between; padding: 10px 12px; border: 1px solid var(--danger); border-radius: var(--r-panel); }
  .link { justify-self: start; font-size: var(--fs-12); color: var(--accent); text-decoration: underline dotted; text-underline-offset: 2px; }
  @media (max-width: 860px) { .out { flex-wrap: wrap; } .act { flex-wrap: wrap; width: 100%; padding-left: 28px; } }
</style>
