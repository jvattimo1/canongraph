<script lang="ts">
  // cg324 — a diagram on the page: drawn from its data, "as of", who made it, a line when a document it cites changed.
  import { untrack } from "svelte";
  import Icon from "../Icon.svelte";
  import DiagramView from "./DiagramView.svelte";
  import DiagramEditor from "./DiagramEditor.svelte";
  import { Draft } from "../../lib/stores/draft.svelte";
  import { overviewStore as S } from "../../lib/stores/overview.svelte";
  import { asOfLine, blankDiagram, byLine, type Diagram } from "../../lib/workspace";
  import type { Block } from "../../lib/overviewLayout";

  let { block }: { block: Block } = $props();
  const data = $derived(S.dataOf<Diagram>(block.id));
  const diagram = $derived<Diagram>(data?.content ?? (block.content as Diagram | undefined) ?? blankDiagram("flow"));
  const draft = new Draft<Diagram>(blankDiagram("flow"));
  let editing = $state(false);

  $effect(() => {
    const d = diagram;
    untrack(() => draft.adopt(d));
  });
  $effect(() => {
    if (S.openEditor === block.id) {
      editing = true;
      S.openEditor = null;
    }
  });
  async function save(d: Diagram) {
    if (await draft.save((v) => S.saveContent(block.id, v))) editing = false;
    return d;
  }
  async function undo(d: Diagram) {
    await draft.undo((v) => S.saveContent(block.id, v));
    return d;
  }
  const empty = $derived(!(diagram.nodes?.length || diagram.items?.length));
  const meta = $derived([asOfLine(data?.as_of ?? block.at), S.directOf(block.id) ? null : byLine(data?.by ?? block.by)].filter(Boolean).join(" · "));
</script>

<div class="db" data-testid="diagram-block">
  {#if editing}
    <DiagramEditor {draft} onsave={save} onundo={undo} onclose={() => (editing = false)} />
  {:else}
    {#if empty}<p class="faint">An empty diagram. Choose Edit to add boxes.</p>{:else}<DiagramView {diagram} />{/if}
    {#if data?.line}<p class="changed" role="status" data-testid="changed-line"><Icon name="alert" size={13} />{data.line}</p>{/if}
    <div class="meta">
      {#if meta}<span class="faint" data-testid="as-of">{meta}</span>{/if}
      <span class="sp"></span>
      {#if draft.canUndo}<button type="button" class="btn btn--sm btn--ghost" onclick={() => void undo(draft.doc)} data-testid="undo-save"><Icon name="undo" size={12} />Undo the last save</button>{/if}
      <button type="button" class="btn btn--sm" onclick={() => (editing = true)} data-testid="edit-diagram"><Icon name="edit" size={12} />Edit</button>
    </div>
  {/if}
</div>

<style>
  .db { display: grid; gap: 8px; min-width: 0; padding: 14px 16px; border: 1px solid var(--line); border-left: 3px solid var(--text-2); border-radius: var(--r-panel); background: var(--bg-1); }
  .meta { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; font-size: var(--fs-12); }
  .sp { flex: 1 1 auto; }
  .changed { margin: 0; display: flex; gap: 6px; align-items: center; font-size: var(--fs-12); color: var(--warn); }
</style>
