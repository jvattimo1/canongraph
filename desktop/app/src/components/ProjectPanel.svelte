<script lang="ts">
  // Settings → AI → This project: what kind of project this is (reading sets it; the person
  // can change it any time), which other projects are linked to it, and whether it may be used
  // beyond those. By default a search here looks only into LINKED projects: projects are often
  // different clients' work, and one must not turn up in another's answers unless a person meant
  // it to. Nothing is re-read to answer.
  import { untrack } from "svelte";
  import { projectCard, type ProjectCard, type ProjectShare } from "../lib/api";
  import { errorMessage } from "../lib/errors";
  import { memory } from "../lib/stores/memory.svelte";
  import { ui } from "../lib/stores/ui.svelte";

  let pc = $state<ProjectCard | null>(null);
  let error = $state<string | null>(null);
  let busy = $state(false);

  async function load() {
    try {
      pc = await projectCard.get();
      error = null;
    } catch (e) {
      error = errorMessage(e);
    }
  }

  $effect(() => {
    void memory.active;
    untrack(() => void load());
  });

  async function act(fn: () => Promise<ProjectCard>) {
    busy = true;
    try {
      pc = await fn();
      error = null;
    } catch (e) {
      error = errorMessage(e);
    } finally {
      busy = false;
    }
  }

  const cap = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);
  const SHARES: ProjectShare[] = ["linked", "open", "off"];
  const SHARE_LABEL: Record<ProjectShare, string> = {
    linked: "Only the projects linked below",
    open: "Any of my projects I have also opened up",
    off: "No other project (keep this one separate)",
  };
  const SHARE_HELP: Record<ProjectShare, string> = {
    linked: "Searches here look only into the projects you link below, and only those can look into this one.",
    open: "Searches here can also draw on your other opened-up projects (past projects of the same kind, a name they hold), and they can draw on this one. Every borrowed passage says which project it came from.",
    off: "This project is never used to answer questions elsewhere and never looks elsewhere, linked or not.",
  };
</script>

<h2>This project</h2>
<p class="lead small">Searches in <b>{memory.active}</b> can also look at your other projects. You decide which: each project stays separate unless you link it or open it up here.</p>
{#if pc}
  <div class="row" data-testid="project-kind">
    <label for="project-kind-select"><b>Kind of project</b></label>
    <select id="project-kind-select" disabled={busy} value={pc.card.kind ?? ""}
      onchange={(e) => { const v = (e.currentTarget as HTMLSelectElement).value; void act(() => projectCard.setKind(v || null)); }}>
      <option value="">Not set yet</option>
      {#if pc.card.kind && !pc.kinds.includes(pc.card.kind)}<option value={pc.card.kind}>{pc.card.kind}</option>{/if}
      {#each pc.kinds as k, ki (k + "#" + ki)}<option value={k}>{cap(k)}</option>{/each}
    </select>
    {#if pc.card.kind_by === "person"}
      <span class="hint">set by you</span>
      <button type="button" class="btn btn--ghost btn--sm" disabled={busy} onclick={() => void act(() => projectCard.setKind(null))}>Let reading decide</button>
    {:else if pc.card.kind_by === "reading"}
      <span class="hint" title={pc.card.kind_reason ?? ""}>set by reading</span>
    {:else}
      <span class="hint">reading sets this when it reads the project</span>
    {/if}
  </div>
  {#if pc.card.summary}<p class="small summary" data-testid="project-summary">{pc.card.summary}</p>{/if}
  <div class="row" data-testid="project-share">
    <label for="project-share-select"><b>Other projects this one may use</b></label>
    <select id="project-share-select" disabled={busy} value={pc.share ?? "linked"}
      onchange={(e) => { const v = (e.currentTarget as HTMLSelectElement).value as ProjectShare; void act(() => projectCard.setShare(v)); }}>
      {#each (pc.shares ?? SHARES) as v, ki (v + "#" + ki)}<option value={v}>{SHARE_LABEL[v]}</option>{/each}
    </select>
  </div>
  <p class="small hint share-help" data-testid="project-share-help">{SHARE_HELP[pc.share ?? "linked"]}</p>
  <p class="small"><b>Linked both ways</b> <span class="hint">- checked on every search here, and this one on theirs{(pc.share ?? "linked") === "off" ? " (not used while sharing is off above)" : ""}</span></p>
  {#if pc.others.some((o) => o.linked)}
    <ul class="links" data-testid="project-links">
      {#each pc.others.filter((o) => o.linked) as o (o.name)}
        <li>{o.name}{#if o.kind}<span class="hint"> · {o.kind}</span>{/if}</li>
      {/each}
    </ul>
  {:else if !pc.others.some((o) => o.reads || o.read_by)}
    <p class="small hint" data-testid="project-links-none">No project is linked to this one yet.</p>
  {/if}
  {#if pc.others.some((o) => o.reads)}
    <p class="small"><b>Reads</b> <span class="hint">- searches here also look in these. They never look here.</span></p>
    <ul class="links" data-testid="project-reads">
      {#each pc.others.filter((o) => o.reads) as o (o.name)}<li>{o.name}{#if o.kind}<span class="hint"> . {o.kind}</span>{/if}</li>{/each}
    </ul>
  {/if}
  {#if pc.others.some((o) => o.read_by)}
    <p class="small"><b>Read by</b> <span class="hint">- searches in these also look here. Searches here never look in them.</span></p>
    <ul class="links" data-testid="project-read-by">
      {#each pc.others.filter((o) => o.read_by) as o (o.name)}<li>{o.name}{#if o.kind}<span class="hint"> . {o.kind}</span>{/if}</li>{/each}
    </ul>
  {/if}
  <div class="row">
    <button type="button" class="btn btn--sm" onclick={() => ui.go("projects")} data-testid="link-on-map">Link projects on the map</button>
  </div>

{/if}
{#if error}<p class="err">{error}</p>{/if}

<style>
  h2 { font-size: var(--fs-13); font-weight: 600; margin: 30px 0 12px; }
  .row { display: flex; gap: 8px; align-items: center; margin: 8px 0; flex-wrap: wrap; }
  .summary { max-width: 70ch; margin: 4px 0 10px; }
  .links { list-style: none; padding: 0; margin: 4px 0; display: grid; gap: 4px; }
  .share-help { max-width: 70ch; margin: 0 0 10px; }
</style>
