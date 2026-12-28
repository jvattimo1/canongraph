<script lang="ts">
  // cg211 — where a call is filed: its project's name or "Not filed", and one control to file it,
  // move it or take it out. The project guess (who the call is about, from the names on it) shows
  // here as a suggestion with its reasons; nothing is filed until the person chooses. Taking a call
  // out goes through the shell's own confirmation dialog.
  import { topSuggestion, type SortSuggestion, type TranscribeJob } from "../lib/calls";

  interface Props {
    /** the project it is in, or null */
    project: string | null;
    projects: string[];
    suggestions?: SortSuggestion[];
    busy?: boolean;
    onfile: (project: string) => void;
    onunfile: () => void;
  }
  let { project, projects, suggestions = [], busy = false, onfile, onunfile }: Props = $props();

  let open = $state(false);
  let chosen = $state("");
  const offered = $derived(projects.filter((p) => p !== project));
  const sug = $derived(project ? null : topSuggestion({ suggestions } as unknown as TranscribeJob, projects));
  function pick(name: string) {
    open = false;
    chosen = "";
    onfile(name);
  }
</script>

<span class="fc" data-testid="file-control">
  <span class="where" class:not={!project} data-testid="where">{project ?? "Not filed"}</span>
  <button type="button" class="btn btn--sm" aria-expanded={open} aria-haspopup="true" disabled={busy} data-testid="file-open" onclick={() => (open = !open)}>
    {project ? "Move or take out" : "File into…"}
  </button>
  {#if open}
    <div class="menu" role="group" aria-label="File this call" data-testid="file-menu">
      {#if sug}
        <p class="sug" data-testid="file-suggestion">
          <span>Looks like <b>{sug.project}</b>{#if sug.reason}<span class="faint"> — {sug.reason}</span>{/if}</span>
          <button type="button" class="btn btn--sm btn--primary" data-testid="file-suggested" onclick={() => pick(sug.project)}>File it</button>
        </p>
      {:else if !project}
        <p class="faint small">No project stands out from what was said.</p>
      {/if}
      {#if offered.length}
        <label class="small" for="file-to">{project ? "Move it to" : "File it in"}</label>
        <span class="row">
          <select id="file-to" class="input sm" bind:value={chosen} data-testid="file-select">
            <option value="" disabled>Choose a project</option>
            {#each offered as p, ki (p + "#" + ki)}<option value={p}>{p}</option>{/each}
          </select>
          <button type="button" class="btn btn--sm btn--primary" disabled={!chosen} data-testid="file-go" onclick={() => pick(chosen)}>{project ? "Move" : "File"}</button>
        </span>
      {:else}
        <p class="faint small">There is no other project to choose. Make one in Settings › Projects.</p>
      {/if}
      {#if project}
        <button type="button" class="link danger" data-testid="file-out" onclick={() => { open = false; onunfile(); }}>Take it out of {project}</button>
      {/if}
    </div>
  {/if}
</span>

<style>
  .fc { position: relative; display: inline-flex; gap: 8px; align-items: center; }
  .where { font-size: var(--fs-12); padding: 2px 8px; border-radius: 999px; border: 1px solid var(--line); color: var(--text-1); max-width: 220px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .where.not { color: var(--text-2); border-style: dashed; }
  .menu { position: absolute; top: calc(100% + 6px); left: 0; z-index: 5; width: 320px; max-width: 80vw; border: 1px solid var(--line); border-radius: var(--r-panel); background: var(--bg-1); padding: 10px 12px; display: grid; gap: 8px; box-shadow: var(--shadow-2); }
  .sug { margin: 0; display: grid; gap: 6px; font-size: var(--fs-12); line-height: 1.4; }
  .row { display: flex; gap: 8px; align-items: center; }
  .row select { flex: 1; min-width: 0; }
  .link { border: 0; background: transparent; padding: 0; font: inherit; font-size: var(--fs-12); color: var(--accent); cursor: pointer; text-align: left; text-decoration: underline dotted; text-underline-offset: 2px; }
  .link.danger { color: var(--danger); }
  .small { font-size: 12px; margin: 0; }
  .faint { color: var(--text-2); }
</style>
