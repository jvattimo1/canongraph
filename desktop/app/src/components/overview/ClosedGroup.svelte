<script lang="ts">
  // cg228 — a closed line under a table: "2 systems are not in use today: not counted" and, opened, each
  // item with its state as the document writes it and its source. Never counted anywhere else on the page.
  import SourceChip from "./SourceChip.svelte";
  import { closedLine, type ClosedSite, type ClosedSystem, type Person } from "../../lib/overview";
  // cg270: a retired or planned system has its page too: its name opens it (only when exactly one page goes by it)
  let { kind, items, canOpen, onopen }: { kind: "systems" | "sites" | "people"; items: (ClosedSystem | ClosedSite | Person)[];
    canOpen?: (rowId: string) => boolean; onopen?: (rowId: string) => void } = $props();
  const srcs = (x: ClosedSystem | ClosedSite | Person) => ("appears" in x ? x.appears.flatMap((a) => (a.source ? [a.source] : [])) : "sources" in x ? x.sources : [x.source]);
  const st = (x: ClosedSystem | ClosedSite | Person) => ("appears" in x ? [x.role, x.organisation].filter(Boolean).join(", ") : x.state);
</script>

{#if items.length}
  <details class="closed" data-testid="closed-group-{kind}">
    <summary data-testid="closed-group-line">{closedLine(kind, items.length)}</summary>
    <ul role="list">
      {#each items as x (x.id)}
        <li>
          <span class="nm">{#if onopen && canOpen?.(x.id)}<button type="button" class="open" data-testid="open-page" onclick={() => onopen?.(x.id)}>{x.name}</button>{:else}{x.name}{/if}{#if "country" in x && x.country}, {x.country}{/if}</span>
          <span class="st" data-testid="closed-state">{st(x)}</span>
          {#each srcs(x) as s}<SourceChip source={s} />{/each}
        </li>
      {/each}
    </ul>
  </details>
{/if}

<style>
  .closed { margin-top: 8px; font-size: var(--fs-12); color: var(--text-1); }
  summary { cursor: pointer; color: var(--text-2); }
  summary:focus-visible { outline: 2px solid var(--accent-ring); outline-offset: 2px; }
  ul { list-style: none; margin: 6px 0 0; padding: 0; display: grid; gap: 4px; }
  li { display: flex; align-items: center; gap: 8px; min-width: 0; flex-wrap: wrap; }
  .nm { color: var(--text-0); }
  .st { color: var(--text-2); }
  .open { border: 0; background: transparent; padding: 0; font: inherit; color: var(--evidence-text); cursor: pointer; text-align: left; }
  .open:hover { text-decoration: underline; }
  .open:focus-visible { outline: 2px solid var(--accent-ring); outline-offset: 2px; }
</style>
