<script lang="ts">
  // The dossier's fact actions (CG 2.3): Confirm, Distrust, Alias, Merge, Retract — each through
  // /api/v1/facts/*, which calls the very verb an agent calls. Destructive ones (Merge, Retract)
  // show what they touch first and say plainly that they cannot be undone; Confirm and Distrust
  // are reversible from the same place.
  import Icon from "./Icon.svelte";
  import { api, facts } from "../lib/api";
  import { bus, EVENTS } from "../lib/bus";
  import { errorMessage, isCancelled } from "../lib/errors";
  import { ui } from "../lib/stores/ui.svelte";
  import { typeLabel } from "../lib/palette";
  import type { FactImpact, ViewNode } from "../lib/types";

  interface Props {
    id: string;
    name: string;
    type: string;
    /** the entity is gone (retracted) — close the dossier */
    ongone: () => void;
    /** the entity now lives under another id (merged into it) */
    onmoved: (id: string) => void;
  }
  let { id, name, type, ongone, onmoved }: Props = $props();

  type Mode = null | "retract" | "merge" | "alias";
  let mode = $state<Mode>(null);
  let impact = $state<FactImpact | null>(null);
  let impactError = $state<string | null>(null);
  let busy = $state(false);
  let error = $state<string | null>(null);

  // merge
  let others = $state<ViewNode[] | null>(null);
  let query = $state("");
  let pick = $state<ViewNode | null>(null);
  let keepThis = $state(true);
  // alias
  let aliasText = $state("");

  async function loadImpact() {
    impactError = null;
    try {
      impact = await facts.impact(id);
    } catch (e) {
      impactError = errorMessage(e);
    }
  }

  $effect(() => {
    void id;
    mode = null;
    impact = null;
    error = null;
    void loadImpact();
  });

  function open(m: Mode) {
    error = null;
    mode = mode === m ? null : m;
    if (mode === "merge" && others === null) void loadOthers();
    if (mode === "alias") aliasText = "";
  }

  async function loadOthers() {
    try {
      const vd = await api.viewdata({ types: [type], limit: 5000 });
      others = (vd.graph?.nodes ?? []).filter((n) => n.id !== id && n.type === type);
    } catch (e) {
      others = [];
      error = errorMessage(e);
    }
  }

  const matches = $derived.by(() => {
    const q = query.trim().toLowerCase();
    const list = others ?? [];
    return (q ? list.filter((n) => n.label.toLowerCase().includes(q)) : list).slice(0, 8);
  });

  function changed() {
    bus.emit(EVENTS.GRAPH_CHANGED);
    bus.emit(EVENTS.ACTIVITY_CHANGED);
  }

  async function run<T>(fn: () => Promise<T>): Promise<T | null> {
    busy = true;
    error = null;
    try {
      return await fn();
    } catch (e) {
      // Cancel in the system dialog Rust shows for Retract and Merge: nothing was sent, say nothing.
      if (!isCancelled(e)) error = errorMessage(e);
      return null;
    } finally {
      busy = false;
    }
  }

  async function doRetract() {
    const r = await run(() => facts.retract(id));
    if (!r) return;
    ui.toast("ok", `Removed ${name}`, r.relationships ? `and ${r.relationships} relationship${r.relationships === 1 ? "" : "s"}` : undefined);
    changed();
    ongone();
  }

  async function doMerge() {
    if (!pick) return;
    const winner = keepThis ? id : pick.id;
    const loser = keepThis ? pick.id : id;
    const r = await run(() => facts.merge(winner, loser));
    if (!r) return;
    ui.toast("ok", `Merged ${r.loser} into ${r.winner}`, "Its relationships and documents now point at one entity.");
    mode = null;
    pick = null;
    others = null;
    changed();
    onmoved(r.winner_id);
  }

  async function doAlias(e: Event) {
    e.preventDefault();
    const text = aliasText.trim();
    if (!text) return;
    const r = await run(() => facts.alias(id, text));
    if (!r) return;
    ui.toast("ok", `“${text}” now means ${name}`, "New mentions under that name land on this entity.");
    mode = null;
    changed();
  }

  async function toggleDistrust() {
    const undo = !!impact?.demoted;
    const r = await run(() => facts.distrust(id, undo));
    if (!r) return;
    ui.toast("ok", undo ? `${name} is trusted again` : `${name} is distrusted`, undo ? "It is back in answers and search." : "It stays in the graph, marked demoted, and drops out of trusted answers. Trust it again any time.");
    changed();
    await loadImpact();
  }

  async function toggleConfirm() {
    const undo = !!impact?.verified;
    const r = await run(() => facts.confirm(id, undo));
    if (!r) return;
    ui.toast("ok", undo ? "Confirmation withdrawn" : `Confirmed ${name}`, undo ? undefined : "Marked as checked by you — pruning never demotes it.");
    changed();
    await loadImpact();
  }
