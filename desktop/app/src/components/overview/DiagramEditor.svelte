<script lang="ts">
  // cg324 — a diagram edited as a FORM, not by dragging: add, rename and remove a box, connect two, move a box between
  // lanes, place an item on the matrix by two numbers, add a source to a box. Save / Cancel / Undo as for a written section.
  import Icon from "../Icon.svelte";
  import CitePicker from "./CitePicker.svelte";
  import DiagramView from "./DiagramView.svelte";
  import type { Draft } from "../../lib/stores/draft.svelte";
  import { addItemTo, addLane, addNode, CAPS, clamp01, connect, disconnect, moveToLane, placeItem, removeItemFrom, removeLane, removeNode, renameNode, type Cite, type Diagram } from "../../lib/workspace";

  let { draft, onsave, onundo, onclose }: { draft: Draft<Diagram>; onsave: (d: Diagram) => Promise<unknown>; onundo: (d: Diagram) => Promise<unknown>; onclose: () => void } = $props();
  const d = $derived(draft.doc);
  const set = (n: Diagram | null, why: string) => (n ? ((draft.doc = n), (draft.error = null)) : (draft.error = why));

  let label = $state("");
  let lane = $state("");
  let from = $state("");
  let to = $state("");
  let elabel = $state("");
  let laneName = $state("");
  let ix = $state(0.5);
  let iy = $state(0.5);
  let citing = $state<{ kind: "node" | "item"; at: number } | null>(null);

  function addBox() {
    if (d.type === "matrix") set(addItemTo(d, label, ix, iy), `A two-by-two can hold at most ${CAPS.items} items, each with a name.`);
    else set(addNode(d, label, lane || undefined), `A diagram can hold at most ${CAPS.nodes} boxes, each with a name.`);
    label = "";
  }
  function link() {
    set(connect(d, from, to, elabel), `Pick two boxes, not already joined (at most ${CAPS.edges} arrows).`);
    elabel = "";
  }
  function cited(c: Cite) {
    if (!citing) return;
    const at = citing.at;
    if (citing.kind === "node") draft.doc = { ...d, nodes: (d.nodes ?? []).map((n, k) => (k === at ? { ...n, source: c } : n)) };
    else draft.doc = { ...d, items: (d.items ?? []).map((n, k) => (k === at ? { ...n, source: c } : n)) };
    citing = null;
  }
  const num = (v: string) => clamp01(parseFloat(v));
  const nodeName = (id: string) => d.nodes?.find((n) => n.id === id)?.label ?? id;
</script>

