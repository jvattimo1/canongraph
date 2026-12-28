<script lang="ts">
  // calls2b — record a call: set it up (title, memory, summary layout, who is on it, "I've told
  // them"), then the live view: the clock, a level meter per track, pause / stop, the transcript
  // about 20 s behind, and a notes pad whose every note is stamped with the call time. The audio is
  // the microphone (you) and what the Mac plays (the others); no bot joins the meeting.
  import { untrack } from "svelte";
  import Icon from "./Icon.svelte";
  import { recorder as R } from "../lib/stores/recorder.svelte";
  import { memory } from "../lib/stores/memory.svelte";
  import { ui } from "../lib/stores/ui.svelte";
  import { trapTab } from "../lib/focustrap";
  import CallBrief from "./CallBrief.svelte";
  import { briefOffered, splitNames } from "../lib/brief";
  import { atBottom,
    CONSENT_POINTS, DECIDE_LATER, DECIDE_LATER_LABEL, LAYOUTS, clockText, modelWritesFor, recApi, liveLine, liveTurns, meterBars, notesOrdered, pendingLine, silenceWarning, trackHint, type LayoutKey,
  } from "../lib/recorder";

  $effect(() => {
    untrack(() => {
      R.start();
      void R.loadPerms();
      void R.loadPending();
    });
  });

  // s8: the consent dialog answers Escape like "Not now" and takes focus when it opens
  let consentEl: HTMLDivElement | undefined = $state();
  $effect(() => {
    if (R.consentOpen && consentEl) consentEl.focus(); // the dialog itself, never "I understand"
  });
  function onKey(e: KeyboardEvent) {
    if (!R.consentOpen) return;
    if (e.key === "Escape") {
      e.preventDefault();
      e.stopPropagation();
      R.consentOpen = false;
    } else if (e.key === "Tab" && consentEl) {
      // Tab stays inside the dialog while it is open
      const items = Array.from(consentEl.querySelectorAll<HTMLElement>("button:not([disabled])"));
      const to = trapTab<HTMLElement>(items, consentEl, document.activeElement as HTMLElement | null, e.shiftKey, (el) => !!el && consentEl!.contains(el));
      if (to) {
        e.preventDefault();
        to.focus();
      }
    }
  }

  const st = $derived(R.status);
  const live = $derived(st.phase === "recording" || st.phase === "paused");
  const turns = $derived(liveTurns(R.live?.segments ?? []));
  const notes = $derived(notesOrdered(R.notes));
  const BARS = 14;
  /** cg317: the people the form names (typed, or filled in from the calendar's event): the brief is offered for them */
  const draftNames = $derived(splitNames(R.draft.attendees));

  // a note is stamped at the moment typing began, not when Enter was pressed
  let noteText = $state("");
  let noteAt = $state<number | null>(null);
  function onNoteInput(v: string) {
    noteText = v;
    if (v.trim() && noteAt == null) noteAt = st.elapsed_s;
    if (!v.trim()) noteAt = null;
  }
  async function submitNote() {
    if (await R.addNote(noteText, noteAt ?? undefined)) {
      noteText = "";
      noteAt = null;
    }
  }
  let editing = $state<string | null>(null);
  let editText = $state("");

  // The live transcript follows the newest line only while the person is at the bottom. Once they scroll
  // up to read, it stays where they put it (new lines no longer pull it down) until they return to the
  // bottom themselves or press "Jump to latest".
  let scroller: HTMLDivElement | undefined = $state();
  let following = $state(true);
  function onScroll() {
    if (scroller) following = atBottom(scroller.scrollHeight, scroller.scrollTop, scroller.clientHeight);
  }
  function jumpToLatest() {
    following = true;
    if (scroller) scroller.scrollTop = scroller.scrollHeight;
  }
  $effect(() => {
    void turns.length;
    if (scroller && untrack(() => following)) scroller.scrollTop = scroller.scrollHeight;
  });

  function hint(kind: "mic" | "system") {
    return trackHint(kind, kind === "mic" ? st.mic : st.system, st.elapsed_s, R.perms);
  }
</script>

<svelte:window onkeydown={onKey} />

