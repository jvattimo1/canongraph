<script lang="ts">
  // cg188 — the project's timeline: the person's own dates, in order. What the documents state is
  // only offered underneath (closed), to accept or dismiss; it is never on the timeline until taken.
  import { tick } from "svelte";
  import Icon from "../Icon.svelte";
  import RowMenu from "../RowMenu.svelte";
  import SourceChip from "./SourceChip.svelte";
  import { overviewStore as S } from "../../lib/stores/overview.svelte";
  import { dateText, nextDateId, parseDateInput, sortDates, whenText, type DateSuggestion, type KeyDate } from "../../lib/overview";

  let { dates, suggestions = [], reading = "on" }: { dates: KeyDate[]; suggestions?: DateSuggestion[]; reading?: "on" | "off" } = $props();

  const sorted = $derived(sortDates(dates));
  const next = $derived(nextDateId(dates));
  const offered = $derived(reading === "on" ? suggestions : []);

  let date = $state("");
  let label = $state("");
  let note = $state("");
  let error = $state<string | null>(null);
  let busy = $state(false);
  let dateField: HTMLInputElement | undefined = $state();
  // cg380: the form opens when asked for; closing it gives the focus back to the button
  let adding = $state(false);
  let addBtn: HTMLButtonElement | undefined = $state();
  async function openAdd() {
    adding = true;
    await tick();
    dateField?.focus();
  }
  async function closeAdd() {
    adding = false;
    error = null;
    date = label = note = "";
    await tick();
    addBtn?.focus();
  }
  const menuId = (id: string) => `date-more-${id}`;
  const focusSoon = (find: () => HTMLElement | null | undefined) => void tick().then(() => find()?.focus());
  const toMenu = (id: string) => focusSoon(() => document.getElementById(menuId(id)) ?? addBtn);
  const escape = (fn: () => void) => (e: KeyboardEvent) => {
    if (e.key !== "Escape") return;
    e.preventDefault();
    fn();
  };

  let editing = $state<string | null>(null);
  let eDate = $state("");
  let eLabel = $state("");
  let eNote = $state("");
  let eError = $state<string | null>(null);
  let editField: HTMLInputElement | undefined = $state();
  let keepBtn: HTMLButtonElement | undefined = $state();
  let removing = $state<string | null>(null);
  let sugError = $state<string | null>(null);

  async function add(e: Event) {
    e.preventDefault();
    if (busy) return;
    const p = parseDateInput(date);
    if (!p.ok) return void (error = p.error);
    if (!label.trim()) return void (error = "Say in a few words what happens that day.");
    busy = true;
    error = null;
    const r = await S.addDate({ date: p.value, label: label.trim(), note: note.trim() || undefined });
    busy = false;
    if (r) return void (error = r);
    await closeAdd();
  }

  function stopEdit(id: string) {
    editing = null;
    toMenu(id);
  }
  function askRemove(id: string) {
    removing = id;
    focusSoon(() => keepBtn);
  }
  function keep(id: string) {
    removing = null;
    toMenu(id);
  }

  function startEdit(d: KeyDate) {
    editing = d.id;
    removing = null;
    eDate = d.date;
    eLabel = d.label;
    eNote = d.note;
    eError = null;
    focusSoon(() => editField);
  }

  async function saveEdit(e: Event) {
    e.preventDefault();
    const p = parseDateInput(eDate);
    if (!p.ok) return void (eError = p.error);
    if (!eLabel.trim()) return void (eError = "Say in a few words what happens that day.");
    const id = editing!;
    const r = await S.editDate(id, { date: p.value, label: eLabel.trim(), note: eNote.trim() || null });
    if (r) return void (eError = r);
    stopEdit(id);
  }

  async function remove(d: KeyDate) {
    removing = null;
    await S.removeDate(d.id);
    focusSoon(() => addBtn);
  }

  async function act(s: DateSuggestion, accept: boolean) {
    sugError = (await (accept ? S.acceptDate(s) : S.dismissDate(s))) ?? null;
  }

  const pending = (d: KeyDate) => d.id.startsWith("pending:");
