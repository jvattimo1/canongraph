<script lang="ts">
  // Settings → Projects → New project (cg149). A project starts with the universal schema, which
  // adapts to the documents, so the form asks for what helps at the outset instead: a name, one line
  // on what the project is about, the main companies and their other names, which other projects to
  // link, and the fiscal-year start.
  // The schema editor stays under Settings → Advanced.
  import { hasTauri } from "../lib/transport";
  import { memory } from "../lib/stores/memory.svelte";
  import { importer } from "../lib/stores/importer.svelte";
  import { ui } from "../lib/stores/ui.svelte";
  import { monthOptions } from "../lib/fiscal";
  import { ABOUT_MAX, MAX_COMPANIES, buildCreateBody, emptyForm, nameProblem } from "../lib/newProject";

  let form = $state(emptyForm());
  let error = $state<string | null>(null);
  let warnings = $state<string[]>([]);
  let creating = $state(false);
  const months = monthOptions().slice(1);

  const others = $derived(memory.memories.map((m) => m.name));

  function toggleLink(name: string, on: boolean) {
    form.links = on ? [...form.links.filter((n) => n !== name), name] : form.links.filter((n) => n !== name);
  }
  function addCompany() {
    if (form.companies.length < MAX_COMPANIES) form.companies = [...form.companies, { name: "", also: "" }];
  }

  async function submit(thenImport: boolean) {
    error = nameProblem(form.name);
    warnings = [];
    if (error) return;
    creating = true;
    const body = buildCreateBody(form);
    const res = await memory.createProject(body);
    creating = false;
    if (res.error) {
      error = res.error;
      return;
    }
    warnings = res.warnings;
    ui.toast(res.warnings.length ? "warn" : "ok", `Created ${body.name}`,
      res.warnings.length ? "Some details were not saved; see the form." : "Switch to it from the project menu, or here.");
    form = emptyForm();
    if (thenImport) {
      await memory.switchMemory(body.name);
      if (memory.active === body.name) void importer.chooseFiles();
    }
  }
</script>

<h2>New project</h2>
<form class="create" onsubmit={(e) => { e.preventDefault(); void submit(false); }} aria-label="New project">
  <label class="field">
    <span class="label">Name</span>
    <input class="input" bind:value={form.name} placeholder="e.g. project-atlas" autocomplete="off" spellcheck="false"
      aria-invalid={error ? "true" : undefined} aria-describedby={error ? "np-error" : undefined} />
  </label>

  <label class="field wide">
    <span class="label">What is this project about? <span class="faint">(optional)</span></span>
    <input class="input" bind:value={form.about} maxlength={ABOUT_MAX} autocomplete="off"
      placeholder="Buy-side diligence on a regional logistics company" aria-describedby="np-about-hint" />
    <span id="np-about-hint" class="hint">One line, in your words. It is shown to your AI apps as background for this project.</span>
  </label>

  <fieldset class="group">
    <legend class="label">Main companies and their other names <span class="faint">(optional)</span></legend>
    <p class="hint">Separate other names with commas. A document that says “HF” is then read as Harbor Foods.</p>
    {#each form.companies as c, i (i)}
      <div class="co">
        <input class="input" bind:value={c.name} aria-label={`Company ${i + 1}`} placeholder="Harbor Foods" autocomplete="off" />
        <input class="input" bind:value={c.also} aria-label={`Company ${i + 1}, also called`} placeholder="HF, Project Kestrel" autocomplete="off" />
      </div>
    {/each}
    {#if form.companies.length < MAX_COMPANIES}
      <button type="button" class="btn btn--ghost btn--sm add" onclick={addCompany}>Add another company</button>
    {/if}
  </fieldset>

  {#if others.length}
    <fieldset class="group">
      <legend class="label">Link to existing projects <span class="faint">(optional)</span></legend>
      <p class="hint">Linked projects are searched together: a search in either one also looks in the other, read-only, and every borrowed passage says which project it came from.</p>
      <ul class="links">
        {#each others as n (n)}
          <li><label><input type="checkbox" checked={form.links.includes(n)} onchange={(e) => toggleLink(n, (e.currentTarget as HTMLInputElement).checked)} /> {n}</label></li>
        {/each}
      </ul>
    </fieldset>
  {/if}

  <label class="field">
    <span class="label">Fiscal year starts in</span>
    <select class="input" bind:value={form.fiscalStart}>
      <option value={null}>Work it out from the documents</option>
      {#each months as o, ki (o.value + "#" + ki)}<option value={o.value}>{o.label}</option>{/each}
    </select>
  </label>

  <p class="next">Next: drop a folder on the window, or press Import.</p>
  <div role="alert" id="np-error">{#if error}<p class="err">{error}</p>{/if}</div>
  {#if warnings.length}
    <div role="status"><p class="hint">Created, but:</p>{#each warnings as w, ki (w + "#" + ki)}<p class="err">{w}</p>{/each}</div>
  {/if}
  <div class="actions">
    <button type="submit" class="btn btn--primary" disabled={creating || !form.name.trim()}>{creating ? "Creating…" : "Create project"}</button>
    {#if hasTauri()}
      <button type="button" class="btn" disabled={creating || !form.name.trim()} onclick={() => void submit(true)}>Create and import…</button>
    {/if}
  </div>
</form>

<style>
  h2 { font-size: var(--fs-13); font-weight: 600; margin: 30px 0 12px; }
  .create { display: grid; gap: 14px; padding: 18px; border-radius: calc(12px * var(--radius-scale)); background: var(--bg-1); border: 1px solid var(--line); }
  .field { display: grid; gap: 6px; max-width: 340px; }
  .field.wide { max-width: 520px; }
  .group { border: 0; padding: 0; margin: 0; display: grid; gap: 8px; min-width: 0; }
  .group legend { padding: 0; margin-bottom: 4px; }
  .co { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1.4fr); gap: 8px; max-width: 520px; }
  .add { justify-self: start; }
  .links { list-style: none; padding: 0; margin: 0; display: grid; gap: 4px; }
  .hint { font-size: var(--fs-12); color: var(--text-2); max-width: 64ch; }
  .next { font-size: var(--fs-12); color: var(--text-1); }
  .err { color: var(--danger); font-size: var(--fs-12); }
  .actions { display: flex; gap: 8px; flex-wrap: wrap; }
</style>
