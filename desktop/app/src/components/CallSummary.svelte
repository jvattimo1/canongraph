<script lang="ts">
  // cg211/cg279 — the summary a person reads, as meeting notes: what the call was in a line, then Key
  // takeaways (a built-in summary: its highlights), then Action items (a checklist the person ticks, with owners and real dates), Context, the Topics in the order of
  // the conversation, Positions agreed (each with its reason), Open questions. A summary written another
  // way (the built-in rules, an older one, another platform's) keeps its own sections after those.
  // Every line keeps its minute, at the END of the line as a small link that opens the transcript there.
  // Bold marks in a written summary are shown as text styling, never as markup.
  import { recorder } from "../lib/stores/recorder.svelte";
  import { clearPoll, pollTimeout } from "../lib/visibleTimer";
  import { LAYOUTS, boldParts, recApi, showContextNotice, writeButton, writeOutcomeText, type CallSummary, type LayoutKey } from "../lib/recorder";
  import { DOCUMENTS_COLUMN, FIGURE_COLUMNS, SINCE_CHOICES, WRITING_LINE, hasDocumentsColumn, leadBlock, restBlock, actionProgress, cutLine, figureRow, listApi, shareText, sinceGroups, sinceHeading, sinceNote, viewEmpty, withSinceMark, type SinceMark, type SummaryView } from "../lib/calllist";
  import { errorMessage } from "../lib/errors";

  interface Props {
    docId: string;
    /** the project the call is filed in when it is not the open one */
    project?: string | null;
    onjump: (ts: string) => void;
  }
  let { docId, project = null, onjump }: Props = $props();

  let data = $state<CallSummary | null>(null);
  // cg337: "Copy as email": the engine builds the text (so AI apps and this page agree); this only copies it
  let emailNote = $state("");
  async function copyEmail() {
    const t = data?.email_text ?? "";
    if (!t) return;
    try {
      await navigator.clipboard.writeText(t);
      emailNote = "Copied. Paste it into a new email.";
    } catch {
      emailNote = "The clipboard refused. Nothing was copied.";
    }
  }
  let err = $state<string | null>(null);
  let layout = $state<LayoutKey | "">("");
  let timer: ReturnType<typeof setTimeout> | null = null;
  /** cg281: the person's own "write it again" in progress (until its ending is known), and how the last one ended */
  let pending = $state<"rules" | "claude" | null>(null);
  let outcome = $state<{ ok: boolean; text: string } | null>(null);

  async function load(id: string, quiet = false) {
    clearPoll(timer);
    try {
      const r = await recApi.summary(id, project);
      if (id !== docId) return;
      data = r;
      err = null;
      if (!layout && r.summary) layout = r.summary.layout;
      if (!r.running && pending) finishWrite(r);
      if (r.running) timer = pollTimeout(() => void load(id, true), 3000);
    } catch (e) {
      if (id === docId && !quiet) err = errorMessage(e);
      // cg285: a poll that failed while a write ran (the engine restarted, a time-out) ends the write: the
      // controls come back and the person is told the ending is not known
      if (id === docId && quiet && pending) finishWrite(null);
    }
  }
  $effect(() => {
    const id = docId;
    void project;
    data = null;
    layout = "";
    pending = null;
    outcome = null;
    emailNote = "";
    void load(id);
    return () => {
      clearPoll(timer);
    };
  });

  const v = $derived<SummaryView | null>(data?.view ?? null);
  // cg279: the engine says who writes THIS call's summary (the one app-wide choice; the call's own project may say no model)
  const w = $derived(data?.writer ?? null);
  const button = $derived(writeButton(data));
  const lead = $derived(v ? leadBlock(v) : null);
  const rest = $derived(v ? restBlock(v) : null);
  const progress = $derived(v ? actionProgress(v.action_items) : { done: 0, total: 0 });
  const writing = $derived(!!data?.running);
  // cg308: a summary cut before the end of a long call says so at the top, in one plain line
  const cut = $derived(v ? cutLine(v.cut, !!w?.will_send && !w?.choose) : null);

  function finishWrite(r: CallSummary | null) {
    pending = null;
    outcome = writeOutcomeText(r?.last, w?.label ?? "the model");
  }

  async function redo(engine: "rules" | "claude") {
    err = null;
    outcome = null;
    pending = engine;
    try {
      const r = await recApi.summarize(docId, (layout || null) as LayoutKey | null, engine, project);
      if (r.running) {
        data = { ...(data ?? r), running: true };
        timer = pollTimeout(() => void load(docId, true), 2500);
      } else {
        await load(docId);
        if (pending) finishWrite({ ...(data ?? r), last: r.last ?? data?.last });
      }
    } catch (e) {
      pending = null;
      err = errorMessage(e);
    }
  }

  /** "Continue": the person has read the provider's disclosure; agree to it once, then write the summary. */
  async function cont() {
    const d = w?.disclosure;
    if (!d) return;
    err = null;
    try {
      await recorder.saveSettings({ summary_writer: d.provider, agreed: d.version });
      await redo("claude");
    } catch (e) {
      err = errorMessage(e);
    }
  }

  /** cg312 "Continue" on the new wording: agree to it once; from then on the project's names go with a filed call
   *  when Reading is on there. The summary shown stays as it is. */
  async function contContext() {
    const d = w?.context_notice;
    if (!d) return;
    err = null;
    try {
      await recorder.saveSettings({ summary_writer: d.provider, agreed: d.version });
      await load(docId);
    } catch (e) {
      err = errorMessage(e);
    }
  }

  /** "Use built-in instead": no model writes any summary (the one choice, for the whole app). */
  async function builtIn() {
    err = null;
    try {
      await recorder.saveSettings({ summary_writer: "rules" });
      await load(docId);
    } catch (e) {
      err = errorMessage(e);
    }
  }

  const since = $derived(v?.since_last ?? null);
  const sinceBy = $derived(sinceGroups(since));

  /** cg317: the person sets (or clears) the status of an item of the earlier call: shown at once, kept by the
   *  engine, put back if it could not be kept. Their choice wins over the code's. */
  async function setSince(itemId: string, value: string) {
    const cur = data?.view?.since_last;
    if (!data?.view || !cur) return;
    const mark = (value || null) as SinceMark | null;
    const before = cur;
    data = { ...data, view: { ...data.view, since_last: withSinceMark(cur, itemId, mark) } };
    try {
      await listApi.markSince(cur.call.id, itemId, mark, project);
    } catch (e) {
      if (data?.view) data = { ...data, view: { ...data.view, since_last: before } };
      err = errorMessage(e);
    }
  }

  /** Tick or untick an action item: shown at once, kept by the engine, put back if it could not be kept. */
  async function tick(id: string, done: boolean) {
    const cur = data?.view;
    if (!cur) return;
    const set = (d: boolean) => {
      if (data?.view) data = { ...data, view: { ...data.view, action_items: data.view.action_items.map((a) => (a.id === id ? { ...a, done: d } : a)) } };
    };
    set(done);
    try {
      await listApi.tick(docId, id, done, project);
    } catch (e) {
      set(!done);
      err = errorMessage(e);
    }
  }
