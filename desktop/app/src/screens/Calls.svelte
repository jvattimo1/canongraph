<script lang="ts">
  import Guard from "../components/Guard.svelte";
  import { conflictsShown } from "../lib/features";
  import SpeakerNote from "../components/SpeakerNote.svelte";
  import Connections from "../components/Connections.svelte";
  import { archivedCallsText } from "../lib/archive";
  // Calls — the running list of every call on this Mac (cg211), and the call you are reading.
  // Left: every call, newest first, grouped by day: recorded here, read from a file, or brought in
  // from another platform, with where it is filed ("Not filed" or the project). File them later,
  // several at once. Right: the call — who was on it, a summary you read as sections (decisions,
  // action items you can tick, open questions, figures, topics), then the transcript.
  // Import by dropping a transcript anywhere (Zoom / Teams / Meet / Otter / Fireflies exports:
  // .vtt .srt .docx .txt .json): the engine recognises a call by what the file says, not its name.
  import { openExternal } from "../lib/external";
  import { untrack } from "svelte";
  import Icon from "../components/Icon.svelte";
  import Empty from "../components/Empty.svelte";
  import QuietNote from "../components/QuietNote.svelte";
  import { callsStore as C } from "../lib/stores/calls.svelte";
  import { callList as L } from "../lib/stores/callList.svelte";
  import { importer } from "../lib/stores/importer.svelte";
  import { graph } from "../lib/stores/graph.svelte";
  import { library } from "../lib/stores/library.svelte";
  import { ui } from "../lib/stores/ui.svelte";
  import {
    bytesText, callTitle, dateText, differenceText, digestEmpty, durationText, groupTurns, isGenericSpeaker, jobActive,
    jobDestination, jobLine, jobsForMemory, jobsOrdered, importedLine, lineMatches, metaText, speakerSlots, type CallParticipant,
    type DigestCue, type TranscribeJob,
  } from "../lib/calls";
  import { WRITING_LINE, listApi, groupByDay, idleLine, metaLine, queueLine, previewLines, resolveCall, sourceLabel, stateLine, stepIndex, tabs, timeOf, whereText, type ListedCall } from "../lib/calllist";
  import { plural } from "../lib/format";
  import { errorMessage } from "../lib/errors";
  import RecordPanel from "../components/RecordPanel.svelte";
  import CallBrief from "../components/CallBrief.svelte";
  import CallSummary from "../components/CallSummary.svelte";
  import CallFileControl from "../components/CallFileControl.svelte";
  import { recorder as REC } from "../lib/stores/recorder.svelte";
  import { memory } from "../lib/stores/memory.svelte";
  import { clockText } from "../lib/recorder";
  import { confText, periodNoteText, type NameSuggestion } from "../lib/calls";
  import { sorting as S } from "../lib/stores/sorting.svelte";

  $effect(() => {
    untrack(() => {
      C.start();
      REC.start();
      L.start();
      C.watch("calls-screen"); // s3a: the transcription poll runs while this screen is open
    });
    return () => C.unwatch("calls-screen");
  });
  /** cg317: "Prepare for a call" opens the form that makes the brief */
  let prepOpen = $state(false);
  const recLive = $derived(REC.status.phase === "recording" || REC.status.phase === "paused");

  // the rail's count and the list share one source of truth for what waits; look again whenever a
  // recording in the queue changes state (one finishing transcription lands in "Not filed")
  $effect(() => {
    untrack(() => S.start());
  });
  const jobSig = $derived(C.jobs.map((j) => `${j.id}:${j.state}`).join("|"));
  $effect(() => {
    void jobSig;
    untrack(() => {
      void S.load();
      void L.load();
    });
  });

  // cg155: a recording dropped here asks where it goes, "Decide later" first
  let dropped = $state<string[]>([]);
  $effect(() => {
    importer.onRecordingDrop = (paths) => (dropped = paths);
    return () => {
      importer.onRecordingDrop = null;
    };
  });
  async function transcribeDropped(unsorted: boolean) {
    const paths = dropped;
    dropped = [];
    await C.transcribe(paths, unsorted);
    void S.load();
    void L.load();
  }

  // the route names the open call: #/calls/<key> (a project's call is "<project>/<doc id>", one that
  // waits to be filed is "@<id>")
  $effect(() => {
    const want = ui.route.screen === "calls" ? ui.route.param : null;
    const rows = L.rows;
    const active = memory.active;
    const names = memory.memories.map((m) => m.name);
    untrack(() => {
      const r = resolveCall(want, rows, active, names);
      if (!r) {
        if (C.selected) void C.open(null);
        return;
      }
      if (r.id !== C.selected || r.project !== C.selectedProject) void C.open(r.id, r.project);
    });
  });

  let find = $state("");
  let searchTimer: ReturnType<typeof setTimeout> | null = null;
  function onSearch(v: string) {
    if (searchTimer) clearTimeout(searchTimer);
    searchTimer = setTimeout(() => L.setQuery(v), 200);
  }

  function pick(c: ListedCall) {
    if (c.state !== "ready") return;
    ui.go("calls", c.key);
  }
  function openId(id: string) {
    ui.go("calls", id);
  }

  const groups = $derived(groupByDay(L.rows));
  const tabRow = $derived(tabs(L.total, L.notFiled, memory.active));
  const flat = $derived(L.rows);
  const openRow = $derived(L.rows.find((r) => r.key === ui.route.param) ?? null);
  const projects = $derived(memory.memories.map((m) => m.name));
  const picked = $derived(L.selectedRows);
  let bulkTo = $state("");
  let shiftDown = $state(false);

  /** Rows can be moved with the arrow keys, opened with Enter and filed with f. */
  function onListKey(e: KeyboardEvent) {
    const t = e.target as HTMLElement;
    if (t.closest("input, select, textarea")) return;
    const cur = flat.findIndex((r) => r.key === t.closest<HTMLElement>("[data-key]")?.dataset.key);
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      const i = stepIndex(cur, e.key === "ArrowDown" ? 1 : -1, flat.length);
      if (i >= 0) document.querySelector<HTMLElement>(`[data-key="${CSS.escape(flat[i].key)}"] .row`)?.focus();
    } else if (e.key === "f" && !e.metaKey && !e.ctrlKey && !e.altKey && cur >= 0) {
      const r = flat[cur];
      if (r.project === null && r.state === "ready") {
        e.preventDefault();
        if (!L.selected.has(r.key)) L.toggle(r.key, true);
        queueMicrotask(() => document.querySelector<HTMLElement>("[data-testid=bulk-to]")?.focus());
      }
    }
  }
  async function fileBulk() {
    if (!bulkTo) return;
    const to = bulkTo;
    const open = ui.route.screen === "calls" ? ui.route.param : null;      // the open call, when it is one of those filed
    const ok = await L.file(to);
    if (ok) bulkTo = "";
    // cg221: the page follows the call by its stable id to where it is now
    const hit = open?.startsWith("@") ? L.lastReply?.results.find((r) => r.id === open.slice(1) && r.ok && r.doc_id) : null;
    if (hit?.doc_id) openId(`${to}/${hit.doc_id}`);
  }
  /** File the open call into a project, then show it where it is now. */
  async function fileOne(c: { id: string; project?: string | null }, project: string) {
    // cg216: a call that is in a project is MOVED (taken out of the old one, then filed): filing it
    // as it is would leave it in both projects while the page said "Move"
    if (!(c.project ? await L.move({ id: c.id, project: c.project }, project) : await L.file(project, [c.id]))) return;
    const doc = L.lastReply?.results[0]?.doc_id;
    if (doc) openId(`${project}/${doc}`);
  }

  const lines = $derived(C.detail?.lines ?? []);
  const slots = $derived(speakerSlots(lines));
  const turns = $derived(groupTurns(lines));
  let showAll = $state(false);
  $effect(() => {
    void C.selected;
    showAll = false;
    find = "";
  });
  const shown = $derived(find.trim() || showAll ? turns : previewTurns(turns));
  function previewTurns(ts: typeof turns) {
    let n = 0;
    const out = [];
    for (const t of ts) {
      if (n >= 8) break;
      const keep = previewLines(t.lines, false, 8 - n);
      n += keep.length;
      out.push({ ...t, lines: keep });
    }
    return out;
  }
  const hits = $derived(find.trim() ? lines.filter((l) => lineMatches(l, find)).length : 0);
  const dg = $derived(C.digest);
  const txOn = $derived(!!C.tx?.enabled && !!C.tx?.installed);
  const queue = $derived(jobsOrdered(jobsForMemory(C.jobs, memory.active)));
  const hasFinished = $derived(queue.some((j) => !jobActive(j)));
  const speakers = $derived((C.detail?.voices ?? C.detail?.audio?.speakers ?? []) as { label: string; name: string | null; suggestions?: NameSuggestion[] }[]);

  // naming a speaker: one draft per label, saved on Enter or when the field loses focus
  let drafts = $state<Record<string, string>>({});
  function draftOf(label: string, name: string | null) {
    return drafts[label] ?? name ?? "";
  }
  async function saveName(label: string, name: string | null) {
    const v = (drafts[label] ?? name ?? "").trim();
    if (v === (name ?? "")) return;
    if (await C.nameSpeaker(label, v)) delete drafts[label];
  }
  function barStyle(j: TranscribeJob) {
    return `width:${Math.round(Math.min(Math.max(j.progress ?? 0, 0), 1) * 100)}%`;
  }

  function person(p: CallParticipant) {
    if (p.entity_id) {
      ui.go("graph");
      graph.select(p.entity_id);
    }
  }
  function openDoc(id: string) {
    ui.go("library", id);
    void library.openDetail(id);
  }
  /** jump the transcript to a summary line's minute (the whole transcript is shown first) */
  function jump(c: { ts: string }) {
    showAll = true;
    queueMicrotask(() => {
      const el = document.querySelector<HTMLElement>(`[data-ts="${CSS.escape(c.ts)}"]`);
      el?.scrollIntoView({ block: "center", behavior: "smooth" });
      el?.classList.add("flash");
      setTimeout(() => el?.classList.remove("flash"), 1600);
    });
  }
  function who(c: DigestCue) {
    return [c.owner ? `${c.owner}` : "", c.due ? `${c.due}` : ""].filter(Boolean).join(" · ");
  }
  /** the source link opens in the person's own browser (the shell checks it again) */
  async function openLink(url: string) {
    const why = await openExternal(url);
    if (why) ui.toast("danger", "Could not open the link", why);
  }
  async function copyLink(url: string) {
    try {
      await navigator.clipboard.writeText(url);
      ui.toast("ok", "Link copied", url, 3000);
    } catch {
      ui.toast("danger", "Could not copy", "Select the address and copy it.");
    }
  }
  /** the person's own title for the open call: saved on Enter or when the box loses focus */
  let titleDraft = $state<string | null>(null);
  $effect(() => {
    void C.selected;
    titleDraft = null;
  });
  async function saveTitle(current: string) {
    const v = titleDraft;
    titleDraft = null;
    if (v === null || v.trim() === current || !C.selected) return;
    try {
      await listApi.title(C.selected, v.trim(), C.selectedProject);
      await C.reopen();
      void L.load();
    } catch (e) {
      ui.toast("danger", "Could not change the title", errorMessage(e));
    }
  }
  async function takeOut(row: { id: string; project: string | null }) {
    const kept = await L.unfile(row);
    if (kept) openId("@" + kept);
  }
