<script lang="ts">
  // cg375 — "Work" of a client account: the projects linked to it (or that read it): name, kind, status and the
  // company it is tied to. A name opens that project as it does on the Projects screen; a project the app no longer
  // lists is plain text.
  import AccountEmpty from "./AccountEmpty.svelte";
  import { EMPTY_WORDS, type WorkData } from "../../lib/account";

  interface Props {
    data: WorkData | null | undefined;
    canOpen?: (name: string) => boolean;
    onopen?: (name: string) => void;
  }
  let { data, canOpen, onopen }: Props = $props();
  const rows = $derived(data?.items ?? []);
</script>

<div class="lw" data-testid="linked-work">
  {#if !rows.length}
    <AccountEmpty text={EMPTY_WORDS.noWork} />
  {:else}
    <div class="wrap">
      <table>
        <caption class="sr">Linked projects</caption>
        <thead><tr><th scope="col">Project</th><th scope="col">Kind</th><th scope="col">Status</th><th scope="col">Company</th><th scope="col">Link</th></tr></thead>
        <tbody>
          {#each rows as w (w.id)}
            <tr data-row={w.id}>
              <th scope="row" class="name">{#if onopen && canOpen?.(w.name)}<button type="button" class="lnk" data-testid="open-project" onclick={() => onopen?.(w.name)}>{w.name}</button>{:else}<span data-testid="project-name">{w.name}</span>{/if}</th>
              <td>{w.kind ?? ""}</td>
              <td>{w.status === "closed" ? "Closed" : "Active"}</td>
              <td>{w.company ?? ""}</td>
              <td>{w.how === "reads" ? "Reads this project" : "Linked"}</td>
            </tr>
          {/each}
        </tbody>
      </table>
    </div>
  {/if}
</div>

<style>
  .lw { min-width: 0; border: 1px solid var(--line); border-radius: var(--r-panel); background: var(--bg-1); overflow: hidden; }
  .wrap { overflow: auto; max-height: min(70vh, 40rem); }
  table { border-collapse: collapse; width: 100%; font-size: var(--fs-13); }
  th, td { padding: 9px 14px; text-align: left; border-bottom: 1px solid var(--line); vertical-align: top; overflow-wrap: anywhere; }
  thead th { position: sticky; top: 0; z-index: 1; font-size: var(--fs-12); color: var(--text-1); font-weight: 600; background: var(--bg-2); }
  tbody tr:last-child > * { border-bottom: 0; }
  th.name { font-weight: 600; color: var(--text-0); }
  .lnk { border: 0; background: transparent; padding: 0; font: inherit; font-weight: 600; color: var(--evidence-text); cursor: pointer; text-align: left; }
  .lnk:hover { text-decoration: underline; }
  .lnk:focus-visible { outline: 2px solid var(--accent-ring); outline-offset: 2px; }
  .sr { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); }
</style>