</script>

<div class="tl" data-testid="timeline">
  {#if sorted.length === 0}
    <p class="empty" data-testid="timeline-empty">Build the timeline of this project: add the dates that matter.</p>
  {:else}
    <ol class="dates" role="list">
      {#each sorted as d (d.id)}
        <li class="d" class:past={d.state === "past"} class:next={d.id === next} data-testid="key-date" data-state={d.state} data-next={d.id === next}>
          {#if editing === d.id}
            <!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
            <form class="edit" onsubmit={saveEdit} onkeydown={escape(() => stopEdit(d.id))} aria-label="Edit {d.label}">
              <label>Date <input type="text" bind:this={editField} bind:value={eDate} placeholder="2027-03-31, 2027-03 or 2027" autocomplete="off" /></label>
              <label>Label <input type="text" bind:value={eLabel} maxlength="120" autocomplete="off" /></label>
              <label>Note <input type="text" bind:value={eNote} maxlength="500" autocomplete="off" /></label>
              {#if eError}<p class="err" role="alert">{eError}</p>{/if}
              <span class="row"><button type="submit" class="btn btn--sm">Save</button><button type="button" class="btn btn--ghost btn--sm" onclick={() => stopEdit(d.id)}>Cancel</button></span>
            </form>
          {:else}
            <time class="when" datetime={d.date}>{dateText(d.date)}</time>
            <span class="what"><span class="l1"><span class="lab" title={d.label}>{d.label}</span>{#if d.id === next && whenText(d)}<span class="badge" data-testid="next-badge">{whenText(d)}</span>{/if}</span>{#if d.note}<span class="nt">{d.note}</span>{/if}</span>
            {#if !pending(d) && removing !== d.id}<span class="mr"><RowMenu name={d.label} id={menuId(d.id)} items={[{ label: "Edit", run: () => startEdit(d) }, { label: "Remove", run: () => askRemove(d.id) }]} /></span>{/if}
            {#if d.source || removing === d.id}
              <span class="meta">
                {#if d.source}<SourceChip source={d.source} />{/if}
                {#if removing === d.id}
                  <!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
                  <span class="ask" role="group" aria-label="Remove {d.label}?" onkeydown={escape(() => keep(d.id))}>Remove this date?
                    <button type="button" class="btn btn--sm" onclick={() => void remove(d)}>Remove</button>
                    <button type="button" class="btn btn--ghost btn--sm" bind:this={keepBtn} onclick={() => keep(d.id)}>Keep</button></span>
                {/if}
              </span>
            {/if}
          {/if}
        </li>
      {/each}
    </ol>
  {/if}

  {#if adding}
  <!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
  <form class="add" onsubmit={add} onkeydown={escape(() => void closeAdd())} aria-label="Add a date" data-testid="add-date">
    <label>Date <input bind:this={dateField} type="text" bind:value={date} placeholder="2027-03-31, 2027-03 or 2027" autocomplete="off" /></label>
    <label class="grow">Label <input type="text" bind:value={label} maxlength="120" placeholder="What happens" autocomplete="off" /></label>
    <label class="grow">Note (optional) <input type="text" bind:value={note} maxlength="500" autocomplete="off" /></label>
    <span class="row"><button type="submit" class="btn btn--sm btn--primary" disabled={busy}>Add</button><button type="button" class="btn btn--ghost btn--sm" onclick={() => void closeAdd()}>Cancel</button></span>
    {#if error}<p class="err" role="alert" data-testid="add-error">{error}</p>{/if}
  </form>
  {:else}
    <div><button type="button" class="btn btn--sm" bind:this={addBtn} onclick={() => void openAdd()} data-testid="add-date-open"><Icon name="plus" size={12} />Add a date</button></div>
  {/if}

  {#if offered.length > 0}
    <details class="found" data-testid="date-suggestions">
      <summary>{offered.length} {offered.length === 1 ? "date" : "dates"} found in the documents</summary>
      <ul role="list">
        {#each offered as s (s.sid)}
          <li class="s" data-testid="date-suggestion">
            <time class="when" datetime={s.date}>{dateText(s.date)}</time>
            <span class="what">{s.label}</span>
            <span class="meta"><SourceChip source={s.source} />
              <button type="button" class="btn btn--sm" aria-label="Accept {s.label}" onclick={() => void act(s, true)}>Accept</button>
              <button type="button" class="btn btn--ghost btn--sm" aria-label="Dismiss {s.label}" onclick={() => void act(s, false)}>Dismiss</button></span>
          </li>
        {/each}
      </ul>
      {#if sugError}<p class="err" role="alert">{sugError}</p>{/if}
    </details>
  {/if}
</div>

<style>
  .tl { display: flex; flex-direction: column; gap: 10px; }
  .empty { margin: 0; font-size: var(--fs-13); color: var(--text-1); }
  .dates, .found ul { list-style: none; margin: 0; padding: 0; border: 1px solid var(--line); border-radius: var(--r-panel); background: var(--bg-1); }
  .dates { position: relative; }
  .d, .s { position: relative; display: grid; grid-template-columns: 92px minmax(0, 1fr) auto; gap: 3px 10px; align-items: start; padding: 9px 12px; border-bottom: 1px solid var(--line); }
  .d:last-child, .s:last-child { border-bottom: 0; }
  .d { border-left: 3px solid var(--line-strong); }
  .d.next { border-left-color: var(--accent); }
  .d.past .when, .d.past .what { color: var(--text-2); }
  .when { font-size: var(--fs-13); font-weight: 600; font-variant-numeric: tabular-nums; color: var(--text-0); white-space: nowrap; }
  .what { font-size: var(--fs-13); color: var(--text-1); overflow-wrap: anywhere; display: flex; flex-direction: column; gap: 2px; }
  .nt { font-size: var(--fs-12); color: var(--text-2); white-space: pre-wrap; }
  .badge { white-space: nowrap; font-size: var(--fs-12); font-weight: 600; color: var(--accent-text, var(--text-0)); background: var(--accent-soft, var(--bg-2)); border-radius: var(--r-small); padding: 1px 7px; }
  .l1 { display: flex; flex-wrap: wrap; gap: 2px 8px; align-items: baseline; }
  .lab { color: var(--text-0); }
  .d.past .lab { color: var(--text-2); }
  .mr { grid-column: 3; margin: -4px -4px -4px 0; }
  .meta { grid-column: 2; display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }
  .ask { font-size: var(--fs-12); display: inline-flex; gap: 6px; align-items: center; }
  .edit { grid-column: 1 / -1; display: flex; flex-direction: column; gap: 6px; }
  .row { display: flex; gap: 6px; }
  label { display: flex; flex-direction: column; gap: 2px; font-size: var(--fs-12); color: var(--text-1); }
  input { padding: 5px 8px; border: 1px solid var(--line-strong); border-radius: var(--r-control); background: var(--bg-1); color: var(--text-0); font: inherit; font-size: var(--fs-13); min-width: 0; box-sizing: border-box; }
  .add { display: flex; flex-wrap: wrap; gap: 8px; align-items: flex-end; }
  .add .grow { flex: 1 1 140px; }
  .add label:first-child { flex: 0 1 190px; }
  .err { flex-basis: 100%; margin: 0; font-size: var(--fs-12); color: var(--danger-text, var(--text-0)); }
  .found summary { cursor: pointer; font-size: var(--fs-13); color: var(--text-1); padding: 4px 0; }
  .found ul { margin-top: 6px; }
  .found .s .meta { grid-column: 2; }
</style>
