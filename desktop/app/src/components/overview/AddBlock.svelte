<script lang="ts">
  // cg171 — "Add a block": four kinds. Your question (the app answers it from the key documents),
  // a panel (one of the project's saved panels), a note (your own text), an analysis (written on
  // request from the facts). Shown inline under the blocks, not as a dialog.
  import { onMount } from "svelte";
  import Icon from "../Icon.svelte";
  import { overviewStore as S } from "../../lib/stores/overview.svelte";
  import { panelsApi, type PanelSummary } from "../../lib/panels";
  import type { AnswerShape } from "../../lib/overview";
  import { blankDiagram, emptyText, type DiagramType } from "../../lib/workspace";

  let { tabId, onclose }: { tabId: string; onclose: () => void } = $props();
  type Kind = "question" | "panel" | "note" | "analysis" | "text" | "diagram";
  // cg324: the strip's "Table" opens this with a question that answers as a table; "Written section" and "Diagram" likewise
  const preset = S.chooserPreset;
  let kind = $state<Kind | null>(preset === "table" ? "question" : preset === "text" ? "text" : preset === "diagram" ? "diagram" : null);
  let question = $state("");
  let shape = $state<AnswerShape>(preset === "table" ? "table" : "value");
  let dtype = $state<DiagramType>("flow");
  let note = $state("");
  let panels = $state<PanelSummary[] | null>(null);
  let panel = $state("");

  const KINDS: { id: Kind; name: string; text: string; icon: string }[] = [
    { id: "question", name: "Your question", text: "Type a question. The app answers it from the key documents, quotes its source and keeps it up to date.", icon: "ask" },
    { id: "panel", name: "A panel", text: "Show one of this project's saved panels: a table, a list, a number, a chart.", icon: "table" },
    { id: "note", name: "A note", text: "Your own text, marked as yours.", icon: "note" },
    { id: "text", name: "A written section", text: "Headings, paragraphs, lists and a table, with citations to your documents you can click.", icon: "edit" },
    { id: "diagram", name: "A diagram", text: "A flow, a swimlane or a two-by-two, drawn from boxes you name. Each box can cite a source.", icon: "map" },
    { id: "analysis", name: "An analysis", text: "Written on request from the facts, marked as the app's view. AI opportunities and risks is the first.", icon: "sparkle" },
  ];
  onMount(() => {
    panelsApi.list().then((r) => { panels = r.panels; panel = r.panels[0]?.name ?? ""; }).catch(() => (panels = []));
  });
  function add() {
    if (kind === "question" && question.trim()) S.addBlock(tabId, { kind: "question", question: question.trim(), shape });
    else if (kind === "panel" && panel) S.addBlock(tabId, { kind: "panel", panel, width: "half" });
    else if (kind === "note") S.addBlock(tabId, { kind: "note", text: note, width: "half" });
    else if (kind === "text") S.addContent(tabId, "text", emptyText());
    else if (kind === "diagram") S.addContent(tabId, "diagram", blankDiagram(dtype));
    else if (kind === "analysis") void S.writeAnalysis();
    if (kind === "analysis") S.chooser = false;
  }
  const ready = $derived(kind === "question" ? !!question.trim() : kind === "panel" ? !!panel : kind === "note" || kind === "text" || kind === "diagram" ? true : kind === "analysis");
</script>

