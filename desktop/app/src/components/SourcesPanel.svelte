<script lang="ts">
  // Settings → Sources: where this memory's documents come from. The Inbox folder (first-run
  // card, then its path + Reveal in Finder), the watched folders (add / pause / remove, and the
  // two prompts the watcher can raise: too many files, files too large), and recent activity.
  // cg33f: every folder says whether it is ACTUALLY being watched — a warning badge, one line on
  // why, and the fix — plus its last scan, what is pending and what was not added (with reasons).
  import { untrack } from "svelte";
  import Icon from "./Icon.svelte";
  import MovedFolder from "./MovedFolder.svelte";
  import { memory } from "../lib/stores/memory.svelte";
  import { ui } from "../lib/stores/ui.svelte";
  import { errorMessage } from "../lib/errors";
  import {
    activitySentence, failureGroups, homeFromInboxRoot, inbox, tildify, unwatchedCount, watch, watchHealth,
    watchStatusLine, type InboxPath, type InboxView, needsConfirm, type MovedCandidate, type NeedsConfirm, type WatchActivity, type WatchView,
  } from "../lib/watch";

  let watches = $state<WatchView[]>([]);
  let inboxView = $state<InboxView | null>(null);
  let inboxPath = $state<InboxPath | null>(null);
  let activity = $state<WatchActivity[]>([]);
  let error = $state<string | null>(null);
  let busy = $state<string | null>(null);
  let removing = $state<string | null>(null);
  let loaded = $state(false);
  // cg360: where a vanished folder may have gone, looked up once per folder while it is missing
  let moved = $state<Record<string, MovedCandidate[]>>({});
  let movedError = $state<Record<string, string>>({});
  let searchError = $state<Record<string, string>>({});
  let confirmAsk = $state<Record<string, NeedsConfirm>>({});
  const asked = new Set<string>();

  const home = $derived(homeFromInboxRoot(inboxView?.root));
  const mine = $derived(watches.filter((w) => w.memory === memory.active));
  const others = $derived(watches.filter((w) => w.memory !== memory.active));
  // only this project's file events: the watcher reports every project's, and another project's
  // file names under this one's settings read as if they belonged here
  const shown = $derived(activity.filter((a) => a.memory === memory.active).slice(0, 12));
  const inboxWatch = $derived(mine.find((w) => w.kind === "inbox") ?? null);
  const notWatched = $derived(unwatchedCount(mine));
  const degraded = $derived(mine.filter((w) => { const h = watchHealth(w); return h.watching && h.tone === "warn"; }).length);
  // "last scan 2m ago" must keep moving while the panel is open
  let now = $state(Date.now());
  $effect(() => {
    const t = setInterval(() => (now = Date.now()), 30_000);
    return () => clearInterval(t);
  });

  async function refresh() {
    try {
      const l = await watch.list();
      watches = l.watches;
      inboxView = l.inbox;
      if (memory.active) inboxPath = await inbox.path(memory.active);
      error = null;
    } catch (e) {
      error = errorMessage(e);
    } finally {
      loaded = true;
    }
  }

  let pendingRefresh: ReturnType<typeof setTimeout> | null = null;
  function refreshSoon() {
    if (pendingRefresh) return;
    pendingRefresh = setTimeout(() => {
      pendingRefresh = null;
      void refresh();
    }, 500);
  }

  let wired = false;
  $effect(() => {
    void memory.active; // re-read the inbox path when the project changes
    untrack(() => {
      void refresh();
      if (!wired) {
        wired = true;
        void watch.activity(100).then((a) => (activity = a)).catch(() => {});
        watch.onActivity((a) => {
          activity = [a, ...activity].slice(0, 100);
          refreshSoon();
        });
      }
    });
  });

  async function act(key: string, fn: () => Promise<unknown>, ok?: string) {
    busy = key;
    try {
      await fn();
      if (ok) ui.toast("ok", ok);
      await refresh();
    } catch (e) {
      ui.toast("danger", "That did not work", errorMessage(e));
    } finally {
      busy = null;
    }
  }

  $effect(() => {
    const missing = new Set(watches.filter((w) => w.status.state === "missing_root").map((w) => w.id));
    untrack(() => {
      for (const id of [...asked]) {
        if (!missing.has(id)) {
          asked.delete(id);
          delete moved[id];
          delete movedError[id];
          delete searchError[id];
          delete confirmAsk[id];
        }
      }
      for (const id of missing) {
        if (asked.has(id)) continue;
        asked.add(id);
        search(id);
      }
    });
  });

  // Look for where a vanished folder went. A failed search is shown as such, never as "nothing found".
  function search(id: string) {
    delete moved[id];
    delete searchError[id];
    watch.candidates(id).then((c) => (moved[id] = c)).catch((e) => {
      searchError[id] = errorMessage(e);
      moved[id] = [];
    });
  }

  async function reconnect(id: string, path: string | null, force = false) {
    busy = `moved-${id}`;
    try {
      const v = path === null ? await watch.reconnectPick(id) : await watch.reconnect(id, path, force);
      if (needsConfirm(v)) {
        delete movedError[id];
        confirmAsk[id] = v;
      } else if (v) {
        delete movedError[id];
        delete confirmAsk[id];
        ui.toast("ok", "Reconnected", `Watching ${tildify(v.path, home)} again.`);
        await refresh();
      }
    } catch (e) {
      movedError[id] = errorMessage(e);
    } finally {
      busy = null;
    }
  }

  const addFolder = () =>
    act("add", async () => {
      if (!memory.active) throw new Error("choose a project first");
      const v = await watch.pick(memory.active);
      if (v) ui.toast("ok", `Watching ${tildify(v.path, home)}`, `New documents there go into ${v.memory}.`);
    });

  const setupInbox = (accept: boolean) =>
    act("inbox", () => inbox.setup(accept, memory.memories.map((m) => m.name)), accept ? "Inbox created" : undefined);
  let { bare = false }: { bare?: boolean } = $props();   // bare: Advanced shows it under its own heading