</script>

{#snippet text(t: string | null | undefined)}{#each boldParts(t) as r, i (i)}{#if r.bold}<b class="term">{r.text}</b>{:else}{r.text}{/if}{/each}{/snippet}
{#snippet min(m: string | null | undefined)}{#if m}<button type="button" class="min" onclick={() => onjump(m)} aria-label={`Open the transcript at ${m}`}>{m}</button>{/if}{/snippet}

<section class="sum" aria-label="Summary" data-testid="call-summary" aria-busy={!data}>
  {#if err}<p class="err small" role="alert">{err}</p>{/if}
  {#if !data}
    <div class="sk" data-testid="summary-skeleton"><span class="skeleton" style="height:44px"></span><span class="skeleton" style="height:96px"></span></div>
  {:else if v}
    {#if cut}<p class="note small" data-testid="summary-cut">{cut}</p>{/if}
    <div class="what" data-testid="summary-what">
      {#each v.what.lines as ln, i (i)}<p class:lead={i === 0}>{ln}</p>{/each}
    </div>
    <p class="by faint small" data-testid="summary-by">{v.written_by}</p>
    {#if writing || pending}<p class="note small" data-testid="summary-writing">{WRITING_LINE}</p>{/if}
    {#if v.note && !writing && !pending}<p class="note small" data-testid="summary-note">{v.note}</p>{/if}
    {#if v.partial}<p class="note small" data-testid="summary-partial">{v.partial}. What came before is not in this transcript.</p>{/if}

    {#if lead}
      <div class="blk" data-testid="sum-takeaways">
        <h3>{lead.title}</h3>
        <ul class="bul" data-testid={lead.highlights ? "summary-said" : "summary-takeaways"}>
          {#each lead.items as h, i (i)}
            <li><span class="t">{@render text(h.text)}</span>{@render min(h.minute)}</li>
          {/each}
        </ul>
      </div>
    {/if}

    {#if since && sinceBy.length}
      <div class="blk since" data-testid="sum-since">
        <h3>{sinceHeading(since)}</h3>
        {#each sinceBy as g (g.key)}
          <div class="grp" data-testid={`since-${g.key}`}>
            <b class="gh">{g.label}</b>
            <ul>
              {#each g.items as i (i.id)}
                <li class:dim={g.key === "done" || g.key === "dropped"}>
                  <span class="t">{#if i.owner}<b class="owner">{i.owner}</b>{" "}{/if}{@render text(i.text)}{#if sinceNote(i)}{" "}<span class="faint small" class:late={i.overdue} data-testid="since-note">{sinceNote(i)}</span>{/if}</span>
                  <span class="ctl">
                    {#if !i.mark && !i.ticked}{@render min(i.ts)}{/if}
                    <select class="input sm" aria-label={`Status of: ${i.text}`} data-testid="since-mark" data-item={i.id} value={i.mark ?? ""} onchange={(e) => void setSince(i.id, (e.currentTarget as HTMLSelectElement).value)}>
                      {#each SINCE_CHOICES as c, ki (c.value + "#" + ki)}<option value={c.value}>{c.label}</option>{/each}
                    </select>
                  </span>
                </li>
              {/each}
            </ul>
          </div>
        {/each}
      </div>
    {/if}

    {#if w?.choose && w.disclosure && !writing}
      <div class="choose" data-testid="summary-choose">
        <b>{w.disclosure.label} would write this summary</b>
        <p class="small" data-testid="summary-disclosure">{w.disclosure.text}</p>
        <div class="row">
          <button type="button" class="btn btn--primary btn--sm" data-testid="summary-continue" onclick={() => void cont()}>Continue</button>
          <button type="button" class="btn btn--sm" data-testid="summary-builtin" onclick={() => void builtIn()}>Use built-in instead</button>
        </div>
      </div>
    {/if}

    {#if showContextNotice(w, writing) && w?.context_notice}
      <div class="choose" data-testid="summary-context-notice">
        <b>What {w.context_notice.label} receives has changed</b>
        <p class="small" data-testid="summary-context-disclosure">{w.context_notice.text}</p>
        <p class="small faint">Until you continue, summaries are written as before, without the project's names.</p>
        <div class="row">
          <button type="button" class="btn btn--primary btn--sm" data-testid="summary-context-continue" onclick={() => void contContext()}>Continue</button>
          <button type="button" class="btn btn--sm" data-testid="summary-context-builtin" onclick={() => void builtIn()}>Use built-in instead</button>
        </div>
      </div>
    {/if}

    {#if v.action_items.length}
      <div class="blk" data-testid="sum-actions">
        <h3>Action items <span class="faint small">{progress.done} of {progress.total} done</span></h3>
        <ul class="checks">
          {#each v.action_items as a (a.id)}
            <li class:done={a.done}>
              <label>
                <input type="checkbox" checked={a.done} data-testid="action-tick" data-item={a.id} onchange={(e) => void tick(a.id, (e.currentTarget as HTMLInputElement).checked)} />
                <span class="t">{#if a.owner}<b class="owner">{a.owner}</b>{" "}{/if}{@render text(a.text)}{#if a.due}{" "}<span class="faint due" data-testid="action-due" title={a.due_said ? `Said on the call: ${a.due_said}` : undefined}>by {a.due}</span>{/if}</span>
              </label>
              {@render min(a.minute)}
            </li>
          {/each}
        </ul>
      </div>
    {/if}

    {#if v.figures.length}
      <div class="blk" data-testid="sum-figures">
        <h3>Figures said</h3>
        <table class="figs">
          <thead><tr>{#each FIGURE_COLUMNS as c (c)}<th scope="col">{c}</th>{/each}{#if hasDocumentsColumn(v.figures)}<th scope="col" data-testid="documents-say-head">{DOCUMENTS_COLUMN}</th>{/if}</tr></thead>
          <tbody>
            {#each v.figures.map(figureRow) as f, i (i)}
              <tr data-testid="figure-row"><td>{f.who}</td><td>{f.what}</td><td class="val">{f.value}</td><td>{f.period}</td><td class="mn">{@render min(f.minute)}</td>{#if hasDocumentsColumn(v.figures)}<td class="docs" data-testid="documents-say">{f.documents ?? "—"}</td>{/if}</tr>
            {/each}
          </tbody>
        </table>
      </div>
    {/if}

    {#if rest}
      <div class="blk" data-testid="sum-context">
        <h3>{rest.title}</h3>
        <ul class="bul" data-testid="summary-said">
          {#each rest.items as h, i (i)}
            <li><span class="t">{@render text(h.text)}</span>{@render min(h.minute)}</li>
          {/each}
        </ul>
      </div>
    {/if}

    {#if v.topics.length}
      <div class="blk" data-testid="sum-topics">
        <h3>Topics</h3>
        {#each v.topics as t, i (i)}
          <div class="topic">
            <b>{t.heading}</b>
            <ul class="bul">
              {#each t.points as p, j (j)}
                <li><span class="t">{@render text(p.text)}</span>{@render min(p.minute)}</li>
              {/each}
            </ul>
          </div>
        {/each}
      </div>
    {/if}

    {#if v.positions.length}
      <div class="blk" data-testid="sum-positions">
        <h3>Positions agreed</h3>
        <ul class="bul">
          {#each v.positions as p, i (i)}
            <li><span class="t"><b class="owner">{p.label}:</b> {@render text(p.text)}</span>{@render min(p.minute)}</li>
          {/each}
        </ul>
      </div>
    {/if}

    {#if v.decisions.length}
      <div class="blk" data-testid="sum-decisions">
        <h3>Decisions</h3>
        <ul class="bul">
          {#each v.decisions as it, i (i)}
            <li><span class="t">{it.text}</span>{@render min(it.minute)}</li>
          {/each}
        </ul>
      </div>
    {/if}

    {#if v.open_questions.length}
      <div class="blk" data-testid="sum-questions">
        <h3>Open questions</h3>
        <ul class="bul">
          {#each v.open_questions as it, i (i)}
            <li><span class="t">{@render text(it.text)}</span>{@render min(it.minute)}</li>
          {/each}
        </ul>
      </div>
    {/if}

    {#if v.attendees.length}
      <div class="blk" data-testid="sum-attendees">
        <h3>Attendees</h3>
        <ul class="att">
          {#each v.attendees as a, ai (`${ai}:${a.name}`)}
            <li><span class="t">{a.name}{#if a.org}{" "}<span class="faint">· {a.org}</span>{/if}</span>{#if a.share != null}<span class="share faint" title="Share of the talking time">{shareText(a.share)}</span>{/if}</li>
          {/each}
        </ul>
      </div>
    {/if}

    {#if viewEmpty(v) && !v.what.lines.length}<p class="faint small">Nothing to summarize yet.</p>{/if}

    <div class="redo" data-testid="summary-controls">
      <select class="input sm" bind:value={layout} aria-label="Summary layout">
        {#each LAYOUTS as l (l.key)}<option value={l.key}>{l.label}</option>{/each}
      </select>
      {#if button}
        <button type="button" class="btn btn--sm" data-testid="summary-write" disabled={writing || !!pending} onclick={() => void redo("claude")}>{button}</button>
      {/if}
      {#if data?.email_text}
        <button type="button" class="btn btn--sm" data-testid="summary-copy-email" onclick={() => void copyEmail()}>Copy as email</button>
      {/if}
    </div>
    {#if emailNote}<p class="faint small" role="status" data-testid="summary-email-note">{emailNote}</p>{/if}
    {#if outcome && !writing && !pending}<p class="small" class:err={!outcome.ok} role="status" data-testid="summary-outcome">{outcome.text}</p>{/if}
    {#if w && (w.code === "project-off" || w.code === "sample" || w.waits) && w.note}<p class="faint small" data-testid="summary-memory-off">{w.note}</p>{/if}
    {#if w && w.code === "built-in"}<p class="faint small" data-testid="summary-built-in">Summaries are written by the built-in rules; choose a model in Settings › Calls.</p>{/if}
  {/if}
</section>

<style>
  .sum { border: 1px solid var(--line); border-radius: var(--r-panel); background: var(--bg-1); padding: 16px 18px; display: grid; gap: 14px; min-height: 180px; align-content: start; }
  .sk { display: grid; gap: 10px; }
  .what p { margin: 0; line-height: 1.5; color: var(--text-1); font-size: var(--fs-13); }
  .what p.lead { color: var(--text-0); font-size: var(--fs-15, 15px); font-weight: 600; margin-bottom: 4px; }
  .term { font-weight: 600; color: var(--text-0); }
  .owner { font-weight: 600; color: var(--text-0); }
  .choose { display: grid; gap: 8px; border: 1px solid var(--line); border-radius: 8px; padding: 10px 12px; background: var(--bg-2); }
  .choose p { margin: 0; line-height: 1.5; color: var(--text-1); }
  .row { display: flex; gap: 8px; }
  .by { margin: -6px 0 0; }
  .note { margin: 0; color: var(--text-1); background: var(--bg-2); border-radius: 6px; padding: 6px 8px; }
  .blk { display: grid; gap: 6px; }
  .blk h3 { margin: 0; font-size: var(--fs-12); font-weight: 600; color: var(--text-0); display: flex; gap: 8px; align-items: baseline; }
  .blk ul { list-style: none; margin: 0; padding: 0; display: grid; gap: 6px; }
  .blk li { display: flex; gap: 10px; align-items: baseline; justify-content: space-between; font-size: var(--fs-13); line-height: 1.5; color: var(--text-1); }
  .t { min-width: 0; overflow-wrap: anywhere; }
  .bul li::before { content: "•"; flex: none; color: var(--text-2); }
  .bul li .t { flex: 1; }
  .checks label { display: flex; gap: 8px; align-items: baseline; cursor: pointer; min-width: 0; }
  .checks input { flex: none; margin: 0; transform: translateY(2px); }
  .checks li.done .t { color: var(--text-2); text-decoration: line-through; }
  .min { flex: none; border: 0; background: transparent; padding: 0; font: inherit; font-size: var(--fs-11, 11px); font-family: var(--mono, monospace); color: var(--accent); cursor: pointer; }
  .topic { display: grid; gap: 4px; margin-top: 2px; }
  .topic > b { font-size: var(--fs-13); color: var(--text-0); }
  .figs { border-collapse: collapse; width: 100%; font-size: var(--fs-12); line-height: 1.4; }
  .figs th { text-align: left; font-weight: 600; color: var(--text-2); padding: 0 10px 4px 0; }
  .figs td { color: var(--text-1); padding: 3px 10px 3px 0; vertical-align: baseline; overflow-wrap: anywhere; border-top: 1px solid var(--line); }
  .figs td.val { color: var(--text-0); font-weight: 600; white-space: nowrap; }
  .figs td.mn { text-align: right; white-space: nowrap; padding-right: 0; }
  .figs td.docs { color: var(--text-2); font-style: italic; }
  .since .grp { display: grid; gap: 4px; }
  .since .gh { font-size: var(--fs-12); color: var(--text-2); }
  .since li.dim .t { color: var(--text-2); }
  .since .ctl { display: flex; gap: 8px; align-items: baseline; flex: none; }
  .since .ctl select { width: auto; max-width: 110px; }
  .late { color: var(--danger); }
  .att li { justify-content: space-between; }
  .share { font-size: var(--fs-12); flex: none; }
  .redo { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; border-top: 1px solid var(--line); padding-top: 10px; }
  .redo select { width: auto; max-width: 220px; }
  .err { color: var(--danger); margin: 0; }
  .small { font-size: 12px; }
  .faint { color: var(--text-2); }
</style>