{#if R.consentOpen}
  <div class="consent-back" role="presentation">
    <div class="consent" role="dialog" aria-modal="true" aria-labelledby="consent-h" data-testid="consent" tabindex="-1" bind:this={consentEl}>
      <h2 id="consent-h">Before you record a call</h2>
      <ul>
        {#each CONSENT_POINTS as p, i (i)}<li>{p}</li>{/each}
      </ul>
      <p class="faint small">This is not legal advice. When in doubt, ask everyone on the call and keep their answer.</p>
      <div class="row-end">
        <button type="button" class="btn btn--ghost" onclick={() => (R.consentOpen = false)}>Not now</button>
        <button type="button" class="btn btn--primary" onclick={() => void R.acknowledgeConsent()}>I understand</button>
      </div>
    </div>
  </div>
{/if}

<section class="rec" aria-label="Record a call" data-testid="record-panel">
  {#if !live}
    <header class="rh">
      <h2><Icon name="mic" size={16} /> Record a call</h2>
      <button type="button" class="link" onclick={() => (R.panelOpen = false)}>Close</button>
    </header>

    {#if R.meeting}
      <div class="meeting" data-testid="meeting-offer">
        <b>{R.meeting.title || "A meeting"} is starting</b>
        {#if R.meeting.attendees.length}<span class="faint small">with {R.meeting.attendees.join(", ")}</span>{/if}
        <span class="row-end">
          <button type="button" class="btn btn--sm" onclick={() => R.openPanel(R.meeting)}>Use these details</button>
          <button type="button" class="link" onclick={() => R.dismissMeeting()}>Dismiss</button>
        </span>
      </div>
    {/if}

    {#if R.blocked && R.blocked !== "Loading…"}
      <div class="blocked" role="status">
        <span>{R.blocked}</span>
        {#if R.settings && !R.settings.consent_ack_at && R.settings.enabled}
          <button type="button" class="btn btn--sm" onclick={() => (R.consentOpen = true)}>Read it</button>
        {:else}
          <button type="button" class="btn btn--sm" onclick={() => ui.go("settings", "calls")}>Open Settings › Calls</button>
        {/if}
      </div>
    {/if}

    <div class="form">
      <label>
        <span class="lab">Title</span>
        <input class="input" placeholder="Harbor Foods — management call" bind:value={R.draft.title} maxlength="140" />
      </label>
      <label>
        <span class="lab">Who is on it <span class="faint">(optional — filled in from your calendar when you allow it; names here replace it)</span></span>
        <input class="input" placeholder="Dana Kline, Marcus Webb" bind:value={R.draft.attendees} />
      </label>
      {#if briefOffered(draftNames)}<CallBrief names={draftNames} onopen={(id) => ui.go("calls", id)} />{/if}
      <div class="two">
        <label>
          <span class="lab">Project <span class="faint">(optional)</span></span>
          <select class="input" bind:value={R.draft.memory} aria-label="Project" data-testid="record-project">
            <option value={DECIDE_LATER}>{DECIDE_LATER_LABEL}</option>
            {#each memory.memories as m (m.name)}<option value={m.name}>{m.name}</option>{/each}
          </select>
        </label>
        <label>
          <span class="lab">Summary layout</span>
          <select class="input" bind:value={R.draft.layout} aria-label="Summary layout">
            {#each LAYOUTS as l (l.key)}<option value={l.key} title={l.hint}>{l.label}</option>{/each}
          </select>
        </label>
      </div>
      <label class="check">
        <input type="checkbox" bind:checked={R.draft.told} />
        <span>I've told the participants that I'm recording <span class="faint">(kept with the call)</span></span>
      </label>
    </div>

    {#if R.perms?.microphone === "denied" || R.perms?.microphone === "restricted"}
      <p class="warn small">CanonGraph may not use the microphone. <button type="button" class="link" onclick={() => void recApi.openSettings("microphone")}>Open System Settings</button></p>
    {/if}
    {#if R.perms && !R.perms.system_audio_supported}
      <p class="warn small">This Mac runs macOS {R.perms.macos}: only your microphone can be recorded. Recording the other side needs macOS 14.4 or later.</p>
    {/if}

    <div class="go">
      <button type="button" class="btn btn--rec" disabled={R.busy || !!R.blocked} onclick={() => void R.record()} data-testid="record-start">
        <span class="rdot" aria-hidden="true"></span> Record
      </button>
      {#if R.settings?.shortcut && R.settings?.enabled}<span class="faint small">or press ⌃⌥⌘R anywhere</span>{/if}
    </div>
    {#if R.error}<p class="err small" role="alert">{R.error}</p>{/if}
    <p class="faint small privacy">
      Records your microphone and the sound this Mac plays — no bot joins the meeting. Everything stays on this Mac;
      {#if !R.draft.memory}{#if R.settings?.writer?.provider && !R.settings.unfiled?.no_model}only the transcript and your notes are sent to {R.settings.writer.label}, to write the summary, even while the call waits in Calls › To sort (the choice in Settings › Calls).{:else}nothing is uploaded while it waits in Calls › To sort.{/if}
      {:else if modelWritesFor(R.settings, R.draft.memory)}only the transcript and your notes are sent to {R.settings?.writer.label}, to write the summary (the choice in Settings › Calls).{:else}nothing is uploaded.{/if}
      {#if R.draft.memory && R.settings?.writer?.provider && !modelWritesFor(R.settings, R.draft.memory)}<span data-testid="rec-memory-off">This project is set to use no model for summaries.</span>{/if}
    </p>

    {#if R.pending.length}
      <div class="pending" data-testid="pending">
        <b class="small">Recordings not transcribed yet</b>
        <ul>
          {#each R.pending as p (p.id)}
            <li>
              <span class="small">{pendingLine(p)}</span>
              <button type="button" class="link" onclick={() => void R.finish(p.id)}>Transcribe</button>
              <button type="button" class="link danger" onclick={() => void R.discard(p.id)}>Delete</button>
            </li>
          {/each}
        </ul>
      </div>
    {/if}
  {:else}
    <header class="live-h" data-testid="live">
      <span class="state" class:paused={st.phase === "paused"}>
        <span class="rdot" class:pulse={st.phase === "recording"} aria-hidden="true"></span>
        {st.phase === "paused" ? "Paused" : "Recording"}
      </span>
      <span class="clock mono" aria-label="Call time">{clockText(st.elapsed_s)}</span>
      <input class="input title-in" value={st.title ?? ""} aria-label="Title" maxlength="140"
        onchange={(e) => void R.update({ title: (e.currentTarget as HTMLInputElement).value })} />
      <span class="push"></span>
      {#if st.phase === "paused"}
        <button type="button" class="btn btn--sm" onclick={() => void R.resume()}><Icon name="record" size={12} /> Resume</button>
      {:else}
        <button type="button" class="btn btn--sm" onclick={() => void R.pause()}><Icon name="pause" size={12} /> Pause</button>
      {/if}
      <button type="button" class="btn btn--sm" aria-pressed={!!st.mic?.muted} data-testid="record-mute" title="CanonGraph's own mute: your side is recorded as silence. It does not change your Mac's volume or the call app." onclick={() => void R.setMuted(!st.mic?.muted)}><Icon name="mic" size={12} /> {st.mic?.muted ? "Unmute my side" : "Mute my side"}</button>
      <button type="button" class="btn btn--sm btn--stop" disabled={R.busy} onclick={() => void R.stop()} data-testid="record-stop"><Icon name="stop" size={12} /> Stop</button>
    </header>
    {#if st.invited?.length}
      <p class="faint small" data-testid="invited">Invited (from your calendar, not proof they are on the call): {st.invited.join(", ")}</p>
      <CallBrief names={st.invited} onopen={(id) => ui.go("calls", id)} />
    {/if}

    <div class="meta-row">
      <label class="small">Into
        <select class="input sm" value={st.unsorted ? DECIDE_LATER : (st.memory ?? memory.active ?? "")} aria-label="Project"
          onchange={(e) => { const v = (e.currentTarget as HTMLSelectElement).value; void R.update(v === DECIDE_LATER ? { unsorted: true } : { memory: v }); }}>
          <option value={DECIDE_LATER}>{DECIDE_LATER_LABEL}</option>
          {#each memory.memories as m (m.name)}<option value={m.name}>{m.name}</option>{/each}
        </select>
      </label>
      <label class="small">Layout
        <select class="input sm" value={st.layout ?? "auto"} onchange={(e) => void R.update({ layout: (e.currentTarget as HTMLSelectElement).value as LayoutKey })} aria-label="Summary layout">
          {#each LAYOUTS as l (l.key)}<option value={l.key}>{l.label}</option>{/each}
        </select>
      </label>
      <label class="check small">
        <input type="checkbox" checked={st.consent_told} onchange={(e) => void R.update({ consent_told: (e.currentTarget as HTMLInputElement).checked })} />
        I've told the participants
      </label>
    </div>

    <div class="meters">
      {#each [{ k: "mic" as const, label: R.settings?.user_name || "You (microphone)", t: st.mic }, { k: "system" as const, label: "Others (the Mac's sound)", t: st.system }] as m (m.k)}
        <div class="meter">
          <span class="m-l small"><Icon name={m.k === "mic" ? "mic" : "monitor"} size={12} /> {m.label}</span>
          <span class="bars" role="meter" aria-label={`${m.label} level`} aria-valuemin="0" aria-valuemax="1" aria-valuenow={m.t?.level ?? 0}>
            {#each Array(BARS) as _, i (i)}<span class="b" class:on={i < meterBars(m.t?.level, BARS)} class:hot={i >= BARS - 2}></span>{/each}
          </span>
          {#if m.k === "system" && silenceWarning(m.t)}<span class="m-hint warn small" data-testid="no-sound-warning">{silenceWarning(m.t)}</span>{:else if hint(m.k)}<span class="m-hint warn small">{hint(m.k)}</span>{:else if m.t?.device}<span class="m-hint faint small">{m.t.device}</span>{/if}
        </div>
      {/each}
    </div>

    <div class="cols">
      <div class="pane">
        <b class="pane-h small">Live transcript</b>
        <div class="live-script" bind:this={scroller} onscroll={onScroll} aria-live="polite" data-testid="live-script">
          {#each turns as t, i (i)}
            <p class:me={t.track === "mic"}><span class="ts mono">{clockText(t.start_s)}</span><b>{t.speaker}</b> {t.text}</p>
          {/each}
        </div>
        {#if !following}<button type="button" class="btn btn--sm latest" data-testid="jump-to-latest" onclick={jumpToLatest}>Jump to latest</button>{/if}
        <span class="faint small">{liveLine(R.live, st.phase)}</span>
      </div>
      <div class="pane">
        <b class="pane-h small">Your notes</b>
        <textarea class="input notes-in" rows="3" placeholder="Type a note, Enter to add it at this moment of the call"
          value={noteText} oninput={(e) => onNoteInput((e.currentTarget as HTMLTextAreaElement).value)}
          onkeydown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); void submitNote(); } }}
          aria-label="Add a note"></textarea>
        <ul class="notes" data-testid="notes">
          {#each notes as n (n.id)}
            <li>
              <span class="ts mono">{clockText(n.at_s)}</span>
              {#if editing === n.id}
                <input class="input sm" bind:value={editText} aria-label="Edit note"
                  onkeydown={(e) => { if (e.key === "Enter") { void R.editNote(n.id, editText); editing = null; } if (e.key === "Escape") editing = null; }} />
              {:else}
                <span class="n-t">{n.text}</span>
                <button type="button" class="link" onclick={() => { editing = n.id; editText = n.text; }}>Edit</button>
                <button type="button" class="link danger" onclick={() => void R.editNote(n.id, null)} aria-label="Delete note">×</button>
              {/if}
            </li>
          {/each}
        </ul>
      </div>
    </div>
    {#if R.error}<p class="err small" role="alert">{R.error}</p>{/if}
  {/if}
</section>

<style>
  .rec { border: 1px solid var(--line); border-radius: var(--r-panel); background: var(--bg-1); padding: 14px 16px; display: grid; gap: 12px; }
  .rh, .live-h { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
  .rh h2 { margin: 0; font-size: var(--fs-15, 15px); font-weight: 600; display: inline-flex; gap: 8px; align-items: center; }
  .rh .link { margin-left: auto; }
  .form { display: grid; gap: 10px; max-width: 620px; }
  .form label { display: grid; gap: 4px; }
  .two { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; }
  .lab { font-size: var(--fs-12); color: var(--text-1); }
  .check { display: flex !important; gap: 8px; align-items: center; font-size: var(--fs-12); color: var(--text-1); }
  .go { display: flex; gap: 12px; align-items: center; }
  .btn--rec { background: var(--danger); color: white; border-color: transparent; display: inline-flex; gap: 8px; align-items: center; padding: 8px 18px; font-weight: 600; }
  .btn--rec:disabled { opacity: 0.5; }
  .btn--stop { border-color: var(--danger); color: var(--danger); }
  .rdot { width: 10px; height: 10px; border-radius: 50%; background: currentColor; display: inline-block; }
  .btn--rec .rdot { background: white; }
  .state { display: inline-flex; align-items: center; gap: 7px; font-weight: 600; color: var(--danger); font-size: var(--fs-13); }
  .state .rdot { background: var(--danger); }
  .state.paused { color: var(--text-1); }
  .state.paused .rdot { background: var(--text-2); }
  .pulse { animation: pulse 1.4s ease-in-out infinite; }
  @keyframes pulse { 50% { opacity: 0.25; } }
  :global([data-reduced-motion="true"]) .pulse { animation: none; }
  .clock { font-size: var(--fs-20, 20px); font-weight: 600; letter-spacing: 0.02em; }
  .title-in { max-width: 320px; }
  .push { flex: 1; }
  .meta-row { display: flex; gap: 16px; flex-wrap: wrap; align-items: center; color: var(--text-1); }
  .meta-row label { display: inline-flex; gap: 6px; align-items: center; }
  .meters { display: grid; gap: 8px; }
  .meter { display: grid; grid-template-columns: 210px auto minmax(0, 1fr); gap: 10px; align-items: center; }
  .m-l { display: inline-flex; gap: 6px; align-items: center; color: var(--text-0); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .bars { display: inline-flex; gap: 2px; }
  .b { width: 7px; height: 12px; border-radius: 2px; background: var(--bg-2); }
  .b.on { background: var(--accent); }
  .b.on.hot { background: var(--danger); }
  .m-hint { overflow-wrap: anywhere; }
  .cols { display: grid; grid-template-columns: minmax(0, 1.4fr) minmax(0, 1fr); gap: 14px; }
  .pane { display: grid; gap: 6px; align-content: start; min-width: 0; }
  .pane-h { color: var(--text-0); }
  .live-script { max-height: 340px; min-height: 120px; overflow: auto; display: grid; gap: 6px; align-content: start; border: 1px solid var(--line); border-radius: 8px; padding: 8px 10px; background: var(--bg-0, transparent); }
  .latest { justify-self: start; }
  .live-script p { margin: 0; font-size: var(--fs-13); line-height: 1.5; color: var(--text-1); overflow-wrap: anywhere; }
  .live-script p b { color: var(--text-0); margin-right: 4px; }
  .live-script p.me b { color: var(--accent); }
  .ts { font-size: var(--fs-11, 11px); color: var(--text-2); margin-right: 8px; }
  .notes-in { resize: vertical; font: inherit; font-size: var(--fs-13); }
  .notes { list-style: none; margin: 0; padding: 0; display: grid; gap: 4px; max-height: 260px; overflow: auto; }
  .notes li { display: flex; gap: 6px; align-items: baseline; font-size: var(--fs-13); }
  .n-t { flex: 1; overflow-wrap: anywhere; color: var(--text-1); }
  .meeting, .blocked, .pending { border: 1px solid var(--line); border-radius: 8px; padding: 8px 10px; display: flex; gap: 8px; align-items: center; flex-wrap: wrap; font-size: var(--fs-13); background: var(--bg-2); }
  .pending { display: grid; }
  .pending ul { list-style: none; margin: 0; padding: 0; display: grid; gap: 4px; }
  .pending li { display: flex; gap: 10px; align-items: baseline; }
  .row-end { display: flex; gap: 8px; justify-content: flex-end; margin-left: auto; align-items: center; }
  .link { border: 0; background: transparent; padding: 0; font: inherit; font-size: var(--fs-12); color: var(--accent); cursor: pointer; text-decoration: underline dotted; text-underline-offset: 2px; }
  .link.danger { color: var(--danger); }
  .privacy { margin: 0; max-width: 70ch; }
  .warn { color: var(--warn); margin: 0; }
  .err { color: var(--danger); margin: 0; }
  .small { font-size: 12px; }
  .faint { color: var(--text-2); }
  .consent-back { position: fixed; inset: 0; background: color-mix(in srgb, black 45%, transparent); display: grid; place-items: center; z-index: 50; }
  .consent { background: var(--bg-1); border: 1px solid var(--line); border-radius: var(--r-panel); padding: 20px 22px; max-width: 560px; display: grid; gap: 10px; }
  .consent h2 { margin: 0; font-size: var(--fs-17, 17px); }
  .consent ul { margin: 0; padding-left: 18px; display: grid; gap: 8px; font-size: var(--fs-13); line-height: 1.5; color: var(--text-1); }
  @media (max-width: 900px) { .cols, .two { grid-template-columns: 1fr; } .meter { grid-template-columns: 1fr; } }
</style>
