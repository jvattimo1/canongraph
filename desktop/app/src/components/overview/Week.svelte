<script lang="ts">
  // cg338 — the "This week" tab: what happened on the project in the last 7 days, in plain words. The engine reads what
  // it already holds (no model); this lists it as plain lists, with a source link where a line has a document, and a
  // Copy button (plain text for a status e-mail). All text is set as text, never as markup.
  import Icon from "../Icon.svelte";
  import { ui } from "../../lib/stores/ui.svelte";
  import { library } from "../../lib/stores/library.svelte";
  import { visibleWeek, copyText, drawn, emptyLine, skippedLine, weekApi, type WeekView } from "../../lib/week";

  let view = $state<WeekView | null>(null);
  let failed = $state(false);
  let note = $state("");

  $effect(() => {
    let alive = true;
    weekApi.get(7).then(
      (v) => { if (alive && v && Array.isArray(v.sections)) { view = visibleWeek(v); failed = false; } },
      () => { if (alive && !view) failed = true; },
    );
    return () => { alive = false; };
  });

  function openDoc(id: string) {
    ui.go("library", id);
    void library.openDetail(id);
  }
  async function copy() {
    if (!view) return;
    try {
      await navigator.clipboard.writeText(copyText(view));
      note = "Copied. Paste it into an e-mail.";
    } catch {
      note = "The clipboard refused. Nothing was copied.";
    }
  }
</script>

<div class="wk" data-testid="week">
  {#if !view}
    <p class="faint" data-testid="week-loading">{failed ? "This week could not be read just now." : "Reading this week…"}</p>
  {:else}
    <div class="bar">
      <p class="head" data-testid="week-header">This week: {view.from_day ?? view.from.slice(0, 10)} to {view.to_day ?? view.to.slice(0, 10)}</p>
      <button type="button" class="btn btn--sm" onclick={() => void copy()} data-testid="week-copy"><Icon name="copy" size={13} />Copy</button>
    </div>
    <p class="note faint" role="status" data-testid="week-copied">{note}</p>
    {#if view.empty}
      <p class="faint" data-testid="week-empty">{emptyLine(view.days)}</p>
    {/if}
    {#each view.sections as s (s.key)}
      {@const d = drawn(s)}
      <section data-testid="week-section" data-key={s.key}>
        <h4>{s.title}</h4>
        <ul>
          {#each d.lines as l, i (i)}
            <li data-testid="week-line"><span>{l.text}</span>{#if l.doc_id}{" "}<button type="button" class="lnk" title="Open the source" data-testid="week-source" onclick={() => openDoc(l.doc_id!)}>Source{l.locator ? `, ${l.locator}` : ""}</button>{/if}</li>
          {/each}
          {#if d.more}<li class="faint" data-testid="week-more">{d.more}</li>{/if}
        </ul>
        {#each d.notes as n, i (i)}<p class="faint" data-testid="week-note">{n.text}</p>{/each}
      </section>
    {/each}
    {#if skippedLine(view)}<p class="faint" data-testid="week-skipped">{skippedLine(view)}</p>{/if}
  {/if}
</div>

<style>
  .wk { display: grid; gap: 8px; }
  .bar { display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; }
  .head { margin: 0; font-size: var(--fs-13); color: var(--text-0); font-weight: 600; }
  .note { margin: 0; min-height: 1em; font-size: var(--fs-12); }
  h4 { margin: 8px 0 2px; font-size: var(--fs-13); color: var(--text-0); }
  ul { margin: 0; padding-left: 18px; font-size: var(--fs-13); color: var(--text-1); display: grid; gap: 3px; }
  section p { margin: 2px 0 0; font-size: var(--fs-12); }
  .lnk { all: unset; cursor: pointer; color: var(--accent); font-size: var(--fs-12); }
  .lnk:hover { text-decoration: underline; }
  .lnk:focus-visible { outline: 2px solid var(--accent-ring); outline-offset: 2px; }
</style>
