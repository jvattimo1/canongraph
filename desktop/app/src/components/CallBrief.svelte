<script lang="ts">
  // cg317 — "Before this call". Two uses of one page: on the Calls screen a small form (pick the people the project's
  // calls name, or type a name) that shows the brief and offers "Copy as text"; and, with `names` given (the people
  // a recording was started with), the one line "Brief for this call" in the recording card, which opens the same
  // page. Made by the engine from stored material only: no model, nothing leaves this Mac. Every line says which
  // call and minute, or which document, it comes from; the call opens from it. No notification, no timer.
  import { untrack } from "svelte";
  import { BRIEF_SECTIONS, briefApi, briefOffered, briefSections, chosenNames, figureLine, itemNote, lastCallLine, noCallLines, openMinute, type BriefPage, type KnownPerson } from "../lib/brief";
  import { errorMessage } from "../lib/errors";

  interface Props {
    /** a recording's people: the form is left out, the brief is one offered line */
    names?: string[] | null;
    project?: string | null;
    onopen?: (callId: string) => void;
    onclose?: () => void;
  }
  let { names = null, project = null, onopen, onclose }: Props = $props();

  const fixed = $derived(briefOffered(names));
  let known = $state<KnownPerson[]>([]);
  let picked = $state<string[]>([]);
  let typed = $state("");
  let page = $state<BriefPage | null>(null);
  let busy = $state(false);
  let err = $state<string | null>(null);
  let copied = $state(false);
  let shown = $state(false);

  const who = $derived(fixed ? (names ?? []) : chosenNames(picked, typed));

  // a different set of people (the form was edited, the calendar's invitees changed): the page shown is no longer theirs
  $effect(() => {
    void who.join("|");
    untrack(() => {
      if (fixed) {
        shown = false;
        page = null;
      }
    });
  });

  $effect(() => {
    if (fixed) return;
    void project;
    untrack(() => {
      briefApi.people(project).then((r) => (known = r.people)).catch(() => (known = []));
    });
  });

  async function show() {
    if (!who.length || busy) return;
    busy = true;
    err = null;
    copied = false;
    try {
      page = await briefApi.get(who, project);
      shown = true;
    } catch (e) {
      err = errorMessage(e);
    } finally {
      busy = false;
    }
  }

  function toggle(n: string) {
    picked = picked.includes(n) ? picked.filter((x) => x !== n) : [...picked, n];
  }

  async function copy() {
    if (!page) return;
    try {
      await navigator.clipboard.writeText(page.text);
      copied = true;
    } catch {
      err = "Copying was refused. Select the text on the page and copy it by hand.";
    }
  }

  const sections = $derived(briefSections(page));
</script>