</script>

{#if !bare}<h1>Sources</h1>{/if}
<p class="lead">Folders CanonGraph keeps in sync with <b>{memory.active ?? "this project"}</b>. New and changed documents are added on their own; a file you delete is marked missing, and its facts are kept.</p>

{#if error}<p class="err">{error}</p>{/if}
{#if notWatched || degraded}
  <div class="banner" role="status" data-testid="unwatched-banner">
    <Icon name="alert" size={15} />
    <span>
      {#if notWatched}<b>{notWatched} folder{notWatched === 1 ? " is" : "s are"} not being watched</b> — changes there are not reaching {memory.active}.{/if}
      {#if degraded}{notWatched ? " " : ""}<b>{degraded} folder{degraded === 1 ? " has" : "s have"} no live updates</b> — only the 5-minute check sees changes.{/if}
      See below for why and the fix.
    </span>
  </div>
{/if}

<h2>Inbox</h2>
{#if !loaded}
  <span class="skeleton" style="height:64px;display:block"></span>
{:else if inboxView?.state === "unasked"}
  <div class="card">
    <div class="card-icon"><Icon name="folder" size={18} /></div>
    <div class="card-main">
      <b>Create a CanonGraph Inbox?</b>
      <span>A folder in your home folder — <span class="mono">~/CanonGraph Inbox</span> — with one folder per project. Anything you drop there from Finder or the Desktop is added to that project.</span>
      <div class="row">
        <button type="button" class="btn btn--primary btn--sm" disabled={busy === "inbox"} onclick={() => setupInbox(true)}>{busy === "inbox" ? "Creating…" : "Create Inbox"}</button>
        <button type="button" class="btn btn--ghost btn--sm" disabled={busy === "inbox"} onclick={() => setupInbox(false)}>Not now</button>
      </div>
    </div>
  </div>
{:else if inboxView?.state === "accepted" && inboxPath}
  {@const ih = inboxWatch ? watchHealth(inboxWatch) : null}
  <div class="mrow">
    <span class="sdot" class:ok={!ih || ih.tone === "ok"} class:warnd={ih?.tone === "warn"}></span>
    <div class="m-main"><b class="mono truncate">{tildify(inboxPath.path, home)}</b><span>Drop files here to add them to {memory.active}.{inboxWatch ? " " + watchStatusLine(inboxWatch, now) : ""}</span></div>
    {#if ih && ih.tone !== "ok"}<span class="chip tiny" class:chip--warn={ih.tone === "warn"} class:chip--info={ih.tone === "info"}>{ih.badge}</span>{/if}
    <button type="button" class="btn btn--sm" onclick={() => act("reveal-inbox", () => watch.reveal({ memory: memory.active ?? "" }))}><Icon name="external" size={13} /> Reveal in Finder</button>
  </div>
  {#if ih?.why}
    <div class="why" class:off={ih.tone === "off"}><Icon name="alert" size={13} /><span><b>{ih.why}</b> {ih.fix}</span></div>
  {/if}
{:else}
  <div class="mrow">
    <span class="sdot"></span>
    <div class="m-main"><b>No Inbox</b><span>You can still drag files onto the window, or watch a folder below.</span></div>
    <button type="button" class="btn btn--sm" disabled={busy === "inbox"} onclick={() => setupInbox(true)}>Create Inbox</button>
  </div>
{/if}

<h2>Watched folders</h2>
<div class="rows" data-tour="sources">
  {#each mine.filter((w) => w.kind === "folder") as w (w.id)}
    {@const health = watchHealth(w)}
    {@const groups = failureGroups(w)}
    <div class="wrow" class:unwatched={!health.watching}>
      <div class="mrow">
        <span class="sdot" class:ok={health.tone === "ok"} class:warnd={health.tone === "warn"}></span>
        <div class="m-main">
          <b class="mono truncate" title={w.path}>{tildify(w.path, home)}</b>
          <span>{watchStatusLine(w, now)}</span>
        </div>
        <span class="chip tiny" class:chip--ok={health.tone === "ok"} class:chip--warn={health.tone === "warn"} class:chip--info={health.tone === "info"}>{#if health.tone === "warn"}<Icon name="alert" size={11} /> {/if}{health.badge}</span>
        <button type="button" class="btn btn--ghost btn--sm btn--icon" title="Reveal in Finder" onclick={() => act(`rev-${w.id}`, () => watch.reveal({ id: w.id }))}><Icon name="external" size={13} /></button>
        {#if w.paused}
          <button type="button" class="btn btn--sm" disabled={busy === w.id} onclick={() => act(w.id, () => watch.resume(w.id))}>Resume</button>
        {:else}
          <button type="button" class="btn btn--ghost btn--sm" disabled={busy === w.id} onclick={() => act(w.id, () => watch.pause(w.id))}>Pause</button>
        {/if}
        <button type="button" class="btn btn--ghost btn--sm btn--icon" title="Stop watching…" onclick={() => (removing = removing === w.id ? null : w.id)}><Icon name="x" size={13} /></button>
      </div>
      {#if health.why}
        <div class="why" class:off={health.tone === "off"}>
          <Icon name="alert" size={13} />
          <span><b>{health.why}</b> {health.fix}</span>
          {#if health.action === "resume" && !w.paused}
            <button type="button" class="btn btn--sm" disabled={busy === w.id} onclick={() => act(w.id, () => watch.resume(w.id), "Reconnected")}>Reconnect</button>
          {/if}
        </div>
      {/if}
      {#if w.status.state === "missing_root"}
        <MovedFolder candidates={moved[w.id] ?? null} {home} busy={busy === `moved-${w.id}`} error={movedError[w.id] ?? null}
          searchError={searchError[w.id] ?? null} confirm={confirmAsk[w.id] ?? null}
          onreconnect={(p) => reconnect(w.id, p)} onpick={() => reconnect(w.id, null)}
          onagain={() => search(w.id)} onforce={() => reconnect(w.id, confirmAsk[w.id].path, true)}
          oncancel={() => delete confirmAsk[w.id]} />
      {/if}
      {#if groups.length}
        <details class="fails">
          <summary>{w.status.failed} file{w.status.failed === 1 ? "" : "s"} not added — why</summary>
          <ul>
            {#each groups as g, ki (g.reason + "#" + ki)}
              <li><b>{g.count}</b> {g.text}{#if g.files.length}: <span class="mono faint">{g.files.slice(0, 5).join(", ")}{g.files.length > 5 ? `, +${g.files.length - 5} more` : ""}</span>{/if}</li>
            {/each}
          </ul>
          <p class="hint">A file that was not added is tried again when it changes.</p>
        </details>
      {/if}
      {#if w.status.state === "over_cap"}
        <div class="confirm">
          <span>Add all {w.status.found} documents from this folder?</span>
          <button type="button" class="btn btn--primary btn--sm" disabled={busy === w.id} onclick={() => act(w.id, () => watch.setLimits(w.id, { overCapOk: true }))}>Add all {w.status.found}</button>
          <button type="button" class="btn btn--ghost btn--sm" onclick={() => act(w.id, () => watch.remove(w.id), "Stopped watching")}>Stop watching</button>
        </div>
      {/if}
      {#if w.status.too_large.length}
        <div class="confirm">
          <span>{w.status.too_large.length} file{w.status.too_large.length === 1 ? " is" : "s are"} over {w.max_file_mb} MB and {w.status.too_large.length === 1 ? "was" : "were"} skipped.</span>
          <button type="button" class="btn btn--sm" disabled={busy === w.id} onclick={() => act(w.id, () => watch.setLimits(w.id, { maxFileMb: Math.min(4096, w.max_file_mb * 5) }))}>Include up to {Math.min(4096, w.max_file_mb * 5)} MB</button>
        </div>
      {/if}
      {#if removing === w.id}
        <div class="confirm">
          <span>Stop watching this folder? Documents already added stay in {w.memory}.</span>
          <button type="button" class="btn btn--danger btn--sm" onclick={() => act(w.id, () => watch.remove(w.id), "Stopped watching")}>Stop watching</button>
          <button type="button" class="btn btn--ghost btn--sm" onclick={() => (removing = null)}>Cancel</button>
        </div>
      {/if}
    </div>
  {:else}
    {#if loaded}<p class="hint">No folders yet. Point CanonGraph at a project folder once — including a Google Drive, Dropbox or iCloud Drive folder — and it keeps up from then on.</p>{/if}
  {/each}
</div>
<div class="row add">
  <button type="button" class="btn btn--sm" disabled={busy === "add" || !memory.active} onclick={addFolder}><Icon name="plus" size={13} /> {busy === "add" ? "Choosing…" : "Watch a folder…"}</button>
  <span class="hint">Skipped always: hidden files, partial downloads, lock files, <span class="mono">node_modules</span>, <span class="mono">.git</span>, build folders, and anything in a <span class="mono">.canongraphignore</span>.</span>
</div>

{#if others.length}
  <p class="hint">{others.length} more folder{others.length === 1 ? "" : "s"} feed other projects.</p>
{/if}

{#if shown.length}
  <h2>Recent activity</h2>
  <ul class="activity">
    {#each shown as a, i (a.at_ms + ":" + i)}
      <li class:warnt={a.kind === "skipped" || a.kind === "error" || a.kind === "no_access" || a.kind === "cap_exceeded"} title={a.detail ?? a.path}>
        <span class="mono faint when">{new Date(a.at_ms).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}</span>
        <span class="truncate">{activitySentence(a)}</span>
      </li>
    {/each}
  </ul>
{/if}

<style>
  h1 {
    font-size: var(--fs-24);
    font-weight: 600;
    letter-spacing: -0.02em;
  }
  h2 {
    font-size: var(--fs-13);
    font-weight: 600;
    margin: 30px 0 12px;
  }
  .lead {
    margin-top: 6px;
    color: var(--text-1);
  }
  .err {
    color: var(--danger);
    font-size: var(--fs-12);
    margin-top: 8px;
  }
  .hint {
    font-size: var(--fs-12);
    color: var(--text-2);
    margin-top: 10px;
  }
  .rows {
    display: grid;
    gap: 6px;
  }
  .wrow {
    display: grid;
    gap: 6px;
  }
  .mrow,
  .card {
    display: flex;
    align-items: center;
    gap: 12px;
    padding: 12px 14px;
    border-radius: var(--r-panel);
    background: var(--bg-1);
    border: 1px solid var(--line);
    min-width: 0;
  }
  .card {
    align-items: flex-start;
  }
  .card-icon {
    color: var(--accent);
    padding-top: 2px;
  }
  .card-main,
  .m-main {
    flex: 1;
    min-width: 0;
    display: flex;
    flex-direction: column;
    gap: 2px;
  }
  .card-main > span,
  .m-main span {
    font-size: var(--fs-12);
    color: var(--text-2);
  }
  .row {
    display: flex;
    align-items: center;
    gap: 8px;
    margin-top: 8px;
  }
  .add {
    margin-top: 12px;
  }
  .add .hint {
    margin-top: 0;
  }
  .sdot {
    width: 8px;
    height: 8px;
    border-radius: 50%;
    flex: none;
    background: var(--text-3);
  }
  .sdot.ok {
    background: var(--ok);
    box-shadow: 0 0 8px var(--ok);
  }
  .sdot.warnd {
    background: var(--warn);
  }
  .tiny {
    height: 18px;
    padding: 0 7px;
    font-size: var(--fs-11);
  }
  .banner {
    display: flex;
    align-items: flex-start;
    gap: 10px;
    margin-top: 14px;
    padding: 10px 14px;
    border-radius: var(--r-panel);
    background: var(--warn-soft);
    color: var(--warn);
    font-size: var(--fs-12);
  }
  .banner span {
    color: var(--text-1);
  }
  .wrow.unwatched .mrow {
    border-color: var(--warn);
  }
  .why {
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 8px 14px;
    border-radius: var(--r-panel);
    background: var(--warn-soft);
    color: var(--warn);
    font-size: var(--fs-12);
  }
  .why span {
    flex: 1;
    min-width: 0;
    color: var(--text-1);
  }
  .why.off {
    background: var(--bg-1);
    color: var(--text-2);
  }
  .fails {
    font-size: var(--fs-12);
    color: var(--text-2);
    padding: 0 14px;
  }
  .fails summary {
    cursor: pointer;
    color: var(--warn);
  }
  .fails ul {
    list-style: none;
    display: grid;
    gap: 3px;
    margin-top: 6px;
  }
  .fails .hint {
    margin-top: 6px;
  }
  .warnt {
    color: var(--warn);
  }
  .confirm {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 8px;
    padding: 10px 14px;
    border-radius: var(--r-panel);
    background: var(--warn-soft);
    font-size: var(--fs-12);
  }
  .confirm span {
    flex: 1;
    min-width: 200px;
  }
  .activity {
    list-style: none;
    display: grid;
    gap: 4px;
    font-size: var(--fs-12);
    color: var(--text-1);
  }
  .activity li {
    display: flex;
    gap: 10px;
    min-width: 0;
  }
  .activity li.warnt {
    color: var(--warn);
  }
  .when {
    flex: none;
    min-width: 64px;
    white-space: nowrap;
  }
</style>
