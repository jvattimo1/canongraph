<script lang="ts">
  // cg155 — choose the project(s) a call is filed in. Opens inline under the call. Several projects
  // may be ticked ("a call may be in more than one project"); `single` makes it a one-of choice
  // (Move to…). Nothing happens until the person presses the button.
  interface Props {
    projects: string[];
    /** projects not offered (the call is already in them) */
    exclude?: string[];
    single?: boolean;
    action: string;
    label: string;
    busy?: boolean;
    onpick: (names: string[]) => void;
    oncancel: () => void;
  }
  let { projects, exclude = [], single = false, action, label, busy = false, onpick, oncancel }: Props = $props();

  const offered = $derived(projects.filter((p) => !exclude.includes(p)));
  let chosen = $state<string[]>([]);

  function toggle(name: string, on: boolean) {
    if (single) chosen = on ? [name] : [];
    else chosen = on ? [...new Set([...chosen, name])] : chosen.filter((x) => x !== name);
  }
</script>

<fieldset class="picker" data-testid="project-picker">
  <legend class="small">{label}</legend>
  {#if !offered.length}
    <p class="faint small">There is no other project to choose. Make one in Settings › Projects.</p>
  {:else}
    <ul>
      {#each offered as p (p)}
        <li>
          <label class="small">
            <input type={single ? "radio" : "checkbox"} name="pick-project" checked={chosen.includes(p)}
              onchange={(e) => toggle(p, (e.currentTarget as HTMLInputElement).checked)} />
            {p}
          </label>
        </li>
      {/each}
    </ul>
  {/if}
  <div class="row">
    <button type="button" class="btn btn--sm btn--primary" disabled={busy || !chosen.length} onclick={() => onpick(chosen)} data-testid="picker-go">{action}</button>
    <button type="button" class="btn btn--sm btn--ghost" onclick={() => oncancel()}>Cancel</button>
  </div>
</fieldset>

<style>
  .picker { border: 1px solid var(--line); border-radius: 8px; padding: 8px 10px; margin: 6px 0 0; display: grid; gap: 6px; background: var(--bg-0, transparent); min-width: 0; }
  legend { padding: 0 4px; color: var(--text-1); }
  ul { list-style: none; margin: 0; padding: 0; display: grid; gap: 4px; max-height: 180px; overflow: auto; }
  label { display: inline-flex; gap: 8px; align-items: center; color: var(--text-0); overflow-wrap: anywhere; }
  .row { display: flex; gap: 8px; }
  .small { font-size: var(--fs-12); }
  .faint { color: var(--text-2); margin: 0; }
</style>