<section class="add" aria-label="Add to this page" data-testid="add-block">
  <header>
    <h2>Add to this page</h2>
    <button type="button" class="btn btn--ghost btn--sm" onclick={onclose}><Icon name="x" size={12} />Close</button>
  </header>
  <div class="kinds" role="radiogroup" aria-label="Kind of block">
    {#each KINDS as k (k.id)}
      <button type="button" role="radio" aria-checked={kind === k.id} class="k" class:on={kind === k.id} onclick={() => (kind = k.id)} data-kind={k.id}>
        <span class="ki"><Icon name={k.icon} size={16} /></span>
        <b>{k.name}</b>
        <span class="kt">{k.text}</span>
      </button>
    {/each}
  </div>

  {#if kind}
    <form class="form" onsubmit={(e) => { e.preventDefault(); if (ready) add(); }}>
      {#if kind === "question"}
        <label>Your question<input type="text" bind:value={question} placeholder="Which ERP version do the plants run?" /></label>
        <fieldset class="shape"><legend>Answer as</legend>
          {#each [["value", "One value"], ["list", "A list"], ["table", "A table"]] as [id, l] (id)}<label class="r"><input type="radio" name="shape" value={id} bind:group={shape} />{l}</label>{/each}
        </fieldset>
        <p class="hint">The app quotes the words it relied on. If the key documents do not say, the block says so.</p>
      {:else if kind === "panel"}
        {#if panels === null}<span class="skeleton" style="height:32px"></span>
        {:else if !panels.length}<p class="hint">This project has no saved panels yet. Ask your AI app to add one.</p>
        {:else}<label>Panel<select bind:value={panel}>{#each panels as p, ki (p.name + "#" + ki)}<option value={p.name}>{p.title}</option>{/each}</select></label>{/if}
      {:else if kind === "note"}
        <label>Your note<textarea rows="3" bind:value={note} placeholder="Write a note for yourself"></textarea></label>
      {:else if kind === "text"}
        <p class="hint">An empty section opens in the editor. Write a heading and a paragraph, add a list or a table, and cite a passage of your documents.</p>
      {:else if kind === "diagram"}
        <fieldset class="shape"><legend>Kind of diagram</legend>
          {#each [["flow", "A flow"], ["swimlane", "A swimlane"], ["matrix", "A two-by-two"]] as [id, l] (id)}<label class="r"><input type="radio" name="dtype" value={id} bind:group={dtype} />{l}</label>{/each}
        </fieldset>
        <p class="hint">It opens as a form: name the boxes, connect them, and place them. Nothing leaves this Mac.</p>
      {:else}
        <label>Analysis<select><option>AI opportunities and risks</option></select></label>
        <p class="hint">Nothing is written until you ask. It takes a minute and is saved as a draft you can edit, keep or discard.</p>
      {/if}
      <div class="btns"><button type="submit" class="btn btn--primary btn--sm" disabled={!ready}>{kind === "analysis" ? "Write it" : kind === "question" ? "Ask" : kind === "text" || kind === "diagram" ? "Add and open it" : "Add"}</button></div>
    </form>
  {/if}
</section>

<style>
  .add { grid-column: span 2; display: grid; gap: 14px; padding: 16px 18px; border: 1px solid var(--accent-ring); border-radius: var(--r-panel); background: var(--accent-softer); min-width: 0; }
  header { display: flex; justify-content: space-between; align-items: center; }
  h2 { margin: 0; font-size: var(--fs-15); font-weight: 600; }
  .kinds { display: grid; grid-template-columns: repeat(auto-fit, minmax(210px, 1fr)); gap: 10px; }
  .k { display: grid; gap: 4px; align-content: start; text-align: left; padding: 12px 14px; border: 1px solid var(--line-strong); border-radius: var(--r-panel); background: var(--bg-1); color: var(--text-1); cursor: pointer; font: inherit; }
  .k:hover { border-color: var(--line-hover); }
  .k.on { border-color: var(--accent); box-shadow: 0 0 0 1px var(--accent); }
  .k:focus-visible { outline: 2px solid var(--accent-ring); outline-offset: 2px; }
  .k b { font-size: var(--fs-13); color: var(--text-0); }
  .kt { font-size: var(--fs-12); line-height: 1.45; }
  .ki { color: var(--text-1); display: grid; }
  .k.on .ki { color: var(--accent); }
  .form { display: grid; gap: 10px; max-width: 640px; }
  label { display: grid; gap: 4px; font-size: var(--fs-12); color: var(--text-1); }
  input[type="text"], select, textarea { padding: 7px 10px; border: 1px solid var(--line-strong); border-radius: var(--r-control); background: var(--bg-1); color: var(--text-0); font: inherit; font-size: var(--fs-13); box-sizing: border-box; width: 100%; }
  .shape { border: 0; margin: 0; padding: 0; display: flex; gap: 16px; flex-wrap: wrap; align-items: center; }
  .shape legend { float: left; margin-right: 12px; padding: 0; font-size: var(--fs-12); color: var(--text-1); }
  label.r { display: inline-flex; flex-direction: row; align-items: center; gap: 6px; font-size: var(--fs-13); color: var(--text-0); }
  .hint { margin: 0; font-size: var(--fs-12); color: var(--text-1); }
</style>
