<script lang="ts">
  // Templates (cg70; one path since 25 Dec 2026): give a finished sample, choose the project, see what
  // the project has for it, and hand the job to your AI app. Laid out like Calls: the samples on the
  // left, the chosen one's steps on the right, and under them what was made from the open project.
  // The library is YOURS (a copy kept outside every project). Engine text is only ever shown as text.
  import { tick, untrack } from "svelte";
  import Icon from "../components/Icon.svelte";
  import Empty from "../components/Empty.svelte";
  import SampleParts from "../components/templates/SampleParts.svelte";
  import CreateStep from "../components/templates/CreateStep.svelte";
  import MadeList from "../components/templates/MadeList.svelte";
  import SampleDetails from "../components/templates/SampleDetails.svelte";
  import { templatesStore as T } from "../lib/stores/templates.svelte";
  import { makeStore as M } from "../lib/stores/make.svelte";
  import { memory } from "../lib/stores/memory.svelte";
  import { ui } from "../lib/stores/ui.svelte";
  import { kindIcon, kindLabel } from "../lib/templates";

  $effect(() => {
    untrack(() => T.start());
    return () => T.stop();
  });

  // a sample was chosen, removed, or the open project changed: look it up (again)
  $effect(() => {
    const name = T.selected;
    const project = memory.active;
    untrack(() => {
      if (name !== M.sample) void M.start(name);
      else if (name && (!M.look || M.look.project !== project) && M.status !== "loading") void M.again();
      else if (name && M.status === "loading") void M.again();
    });
  });

  let madeAt = $state<HTMLElement | null>(null);
  let stepsAt = $state<HTMLElement | null>(null);
  // #/templates/outputs (an older address, still linked to) shows the files that were made
  $effect(() => {
    if (ui.route.screen === "templates" && ui.route.param === "outputs" && T.outputsStatus === "loaded" && madeAt) madeAt.scrollIntoView({ block: "start" });
  });

  async function choose(name: string) {
    T.pick(name);
    await tick();
    // one column: the steps are below the list
    if (stepsAt && window.matchMedia("(max-width: 860px)").matches) stepsAt.scrollIntoView({ block: "start" });
  }

  /** a question that appears takes the keyboard to its safe answer */
  const takeFocus = (el: HTMLElement) => el.querySelector("button")?.focus();

  const sel = $derived(T.templates.find((t) => t.name === T.selected) ?? null);
  const projects = $derived(memory.memories.filter((m) => m.status !== "closed" || m.name === memory.active).map((m) => m.name));
  const none = $derived(T.status === "loaded" && !T.templates.length && !T.queue.length);
</script>

