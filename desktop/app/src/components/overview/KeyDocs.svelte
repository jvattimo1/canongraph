<script lang="ts">
  // cg171 — key documents: what each covers in one line, open it, pin or unpin it.
  import { tick } from "svelte";
  import Icon from "../Icon.svelte";
  import RowMenu from "../RowMenu.svelte";
  import { overviewStore as S } from "../../lib/stores/overview.svelte";
  import { ui } from "../../lib/stores/ui.svelte";
  import { library } from "../../lib/stores/library.svelte";
  import { docShort, NAME_MAX, type KeyDocument } from "../../lib/overview";
  let { docs }: { docs: KeyDocument[] } = $props();
  // cg201: "About another company" asks the company's name (prefilled with the document's own answer)
  let asking = $state<string | null>(null);
  let company = $state("");
  let error = $state<string | null>(null);
  let field = $state<HTMLInputElement | null>(null);
  const menuId = (d: KeyDocument) => `kd-more-${d.doc_id}`;
  /** the form goes; the focus is back on the row's menu (or, when the row left, nowhere) */
  async function close(d: KeyDocument) {
    asking = null;
    await tick();
    document.getElementById(menuId(d))?.focus();
  }
  async function ask(d: KeyDocument) {
    asking = d.doc_id;
    company = d.company ?? "";
    error = null;
    await tick();
    field?.focus();
  }
  async function send(e: Event, d: KeyDocument) {
    e.preventDefault();
    const n = company.replace(/\s+/g, " ").trim();
    if (n.length > NAME_MAX) {
      error = `A company name can be at most ${NAME_MAX} characters.`;
      return;
    }
    const err = await S.markAbout(d.doc_id, "other", n || null);
    if (err) error = err;
    else await close(d);
  }
  function open(d: KeyDocument) {
    ui.go("library", d.doc_id);
    void library.openDetail(d.doc_id);
  }
</script>

<ul class="docs" role="list">
  {#each docs as d, ki (d.doc_id + "#" + ki)}
    <li class="doc" data-testid="key-doc" data-pinned={d.pinned}>
      <span class="ic" aria-hidden="true"><Icon name="file" size={15} /></span>
      <span class="tx">
        <button type="button" class="nm" onclick={() => open(d)} title={d.name}>{docShort(d.name)}</button>
        <span class="cv" title={d.covers}>{d.covers}</span>
        {#if d.coverage}<span class="cov" data-testid="key-doc-coverage">{d.coverage}</span>{/if}
      </span>
      <button type="button" class="pin btn btn--ghost btn--sm" class:on={d.pinned} title={d.pinned ? "Unpin" : "Pin"} aria-pressed={d.pinned} aria-label="{d.pinned ? 'Unpin' : 'Pin'} {docShort(d.name)}" onclick={() => void S.pin(d.doc_id, !d.pinned)}>
        <Icon name="pin" size={13} />{#if d.pinned}Pinned{/if}
      </button>
      <RowMenu name={docShort(d.name)} id={menuId(d)} items={[{ label: "About another company", run: () => void ask(d) }]} />
      {#if asking === d.doc_id}
        <!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
        <form class="other" onsubmit={(e) => void send(e, d)} onkeydown={(e) => { if (e.key === "Escape") { e.preventDefault(); void close(d); } }} data-testid="about-other-form">
          <label for="oc-{d.doc_id}">Which company is {docShort(d.name)} about?</label>
          <input id="oc-{d.doc_id}" type="text" bind:this={field} bind:value={company} maxlength="120" autocomplete="off" />
          {#if error}<span class="err" role="alert">{error}</span>{/if}
          <span class="ob"><button type="submit" class="btn btn--sm btn--primary">Set it aside</button><button type="button" class="btn btn--sm btn--ghost" onclick={() => void close(d)}>Cancel</button></span>
        </form>
      {/if}
    </li>
  {/each}
</ul>

<style>
  .cov { display: block; font-size: var(--fs-11); color: var(--text-2); }
  .docs { list-style: none; margin: 0; padding: 0; border: 1px solid var(--line); border-radius: var(--r-panel); background: var(--bg-1); }
  .doc { display: grid; grid-template-columns: auto minmax(0, 1fr) auto auto; gap: 2px 6px; align-items: center; padding: 7px 8px 7px 12px; border-bottom: 1px solid var(--line); }
  .doc:last-child { border-bottom: 0; }
  .ic { color: var(--text-2); display: grid; align-self: start; margin: 2px 4px 0 0; }
  .tx { display: grid; min-width: 0; gap: 1px; }
  .nm { justify-self: start; max-width: 100%; font-size: var(--fs-13); font-weight: 600; color: var(--text-0); background: transparent; border: 0; padding: 0; cursor: pointer; text-align: left; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .nm:hover { color: var(--accent); }
  .nm:focus-visible { outline: 2px solid var(--accent-ring); outline-offset: 2px; border-radius: 3px; }
  .cv { font-size: var(--fs-12); color: var(--text-1); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .other { grid-column: 2 / -1; display: grid; gap: 6px; padding: 6px 4px 4px 0; font-size: var(--fs-12); color: var(--text-1); }
  .err { color: var(--danger-text, var(--text-0)); }
  .ob { display: flex; gap: 6px; }
  .pin { color: var(--text-2); }
  .pin.on { color: var(--text-0); font-weight: 600; background: var(--accent-soft); }
</style>
