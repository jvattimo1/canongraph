<script lang="ts">
  import Guard from "../components/Guard.svelte";
  // The schema editor (Phase 4). Live types and relations with counts and descriptions; every
  // edit — rename, describe, retire/restore, retype, retarget, add — opens the preview sheet first.
  // History on the right, each applied change undoable.
  import { tick, untrack } from "svelte";
  import Icon from "../components/Icon.svelte";
  import Empty from "../components/Empty.svelte";
  import SchemaSheet from "../components/SchemaSheet.svelte";
  import PackGallery from "../components/PackGallery.svelte";
  import { packsStore } from "../lib/stores/packs.svelte";
  import { schemaStore as S, toKey } from "../lib/stores/schema.svelte";
  import { memory } from "../lib/stores/memory.svelte";
  import { ui } from "../lib/stores/ui.svelte";
  import { typeColorRef, typeLabel } from "../lib/palette";
  import { plural, relativeTime } from "../lib/format";
  import type { SchemaType } from "../lib/types";

  const PROP_TYPES = ["STRING", "INTEGER", "FLOAT", "BOOLEAN", "DATE"];

  $effect(() => {
    // Loads run UNTRACKED: a load that reads and writes its own status inside a tracking effect re-runs
    // itself on every failure — with the engine down that is a tight loop (the 2.3 error sweep froze here).
    if (S.status === "idle") untrack(() => void S.load());
  });
  $effect(() => {
    untrack(() => void S.load());
  });

  const v = $derived(S.view);
  const types = $derived(v?.types ?? []);
  const retired = $derived(((v?.retired_types ?? []) as (SchemaType | string)[]).map((t) => (typeof t === "string" ? { key: t, label: typeLabel(t), count: 0, properties: [], description: null } : t)));
  const described = $derived(types.filter((t) => t.description?.trim()).length);
  const totalEntities = $derived(types.reduce((n, t) => n + t.count, 0));
  const undone = $derived(new Set((v?.history ?? []).filter((h) => h.undoes).map((h) => h.undoes!)));

  // ---- inline editing state (one editor open at a time) ---------------------------------------
  type Edit =
    | { kind: "rename-type"; type: string; value: string }
    | { kind: "describe"; type?: string; rel?: string; value: string }
    | { kind: "prop"; type: string; prop: string; rename: string; retype: string; current: string }
    | { kind: "add-prop"; type: string; value: string; ptype: string }
    | { kind: "rename-rel"; rel: string; value: string }
    | { kind: "retarget"; rel: string; from: string; to: string }
    | { kind: "add-type"; value: string; description: string }
    | { kind: "add-rel"; key: string; from: string; to: string };
  let edit = $state<Edit | null>(null);
  let focusEl: HTMLInputElement | HTMLTextAreaElement | undefined = $state();

  async function open(e: Edit) {
    edit = e;
    await tick();
    focusEl?.focus();
    if (focusEl instanceof HTMLInputElement) focusEl.select();
  }

  function submit() {
    const e = edit;
    if (!e) return;
    switch (e.kind) {
      case "rename-type": {
        const to = toKey(e.value);
        if (to && to !== e.type) void S.propose("rename_type", { from: e.type, to });
        break;
      }
      case "describe":
        void S.propose("describe", { ...(e.type ? { type: e.type } : { rel: e.rel }), description: e.value.trim() });
        break;
      case "add-prop": {
        const k = toKey(e.value);
        if (k) void S.propose("add_property", { type: e.type, property: k, property_type: e.ptype });
        break;
      }
      case "rename-rel": {
        const to = toKey(e.value);
        if (to && to !== e.rel) void S.propose("rename_relationship", { from: e.rel, to });
        break;
      }
      case "retarget":
        void S.propose("retarget_relationship", { key: e.rel, from_type: e.from, to_type: e.to });
        break;
      case "add-type": {
        const k = toKey(e.value);
        if (k) void S.propose("add_type", { type: k, ...(e.description.trim() ? { description: e.description.trim() } : {}) });
        break;
      }
      case "add-rel": {
        const k = toKey(e.key);
        if (k) void S.propose("add_relationship", { key: k, from: e.from, to: e.to });
        break;
      }
      default:
        return;
    }
    edit = null;
  }

  function propRename(e: Extract<Edit, { kind: "prop" }>) {
    const to = toKey(e.rename);
    if (to && to !== e.prop) void S.propose("rename_property", { type: e.type, from: e.prop, to });
    edit = null;
  }

  function propRetype(e: Extract<Edit, { kind: "prop" }>) {
    if (e.retype !== e.current) void S.propose("retype_property", { type: e.type, property: e.prop, to_type: e.retype });
    edit = null;
  }

  function onKey(ev: KeyboardEvent) {
    if (ev.key === "Escape" && edit && !S.pending) {
      ev.stopPropagation();
      edit = null;
    }
  }

  async function undo(id: number) {
    const err = await S.undo(id);
    if (err) ui.toast("danger", "Could not undo", err);
    else ui.toast("ok", `Undid change #${id}`, "Undoing is itself a change — it appears at the top of History.");
  }

  const HIST_ICON: Record<string, string> = {
    topology_set: "layers",
    type_added: "plus",
    property_added: "plus",
    relationship_added: "plus",
    type_renamed: "edit",
    property_renamed: "edit",
    relationship_renamed: "edit",
    type_described: "quote",
    relationship_described: "quote",
    type_retired: "eye-off",
    type_restored: "eye",
    property_retyped: "sliders",
    relationship_retargeted: "arrow-right",
  };
