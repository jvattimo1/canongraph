<script lang="ts">
  // cg380 — the quiet menu at the end of a row: "More for <the row>". Enter, Space or the down arrow opens it on its
  // first item, the arrows, Home and End move, Escape or a click elsewhere closes it; the focus goes back to the button.
  import { tick } from "svelte";
  import { menuStep, type MenuItem } from "../lib/rowMenu";

  let { name, items, id }: { name: string; items: MenuItem[]; id?: string } = $props();
  let open = $state(false);
  let up = $state(false);
  let wrap = $state<HTMLElement | null>(null);
  let btn = $state<HTMLButtonElement | null>(null);
  let menu = $state<HTMLElement | null>(null);

  const all = () => Array.from(menu?.querySelectorAll<HTMLButtonElement>('[role="menuitem"]') ?? []);

  async function show() {
    // near the bottom of the window the menu opens upwards
    up = !!btn && window.innerHeight - btn.getBoundingClientRect().bottom < items.length * 32 + 24;
    open = true;
    await tick();
    all()[0]?.focus();
  }
  function hide(back = true) {
    open = false;
    if (back) btn?.focus();
  }
  function pick(a: MenuItem) {
    hide();
    a.run();
  }
  function btnKey(e: KeyboardEvent) {
    if (e.key !== "ArrowDown" || open) return;
    e.preventDefault();
    void show();
  }
  function menuKey(e: KeyboardEvent) {
    if (e.key === "Escape") {
      e.preventDefault();
      e.stopPropagation();
      return hide();
    }
    if (e.key === "Tab") return hide();
    const list = all();
    const to = menuStep(e.key, list.indexOf(document.activeElement as HTMLButtonElement), list.length);
    if (to == null) return;
    e.preventDefault();
    list[to].focus();
  }
  function outside(e: PointerEvent) {
    if (open && !wrap?.contains(e.target as Node)) hide(false);
  }
</script>

<svelte:window onpointerdown={outside} />

<span class="rm" bind:this={wrap}>
  <button
    type="button"
    class="more"
    {id}
    bind:this={btn}
    aria-label="More for {name}"
    aria-haspopup="menu"
    aria-expanded={open}
    title="More"
    onclick={() => (open ? hide() : void show())}
    onkeydown={btnKey}
    data-testid="row-menu"
  ><span class="d"></span><span class="d"></span><span class="d"></span></button>
  {#if open}
    <ul class="menu" class:up role="menu" aria-label="More for {name}" bind:this={menu} tabindex="-1" onkeydown={menuKey}>
      {#each items as a, i (a.label + "#" + i)}
        <li role="none"><button type="button" role="menuitem" tabindex="-1" onclick={() => pick(a)}>{a.label}</button></li>
      {/each}
    </ul>
  {/if}
</span>

<style>
  .rm { position: relative; display: inline-flex; flex: none; }
  .more { display: inline-flex; align-items: center; justify-content: center; gap: 3px; width: 28px; height: 28px; border: 0; border-radius: var(--r-control); background: transparent; color: var(--text-2); cursor: pointer; }
  .more:hover, .more[aria-expanded="true"] { background: var(--bg-3); color: var(--text-0); }
  .more:focus-visible { outline: 2px solid var(--accent-ring); outline-offset: 1px; }
  .d { width: 3px; height: 3px; border-radius: 50%; background: currentColor; }
  .menu { position: absolute; z-index: 30; top: calc(100% + 4px); right: 0; min-width: 160px; margin: 0; padding: 4px; list-style: none; border: 1px solid var(--line-strong); border-radius: var(--r-panel); background: var(--bg-2); box-shadow: var(--shadow-2); }
  .menu.up { top: auto; bottom: calc(100% + 4px); }
  .menu button { width: 100%; padding: 6px 10px; border: 0; border-radius: var(--r-small); background: transparent; color: var(--text-0); font: inherit; font-size: var(--fs-13); text-align: left; white-space: nowrap; cursor: pointer; }
  .menu button:hover, .menu button:focus-visible { background: var(--bg-3); outline: none; }
  .menu button:focus-visible { box-shadow: inset 0 0 0 2px var(--accent-ring); }
</style>
