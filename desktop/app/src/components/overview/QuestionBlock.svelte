<script lang="ts">
  // cg171 — "Your question": a question the person typed, answered by the app from the key documents
  // with a checked quote, and kept up to date. Four states: asked (waiting), working, answered (one
  // value, a list or a table) and not stated (the documents do not say). Nothing is guessed.
  import Icon from "../Icon.svelte";
  import FactButton from "./FactButton.svelte";
  import SourceChip from "./SourceChip.svelte";
  import { NOT_STATED, type Answer, type AnswerShape } from "../../lib/overview";
  import type { Block } from "../../lib/overviewLayout";

  interface Props {
    block: Block;
    answer: Answer | null;
    editing: boolean;
    onask: (q: string, shape: AnswerShape) => void;
  }
  let { block, answer, editing, onask }: Props = $props();
  let q = $state("");
  let shape = $state<AnswerShape>("value");
  $effect(() => {
    q = block.question ?? "";
    shape = block.shape ?? "value";
  });
  const st = $derived(answer?.state ?? "asked");
</script>

<div class="qb" data-testid="question-block" data-state={st}>
  {#if editing}
    <form class="ed" onsubmit={(e) => { e.preventDefault(); if (q.trim()) onask(q.trim(), shape); }}>
      <label>Question<input type="text" bind:value={q} /></label>
      <label>Answer as<select bind:value={shape}><option value="value">One value</option><option value="list">A list</option><option value="table">A table</option></select></label>
      <button type="submit" class="btn btn--sm" disabled={!q.trim() || (q.trim() === block.question && shape === block.shape)}>Ask again</button>
    </form>
  {:else}
    <p class="q">{block.question}</p>
  {/if}

  {#if st === "needs_reading"}
    <p class="st" role="status" data-testid="needs-reading"><Icon name="info" size={14} /><span><b>Reading is off.</b> A question is answered by reading the key documents; switch Reading on for this project and it is asked.</span></p>
  {:else if st === "asked"}
    <p class="st" role="status"><Icon name="history" size={14} /><span><b>Asked.</b> The app reads the key documents next.</span></p>
  {:else if st === "working"}
    <p class="st" role="status" aria-live="polite"><span class="spin" aria-hidden="true"></span><span><b>Reading the key documents…</b> It fills in on its own.</span></p>
  {:else if st === "not_stated"}
    <p class="ns" data-testid="not-stated"><b>{NOT_STATED}.</b> <span class="faint">The app checks again when a key document changes.</span></p>
  {:else if answer?.shape === "list" && answer.items}
    <ul class="list" role="list">
      {#each answer.items as it (it.id)}<li><FactButton fact={it} size="line" name={block.question} /><SourceChip source={it.source} /></li>{/each}
    </ul>
  {:else if answer?.shape === "table" && answer.table}
    <div class="wrap">
      <table>
        <caption class="sr">{block.question}</caption>
        <thead><tr>{#each answer.table.columns as c, ki (c + "#" + ki)}<th scope="col">{c}</th>{/each}<th scope="col">Source</th></tr></thead>
        <tbody>
          {#each answer.table.rows as r (r.id)}
            <tr>{#each r.cells as c, i (i)}{#if i === 0}<th scope="row">{c}</th>{:else}<td>{c}</td>{/if}{/each}<td class="s"><SourceChip source={r.source} /></td></tr>
          {/each}
        </tbody>
      </table>
    </div>
  {:else if answer?.value}
    <p class="one"><FactButton fact={answer.value} size="tile" name={block.question} /></p>
    <p class="src"><SourceChip source={answer.value.source} /></p>
  {/if}
</div>

<style>
  .qb { display: grid; gap: 8px; padding: 14px 16px; border: 1px solid var(--line); border-radius: var(--r-panel); background: var(--bg-1); min-width: 0; }
  .q { margin: 0; font-size: var(--fs-13); color: var(--text-1); overflow-wrap: anywhere; }
  .one { margin: 0; font-size: 28px; }
  .src { margin: 0; }
  .st { margin: 0; display: flex; gap: 8px; align-items: center; font-size: var(--fs-13); color: var(--text-1); }
  .st b { color: var(--text-0); font-weight: 600; }
  .ns { margin: 0; font-size: var(--fs-13); color: var(--text-1); }
  .ns b { color: var(--text-0); font-weight: 600; }
  .list { list-style: none; margin: 0; padding: 0; display: grid; gap: 6px; }
  .list li { display: flex; gap: 10px; align-items: baseline; flex-wrap: wrap; }
  .wrap { overflow-x: auto; border: 1px solid var(--line); border-radius: var(--r-control); }
  table { border-collapse: collapse; width: 100%; font-size: var(--fs-13); }
  th, td { padding: 7px 12px; text-align: left; border-bottom: 1px solid var(--line); overflow-wrap: anywhere; }
  thead th { background: var(--bg-2); font-size: var(--fs-12); color: var(--text-1); }
  tbody tr:last-child > * { border-bottom: 0; }
  .ed { display: flex; gap: 8px; align-items: end; flex-wrap: wrap; }
  .ed label { display: grid; gap: 3px; font-size: var(--fs-12); color: var(--text-1); }
  .ed label:first-child { flex: 1 1 260px; }
  input, select { height: 30px; padding: 0 9px; border: 1px solid var(--line-strong); border-radius: var(--r-control); background: var(--bg-1); color: var(--text-0); font: inherit; font-size: var(--fs-13); }
  .spin { flex: none; width: 12px; height: 12px; border-radius: 50%; border: 2px solid var(--line-strong); border-top-color: var(--accent); animation: spin 1.1s linear infinite; }
  @keyframes spin { to { transform: rotate(360deg); } }
  :global([data-reduced-motion="true"]) .spin { animation: none; }
  .sr { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); }
</style>