<div class="tpl">
  <aside class="list" aria-label="Samples">
    <div class="list-head">
      <h1>Templates</h1>
      {#if T.supported !== false}
        <button type="button" class="btn btn--sm" data-testid="add-sample" onclick={() => void T.choose()}><Icon name="plus" size={12} /> Add a file</button>
      {/if}
    </div>
    {#if T.templates.length}<p class="step"><span class="no">1</span> Choose a sample</p>{/if}
    {#if T.addError}<p class="err" role="alert">{T.addError}</p>{/if}
    {#if T.queue.length}
      <ul class="adds" data-testid="add-queue" aria-label="Files being added">
        {#each T.queue as it (it.id)}
          <li class="add-row {it.state}" data-state={it.state}>
            <span class="add-ic">
              {#if it.state === "adding"}<span class="spinner"></span>{:else if it.state === "added"}<Icon name="check" size={13} />{:else}<Icon name="alert" size={13} />{/if}
            </span>
            <span class="add-name truncate" title={it.name}>{it.name}</span>
            <span class="add-state" role={it.state === "failed" ? "alert" : "status"}>
              {#if it.state === "adding"}Adding… this can take a minute{:else if it.state === "added"}Added{:else}Could not add: {it.reason}{/if}
            </span>
            {#if it.state !== "adding"}
              <span class="add-btns">
                {#if it.state === "failed"}<button type="button" class="link" onclick={() => void T.retryAdd(it.id)}>Try again</button>{/if}
                <button type="button" class="link" aria-label="Dismiss {it.name}" onclick={() => T.dismissAdd(it.id)}>Dismiss</button>
              </span>
            {/if}
          </li>
        {/each}
      </ul>
    {/if}
    {#if T.status === "error"}
      <p class="err" role="alert">Your samples could not be loaded. {T.error}</p>
      <button type="button" class="btn btn--sm fit" onclick={() => void T.load()}>Try again</button>
    {:else if (T.status === "loading" || T.status === "idle") && !T.templates.length}
      <div class="sk">{#each [0, 1, 2] as i (i)}<span class="skeleton" style="height:48px"></span>{/each}</div>
    {:else if none}
      <p class="faint small">No samples yet.</p>
    {/if}
    {#if T.templates.length}
      <ul class="rows">
        {#each T.templates as t, i (t.name + "#" + i)}
          <li>
            <button type="button" class="row" class:on={T.selected === t.name} aria-pressed={T.selected === t.name} data-testid="sample-row" onclick={() => void choose(t.name)}>
              <span class="r-ic"><Icon name={kindIcon(t.kind)} size={15} /></span>
              <span class="r-body">
                <span class="r-name truncate" title={t.name}>{t.name}</span>
                <span class="r-meta faint truncate" title={t.description || undefined}>{[kindLabel(t.kind), t.sample ? "invented example" : "", t.description].filter(Boolean).join(" · ")}</span>
              </span>
            </button>
          </li>
        {/each}
      </ul>
      <p class="faint small">A finished deck, memo or workbook works as it is. Drop one anywhere on this page. A copy is kept on this Mac, outside every project.</p>
      {#if T.samplesMissing.length}<button type="button" class="link fit" disabled={T.installingSamples} onclick={() => void T.installSamples()}>Add the invented examples</button>{/if}
    {/if}
  </aside>

  <div class="view" aria-label="Make a file" role="region" bind:this={stepsAt}>
    {#if T.supported === false || !M.supported}
      <p class="say" role="status">This version of the CanonGraph engine cannot do this yet. Restart CanonGraph, or update it.</p>
    {:else if none}
      <Empty icon="layers" title="Start from something finished">
        Add a deck, memo or workbook you are proud of. Your AI app makes a new one like it, with what your project knows and a source for every figure.
        {#snippet actions()}
          <button type="button" class="btn btn--primary" onclick={() => void T.choose()}><Icon name="upload" size={13} /> Add a file</button>
          <button type="button" class="btn" disabled={T.installingSamples} onclick={() => void T.installSamples()}>{#if T.installingSamples}<span class="spinner"></span>{/if} Try invented examples</button>
        {/snippet}
      </Empty>
    {:else if sel}
      <header class="head">
        <h2>{sel.name}</h2>
        {#if T.confirmRemove !== sel.name}
          <button type="button" class="btn btn--sm btn--ghost" onclick={() => (T.confirmRemove = sel.name)}>Remove</button>
        {/if}
      </header>
      {#if T.confirmRemove === sel.name}
        <div class="confirm" role="alertdialog" tabindex="-1" aria-label="Remove {sel.name}" use:takeFocus onkeydown={(e) => { if (e.key === "Escape") T.confirmRemove = null; }}>
          <span>Remove “{sel.name}” from your samples? Files already made from it stay where they are.</span>
          <span class="c-btns">
            <button type="button" class="btn btn--sm" onclick={() => (T.confirmRemove = null)}>Keep it</button>
            <button type="button" class="btn btn--sm btn--danger" disabled={T.removing} onclick={() => void T.remove(sel.name)}>Remove</button>
          </span>
        </div>
      {/if}

      <section class="part" aria-labelledby="t-project">
        <h2 class="step" id="t-project"><span class="no">2</span> Choose the project</h2>
        <div class="proj">
          <span class="pick"><select class="input" aria-labelledby="t-project" data-testid="make-project" value={memory.switching ?? memory.active} disabled={!!memory.switching || !!M.busy} onchange={(e) => void memory.switchMemory(e.currentTarget.value)}>
            {#each projects as p, i (p + "#" + i)}<option value={p}>{p}</option>{/each}
          </select><Icon name="chevron-down" size={14} /></span>
          <span class="faint small" aria-live="polite">{memory.switching ? `Opening ${memory.switching}…` : "Choosing another project opens it in CanonGraph."}</span>
        </div>
        {#if memory.switchError}<p class="err" role="alert">{memory.switchError}</p>{/if}
      </section>

      <section class="part" aria-labelledby="t-parts" aria-busy={M.status === "loading"}>
        <h2 class="step" id="t-parts"><span class="no">3</span> What will be filled</h2>
        {#if M.status === "error"}
          <p class="err" role="alert">CanonGraph could not compare this sample with the project. {(M.lookError ?? "").replace(/^\p{Ll}/u, (c) => c.toUpperCase())}</p>
          <button type="button" class="btn btn--sm fit" onclick={() => void M.again()}>Try again</button>
        {:else if !M.look}
          <div class="sk" data-testid="look-loading">{#each [0, 1, 2] as i (i)}<span class="skeleton" style="height:28px"></span>{/each}</div>
        {:else}
          <SampleParts />
        {/if}
      </section>

      <section class="part" aria-labelledby="t-create">
        <h2 class="step" id="t-create"><span class="no">4</span> Create</h2>
        <CreateStep />
      </section>
      <div class="part">{#key sel.name}<SampleDetails />{/key}</div>
    {:else if T.templates.length}
      <p class="faint say" data-testid="pick-hint">Choose a sample on the left. You will see what your project has for it before anything is made.</p>
    {/if}

    {#if T.supported !== false && (!none || T.outputs.length)}
      <section class="part made" aria-labelledby="t-made" bind:this={madeAt} data-testid="made">
        <h2 id="t-made">Made from this project</h2>
        <MadeList onagain={(n) => void choose(n)} />
      </section>
    {/if}
  </div>
</div>

<style>
  .tpl { position: absolute; inset: 0; display: grid; grid-template-columns: minmax(260px, 340px) minmax(0, 1fr); }
  .list { border-right: 1px solid var(--line); padding: 20px 14px; display: grid; gap: 10px; align-content: start; overflow: auto; min-width: 0; }
  .list-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap; }
  h1 { font-size: var(--fs-20, 20px); font-weight: 600; letter-spacing: -0.02em; margin: 0; }
  .view { overflow: auto; padding: 24px 32px 60px; display: grid; gap: 28px; align-content: start; grid-auto-rows: max-content; min-width: 0; }
  .view > * { width: 100%; max-width: 820px; min-width: 0; }
  .head { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
  h2 { margin: 0; font-size: var(--fs-15); font-weight: 600; letter-spacing: -0.01em; color: var(--text-0); overflow-wrap: anywhere; }
  .head h2 { font-size: var(--fs-18); }
  .step { margin: 0; display: flex; align-items: center; gap: 8px; font-size: var(--fs-13); font-weight: 600; color: var(--text-0); }
  h2.step { font-size: var(--fs-15); }
  .no { flex: none; width: 20px; height: 20px; border-radius: 50%; display: grid; place-items: center; font-size: 11px; font-weight: 600; color: var(--text-1); border: 1px solid var(--line-strong); }
  .part { display: grid; gap: 12px; min-width: 0; }
  .made:first-child { border-top: 0; padding-top: 0; }
  .made:not(:first-child) { border-top: 1px solid var(--line); padding-top: 24px; scroll-margin-top: 12px; }
  .proj { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 12px; }
  .pick { position: relative; display: inline-flex; max-width: 100%; }
  .pick select { width: auto; max-width: 100%; min-width: 220px; padding-right: 32px; appearance: none; }
  .pick :global(svg) { position: absolute; right: 10px; top: 50%; translate: 0 -50%; pointer-events: none; color: var(--text-2); }
  .rows { list-style: none; margin: 0; padding: 0; display: grid; gap: 4px; }
  .row { display: flex; gap: 10px; width: 100%; text-align: left; padding: 9px 10px; border-radius: calc(9px * var(--radius-scale)); border: 1px solid transparent; background: transparent; color: var(--text-1); cursor: pointer; min-width: 0; }
  .row:hover { background: var(--bg-1); }
  .row.on { background: var(--bg-2); border-color: var(--line); }
  .r-ic { flex: none; padding-top: 2px; color: var(--text-2); }
  .r-body { display: grid; gap: 2px; min-width: 0; flex: 1; }
  .r-name { font-size: var(--fs-13); font-weight: 600; color: var(--text-0); }
  .r-meta { font-size: var(--fs-12); }
  .small { margin: 0; font-size: var(--fs-12); line-height: 1.5; }
  .say { margin: 0; font-size: var(--fs-13); line-height: 1.55; max-width: 60ch; }
  .err { margin: 0; color: var(--danger); font-size: var(--fs-12); line-height: 1.5; white-space: pre-line; overflow-wrap: anywhere; }
  .fit { justify-self: start; }
  .link { padding: 0; font: inherit; font-size: var(--fs-12); color: var(--accent); text-decoration: underline dotted; text-underline-offset: 2px; }
  .sk { display: grid; gap: 8px; }
  .adds { list-style: none; margin: 0; padding: 0; display: grid; gap: 6px; }
  .add-row { display: grid; grid-template-columns: auto minmax(0, 1fr); gap: 2px 8px; align-items: center; padding: 8px 10px; border: 1px solid var(--line); border-radius: var(--r-panel); background: var(--bg-1); font-size: var(--fs-12); min-width: 0; }
  .add-row.failed { border-color: var(--danger); }
  .add-ic { display: grid; place-items: center; color: var(--text-2); }
  .add-row.added .add-ic { color: var(--ok); }
  .add-row.failed .add-ic, .add-row.failed .add-state { color: var(--danger); }
  .add-name { font-weight: 600; color: var(--text-0); }
  .add-state, .add-btns { grid-column: 2; overflow-wrap: anywhere; line-height: 1.45; }
  .add-state { color: var(--text-2); }
  .add-btns { display: flex; gap: 12px; }
  .confirm { display: flex; gap: 12px; align-items: center; justify-content: space-between; flex-wrap: wrap; padding: 10px 12px; border: 1px solid var(--danger); border-radius: var(--r-panel); font-size: var(--fs-12); }
  .c-btns { display: inline-flex; gap: 6px; }
  @media (max-width: 860px) {
    .tpl { grid-template-columns: minmax(0, 1fr); align-content: start; overflow: auto; }
    .list { border-right: 0; border-bottom: 1px solid var(--line); overflow: visible; padding: 16px; }
    .view { overflow: visible; padding: 20px 16px 48px; }
  }
</style>
