<script lang="ts">
  // The keyboard shortcuts overlay (?): everything the app answers to, grouped, in one glance.
  import Icon from "./Icon.svelte";
  import { ui } from "../lib/stores/ui.svelte";
  import { conflictsShown } from "../lib/features";

  const GROUPS: { title: string; keys: [string[], string][] }[] = [
    {
      title: "Anywhere",
      keys: [
        [["⌘", "K"], "Search, ask, jump, run an action"],
        [["/"], "Ask a question"],
        [["⌘", "3"], "Documents"],
        [["⌘", "1"], "Ask"],
        ...(conflictsShown() ? ([[["⌘", "7"], "Findings › Conflicts"]] as [string[], string][]) : []),
        [["⌘", "4"], "Findings › Links"],
        [["⌘", "2"], "Findings › History"],
        [["⌘", "9"], "Templates"],
        [["⌘", "6"], "Overview › Panels"],
        [["⌘", "8"], "Calls"],
        [["⌘", "0"], "Projects"],
        [["⌘", "O"], "Add a folder"],
        [["⌘", ","], "Settings"],
        [["?"], "This list"],
      ],
    },
    {
      title: "Graph",
      keys: [
        [["esc"], "Clear the focus / close the settings"],
        [["↵"], "Focus the highlighted search result"],
      ],
    },
  ];

  function onKey(e: KeyboardEvent) {
    if (ui.shortcutsOpen && e.key === "Escape") {
      e.preventDefault();
      ui.shortcutsOpen = false;
    }
  }
</script>

<svelte:window onkeydown={onKey} />

{#if ui.shortcutsOpen}
  <div class="scrim" role="presentation" onclick={() => (ui.shortcutsOpen = false)}></div>
  <div class="sc" role="dialog" aria-modal="true" aria-labelledby="sc-t">
    <header>
      <Icon name="keyboard" size={16} />
      <h2 id="sc-t">Keyboard shortcuts</h2>
      <button type="button" class="btn btn--ghost btn--icon btn--sm" aria-label="Close" onclick={() => (ui.shortcutsOpen = false)}><Icon name="x" size={14} /></button>
    </header>
    <div class="cols">
      {#each GROUPS as g (g.title)}
        <section>
          <h3 class="label">{g.title}</h3>
          <ul>
            {#each g.keys as [keys, what], i (i)}
              <li><span class="keys">{#each keys as k (k)}<span class="kbd">{k}</span>{/each}</span><span class="what">{what}</span></li>
            {/each}
          </ul>
        </section>
      {/each}
    </div>
  </div>
{/if}

<style>
  .scrim {
    position: fixed;
    inset: 0;
    background: var(--bg-scrim);
    z-index: 88;
  }
  .sc {
    position: fixed;
    top: 50%;
    left: 50%;
    transform: translate(-50%, -50%);
    width: min(760px, calc(100vw - 64px));
    z-index: 89;
    padding: 18px 20px 20px;
    border-radius: calc(16px * var(--radius-scale));
    background: var(--bg-glass-strong);
    backdrop-filter: blur(20px) saturate(150%);
    border: 1px solid var(--line-strong);
    box-shadow: var(--shadow-3);
    animation: pop-in-center var(--dur-4) var(--ease-spring) both;
  }
  header {
    display: flex;
    align-items: center;
    gap: 10px;
    color: var(--accent);
    margin-bottom: 14px;
  }
  h2 {
    margin: 0;
    font-size: var(--fs-15);
    color: var(--text-0);
    font-weight: 600;
    flex: 1;
  }
  .cols {
    display: grid;
    grid-template-columns: repeat(2, 1fr);
    gap: 18px 28px;
  }
  h3 {
    margin: 0 0 8px;
  }
  ul {
    list-style: none;
    margin: 0;
    padding: 0;
    display: grid;
    gap: 6px;
  }
  li {
    display: grid;
    grid-template-columns: 76px 1fr;
    align-items: center;
    gap: 10px;
    font-size: var(--fs-13);
    color: var(--text-1);
  }
  .keys {
    display: flex;
    gap: 3px;
  }
</style>