</script>

<svelte:window onkeydown={onKey} />

<div class="schema">
  <div class="page">
    <header class="head" data-tour="schema-head">
      <div>
        <div class="label">{v?.vertical ?? S.topology?.vertical ?? "Schema"}</div>
        <h1>Schema</h1>
        <p class="sub">
          {#if v}
            {plural(types.length, "type")} · {plural(v.relationships.length, "relation")} · {described} of {types.length} described · {plural(totalEntities, "entity", "entities")} in {memory.active}
            <span class="fp mono" title="Schema fingerprint — changes with every applied edit">{v.fingerprint}</span>
          {:else}&nbsp;{/if}
        </p>
      </div>
      <div class="head-actions">
        <button type="button" class="btn btn--sm" disabled={!S.editable || !v} onclick={() => open({ kind: "add-type", value: "", description: "" })}><Icon name="plus" size={13} /> Add type</button>
      </div>
    </header>

    {#if S.status === "error"}
      <Empty icon="alert" title="Could not load the schema">{S.error}</Empty>
    {:else if !v && !S.topology}
      <div class="grid">{#each Array(6) as _, i (i)}<div class="type-card sk"><span class="skeleton" style="height:14px;width:40%"></span><span class="skeleton" style="height:10px;width:90%"></span><span class="skeleton" style="height:10px;width:70%"></span></div>{/each}</div>
    {:else if !v}
      <p class="ro"><Icon name="info" size={14} /> This engine serves the schema read-only. Editing arrives with an engine that has <span class="mono">/v1/schema</span>.</p>
    {:else}
      <div class="cols">
        <div class="main">
          {#if edit?.kind === "add-type"}
            {@const e = edit}
            <form class="add-card" onsubmit={(ev) => { ev.preventDefault(); submit(); }}>
              <div class="label">New type</div>
              <input class="input" bind:this={focusEl} bind:value={e.value} placeholder="e.g. workstream" />
              <textarea class="input desc-in" rows="2" bind:value={e.description} placeholder="What is it? One sentence — extraction uses this to decide what belongs here."></textarea>
              <div class="row"><button type="submit" class="btn btn--primary btn--sm" disabled={!toKey(e.value)}>Preview</button><button type="button" class="btn btn--ghost btn--sm" onclick={() => (edit = null)}>Cancel</button><span class="mono faint small">{toKey(e.value)}</span></div>
            </form>
          {/if}

          <PackGallery />
          <div class="sec-head"><div class="label">Entity types</div></div>
          <div class="grid">
            {#each types as t (t.key)}
              <article class="type-card" style:--c={typeColorRef(t.key)}>
                <header class="tc-head">
                  <span class="sw"></span>
                  {#if edit?.kind === "rename-type" && edit.type === t.key}
                    {@const e = edit}
                    <form class="inline" onsubmit={(ev) => { ev.preventDefault(); submit(); }}>
                      <input class="input sm" bind:this={focusEl} bind:value={e.value} aria-label="New type name" />
                      <button type="submit" class="btn btn--primary btn--sm">Preview</button>
                    </form>
                  {:else}
                    <div class="tc-name">
                      <h3>{t.label}</h3>
                      <button type="button" class="key mono" title="Rename" onclick={() => open({ kind: "rename-type", type: t.key, value: t.key })}>{t.key}<Icon name="edit" size={10} /></button>
                    </div>
                  {/if}
                  <span class="count mono num" class:zero={!t.count}>{t.count}</span>
                </header>
                {#if packsStore.autoTypeFor(t.key)}
                  {@const autoT = packsStore.autoTypeFor(t.key)!}
                  <div class="auto-t" title={autoT.reason ?? ""}>
                    <Icon name="sparkle" size={11} />
                    <span>Added automatically</span>
                    <button type="button" class="linkbtn" disabled={packsStore.busy === t.key} onclick={() => void packsStore.undoAutoType(autoT.change_id, t.key)}>Undo</button>
                  </div>
                {/if}

                {#if edit?.kind === "describe" && edit.type === t.key}
                  {@const e = edit}
                  <form class="desc-form" onsubmit={(ev) => { ev.preventDefault(); submit(); }}>
                    <textarea class="input desc-in" rows="3" bind:this={focusEl} bind:value={e.value}></textarea>
                    <div class="row"><button type="submit" class="btn btn--primary btn--sm">Preview</button><button type="button" class="btn btn--ghost btn--sm" onclick={() => (edit = null)}>Cancel</button></div>
                  </form>
                {:else}
                  <button type="button" class="desc" class:missing={!t.description} onclick={() => open({ kind: "describe", type: t.key, value: t.description ?? "" })} title="Click to edit the description">
                    {t.description || "No description yet — add one; extraction is measurably better with it."}
                  </button>
                {/if}

                <div class="props">
                  {#each t.properties as pr, ki (pr.name + "#" + ki)}
                    <button type="button" class="prop" class:id={pr.identity} class:on={edit?.kind === "prop" && edit.type === t.key && edit.prop === pr.name}
                      title="{pr.identity ? 'Identity · ' : ''}{pr.type} · set on {pr.count} of {t.count}"
                      onclick={() => (edit = { kind: "prop", type: t.key, prop: pr.name, rename: pr.name, retype: pr.type, current: pr.type })}>
                      {#if pr.identity}<Icon name="target" size={10} />{/if}{pr.name}<span class="pc mono">{pr.count}</span>
                    </button>
                  {/each}
                  <button type="button" class="prop add" onclick={() => open({ kind: "add-prop", type: t.key, value: "", ptype: "STRING" })} title="Add a property"><Icon name="plus" size={10} /></button>
                </div>

                {#if edit?.kind === "prop" && edit.type === t.key}
                  {@const e = edit}
                  <div class="prop-ed">
                    <div class="pe-row">
                      <span class="label">Rename</span>
                      <input class="input sm" bind:value={e.rename} aria-label="New property name" />
                      <button type="button" class="btn btn--sm" disabled={toKey(e.rename) === e.prop || !toKey(e.rename)} onclick={() => propRename(e)}>Preview</button>
                    </div>
                    <div class="pe-row">
                      <span class="label">Type</span>
                      <select class="input sm" bind:value={e.retype} aria-label="Property type" disabled={t.properties.find((x) => x.name === e.prop)?.identity}>
                        {#each PROP_TYPES as pt (pt)}<option value={pt}>{pt}</option>{/each}
                      </select>
                      <button type="button" class="btn btn--sm" disabled={e.retype === e.current} onclick={() => propRetype(e)}>Preview</button>
                    </div>
                    {#if t.properties.find((x) => x.name === e.prop)?.identity}<p class="faint small">An identity property keeps its type — retyping it would move entity ids.</p>{/if}
                    <button type="button" class="btn btn--ghost btn--sm close" onclick={() => (edit = null)}>Done</button>
                  </div>
                {:else if edit?.kind === "add-prop" && edit.type === t.key}
                  {@const e = edit}
                  <form class="prop-ed" onsubmit={(ev) => { ev.preventDefault(); submit(); }}>
                    <div class="pe-row">
                      <input class="input sm" bind:this={focusEl} bind:value={e.value} placeholder="property name" />
                      <select class="input sm" bind:value={e.ptype} aria-label="Property type">{#each PROP_TYPES as pt (pt)}<option value={pt}>{pt}</option>{/each}</select>
                      <button type="submit" class="btn btn--primary btn--sm" disabled={!toKey(e.value)}>Preview</button>
                    </div>
                  </form>
                {/if}

                <footer class="tc-actions">
                  <button type="button" class="btn btn--ghost btn--sm" onclick={() => open({ kind: "rename-type", type: t.key, value: t.key })}><Icon name="edit" size={12} />Rename</button>
                  <button type="button" class="btn btn--ghost btn--sm" onclick={() => open({ kind: "describe", type: t.key, value: t.description ?? "" })}><Icon name="quote" size={12} />Describe</button>
                  <button type="button" class="btn btn--ghost btn--sm" onclick={() => S.propose("retire_type", { type: t.key })}><Icon name="eye-off" size={12} />Retire</button>
                </footer>
              </article>
            {/each}
          </div>

          {#if retired.length}
            <div class="sec-head"><div class="label">Retired</div><span class="faint small">Kept in the log; out of search and the graph until restored.</span></div>
            <div class="retired">
              {#each retired as t (t.key)}
                <div class="ret">
                  <span class="sw" style:--c={typeColorRef(t.key)}></span>
                  <b>{t.label}</b><span class="mono faint">{t.key}</span>
                  <span class="mono faint">{plural(t.count, "entity", "entities")}</span>
                  <button type="button" class="btn btn--sm" onclick={() => S.propose("restore_type", { type: t.key })}><Icon name="eye" size={12} />Restore</button>
                </div>
              {/each}
            </div>
          {/if}

          <div class="sec-head">
            <div class="label">Relations</div>
            <button type="button" class="btn btn--ghost btn--sm" onclick={() => open({ kind: "add-rel", key: "", from: types[0]?.key ?? "", to: types[1]?.key ?? types[0]?.key ?? "" })}><Icon name="plus" size={12} />Add relation</button>
          </div>
          {#if edit?.kind === "add-rel"}
            {@const e = edit}
            <form class="rel-form" onsubmit={(ev) => { ev.preventDefault(); submit(); }}>
              <select class="input sm" bind:value={e.from} aria-label="From type">{#each types as t (t.key)}<option value={t.key}>{t.label}</option>{/each}</select>
              <input class="input sm" bind:this={focusEl} bind:value={e.key} placeholder="relation, e.g. owns" />
              <select class="input sm" bind:value={e.to} aria-label="To type">{#each types as t (t.key)}<option value={t.key}>{t.label}</option>{/each}</select>
              <button type="submit" class="btn btn--primary btn--sm" disabled={!toKey(e.key)}>Preview</button>
              <button type="button" class="btn btn--ghost btn--sm" onclick={() => (edit = null)}>Cancel</button>
            </form>
          {/if}
          <div class="rels">
            {#each v.relationships as r (r.key)}
              <div class="rel" class:warn={r.touches_retired}>
                <span class="end" style:--c={typeColorRef(r.from)}><span class="d"></span>{typeLabel(r.from)}</span>
                <span class="arrow">
                  {#if edit?.kind === "rename-rel" && edit.rel === r.key}
                    {@const e = edit}
                    <form class="inline" onsubmit={(ev) => { ev.preventDefault(); submit(); }}><input class="input sm" bind:this={focusEl} bind:value={e.value} aria-label="New relation name" /></form>
                  {:else}
                    <button type="button" class="mono rk" title="Rename" onclick={() => open({ kind: "rename-rel", rel: r.key, value: r.key })}>{r.key.replace(/_/g, " ")}</button>
                  {/if}
                  <span class="line"></span>
                </span>
                <span class="end" style:--c={typeColorRef(r.to)}><span class="d"></span>{typeLabel(r.to)}</span>
                <span class="rdesc" title={r.description ?? ""}>
                  {#if edit?.kind === "describe" && edit.rel === r.key}
                    {@const e = edit}
                    <form class="inline" onsubmit={(ev) => { ev.preventDefault(); submit(); }}><input class="input sm" bind:this={focusEl} bind:value={e.value} placeholder="describe this relation" /></form>
                  {:else}
                    <button type="button" class="linkish" class:missing={!r.description} onclick={() => open({ kind: "describe", rel: r.key, value: r.description ?? "" })}>{r.description || "add a description"}</button>
                  {/if}
                </span>
                <span class="count mono num" class:zero={!r.count}>{r.count}</span>
                <button type="button" class="btn btn--ghost btn--sm btn--icon" title="Retarget (change the endpoint types)" onclick={() => (edit = { kind: "retarget", rel: r.key, from: r.from, to: r.to })}><Icon name="arrow-right" size={12} /></button>
              </div>
              {#if edit?.kind === "retarget" && edit.rel === r.key}
                {@const e = edit}
                <form class="rel-form sub" onsubmit={(ev) => { ev.preventDefault(); submit(); }}>
                  <span class="faint small">Retarget <b class="mono">{r.key}</b> to connect</span>
                  <select class="input sm" bind:value={e.from} aria-label="From type">{#each types as t (t.key)}<option value={t.key}>{t.label}</option>{/each}</select>
                  <span class="faint">→</span>
                  <select class="input sm" bind:value={e.to} aria-label="To type">{#each types as t (t.key)}<option value={t.key}>{t.label}</option>{/each}</select>
                  <button type="submit" class="btn btn--primary btn--sm" disabled={e.from === r.from && e.to === r.to}>Preview</button>
                  <button type="button" class="btn btn--ghost btn--sm" onclick={() => (edit = null)}>Cancel</button>
                </form>
              {/if}
            {/each}
          </div>
        </div>

        <aside class="history" aria-label="Schema history">
          <div class="label">History</div>
          <ol>
            {#each v.history as h (h.change_id)}
              {@const isUndone = undone.has(h.change_id)}
              <li class:undone={isUndone} class:skipped={!h.applied}>
                <span class="hi"><Icon name={HIST_ICON[h.kind] ?? "dot"} size={12} /></span>
                <div class="hb">
                  <div class="hs">{h.summary}</div>
                  <div class="hm mono">#{h.change_id} · {relativeTime(h.at)} · {h.actor}{#if h.undoes} · undoes #{h.undoes}{/if}</div>
                  {#if h.reason}<div class="hr">{h.reason}</div>{/if}
                  {#if !h.applied && h.skipped_reason}<div class="hr warn">skipped: {h.skipped_reason}</div>{/if}
                </div>
                {#if h.kind !== "topology_set" && h.applied && !isUndone && !h.undoes}
                  <button type="button" class="btn btn--ghost btn--sm undo" disabled={S.undoing === h.change_id} onclick={() => undo(h.change_id)}>{S.undoing === h.change_id ? "Undoing…" : "Undo"}</button>
                {:else if isUndone}
                  <span class="chip tiny">undone</span>
                {/if}
              </li>
            {/each}
          </ol>
        </aside>
      </div>
    {/if}
  </div>
</div>

<Guard label="The schema sheet" float><SchemaSheet /></Guard>

<style>
  .auto-t {
    display: flex;
    align-items: center;
    gap: 6px;
    font-size: var(--fs-11);
    color: var(--accent);
    margin: -2px 0 0;
  }
  .auto-t .linkbtn {
    margin-left: auto;
    font-size: var(--fs-11);
  }
  .schema {
    position: absolute;
    inset: 0;
    overflow: auto;
  }
  .page {
    max-width: 1320px;
    margin: 0 auto;
    padding: 28px 36px 60px;
  }
  .head {
    display: flex;
    justify-content: space-between;
    align-items: flex-end;
    gap: 20px;
  }
  h1 {
    font-size: var(--fs-24);
    font-weight: 600;
    letter-spacing: -0.02em;
    margin-top: 4px;
  }
  .sub {
    margin-top: 4px;
    color: var(--text-2);
    font-size: var(--fs-12);
  }
  .fp {
    margin-left: 8px;
    font-size: 10.5px;
    color: var(--text-3);
    padding: 1px 6px;
    border: 1px solid var(--line);
    border-radius: calc(4px * var(--radius-scale));
  }
  .head-actions {
    display: flex;
    gap: 8px;
  }
  .linkbtn {
    align-self: flex-start;
    color: var(--accent);
    font-size: var(--fs-12);
  }
  .ro {
    display: flex;
    gap: 8px;
    align-items: center;
    margin-top: 20px;
    color: var(--text-1);
  }
  .cols {
    display: grid;
    grid-template-columns: minmax(0, 1fr) 300px;
    gap: 24px;
    margin-top: 8px;
  }
  .sec-head {
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 12px;
    margin: 22px 0 12px;
  }
  .small {
    font-size: var(--fs-12);
  }
  .grid {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(300px, 1fr));
    gap: 12px;
  }
  .type-card,
  .add-card {
    display: flex;
    flex-direction: column;
    padding: 16px;
    border-radius: calc(12px * var(--radius-scale));
    background: var(--bg-1);
    border: 1px solid var(--line);
    position: relative;
    overflow: hidden;
    transition: border-color var(--dur-1) var(--ease);
  }
  .type-card::before {
    content: "";
    position: absolute;
    inset: 0 0 auto 0;
    height: 2px;
    background: var(--c);
    opacity: 0.8;
  }
  .type-card:hover {
    border-color: var(--line-strong);
  }
  .type-card.sk {
    gap: 10px;
    height: 170px;
  }
  .add-card {
    margin-top: 18px;
    gap: 8px;
    border-color: var(--accent-ring);
  }
  .tc-head {
    display: flex;
    align-items: center;
    gap: 10px;
    min-height: 28px;
  }
  .sw {
    width: 10px;
    height: 10px;
    border-radius: 50%;
    background: var(--c);
    box-shadow: 0 0 10px var(--c);
    flex: none;
  }
  .tc-name {
    flex: 1;
    display: flex;
    align-items: baseline;
    gap: 8px;
    min-width: 0;
  }
  h3 {
    font-size: var(--fs-15);
    font-weight: 600;
  }
  .key {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    font-size: var(--fs-11);
    color: var(--text-2);
    padding: 1px 4px;
    border-radius: calc(4px * var(--radius-scale));
  }
  .key :global(.icon) {
    opacity: 0;
    transition: opacity var(--dur-1) var(--ease);
  }
  .key:hover {
    color: var(--text-0);
    background: var(--bg-3);
  }
  .key:hover :global(.icon) {
    opacity: 1;
  }
  .count {
    font-size: var(--fs-12);
    color: var(--text-0);
    padding: 1px 8px;
    border-radius: var(--r-chip);
    background: var(--bg-3);
    flex: none;
  }
  .count.zero {
    color: var(--text-3);
  }
  .inline {
    display: flex;
    gap: 6px;
    flex: 1;
    min-width: 0;
  }
  .input.sm {
    height: 26px;
    font-size: var(--fs-12);
    padding: 0 8px;
  }
  select.input.sm {
    width: auto;
    padding-right: 20px;
  }
  .desc {
    margin-top: 10px;
    font-size: var(--fs-12);
    line-height: 1.55;
    color: var(--text-1);
    min-height: 37px;
    text-align: left;
    padding: 2px 4px;
    margin-left: -4px;
    border-radius: calc(6px * var(--radius-scale));
  }
  .desc:hover {
    background: var(--bg-2);
    color: var(--text-0);
  }
  .desc.missing {
    color: var(--text-2);
    font-style: italic;
  }
  .desc-form {
    margin-top: 10px;
    display: grid;
    gap: 6px;
  }
  .desc-in {
    font-family: var(--font-sans);
    font-size: var(--fs-12);
    min-height: 56px;
  }
  .row {
    display: flex;
    gap: 6px;
    align-items: center;
  }
  .props {
    display: flex;
    flex-wrap: wrap;
    gap: 5px;
    margin-top: 12px;
  }
  .prop {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    height: 22px;
    padding: 0 7px;
    border-radius: calc(6px * var(--radius-scale));
    font-family: var(--font-mono);
    font-size: 11px;
    color: var(--text-1);
    background: var(--bg-2);
    border: 1px solid var(--line);
  }
  .prop:hover,
  .prop.on {
    border-color: var(--line-hover);
    color: var(--text-0);
  }
  .prop.id {
    color: var(--c);
    border-color: var(--line-strong);
  }
  .prop.add {
    color: var(--text-2);
    border-style: dashed;
  }
  .pc {
    font-size: 9.5px;
    color: var(--text-3);
  }
  .prop-ed {
    margin-top: 10px;
    padding: 10px;
    border-radius: calc(9px * var(--radius-scale));
    background: var(--bg-2);
    border: 1px solid var(--line);
    display: grid;
    gap: 8px;
  }
  .pe-row {
    display: flex;
    align-items: center;
    gap: 6px;
  }
  .pe-row .label {
    width: 52px;
    flex: none;
  }
  .prop-ed .close {
    justify-self: end;
  }
  .tc-actions {
    display: flex;
    gap: 2px;
    margin-top: auto;
    padding-top: 12px;
  }
  .tc-actions .btn {
    color: var(--text-2);
  }
  .tc-actions .btn:hover {
    color: var(--text-0);
  }
  .retired {
    display: grid;
    gap: 6px;
  }
  .ret {
    display: flex;
    align-items: center;
    gap: 10px;
    padding: 10px 14px;
    border-radius: calc(10px * var(--radius-scale));
    border: 1px dashed var(--line-strong);
    color: var(--text-1);
  }
  .ret .btn {
    margin-left: auto;
  }
  .rel-form {
    display: flex;
    align-items: center;
    gap: 6px;
    margin-bottom: 8px;
    padding: 10px 12px;
    border-radius: calc(10px * var(--radius-scale));
    background: var(--bg-1);
    border: 1px solid var(--accent-ring);
  }
  .rel-form.sub {
    margin: 0;
    border-radius: 0;
    border-width: 0 0 1px;
    border-color: var(--line);
    background: var(--bg-2);
  }
  .rels {
    border: 1px solid var(--line);
    border-radius: calc(12px * var(--radius-scale));
    background: var(--bg-1);
    overflow: hidden;
  }
  .rel {
    display: grid;
    grid-template-columns: 130px minmax(140px, 180px) 130px minmax(0, 1fr) 44px 30px;
    align-items: center;
    gap: 12px;
    min-height: 44px;
    padding: 0 10px 0 16px;
    border-bottom: 1px solid var(--line);
  }
  .rel:last-child {
    border-bottom: 0;
  }
  .rel:hover {
    background: var(--bg-2);
  }
  .rel.warn {
    background: var(--warn-soft);
  }
  .end {
    display: flex;
    align-items: center;
    gap: 8px;
    font-weight: 500;
    min-width: 0;
  }
  .d {
    width: 8px;
    height: 8px;
    border-radius: 50%;
    background: var(--c);
    flex: none;
  }
  .arrow {
    position: relative;
    display: flex;
    align-items: center;
    justify-content: center;
    height: 26px;
  }
  .line {
    position: absolute;
    left: 0;
    right: 6px;
    top: 50%;
    height: 1px;
    background: var(--line-strong);
    z-index: 0;
  }
  .line::after {
    content: "";
    position: absolute;
    right: -6px;
    top: -3px;
    border-left: 6px solid var(--line-hover);
    border-top: 3.5px solid transparent;
    border-bottom: 3.5px solid transparent;
  }
  .rk {
    position: relative;
    z-index: 1;
    padding: 1px 8px;
    font-size: var(--fs-11);
    color: var(--text-1);
    background: var(--bg-1);
    border: 1px solid var(--line-strong);
    border-radius: var(--r-chip);
  }
  .rk:hover {
    color: var(--accent);
    border-color: var(--accent-ring);
  }
  .arrow .inline {
    position: relative;
    z-index: 1;
  }
  .rdesc {
    min-width: 0;
    font-size: var(--fs-12);
    color: var(--text-2);
    overflow: hidden;
    white-space: nowrap;
    text-overflow: ellipsis;
  }
  .linkish {
    max-width: 100%;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    text-align: left;
    color: var(--text-1);
  }
  .linkish:hover {
    color: var(--text-0);
  }
  .linkish.missing {
    color: var(--text-3);
    font-style: italic;
  }
  .rel .count {
    justify-self: end;
  }
  .history {
    position: sticky;
    top: 0;
    align-self: start;
    margin-top: 22px;
  }
  .history ol {
    list-style: none;
    margin: 12px 0 0;
    padding: 0;
    display: grid;
    gap: 2px;
  }
  .history li {
    display: flex;
    align-items: flex-start;
    gap: 10px;
    padding: 9px 8px;
    border-radius: calc(9px * var(--radius-scale));
    position: relative;
  }
  .history li:hover {
    background: var(--bg-1);
  }
  .history li.undone .hs {
    text-decoration: line-through;
    color: var(--text-2);
  }
  .hi {
    width: 22px;
    height: 22px;
    flex: none;
    display: grid;
    place-items: center;
    border-radius: calc(6px * var(--radius-scale));
    color: var(--text-1);
    background: var(--bg-2);
    border: 1px solid var(--line);
  }
  .hb {
    flex: 1;
    min-width: 0;
  }
  .hs {
    font-size: var(--fs-12);
    color: var(--text-0);
    font-weight: 500;
  }
  .hm {
    margin-top: 2px;
    font-size: 10.5px;
    color: var(--text-2);
  }
  .hr {
    margin-top: 3px;
    font-size: var(--fs-11);
    color: var(--text-2);
  }
  .hr.warn {
    color: var(--warn);
  }
  .undo {
    opacity: 0;
    transition: opacity var(--dur-1) var(--ease);
  }
  .history li:hover .undo,
  .undo:focus-visible {
    opacity: 1;
  }
  .tiny {
    height: 18px;
    padding: 0 7px;
    font-size: 10.5px;
  }
</style>