{#snippet cite(c: { id: string; title: string; date: string }, ts: string | null, text: string)}
  <span class="cite faint small">{text}{#if openMinute(ts) || onopen}{" "}<button type="button" class="min" data-testid="brief-open" onclick={() => onopen?.(c.id)} aria-label={`Open the call ${c.title}${openMinute(ts) ? ` (cited at ${ts})` : ""}`}>{openMinute(ts) ?? "open"}</button>{/if}</span>
{/snippet}

{#if fixed}
  <div class="line" data-testid="brief-line">
    {#if !shown}
      <button type="button" class="btn btn--sm" data-testid="brief-for-call" disabled={busy} onclick={() => void show()}>Brief for this call</button>
      <span class="faint small">{(names ?? []).join(", ")}</span>
    {/if}
    {#if err}<span class="err small" role="alert">{err}</span>{/if}
  </div>
{:else}
  <section class="brief form" aria-label="Prepare for a call" data-testid="brief-form">
    <header class="hd">
      <h2>Prepare for a call</h2>
      <button type="button" class="btn btn--sm" onclick={() => onclose?.()} data-testid="brief-close">Close</button>
    </header>
    <p class="faint small">Who is on it? Made from your calls, summaries and documents on this Mac; nothing is sent anywhere.</p>
    {#if known.length}
      <div class="chips" role="group" aria-label="People in this project's calls" data-testid="brief-people">
        {#each known.slice(0, 40) as p, ki (p.name + "#" + ki)}
          <button type="button" class="chip" class:on={picked.includes(p.name)} aria-pressed={picked.includes(p.name)} data-testid="brief-person" onclick={() => toggle(p.name)}>{p.name} <span class="faint">{p.calls}</span></button>
        {/each}
      </div>
    {/if}
    <label class="small">Or type a name
      <input class="input" placeholder="Hazel Birchfield, Rowan Fernley" bind:value={typed} maxlength="400" data-testid="brief-typed" onkeydown={(e) => { if (e.key === "Enter") void show(); }} />
    </label>
    <div class="row">
      <button type="button" class="btn btn--primary btn--sm" data-testid="brief-show" disabled={!who.length || busy} onclick={() => void show()}>{busy ? "Reading…" : "Show the brief"}</button>
    </div>
    {#if err}<p class="err small" role="alert">{err}</p>{/if}
  </section>
{/if}

{#if shown && page}
  <section class="brief page" aria-label="Before this call" data-testid="brief-page">
    <header class="hd">
      <h2>Before this call <span class="faint small">{page.with.join(", ")}</span></h2>
      <span class="btns">
        <button type="button" class="btn btn--sm" data-testid="brief-copy" onclick={() => void copy()}>{copied ? "Copied" : "Copy as text"}</button>
        {#if fixed}<button type="button" class="btn btn--sm" onclick={() => (shown = false)}>Hide</button>{/if}
      </span>
    </header>
    <p class="last" data-testid="brief-last">{lastCallLine(page)}</p>
    {#each noCallLines(page) as l, ki (l + "#" + ki)}<p class="faint small" data-testid="brief-nocall">{l}</p>{/each}
    {#each sections as s (s.key)}
      <div class="blk" data-testid={`brief-${s.key}`}>
        <h3>{BRIEF_SECTIONS.find((x) => x.key === s.key)?.label} <span class="faint small">{s.count}</span></h3>
        <ul>
          {#if s.key === "open_items"}
            {#each page.open_items as i, k (k)}<li><span class="t">{#if i.owner}<b class="owner">{i.owner}</b>{" "}{/if}{i.text}{#if itemNote(i)}{" "}<span class="faint small">{itemNote(i)}</span>{/if}</span>{@render cite(i.call, i.ts, i.cite)}</li>{/each}
          {:else if s.key === "waiting_on_us"}
            {#each page.waiting_on_us as i, k (k)}<li><span class="t">{#if i.owner}<b class="owner">{i.owner}</b>{" "}{/if}{i.text}{#if itemNote(i)}{" "}<span class="faint small">{itemNote(i)}</span>{/if}</span>{@render cite(i.call, i.ts, i.cite)}</li>{/each}
          {:else if s.key === "questions"}
            {#each page.questions as x, k (k)}<li><span class="t">{x.text}</span>{@render cite(x.call, x.ts, x.cite)}</li>{/each}
          {:else}
            {#each page.contradicted as f, k (k)}<li><span class="t">{figureLine(f)}</span>{@render cite(f.call, f.ts, f.cite)}</li>{/each}
          {/if}
        </ul>
      </div>
    {/each}
    {#if page.last_call && !sections.length}<p class="faint small" data-testid="brief-nothing">Nothing is open from those calls.</p>{/if}
  </section>
{/if}

<style>
  .brief { border: 1px solid var(--line); border-radius: var(--r-panel); background: var(--bg-1); padding: 14px 16px; display: grid; gap: 10px; }
  .hd { display: flex; gap: 10px; align-items: baseline; justify-content: space-between; flex-wrap: wrap; }
  .hd h2 { margin: 0; font-size: var(--fs-14, 14px); color: var(--text-0); display: flex; gap: 8px; align-items: baseline; flex-wrap: wrap; }
  .btns, .row { display: flex; gap: 8px; align-items: center; }
  .chips { display: flex; gap: 6px; flex-wrap: wrap; }
  .chip { border: 1px solid var(--line); background: var(--bg-2); border-radius: 999px; padding: 3px 10px; font: inherit; font-size: var(--fs-12); color: var(--text-1); cursor: pointer; }
  .chip.on { border-color: var(--accent); color: var(--text-0); }
  .line { display: flex; gap: 10px; align-items: baseline; flex-wrap: wrap; }
  .last { margin: 0; color: var(--text-0); font-size: var(--fs-13); font-weight: 600; }
  .blk { display: grid; gap: 6px; }
  .blk h3 { margin: 0; font-size: var(--fs-12); font-weight: 600; color: var(--text-0); display: flex; gap: 8px; align-items: baseline; }
  .blk ul { list-style: none; margin: 0; padding: 0; display: grid; gap: 6px; }
  .blk li { display: flex; gap: 10px; align-items: baseline; justify-content: space-between; font-size: var(--fs-13); line-height: 1.5; color: var(--text-1); }
  .t { min-width: 0; overflow-wrap: anywhere; }
  .owner { font-weight: 600; color: var(--text-0); }
  .cite { flex: none; text-align: right; max-width: 45%; overflow-wrap: anywhere; }
  .min { border: 0; background: transparent; padding: 0; font: inherit; font-size: var(--fs-11, 11px); font-family: var(--mono, monospace); color: var(--accent); cursor: pointer; }
  .err { color: var(--danger); margin: 0; }
  .small { font-size: 12px; }
  .faint { color: var(--text-2); }
</style>