</script>

<div class="fa">
  <div class="bar" role="toolbar" aria-label="Act on this entity">
    <button type="button" class="btn btn--sm btn--ghost" class:on={impact?.verified} disabled={busy || !impact} onclick={toggleConfirm} title={impact?.verified ? "Withdraw your confirmation" : "Vouch for this entity — it is right"}>
      <Icon name="check" size={13} />{impact?.verified ? "Confirmed" : "Confirm"}
    </button>
    <button type="button" class="btn btn--sm btn--ghost" class:on={impact?.demoted} disabled={busy || !impact} onclick={toggleDistrust} title={impact?.demoted ? "Put it back into trusted answers" : "Keep it, but stop trusting it in answers (reversible)"}>
      <Icon name={impact?.demoted ? "eye" : "eye-off"} size={13} />{impact?.demoted ? "Trust again" : "Distrust"}
    </button>
    <button type="button" class="btn btn--sm btn--ghost" class:on={mode === "alias"} disabled={busy} onclick={() => open("alias")} title="Another name for this entity"><Icon name="link" size={13} />Alias</button>
    <button type="button" class="btn btn--sm btn--ghost" class:on={mode === "merge"} disabled={busy} onclick={() => open("merge")} title="This and another entity are the same thing"><Icon name="merge" size={13} />Merge</button>
    <button type="button" class="btn btn--sm btn--ghost danger" class:on={mode === "retract"} disabled={busy} onclick={() => open("retract")} title="Remove this entity from the project"><Icon name="trash" size={13} />Retract</button>
  </div>
  {#if impactError && !mode}<p class="err">{impactError}</p>{/if}

  {#if mode === "retract"}
    <div class="panel">
      {#if !impact}
        <span class="skeleton" style="height:36px;display:block"></span>
      {:else if impact.retract_refused}
        <p class="t">Can't retract {name}</p>
        <p class="s">{impact.retract_refused}</p>
      {:else}
        <p class="t">Remove <b>{name}</b> from this project?</p>
        <p class="s">
          {impact.relationships ? `Its ${impact.relationships} relationship${impact.relationships === 1 ? "" : "s"} go with it. ` : ""}{impact.documents ? `The ${impact.documents} document${impact.documents === 1 ? "" : "s"} that mention it keep their text. ` : ""}This deletes the fact from the log, not just the view — it cannot be undone. To hide it without deleting, use Distrust.
        </p>
        <div class="row">
          <button type="button" class="btn btn--danger btn--sm" disabled={busy} onclick={doRetract}>{busy ? "Removing…" : "Remove for good"}</button>
          <button type="button" class="btn btn--ghost btn--sm" onclick={() => (mode = null)}>Cancel</button>
        </div>
      {/if}
    </div>
  {:else if mode === "merge"}
    <div class="panel">
      <p class="t">Merge with another {typeLabel(type).toLowerCase()}</p>
      {#if pick}
        <p class="s">
          Keep <b>{keepThis ? name : pick.label}</b>; fold <b>{keepThis ? pick.label : name}</b> into it. Its relationships and documents move over, and its name keeps resolving here. A merge cannot be undone.
        </p>
        <div class="row">
          <button type="button" class="btn btn--primary btn--sm" disabled={busy} onclick={doMerge}>{busy ? "Merging…" : "Merge"}</button>
          <button type="button" class="btn btn--ghost btn--sm" disabled={busy} onclick={() => (keepThis = !keepThis)} title="Swap which one survives"><Icon name="refresh" size={12} />Keep the other</button>
          <button type="button" class="btn btn--ghost btn--sm" onclick={() => (pick = null)}>Back</button>
        </div>
      {:else}
        <input class="input sm" bind:value={query} placeholder="Find the duplicate…" aria-label="Find the entity to merge with" />
        {#if others === null}
          <span class="skeleton" style="height:28px;display:block;margin-top:6px"></span>
        {:else if !matches.length}
          <p class="s">{others.length ? "Nothing matches." : `There is no other ${typeLabel(type).toLowerCase()} in this project.`}</p>
        {:else}
          <ul class="picks">
            {#each matches as n (n.id)}
              <li><button type="button" onclick={() => { pick = n; keepThis = true; }}><span class="truncate">{n.label}</span>{#if n.degree}<span class="mono deg">{n.degree}</span>{/if}</button></li>
            {/each}
          </ul>
        {/if}
      {/if}
    </div>
  {:else if mode === "alias"}
    <form class="panel" onsubmit={doAlias}>
      <p class="t">Another name for {name}</p>
      <p class="s">An abbreviation or old name. Mentions under it will land here instead of becoming a new entity.</p>
      <div class="row">
        <input class="input sm" bind:value={aliasText} placeholder="e.g. a short name" aria-label="Alias" />
        <button type="submit" class="btn btn--primary btn--sm" disabled={busy || !aliasText.trim()}>{busy ? "Adding…" : "Add alias"}</button>
      </div>
    </form>
  {/if}
  {#if error}<p class="err" role="alert">{error}</p>{/if}
</div>

<style>
  .fa {
    border-top: 1px solid var(--line);
    padding: 8px 10px;
    display: grid;
    gap: 8px;
  }
  .bar {
    display: flex;
    flex-wrap: wrap;
    gap: 0;
  }
  .bar .btn {
    padding-inline: 7px;
    gap: 5px;
  }
  .bar .danger {
    margin-left: auto;
  }
  .bar .on {
    color: var(--accent);
    background: var(--accent-soft);
  }
  .bar .danger:hover,
  .bar .danger.on {
    color: var(--danger);
  }
  .panel {
    display: grid;
    gap: 6px;
    padding: 10px 12px;
    border-radius: calc(10px * var(--radius-scale));
    border: 1px solid var(--line);
    background: var(--bg-1);
  }
  .t {
    margin: 0;
    font-weight: 600;
  }
  .s {
    margin: 0;
    color: var(--text-1);
    font-size: var(--fs-12, 12px);
    line-height: 1.45;
  }
  .row {
    display: flex;
    gap: 6px;
    align-items: center;
    flex-wrap: wrap;
  }
  .row .input {
    flex: 1;
    min-width: 0;
  }
  .picks {
    list-style: none;
    margin: 0;
    padding: 0;
    display: grid;
    gap: 2px;
    max-height: 200px;
    overflow: auto;
  }
  .picks button {
    width: 100%;
    display: flex;
    justify-content: space-between;
    gap: 8px;
    padding: 5px 8px;
    border-radius: calc(6px * var(--radius-scale));
    text-align: left;
  }
  .picks button:hover {
    background: var(--bg-2);
  }
  .deg {
    color: var(--text-2);
  }
  .err {
    margin: 0;
    color: var(--danger);
    font-size: var(--fs-12, 12px);
  }
</style>
