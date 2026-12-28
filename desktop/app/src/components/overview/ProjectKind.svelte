<script lang="ts">
  // 24 Dec: what kind of project the page is laid out for, said where the page is read, with the one control that
  // changes it (the project's own kind, as in Settings and on the project map: one value, three places).
  import { projectCard, type ProjectCard } from "../../lib/api";
  import { overviewStore as S } from "../../lib/stores/overview.svelte";
  import { layoutLine } from "../../lib/account";
  let { kind, why }: { kind: string; why?: string | null } = $props();
  const line = $derived(kind === "account" ? layoutLine(why) : null);
  let card = $state<ProjectCard | null>(null);
  let open = $state(false);
  let busy = $state(false);
  let error = $state<string | null>(null);
  const cap = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);
  async function act(fn: () => Promise<ProjectCard>, failed = "This could not be saved. Try again.") {
    if (busy) return;
    busy = true;
    error = null;
    try {
      card = await fn();
    } catch {
      error = failed;
    }
    busy = false;
  }
  async function toggle() {
    open = !open;
    if (open) await act(() => projectCard.get(), "The kinds could not be loaded.");
  }
  async function pick(v: string) {
    await act(() => projectCard.setKind(v || null));
    if (!error) {
      open = false;
      await S.load();
    }
  }
</script>

{#if line || S.editing || open}
  <div class="kd" data-testid="project-kind-line">
    <span>{line ?? "The page is laid out for the kind of project this is."}</span>
    <button type="button" class="chg" aria-expanded={open} onclick={() => void toggle()} data-testid="project-kind-change">{open ? "Close" : line ? "Change" : "Change the kind"}</button>
    {#if open && card}
      <label>Kind of project
        <select disabled={busy} value={card.card.kind ?? ""} onchange={(e) => void pick((e.currentTarget as HTMLSelectElement).value)} data-testid="project-kind-pick">
          <option value="">Let CanonGraph decide</option>
          {#if card.card.kind && !card.kinds.includes(card.card.kind)}<option value={card.card.kind}>{card.card.kind}</option>{/if}
          {#each card.kinds as k, ki (k + "#" + ki)}<option value={k}>{k === "client account" ? "Client account (companies, people, opportunities)" : cap(k)}</option>{/each}
        </select>
      </label>
    {/if}
    {#if error}<span class="err" role="alert">{error}</span>{/if}
    {#if open && !card && error}<button type="button" class="chg" onclick={() => void act(() => projectCard.get(), "The kinds could not be loaded.")}>Try again</button>{/if}
  </div>
{/if}

<style>
  .kd { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 10px; margin-top: 4px; font-size: var(--fs-12); color: var(--text-2); }
  .chg { border: 0; background: transparent; padding: 0; font: inherit; color: var(--evidence-text); cursor: pointer; text-decoration: underline; }
  .chg:focus-visible, select:focus-visible { outline: 2px solid var(--accent-ring); outline-offset: 2px; }
  label { display: flex; align-items: center; gap: 8px; color: var(--text-1); }
  select { font: inherit; padding: 4px 8px; color: var(--text-0); background: var(--bg-1); border: 1px solid var(--line); border-radius: var(--r-small); }
  .err { color: var(--text-0); }
</style>