<div class="de" role="group" aria-label="Edit this diagram" data-testid="diagram-editor">
  <label class="t">Title (optional)<input type="text" value={d.title ?? ""} maxlength="120" oninput={(e) => (draft.doc = { ...d, title: e.currentTarget.value || undefined })} /></label>

  {#if d.type === "swimlane"}
    <fieldset><legend>Lanes</legend>
      {#each d.lanes ?? [] as l (l.id)}
        <div class="row"><input type="text" value={l.label} aria-label="Lane name" maxlength="80" oninput={(e) => (draft.doc = { ...d, lanes: (d.lanes ?? []).map((x) => (x.id === l.id ? { ...x, label: e.currentTarget.value } : x)) })} /><button type="button" class="btn btn--sm btn--ghost" aria-label="Remove the lane {l.label}" onclick={() => set(removeLane(d, l.id), "A swimlane needs at least one lane.")}><Icon name="trash" size={12} /></button></div>
      {/each}
      <div class="row"><input type="text" bind:value={laneName} placeholder="New lane" aria-label="New lane name" /><button type="button" class="btn btn--sm" disabled={!laneName.trim() || (d.lanes?.length ?? 0) >= CAPS.lanes} onclick={() => { set(addLane(d, laneName), `At most ${CAPS.lanes} lanes.`); laneName = ""; }}>Add a lane</button></div>
    </fieldset>
  {/if}

  {#if d.type === "matrix"}
    <fieldset><legend>Axes</legend>
      {#each ["x", "y"] as ax (ax)}
        {@const a = d[ax === "x" ? "x" : "y"]}
        <div class="row ax">
          <b>{ax === "x" ? "Across" : "Up"}</b>
          <input type="text" aria-label="{ax} axis name" value={a?.label ?? ""} maxlength="40" oninput={(e) => (draft.doc = { ...d, [ax]: { ...(a ?? { label: "", low: "", high: "" }), label: e.currentTarget.value } })} />
          <input type="text" aria-label="{ax} axis low end" value={a?.low ?? ""} maxlength="40" oninput={(e) => (draft.doc = { ...d, [ax]: { ...(a ?? { label: "", low: "", high: "" }), low: e.currentTarget.value } })} />
          <input type="text" aria-label="{ax} axis high end" value={a?.high ?? ""} maxlength="40" oninput={(e) => (draft.doc = { ...d, [ax]: { ...(a ?? { label: "", low: "", high: "" }), high: e.currentTarget.value } })} />
        </div>
      {/each}
    </fieldset>
    <fieldset><legend>Items (place each from 0 to 1)</legend>
      {#each d.items ?? [] as it, k (k)}
        <div class="row">
          <input type="text" value={it.label} aria-label="Item {k + 1} name" maxlength="80" oninput={(e) => (draft.doc = { ...d, items: (d.items ?? []).map((x, j) => (j === k ? { ...x, label: e.currentTarget.value } : x)) })} />
          <label class="n">across<input type="number" min="0" max="1" step="0.05" value={it.x} aria-label="Item {k + 1} across" onchange={(e) => (draft.doc = placeItem(d, k, num(e.currentTarget.value), it.y))} /></label>
          <label class="n">up<input type="number" min="0" max="1" step="0.05" value={it.y} aria-label="Item {k + 1} up" onchange={(e) => (draft.doc = placeItem(d, k, it.x, num(e.currentTarget.value)))} /></label>
          <button type="button" class="btn btn--sm btn--ghost" onclick={() => (citing = { kind: "item", at: k })}>{it.source ? "Change source" : "Add a source"}</button>
          <button type="button" class="btn btn--sm btn--ghost" aria-label="Remove {it.label}" onclick={() => (draft.doc = removeItemFrom(d, k))}><Icon name="trash" size={12} /></button>
        </div>
      {/each}
      <div class="row"><input type="text" bind:value={label} placeholder="New item" aria-label="New item name" /><label class="n">across<input type="number" min="0" max="1" step="0.05" bind:value={ix} /></label><label class="n">up<input type="number" min="0" max="1" step="0.05" bind:value={iy} /></label><button type="button" class="btn btn--sm" disabled={!label.trim()} onclick={addBox} data-testid="add-box">Add the item</button></div>
    </fieldset>
  {:else}
    <fieldset><legend>Boxes</legend>
      {#each d.nodes ?? [] as n, k (n.id)}
        <div class="row">
          <input type="text" value={n.label} aria-label="Box {k + 1} name" maxlength="80" oninput={(e) => (draft.doc = renameNode(d, n.id, e.currentTarget.value))} />
          {#if d.type === "swimlane"}
            <select aria-label="Lane of {n.label}" value={n.lane} onchange={(e) => (draft.doc = moveToLane(d, n.id, e.currentTarget.value))}>{#each d.lanes ?? [] as l (l.id)}<option value={l.id}>{l.label}</option>{/each}</select>
          {/if}
          <button type="button" class="btn btn--sm btn--ghost" onclick={() => (citing = { kind: "node", at: k })}>{n.source ? "Change source" : "Add a source"}</button>
          {#if n.source}<button type="button" class="btn btn--sm btn--ghost" aria-label="Take the source off {n.label}" onclick={() => (draft.doc = { ...d, nodes: (d.nodes ?? []).map((x, j) => { if (j !== k) return x; const { source: _s, ...rest } = x; return rest; }) })}><Icon name="x" size={12} /></button>{/if}
          <button type="button" class="btn btn--sm btn--ghost" aria-label="Remove {n.label}" onclick={() => (draft.doc = removeNode(d, n.id))}><Icon name="trash" size={12} /></button>
        </div>
      {/each}
      <div class="row"><input type="text" bind:value={label} placeholder="New box" aria-label="New box name" />
        {#if d.type === "swimlane"}<select bind:value={lane} aria-label="Lane of the new box">{#each d.lanes ?? [] as l (l.id)}<option value={l.id}>{l.label}</option>{/each}</select>{/if}
        <button type="button" class="btn btn--sm" disabled={!label.trim()} onclick={addBox} data-testid="add-box">Add the box</button></div>
    </fieldset>
    <fieldset><legend>Arrows</legend>
      {#each d.edges ?? [] as e, k (k)}
        <div class="row"><span>{nodeName(e.from)} to {nodeName(e.to)}{e.label ? ` (${e.label})` : ""}</span><button type="button" class="btn btn--sm btn--ghost" aria-label="Remove the arrow from {nodeName(e.from)} to {nodeName(e.to)}" onclick={() => (draft.doc = disconnect(d, k))}><Icon name="trash" size={12} /></button></div>
      {/each}
      <div class="row">
        <select bind:value={from} aria-label="From"><option value="">From…</option>{#each d.nodes ?? [] as n (n.id)}<option value={n.id}>{n.label}</option>{/each}</select>
        <select bind:value={to} aria-label="To"><option value="">To…</option>{#each d.nodes ?? [] as n (n.id)}<option value={n.id}>{n.label}</option>{/each}</select>
        <input type="text" bind:value={elabel} placeholder="Label (optional)" aria-label="Arrow label" maxlength="80" />
        <button type="button" class="btn btn--sm" disabled={!from || !to} onclick={link} data-testid="connect">Connect</button>
      </div>
    </fieldset>
  {/if}

  {#if citing}<CitePicker onpick={cited} onclose={() => (citing = null)} />{/if}

  <div class="prev"><span class="faint small">How it looks</span><DiagramView diagram={d} /></div>
  {#if draft.error}<p class="err" role="alert" data-testid="editor-error">{draft.error}</p>{/if}
  <div class="foot">
    <span class="sp"></span>
    {#if draft.canUndo}<button type="button" class="btn btn--sm btn--ghost" disabled={draft.saving} onclick={() => void onundo(draft.doc)} data-testid="undo-save"><Icon name="undo" size={12} />Undo the last save</button>{/if}
    <button type="button" class="btn btn--sm btn--ghost" onclick={() => { draft.cancel(); onclose(); }} data-testid="cancel">Cancel</button>
    <button type="button" class="btn btn--sm btn--primary" disabled={draft.saving} onclick={() => void onsave(draft.doc)} data-testid="save">{draft.saving ? "Saving…" : "Save"}</button>
  </div>
</div>

<style>
  .de { display: grid; gap: 10px; min-width: 0; }
  fieldset { margin: 0; padding: 8px 10px; border: 1px solid var(--line); border-radius: var(--r-control); display: grid; gap: 6px; min-width: 0; }
  legend { font-size: var(--fs-12); font-weight: 600; color: var(--text-2); padding: 0 4px; }
  .row { display: flex; gap: 6px; align-items: center; flex-wrap: wrap; min-width: 0; }
  .row input[type="text"] { flex: 1 1 140px; }
  .n { display: inline-flex; gap: 4px; align-items: center; font-size: var(--fs-12); color: var(--text-1); }
  .n input { width: 70px; }
  .t { display: grid; gap: 3px; font-size: var(--fs-12); color: var(--text-1); }
  input, select { padding: 5px 8px; border: 1px solid var(--line-strong); border-radius: var(--r-control); background: var(--bg-1); color: var(--text-0); font: inherit; font-size: var(--fs-13); box-sizing: border-box; min-width: 0; }
  .ax b { min-width: 52px; font-size: var(--fs-12); }
  .prev { display: grid; gap: 4px; }
  .small { font-size: var(--fs-12); }
  .err { margin: 0; padding: 8px 10px; border: 1px solid var(--danger); border-radius: var(--r-control); font-size: var(--fs-13); }
  .foot { display: flex; gap: 6px; align-items: center; flex-wrap: wrap; }
  .sp { flex: 1 1 auto; }
</style>