</script>
<svelte:window onkeydown={(e) => { if (e.key === "Shift") shiftDown = true; }} onkeyup={(e) => { if (e.key === "Shift") shiftDown = false; }} onblur={() => (shiftDown = false)} />

<div class="calls">
  <aside class="list" aria-label="Calls">
    <div class="list-head">
      <h1>Calls</h1>
      <span class="head-btns">
        <button type="button" class="btn btn--sm btn--recsm" class:on={recLive} onclick={() => REC.openPanel()} data-testid="open-record">
          <span class="rdot" aria-hidden="true"></span> {recLive ? `Recording ${clockText(REC.status.elapsed_s)}` : "Record"}
        </button>
        <button type="button" class="btn btn--sm" aria-expanded={prepOpen} data-testid="open-prepare" onclick={() => (prepOpen = !prepOpen)}>Prepare for a call</button>
        <button type="button" class="btn btn--sm" title={txOn ? "Import a transcript or recording" : "Import a transcript"} aria-label={txOn ? "Import a transcript or recording" : "Import a transcript"} onclick={() => void importer.chooseFiles()}><Icon name="upload" size={12} /> Import</button>
      </span>
    </div>
    {#if queueLine(L.summaryQueue)}
      <div class="queue faint" data-testid="summary-queue">
        <span>{queueLine(L.summaryQueue)}</span>
        <button type="button" class="link" data-testid="summary-queue-toggle" onclick={() => void L.setCatchupPaused(!L.summaryQueue?.paused)}>{L.summaryQueue?.paused ? "Resume" : "Pause"}</button>
      </div>
    {/if}
    {#if idleLine(L.idle)}
      <div class="queue faint" data-testid="idle-line"><span>{idleLine(L.idle)}</span></div>
    {/if}
    {#if recLive}
      <button type="button" class="live" data-testid="live-line" onclick={() => REC.openPanel()}>
        <span class="rdot" aria-hidden="true"></span>
        <b>{REC.status.phase === "paused" ? "Paused" : "Recording now"}</b>
        <span class="mono faint">{clockText(REC.status.elapsed_s)}</span>
      </button>
    {/if}
    {#if queue.length}
      <div class="queue" aria-label="Recordings being transcribed" data-testid="tx-queue">
        <div class="q-head">
          <b>Recordings</b>
          {#if hasFinished}<button type="button" class="link" onclick={() => void C.clearJobs()}>Clear finished</button>{/if}
        </div>
        <ul>
          {#each queue as j (j.id)}
            <li class="job" data-state={j.state}>
              <span class="j-name" title={j.name}>{j.name}</span>
              <span class="j-line faint" class:err={j.state === "failed"}>{[jobLine(j), jobDestination(j, memory.active)].filter(Boolean).join(" · ")}</span>
              {#if jobActive(j)}
                <span class="bar-track" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow={Math.round((j.progress ?? 0) * 100)} aria-label={`Transcribing ${j.name}`}><span class="bar-fill" style={barStyle(j)}></span></span>
                <button type="button" class="link" onclick={() => void C.cancelJob(j.id)}>Cancel</button>
              {:else if j.state === "failed" || j.state === "cancelled"}
                <button type="button" class="link" onclick={() => void C.retryJob(j.id)}>Try again</button>
              {:else if j.doc_id}
                <button type="button" class="link" onclick={() => openId(j.doc_id!)}>Open</button>
              {/if}
            </li>
          {/each}
        </ul>
      </div>
    {/if}
    {#if C.txError}<p class="err small" role="alert">{C.txError}</p>{/if}
    <div class="tabs" role="tablist" aria-label="Which calls" data-testid="call-tabs">
      {#each tabRow as t (t.id)}
        <button type="button" role="tab" class="tab" class:on={L.tab === t.id} aria-selected={L.tab === t.id} data-testid={`tab-${t.id}`}
          title={t.id === "project" ? (memory.active ?? "") : undefined} onclick={() => L.setTab(t.id)}>
          {t.label}{#if t.count != null && t.count > 0} <span class="count" data-testid={`count-${t.id}`}>{t.count}</span>{/if}
        </button>
      {/each}
    </div>
    {#if archivedCallsText(L.archivedCalls)}<p class="faint small" data-testid="archived-calls">{archivedCallsText(L.archivedCalls)}</p>{/if}
    <input
      class="input"
      type="search"
      placeholder="Search calls by title or person"
      aria-label="Search calls"
      value={L.query}
      oninput={(e) => onSearch((e.currentTarget as HTMLInputElement).value)}
    />
    {#if picked.length}
      <div class="bulk" role="group" aria-label="File the calls you ticked" data-testid="bulk-bar">
        <b>{plural(picked.length, "call")} ticked</b>
        <select class="input sm" bind:value={bulkTo} aria-label="Project to file them into" data-testid="bulk-to">
          <option value="" disabled>File into…</option>
          {#each projects as p (p)}<option value={p}>{p}</option>{/each}
        </select>
        <button type="button" class="btn btn--sm btn--primary" disabled={!bulkTo || L.busy} data-testid="bulk-file" onclick={() => void fileBulk()}>File {picked.length} {picked.length === 1 ? "call" : "calls"} into {bulkTo || "…"}</button>
        <button type="button" class="link" onclick={() => L.clearSelection()}>Clear</button>
      </div>
    {/if}
    {#if L.outcome}<p class="out" class:bad={!L.outcome.ok} role="status" data-testid="file-outcome">{L.outcome.text}</p>{/if}
    {#if L.status === "idle" || (L.status === "loading" && !L.rows.length)}
      <div class="sk" data-testid="list-skeleton">{#each [0, 1, 2, 3] as i (i)}<span class="skeleton" style="height:52px"></span>{/each}</div>
    {:else if L.status === "error"}
      <p class="err" role="alert">{L.error}</p>
    {:else if C.supported === false}
      <p class="faint small">This engine is older than calls. Update CanonGraph to import transcripts.</p>
    {:else if !L.rows.length}
      <p class="faint small" data-testid="list-empty">{L.query ? "No call matches that." : L.tab === "not" ? "Nothing is waiting to be filed." : L.tab === "project" ? "No calls in this project yet." : "No calls yet."}</p>
    {:else}
      <!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
      <div class="days" role="list" onkeydown={onListKey} data-testid="call-list">
        {#each groups as g (g.id)}
          <section class="day" aria-label={g.label}>
            <h2 class="day-h" data-testid="day-head">{g.label}</h2>
            <ul class="rows">
              {#each g.calls as c (c.key)}
                {@const sel = L.selected.has(c.key)}
                <li class="item" class:has-sel={picked.length > 0 || shiftDown} data-key={c.key} data-state={c.state}>
                  {#if c.project === null && c.state === "ready"}
                    <input type="checkbox" class="pick" checked={sel} aria-label={`Tick ${c.title} to file it`} data-testid="call-tick" onchange={(e) => L.toggle(c.key, (e.currentTarget as HTMLInputElement).checked)} />
                  {/if}
                  <button type="button" class="row" class:on={ui.route.param === c.key} class:waiting={c.state !== "ready"} disabled={c.state === "transcribing"} data-testid="call-row"
                    onclick={(e) => { if (e.shiftKey && c.project === null && c.state === "ready") L.toggle(c.key); else pick(c); }}>
                    <span class="l1">
                      <span class="r-time mono faint">{timeOf(c.started)}</span>
                      <span class="r-title" title={c.title}>{c.title}</span>
                      <span class="tag" class:not={c.project === null} data-testid="where" title={whereText(c)}>{whereText(c)}</span>
                    </span>
                    <span class="l2 faint" class:err={c.state === "failed"}>{c.state === "ready" ? metaLine(c) : stateLine(c)}{#if c.state === "ready" && c.writing}<span class="writing" data-testid="row-writing">{" · "}{WRITING_LINE}</span>{/if}{#if c.state === "ready" && c.action_items_open}<span class="open" title="Action items not ticked">{" · "}{c.action_items_open} open</span>{/if}</span>
                  </button>
                </li>
              {/each}
            </ul>
          </section>
        {/each}
        {#if L.hasMore}
          <button type="button" class="btn btn--sm more" disabled={L.loadingMore} onclick={() => void L.more()} data-testid="more-calls">{L.loadingMore ? "Loading…" : `Show more (${L.total - L.rows.length} left)`}</button>
        {/if}
      </div>
    {/if}
  </aside>

  <section class="view" aria-label="Call">
    {#if C.recheck.line}
      <div class="recheck" data-testid="recheck-note">
        <QuietNote text={C.recheck.line} testid="recheck-line">
          {#if C.recheck.moved.length === 1 && C.recheck.moved[0].can_undo}<button type="button" class="link" data-testid="recheck-undo" onclick={() => void C.undoRecheck()}>Undo</button>{" "}{/if}
          <button type="button" class="link" data-testid="recheck-ok" onclick={() => void C.recheckSeen()}>Dismiss</button>
        </QuietNote>
        {#if C.recheck.moved.length > 1}
          <ul class="recheck-list" data-testid="recheck-list">
            {#each C.recheck.moved as m, ki (`${m.project ?? ""}\u0000${m.doc_id}` + "#" + ki)}
              <li><span>{m.name}</span>{#if m.can_undo} <button type="button" class="link" data-testid="recheck-undo-each" onclick={() => void C.undoRecheck(m)}>Undo</button>{/if}</li>
            {/each}
          </ul>
        {/if}
      </div>
    {/if}
    {#if C.lastNotCall}
      <div class="drop-offer" role="status" data-testid="not-a-call-undo">
        <span class="faint small">It is an ordinary document now.</span>
        <button type="button" class="btn btn--sm" onclick={() => void C.undoNotACall()}>Undo</button>
      </div>
    {/if}
    {#if REC.panelOpen || recLive}<Guard label="The record panel" float><RecordPanel /></Guard>{/if}
    {#if prepOpen}<CallBrief onopen={(id) => openId(id)} onclose={() => (prepOpen = false)} />{/if}
    {#if dropped.length}
      <div class="drop-offer" role="dialog" aria-label="Where should this recording go?" data-testid="drop-offer">
        <b>{dropped.length === 1 ? dropped[0].split(/[\\/]/).pop() : plural(dropped.length, "recording")}</b>
        <span class="faint small">Transcribed on this Mac. Where should {dropped.length === 1 ? "it" : "they"} go?</span>
        <span class="offer-btns">
          <button type="button" class="btn btn--sm btn--primary" onclick={() => void transcribeDropped(true)} data-testid="drop-later">Decide later</button>
          {#if memory.active}<button type="button" class="btn btn--sm" onclick={() => void transcribeDropped(false)} data-testid="drop-active">Into {memory.active}</button>{/if}
          <button type="button" class="link" onclick={() => (dropped = [])}>Cancel</button>
        </span>
      </div>
    {/if}
    {#if !C.selected}
      {#if L.status === "loaded" && !L.rows.length && !L.query && L.tab === "all"}
        <Empty icon="call" title="No calls yet">
          Record your calls here, or drop a transcript anywhere in CanonGraph — a Zoom, Teams, Meet, Otter or Fireflies export
          (.vtt, .srt, .docx, .txt or .json). Everything is read on this Mac: who spoke, what was said,
          and at which minute. File each call into a project whenever it suits you.
          {#if C.tx == null}
            <!-- s3a: not known yet (asked when this screen opens): say nothing about recordings for one request -->
          {:else if txOn}
            You can also drop a recording (.m4a, .mp3, .wav, .mp4, .mov): it is transcribed here, one at a time, and
            nothing is uploaded.
          {:else}
            Have a recording instead? Turn on call transcription in Settings to transcribe audio and video on this Mac
            (a one-time download of {bytesText(C.tx?.download_bytes ?? 0) || "about 530 MB"}; nothing is uploaded).
          {/if}
          {#snippet actions()}
            <button type="button" class="btn" onclick={() => void importer.chooseFiles()}><Icon name="upload" size={13} /> {txOn ? "Import a transcript or recording" : "Import a transcript"}</button>
            {#if C.tx != null && !txOn}<button type="button" class="btn btn--ghost" onclick={() => ui.go("settings", "calls")}>Set up recordings</button>{/if}
          {/snippet}
        </Empty>
      {:else if L.rows.length}
        <p class="faint pick-hint" data-testid="pick-hint">Choose a call on the left to read its summary. Tick calls that are not filed to file several at once, or press <kbd>f</kbd> on one.</p>
      {/if}
    {:else if C.detailStatus === "loading" && !C.detail}
      <div class="sk" data-testid="detail-skeleton">{#each [0, 1, 2, 3] as i (i)}<span class="skeleton" style="height:48px"></span>{/each}</div>
    {:else if C.detailStatus === "error"}
      <p class="err" role="alert">{C.detailError}</p>
    {:else if C.detail}
      {@const d = C.detail}
      <header class="head">
        <input class="title-edit" aria-label="Title of this call" data-testid="call-title" maxlength="140" value={titleDraft ?? callTitle(d)}
          oninput={(e) => (titleDraft = (e.currentTarget as HTMLInputElement).value)}
          onkeydown={(e) => { if (e.key === "Enter") (e.currentTarget as HTMLInputElement).blur(); if (e.key === "Escape") { titleDraft = null; (e.currentTarget as HTMLInputElement).blur(); } }}
          onblur={() => void saveTitle(callTitle(d))} />
        <p class="sub">
          <span class="mono">{dateText(d)}</span>{#if durationText(d.duration_s)}{" · "}{durationText(d.duration_s)}{/if}{" · "}{sourceLabel(openRow?.source ?? (d.imported_from?.platform ?? (d.recording ? "recorded" : d.at_your_word ? "word" : "file")))}
          {#if !d.date} <span class="faint">— nothing in the file said when this call took place</span>{/if}
        </p>
        <p class="where-row">
          <CallFileControl project={d.project ?? C.selectedProject ?? (C.selected?.startsWith("@") ? null : memory.active)} {projects} suggestions={d.suggestions ?? []} busy={L.busy}
            onfile={(p) => void fileOne(C.selected!.startsWith("@") ? { id: C.selected!.slice(1) } : { id: openRow?.id ?? C.selected!, project: d.project ?? C.selectedProject ?? memory.active }, p)}
            onunfile={() => void takeOut({ id: openRow?.id ?? C.selected!, project: d.project ?? C.selectedProject ?? memory.active })} />
        </p>
        <Connections docId={C.selected!.startsWith("@") ? C.selected!.slice(1) : C.selected!} />
        {#if importedLine(d)}
          {@const imp = importedLine(d)!}
          <p class="faint small imported" data-testid="imported-from">{imp.text}{#if imp.url}{" · "}<a class="addr" href={imp.url} rel="noopener noreferrer" data-testid="source-address" title="Opens in your browser" onclick={(e) => { e.preventDefault(); void openLink(imp.url!); }}>{imp.url}</a> <button type="button" class="link" data-testid="copy-link" onclick={() => void copyLink(imp.url!)}>Copy link</button>{/if}</p>
        {/if}
        {#if !C.selected?.startsWith("@") && d.can_treat_as_document}
          <p class="notcall"><button type="button" class="link" data-testid="treat-as-document" title="It moves to Documents. Its notes and summary are kept." onclick={() => void C.treatAsDocument(d.doc_id)}>Treat as a document</button></p>
        {/if}
        {#if !C.selected?.startsWith("@")}
          <p class="notcall"><button type="button" class="link" data-testid="not-a-call" title="It stays in your project as an ordinary document" onclick={() => void C.notACall(d.doc_id)}>This is not a call</button></p>
        {/if}
        {#if d.partial}<p class="partial" data-testid="partial-call">{d.partial}</p>{/if}
        <ul class="people" aria-label="Attendees">
          {#each d.participants as p, pi (`${pi}:${p.name}`)}
            <li>
              {#if p.entity_id}
                <button type="button" class="chip chip--known" title="In your project — open" onclick={() => person(p)}>{p.name}</button>
              {:else}
                <span class="chip" title={p.match === "ambiguous" ? "Two people in your project share this name" : "Not in your project yet"}>{p.name}</span>
              {/if}
              {#if p.org}<span class="faint small">{p.org}</span>{:else if p.org_domain}<span class="faint small">{p.org_domain}</span>{/if}
            </li>
          {/each}
        </ul>
        {#if speakers.length}
          <div class="spk" aria-label="Name the speakers" data-testid="speakers">
            <b class="spk-h">Who is who</b>
            <p class="faint small spk-note">
              <SpeakerNote diarized={d.audio?.diarized} untilS={d.audio?.diarized_until_s} /> 
              Naming a speaker updates the transcript, search and the digest; clear the name to undo.
            </p>
            <ul>
              {#each speakers as sp, si (`${si}:${sp.label}`)}
                <li>
                  <span class="spk-label mono">{sp.label}</span>
                  <input
                    class="input sm"
                    placeholder={isGenericSpeaker(sp.label) ? "Add a name" : sp.label}
                    aria-label={`Name for ${sp.label}`}
                    value={draftOf(sp.label, sp.name)}
                    disabled={C.naming === sp.label}
                    oninput={(e) => (drafts[sp.label] = (e.currentTarget as HTMLInputElement).value)}
                    onkeydown={(e) => { if (e.key === "Enter") (e.currentTarget as HTMLInputElement).blur(); }}
                    onblur={() => void saveName(sp.label, sp.name)}
                  />
                  {#if !sp.name && sp.suggestions?.length}
                    <span class="sugg" data-testid="name-suggestion">
                      {#each sp.suggestions.slice(0, 2) as sg, gi (`${gi}:${sg.name}`)}
                        <button type="button" class="chip" title={`${sg.why} — a suggestion, not a fact`} disabled={C.naming === sp.label}
                          onclick={() => { drafts[sp.label] = sg.name; void saveName(sp.label, sp.name); }}>{sg.name}? <span class="faint">{confText(sg.conf)}</span></button>
                      {/each}
                    </span>
                  {/if}
                </li>
              {/each}
            </ul>
            {#if C.nameError}<p class="err small" role="alert">{C.nameError}</p>{/if}
          </div>
        {/if}
      </header>

      <CallSummary docId={C.selected!} project={C.selectedProject} onjump={(ts) => jump({ ts })} />

      {#if d.notes?.length}
        <div class="digest" aria-label="Your notes" data-testid="call-notes">
          <div class="blk">
            <b class="blk-h"><Icon name="edit" size={13} /> Your notes during the call</b>
            <ul>
              {#each d.notes as n, i (i)}
                <li><button type="button" class="min" onclick={() => jump(n)}>{n.ts}</button><span>{n.text}</span></li>
              {/each}
            </ul>
          </div>
        </div>
      {/if}

      {#if C.digestStatus === "loading"}
        <div class="digest"><span class="skeleton" style="height:70px"></span></div>
      {:else if dg && !digestEmpty(dg)}
        <div class="digest" aria-label="What this call says">
          {#if conflictsShown() && dg.differences.length}
            <div class="blk">
              <b class="blk-h"><Icon name="split" size={13} /> Differs from your documents</b>
              <ul>
                {#each dg.differences as x, i (i)}
                  <li>
                    <button type="button" class="min" onclick={() => jump(x.call)}>{x.call.ts}</button>
                    <span>{differenceText(x)}</span>
                    <button type="button" class="src" onclick={() => openDoc(x.document.doc_id)}>{x.document.document}{#if x.document.locator}, {x.document.locator}{/if}</button>
                  </li>
                {/each}
              </ul>
            </div>
          {/if}
          {#if dg.unverified?.length}
            <div class="blk">
              <b class="blk-h"><Icon name="help" size={13} /> Unverified — could not be confirmed in the document</b>
              <ul>
                {#each dg.unverified as x, i (i)}
                  <li>
                    <button type="button" class="min" onclick={() => jump(x.call)}>{x.call.ts}</button>
                    <span>{x.call.speaker} said {x.label} {x.call.text}; {x.document.document} may say {x.document.text}, but that is not in the document ({x.check ?? "not found"}). Not counted as a match{conflictsShown() ? " or a conflict" : ""}.</span>
                  </li>
                {/each}
              </ul>
            </div>
          {/if}
          {#if dg.different_period?.length}
            <div class="blk">
              <b class="blk-h"><Icon name="split" size={13} /> Same measure, different period</b>
              <ul>
                {#each dg.different_period as n, i (i)}
                  <li>
                    <button type="button" class="min" onclick={() => jump(n.call)}>{n.call.ts}</button>
                    <span>{periodNoteText(n)}</span>
                  </li>
                {/each}
              </ul>
            </div>
          {/if}
          {#if dg.figures.length}
            <div class="blk">
              <b class="blk-h"><Icon name="table" size={13} /> Figures stated</b>
              <ul>
                {#each dg.figures as f, i (i)}
                  <li>
                    <button type="button" class="min" onclick={() => jump(f)}>{f.ts}</button>
                    <span><b>{f.label}</b> {f.text}{#if f.from_document} <span class="faint">(read from a document)</span>{/if} — {f.speaker}</span>
                  </li>
                {/each}
              </ul>
            </div>
          {/if}
          {#if dg.decisions.length}
            <div class="blk">
              <b class="blk-h"><Icon name="check" size={13} /> Decisions</b>
              <ul>
                {#each dg.decisions as x, i (i)}
                  <li><button type="button" class="min" onclick={() => jump(x)}>{x.ts}</button><span>{x.text}</span></li>
                {/each}
              </ul>
            </div>
          {/if}
          {#if dg.action_items.length}
            <div class="blk">
              <b class="blk-h"><Icon name="arrow-right" size={13} /> Action items</b>
              <ul>
                {#each dg.action_items as x, i (i)}
                  <li>
                    <button type="button" class="min" onclick={() => jump(x)}>{x.ts}</button>
                    <span>{x.text}{#if who(x)} <span class="faint">({who(x)})</span>{/if}</span>
                  </li>
                {/each}
              </ul>
            </div>
          {/if}
          <p class="faint small foot">Read from the words said, by plain rules — each line opens the minute it came from. {#if dg.agree}{plural(dg.agree, "figure")} agree with your documents.{/if}</p>
        </div>
      {/if}

      <div class="bar">
        <h3 class="tx-h">Transcript</h3>
        <input class="input" type="search" placeholder="Find in this call" aria-label="Find in this call" bind:value={find} />
        {#if find.trim()}<span class="faint small">{plural(hits, "line")}</span>{/if}
        <span class="faint small push">{plural(d.turns_total, "line")}</span>
      </div>

      <div class="script" aria-label="Transcript" data-testid="transcript">
        {#each shown as t (t.first)}
          <div class="turn" style:--slot={slots.get(t.speaker) ?? 0}>
            <div class="who"><span class="dot" aria-hidden="true"></span><b>{t.speaker}</b></div>
            <div class="said">
              {#each t.lines as l (l.n)}
                <p data-ts={l.ts} class:hit={lineMatches(l, find)}>
                  <span class="ts mono" title={l.locator}>{l.ts}</span>{l.text}
                </p>
              {/each}
            </div>
          </div>
        {/each}
        {#if !find.trim() && !showAll && lines.length > 8}
          <button type="button" class="btn btn--sm show-all" data-testid="show-all" onclick={() => (showAll = true)}>Show all {plural(d.turns_total, "line")}</button>
        {:else if d.more}
          <button type="button" class="btn btn--sm" onclick={() => void C.loadMore()}>Show the rest ({plural(d.more, "line")})</button>
        {/if}
      </div>
    {/if}
  </section>
</div>

<style>
  .calls { position: absolute; inset: 0; display: grid; grid-template-columns: minmax(260px, 340px) minmax(0, 1fr); }
  .list { border-right: 1px solid var(--line); padding: 20px 14px; display: grid; gap: 10px; align-content: start; overflow: auto; min-width: 0; }
  .list-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap; }
  .head-btns { display: inline-flex; gap: 6px; flex-wrap: wrap; }
  .btn--recsm { display: inline-flex; gap: 6px; align-items: center; }
  .btn--recsm .rdot { width: 8px; height: 8px; border-radius: 50%; background: var(--danger); display: inline-block; }
  .btn--recsm.on { border-color: var(--danger); color: var(--danger); }
  h1 { font-size: var(--fs-20, 20px); font-weight: 600; letter-spacing: -0.02em; margin: 0; }
  .rows { list-style: none; margin: 0; padding: 0; display: grid; gap: 4px; }
  .row { display: grid; gap: 2px; width: 100%; text-align: left; padding: 9px 10px; border-radius: calc(9px * var(--radius-scale)); border: 1px solid transparent; background: transparent; color: var(--text-1); cursor: pointer; min-width: 0; }
  .row:hover { background: var(--bg-1); }
  .row.on { background: var(--bg-2); border-color: var(--line); }
  .r-title { font-size: var(--fs-13); font-weight: 600; color: var(--text-0); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .view { overflow: auto; padding: 24px 32px 60px; display: grid; gap: 16px; align-content: start; grid-auto-rows: max-content; min-width: 0; }
  .title-edit { width: 100%; margin: 0; padding: 2px 6px; margin-left: -6px; border: 1px solid transparent; border-radius: 6px; background: transparent; color: var(--text-0); font: inherit; font-size: var(--fs-20, 20px); font-weight: 600; letter-spacing: -0.02em; text-overflow: ellipsis; }
  .title-edit:hover { border-color: var(--line); }
  .title-edit:focus { border-color: var(--accent); outline: none; background: var(--bg-1); }
  .sub { margin: 4px 0 0; font-size: var(--fs-13); color: var(--text-1); }
  .people { list-style: none; margin: 10px 0 0; padding: 0; display: flex; flex-wrap: wrap; gap: 6px 14px; }
  .people li { display: inline-flex; align-items: center; gap: 6px; }
  .chip--known { cursor: pointer; border: 1px solid var(--accent); background: transparent; color: var(--text-0); }
  .queue { border: 1px solid var(--line); border-radius: var(--r-panel); background: var(--bg-1); padding: 10px 12px; display: grid; gap: 8px; }
  .q-head { display: flex; align-items: center; justify-content: space-between; font-size: var(--fs-12); color: var(--text-0); }
  .queue ul { list-style: none; margin: 0; padding: 0; display: grid; gap: 10px; }
  .job { display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 2px 8px; align-items: center; font-size: var(--fs-12); }
  .j-name { color: var(--text-0); font-weight: 600; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .j-line { grid-column: 1; overflow-wrap: anywhere; }
  .bar-track { grid-column: 1; height: 4px; border-radius: 2px; background: var(--bg-2); overflow: hidden; }
  .bar-fill { display: block; height: 100%; background: var(--accent); transition: width 0.4s ease; }
  .job > .link { grid-column: 2; grid-row: 1; }
  .link { border: 0; background: transparent; padding: 0; font: inherit; font-size: var(--fs-12); color: var(--accent); cursor: pointer; text-decoration: underline dotted; text-underline-offset: 2px; }
  .spk { margin-top: 12px; border: 1px solid var(--line); border-radius: var(--r-panel); background: var(--bg-1); padding: 10px 12px; display: grid; gap: 6px; }
  .spk-h { font-size: var(--fs-12); color: var(--text-0); }
  .spk-note { margin: 0; }
  .spk ul { list-style: none; margin: 0; padding: 0; display: grid; gap: 6px; }
  .spk li { display: grid; grid-template-columns: 96px minmax(0, 260px); gap: 10px; align-items: center; }
  .spk-label { font-size: var(--fs-12); color: var(--text-2); }
  .spk li { grid-template-columns: 96px minmax(0, 260px) minmax(0, 1fr); }
  .sugg { display: inline-flex; gap: 6px; flex-wrap: wrap; }
  .sugg .chip { cursor: pointer; font-size: var(--fs-12); }
  .imported { margin: 4px 0 0; }
  .notcall { margin: 4px 0 0; font-size: var(--fs-12); }
  .partial { margin: 6px 0 0; font-size: var(--fs-12); color: var(--text-1); background: var(--bg-2); border-radius: 6px; padding: 5px 8px; }
  .digest { border: 1px solid var(--line); border-radius: var(--r-panel); background: var(--bg-1); padding: 12px 14px; display: grid; gap: 12px; }
  .blk { display: grid; gap: 6px; }
  .blk-h { display: inline-flex; align-items: center; gap: 6px; font-size: var(--fs-12); text-transform: none; color: var(--text-0); }
  .blk ul { list-style: none; margin: 0; padding: 0; display: grid; gap: 5px; }
  .blk li { display: grid; grid-template-columns: 56px minmax(0, 1fr) auto; gap: 8px; align-items: baseline; font-size: var(--fs-12); line-height: 1.45; color: var(--text-1); }
  .blk li > span { overflow-wrap: anywhere; min-width: 0; }
  .min { border: 0; background: transparent; padding: 0; font: inherit; font-family: var(--mono, monospace); color: var(--accent); cursor: pointer; text-align: left; }
  .src { border: 0; background: transparent; padding: 0; font: inherit; color: var(--accent); cursor: pointer; text-decoration: underline dotted; text-underline-offset: 2px; max-width: 220px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .foot { margin: 0; }
  .bar { display: flex; align-items: center; gap: 10px; }
  .bar .input { max-width: 320px; }
  .push { margin-left: auto; }
  .script { display: grid; gap: 14px; }
  .turn { display: grid; grid-template-columns: 150px minmax(0, 1fr); gap: 12px; --h: calc(var(--slot) * 57 + 205); }
  .who { display: flex; align-items: flex-start; gap: 7px; font-size: var(--fs-12); color: var(--text-0); padding-top: 2px; min-width: 0; }
  .who b { overflow-wrap: anywhere; font-weight: 600; }
  .dot { width: 8px; height: 8px; border-radius: 50%; margin-top: 4px; flex: none; background: hsl(var(--h) 60% 58%); }
  .said { display: grid; gap: 4px; min-width: 0; }
  .said p { margin: 0; font-size: var(--fs-13); line-height: 1.55; color: var(--text-1); overflow-wrap: anywhere; border-radius: 6px; padding: 1px 4px; }
  .said p.hit { background: color-mix(in srgb, var(--accent) 18%, transparent); color: var(--text-0); }
  :global(.said p.flash) { background: color-mix(in srgb, var(--accent) 28%, transparent); }
  .ts { font-size: var(--fs-11, 11px); color: var(--text-2); margin-right: 8px; }
  .err { color: var(--danger); font-size: var(--fs-13); }
  .drop-offer { border: 1px solid var(--accent); border-radius: var(--r-panel); background: var(--bg-1); padding: 10px 12px; display: flex; gap: 6px 12px; align-items: center; flex-wrap: wrap; font-size: var(--fs-13); }
  .drop-offer b { overflow-wrap: anywhere; }
  .recheck { margin: 0 0 8px; }
  .recheck :global(.quiet-note) { margin: 0 0 4px; }
  .recheck-list { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 2px; font-size: var(--fs-12); color: var(--text-2); }
  .recheck-list li { display: flex; gap: 8px; align-items: center; overflow-wrap: anywhere; }
  .offer-btns { display: inline-flex; gap: 8px; align-items: center; margin-left: auto; }
  .small { font-size: 12px; }
  @media (max-width: 860px) { .calls { grid-template-columns: 1fr; } .turn { grid-template-columns: 1fr; } }

  .tabs { display: flex; gap: 4px; border-bottom: 1px solid var(--line); }
  .tab { border: 0; background: transparent; color: var(--text-2); padding: 6px 8px; font: inherit; font-size: var(--fs-12); cursor: pointer; border-bottom: 2px solid transparent; margin-bottom: -1px; }
  .tab.on { color: var(--text-0); border-bottom-color: var(--accent); }
  .tab .count { display: inline-block; margin-left: 4px; min-width: 16px; padding: 0 5px; border-radius: 8px; background: var(--accent); color: var(--bg-0); font-size: 11px; text-align: center; }
  .queue { display: flex; gap: 8px; align-items: baseline; justify-content: space-between; font-size: var(--fs-12); padding: 2px 2px 6px; }
  .writing { color: var(--accent); }
  .live { display: flex; align-items: center; gap: 8px; padding: 8px 10px; border: 1px solid var(--danger); border-radius: calc(9px * var(--radius-scale)); background: transparent; color: var(--text-0); cursor: pointer; font: inherit; font-size: var(--fs-12); }
  .live .rdot { width: 8px; height: 8px; border-radius: 50%; background: var(--danger); }
  .bulk { display: flex; flex-wrap: wrap; gap: 6px 8px; align-items: center; padding: 8px 10px; border: 1px solid var(--accent); border-radius: var(--r-panel); background: var(--bg-1); font-size: var(--fs-12); }
  .bulk select { width: auto; max-width: 160px; }
  .out { margin: 0; font-size: var(--fs-12); color: var(--text-1); }
  .out.bad { color: var(--danger); }
  .days { display: grid; gap: 12px; }
  .day-h { margin: 0 0 4px; padding: 0 4px; font-size: var(--fs-11, 11px); font-weight: 600; letter-spacing: 0.04em; text-transform: uppercase; color: var(--text-2); }
  .item { position: relative; display: block; }
  .pick { position: absolute; left: 6px; top: 12px; z-index: 1; margin: 0; opacity: 0; }
  .item:hover .pick, .item:focus-within .pick, .item.has-sel .pick, .pick:checked { opacity: 1; }
  .item:has(.pick):hover .row, .item.has-sel:has(.pick) .row { padding-left: 28px; }
  .item:has(.pick:checked) .row { padding-left: 28px; background: var(--bg-2); }
  .row.waiting { opacity: 0.8; }
  .l1 { display: grid; grid-template-columns: auto minmax(0, 1fr) auto; gap: 8px; align-items: baseline; min-width: 0; }
  .r-time { font-size: var(--fs-11, 11px); min-width: 34px; }
  .tag { font-size: 11px; padding: 0 7px; border-radius: 999px; border: 1px solid var(--line); color: var(--text-1); max-width: 110px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .tag.not { color: var(--text-2); border-style: dashed; }
  .l2 { font-size: var(--fs-12); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .l2.err { color: var(--danger); }
  .more { justify-self: start; }
  .pick-hint { margin: 40px 0; max-width: 46ch; line-height: 1.5; }
  .where-row { margin: 8px 0 0; }
  .addr { user-select: text; overflow-wrap: anywhere; font-family: var(--mono, monospace); }
  .tx-h { margin: 0; font-size: var(--fs-13); font-weight: 600; color: var(--text-0); }
  .show-all { justify-self: start; }
</style>
