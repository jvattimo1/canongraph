<script lang="ts">
  // "Send to" for the open panel (cg144): a menu of file formats. Each item writes the file through
  // the engine (which runs the panel fresh and puts the file in the project's outputs folder), then
  // the row below says "Saved <file>" with Open and Show in Finder (the outputs route the Templates
  // screen already uses). Disabled, with a plain reason and a Refresh offer, when the panel is out of
  // date or cannot be drawn. Keyboard: Enter/Space/ArrowDown opens, arrows move, Escape closes and
  // gives the focus back to the button.
  import { tick } from "svelte";
  import Icon from "../Icon.svelte";
  import { panelsStore as P } from "../../lib/stores/panels.svelte";
  import { EXPORT_FORMATS, savedLine, sendToState, type ExportFormat } from "../../lib/panels";

  let { title }: { title: string } = $props();

  let open = $state(false);
  let btn = $state<HTMLButtonElement | null>(null);
  let menu = $state<HTMLElement | null>(null);

  const st = $derived(sendToState(P.run, P.runStatus === "loading", P.sending));

  const items = () => Array.from(menu?.querySelectorAll<HTMLButtonElement>('[role="menuitem"]:not([disabled])') ?? []);

  async function show() {
    open = true;
    await tick();
    items()[0]?.focus();
  }
  function hide(focusBack = true) {
    open = false;
    if (focusBack) btn?.focus();
  }
  function onBtnKey(e: KeyboardEvent) {
    if (e.key === "ArrowDown" && !open) {
      e.preventDefault();
      void show();
    }
  }
  function onMenuKey(e: KeyboardEvent) {
    const list = items();
    const i = list.indexOf(document.activeElement as HTMLButtonElement);
    if (e.key === "Escape") {
      e.preventDefault();
      hide();
    } else if (e.key === "ArrowDown") {
      e.preventDefault();
      list[(i + 1) % list.length]?.focus();
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      list[(i - 1 + list.length) % list.length]?.focus();
    } else if (e.key === "Home") {
      e.preventDefault();
      list[0]?.focus();
    } else if (e.key === "End") {
      e.preventDefault();
      list[list.length - 1]?.focus();
    } else if (e.key === "Tab") {
      hide(false);
    }
  }
  function onFocusOut(e: FocusEvent) {
    const next = e.relatedTarget as Node | null;
    if (open && next && !menu?.contains(next) && next !== btn) open = false;
  }
  async function send(f: ExportFormat) {
    if (!P.selected) return;
    hide();
    await P.sendTo(P.selected, f);
  }
  async function refresh() {
    hide();
    await P.refresh();
  }
</script>

<div class="send" onfocusout={onFocusOut}>
  <button
    type="button"
    class="btn btn--sm"
    bind:this={btn}
    aria-haspopup="menu"
    aria-expanded={open}
    aria-label="Send {title} to a file"
    data-testid="send-to"
    onclick={() => (open ? hide(false) : void show())}
    onkeydown={onBtnKey}
  >
    <Icon name="download" size={13} /> Send to
  </button>
  {#if open}
    <div class="menu" role="menu" aria-label="Send to" bind:this={menu} tabindex="-1" onkeydown={onMenuKey} data-testid="send-to-menu">
      {#if !st.enabled}
        <p class="why" role="status" data-testid="send-to-reason">{st.reason}</p>
        {#if st.refresh}
          <button type="button" role="menuitem" class="item" onclick={refresh} data-testid="send-to-refresh"><Icon name="refresh" size={13} /> Refresh now</button>
        {/if}
      {/if}
      {#each EXPORT_FORMATS as f (f.id)}
        <button type="button" role="menuitem" class="item" disabled={!st.enabled} aria-disabled={!st.enabled} onclick={() => void send(f.id)} data-testid="send-to-{f.id}">
          <b>{f.label}</b><span class="hint">{f.hint}</span>
        </button>
      {/each}
    </div>
  {/if}
</div>
{#if P.sending}
  <p class="line faint" role="status">Writing the file…</p>
{:else if P.sent}
  <p class="line" role="status" data-testid="send-to-saved">
    <span>{savedLine(P.sent)}</span>
    <button type="button" class="btn btn--sm btn--ghost" onclick={() => void P.openSent(false)}>Open</button>
    <button type="button" class="btn btn--sm btn--ghost" onclick={() => void P.openSent(true)}>Show in Finder</button>
  </p>
{:else if P.sendError}
  <p class="line err" role="alert" data-testid="send-to-error">{P.sendError}</p>
{/if}

<style>
  .send { position: relative; display: inline-block; }
  .menu { position: absolute; right: 0; top: calc(100% + 4px); z-index: 20; min-width: 260px; display: grid; gap: 2px; padding: 6px; border: 1px solid var(--line); border-radius: var(--r-panel); background: var(--bg-1); box-shadow: var(--shadow-3); }
  .why { margin: 4px 6px 6px; font-size: var(--fs-12); color: var(--text-1); max-width: 300px; }
  .item { display: grid; gap: 1px; text-align: left; padding: 8px 10px; border: 0; border-radius: calc(8px * var(--radius-scale)); background: transparent; color: var(--text-0); cursor: pointer; font-size: var(--fs-13); }
  .item:hover:not([disabled]), .item:focus-visible { background: var(--bg-2); outline: none; }
  .item:focus-visible { box-shadow: 0 0 0 2px var(--accent-ring); }
  .item[disabled] { color: var(--text-3); cursor: not-allowed; }
  .hint { font-size: var(--fs-12); color: var(--text-1); }
  .item[disabled] .hint { color: var(--text-3); }
  .line { flex-basis: 100%; margin: 0; font-size: var(--fs-12); display: flex; flex-wrap: wrap; gap: 6px; align-items: center; overflow-wrap: anywhere; }
  .err { color: var(--danger); }
</style>
