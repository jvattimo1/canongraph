<script lang="ts">
  // cg201 — "About: <company>" beside the project name: the company the project is about. The
  // person can change it (the name and other names the documents use); "Use the documents' answer"
  // goes back to automatic. A change is applied behind, and the page says "Updating…".
  import { tick } from "svelte";
  import Icon from "../Icon.svelte";
  import { overviewStore as S } from "../../lib/stores/overview.svelte";
  import { aboutLabel, parseSubject, type Subject } from "../../lib/overview";
  import { NOTE_UPDATING } from "../../lib/calm";
  let { subject }: { subject: Subject | null | undefined } = $props();
  let open = $state(false);
  let name = $state("");
  let others = $state("");
  let error = $state<string | null>(null);
  let busy = $state(false);
  let field = $state<HTMLInputElement | null>(null);

  async function start() {
    name = subject?.name ?? "";
    others = (subject?.names ?? []).slice(1).join(", ");
    error = null;
    open = true;
    await tick();
    field?.focus();
  }
  async function save(e: Event) {
    e.preventDefault();
    if (busy) return;
    const p = parseSubject(name, others);
    if (!p.ok) {
      error = p.error;
      return;
    }
    busy = true;
    const err = await S.setSubject({ name: p.name, aliases: p.aliases });
    busy = false;
    if (err) error = err;
    else open = false;
  }
  async function automatic() {
    if (busy) return;
    busy = true;
    const err = await S.setSubject(null);
    busy = false;
    if (err) error = err;
    else open = false;
  }
</script>

<div class="about" data-testid="about">
  {#if subject}
    <span class="lbl" data-testid="about-label" title={subject.by === "you" ? "You said so" : subject.source ? `From ${subject.source}` : "From the documents"}>{aboutLabel(subject)}</span>
  {/if}
  {#if !open}
    <button type="button" class="chg" onclick={() => void start()} data-testid="about-change">{subject ? "Change" : "Say which company this is about"}</button>
  {/if}
  {#if S.aboutPending}<span class="upd" role="status" data-testid="about-updating">{NOTE_UPDATING}</span>{/if}
  {#if open}
    <form class="form" onsubmit={save} data-testid="about-form">
      <label for="about-name">Company</label>
      <input id="about-name" type="text" bind:this={field} bind:value={name} maxlength="120" autocomplete="off" />
      <label for="about-others">Other names the documents use (separate with commas)</label>
      <input id="about-others" type="text" bind:value={others} autocomplete="off" />
      {#if error}<p class="err" role="alert">{error}</p>{/if}
      <div class="btns">
        <button type="submit" class="btn btn--sm btn--primary" disabled={busy}>Save</button>
        <button type="button" class="btn btn--sm btn--ghost" onclick={() => (open = false)}>Cancel</button>
        {#if subject?.by === "you"}<button type="button" class="btn btn--sm btn--ghost" disabled={busy} onclick={() => void automatic()} data-testid="about-auto"><Icon name="undo" size={12} />Use the documents' answer</button>{/if}
      </div>
    </form>
  {/if}
</div>

<style>
  .about { display: flex; flex-wrap: wrap; align-items: baseline; gap: 4px 10px; font-size: var(--fs-12); color: var(--text-1); }
  .lbl { font-weight: 500; color: var(--text-1); }
  .chg { all: unset; cursor: pointer; color: var(--text-2); border-bottom: 1px dashed var(--text-2); font-size: var(--fs-12); }
  .chg:hover { color: var(--accent); }
  .chg:focus-visible { outline: 2px solid var(--accent-ring); outline-offset: 2px; }
  .upd { color: var(--text-2); font-style: italic; }
  .form { display: grid; gap: 6px; width: min(420px, 100%); padding: 10px 12px; border: 1px solid var(--line); border-radius: var(--r-panel); background: var(--bg-1); }
  .form label { font-size: var(--fs-12); color: var(--text-1); }
  .err { margin: 0; color: var(--danger-text, var(--text-0)); }
  .btns { display: flex; flex-wrap: wrap; gap: 6px; }
</style>
