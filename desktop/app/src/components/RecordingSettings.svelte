<script lang="ts">
  // Settings › Calls › Recording (calls2b). Off until turned on, and turning it on shows what
  // recording a call means (consent laws differ). Then: the name on the microphone track, the live
  // transcript, the ⌃⌥⌘R shortcut, the opt-in calendar offer, and who writes the summary: ONE choice
  // for the whole app (a provider on this Mac, or the built-in summary with no model). Choosing a
  // provider the person has not agreed to shows its own disclosure first (Continue / Use built-in instead).
  import { untrack } from "svelte";
  import { recorder as R } from "../lib/stores/recorder.svelte";
  import { BUILTIN_LABEL, CONSENT_POINTS, LAYOUTS, MODEL_CHOICES, modelChoice, needsAgreement, recApi, writerValue, type LayoutKey } from "../lib/recorder";

  $effect(() => {
    untrack(() => {
      R.start();
      void R.loadSettings();
      void R.loadPerms();
    });
  });

  const st = $derived(R.settings);
  // cg279: the providers the person can choose (Claude Code keeps the id "claude-code")
  const readers = $derived(st?.providers ?? []);
  /** a provider picked whose disclosure the person has still to read: nothing is saved until Continue */
  let pending = $state<string | null>(null);
  const value = $derived(pending ?? (st ? writerValue(st) : "rules"));
  const pendingProvider = $derived(readers.find((p) => p.id === pending));
  const pendingDisclosure = $derived(pending && st ? st.disclosures?.[pending] : undefined);

  function choose(id: string) {
    if (id !== "rules" && needsAgreement(st, id)) {
      pending = id;
      return;
    }
    pending = null;
    void R.saveSettings({ summary_writer: id });
  }
  async function agree() {
    if (!pending || !pendingDisclosure) return;
    const id = pending;
    await R.saveSettings({ summary_writer: id, agreed: pendingDisclosure.version });
    pending = null;
  }
  let showConsent = $state(false);
  let name = $state<string | null>(null);
  let instr = $state<string | null>(null);

  function turnOn() {
    if (!st?.consent_ack_at) showConsent = true;
    else void R.saveSettings({ enabled: true });
  }
  // macOS's own state words, in plain words ("not_determined" is "not asked yet")
  const PERM_WORDS: Record<string, string> = { not_determined: "not asked yet", authorized: "allowed", granted: "allowed", denied: "not allowed", restricted: "not allowed on this Mac" };
  function permWord(v: string | null | undefined): string {
    return v ? (PERM_WORDS[v] ?? v.replaceAll("_", " ")) : "…";
  }
</script>

<h2 id="recording">Record calls</h2>
{#if !st}
  <p class="hint">{R.settingsError ?? "Loading…"}</p>
{:else}
  <div class="card" data-testid="rec-settings">
    <div class="top">
      <div class="t">
        <b>Recording</b>
        <span>
          {#if st.enabled}On. Record from the Calls tab{#if st.shortcut}, with ⌃⌥⌘R{/if} or from the menu bar while a call records. Your microphone and the sound this Mac plays are recorded — no bot joins the meeting.
          {:else}Off. Nothing is ever recorded unless you turn this on and then click Record.{/if}
        </span>
      </div>
      {#if st.enabled}
        <button type="button" class="btn btn--sm" onclick={() => void R.saveSettings({ enabled: false })}>Turn off</button>
      {:else}
        <button type="button" class="btn btn--primary btn--sm" onclick={turnOn}>Turn on recording</button>
      {/if}
    </div>
    {#if showConsent}
      <div class="consent" data-testid="rec-consent">
        <b>Before you turn it on</b>
        <ul>{#each CONSENT_POINTS as p, i (i)}<li>{p}</li>{/each}</ul>
        <p class="hint">This is not legal advice.</p>
        <div class="row">
          <button type="button" class="btn btn--primary btn--sm" onclick={() => { showConsent = false; void R.saveSettings({ enabled: true, consent_ack: true }); }}>I understand — turn on</button>
          <button type="button" class="btn btn--ghost btn--sm" onclick={() => (showConsent = false)}>Cancel</button>
        </div>
      </div>
    {/if}
    {#if !st.transcription.enabled || !st.transcription.installed}
      <p class="hint">A recording becomes a transcript with the call-transcription models above — turn those on too.</p>
    {/if}
    {#if R.settingsError}<p class="err">{R.settingsError}</p>{/if}
  </div>

  {#if st.enabled}
    <label class="field">
      <span><b>Your name on your microphone</b><br /><span class="hint">Your lines in every transcript are labelled with it (and it is matched to you in your project).</span></span>
      <input class="input" placeholder="Me" value={name ?? st.user_name} maxlength="80"
        oninput={(e) => (name = (e.currentTarget as HTMLInputElement).value)}
        onblur={() => { if (name != null && name !== st.user_name) void R.saveSettings({ user_name: name }); }} />
    </label>
    <label class="check">
      <input type="checkbox" checked={st.live_transcript} onchange={(e) => void R.saveSettings({ live_transcript: (e.currentTarget as HTMLInputElement).checked })} />
      <span><b>Show the transcript while recording</b><br /><span class="hint">About 20 seconds behind the call, on this Mac. Uses about 1–2 GB of memory while recording; the full transcript is made after the call either way.</span></span>
    </label>
    <label class="check">
      <input type="checkbox" checked={st.shortcut} onchange={(e) => void R.saveSettings({ shortcut: (e.currentTarget as HTMLInputElement).checked })} />
      <span><b>⌃⌥⌘R starts and stops a recording</b><br /><span class="hint">From any app. It starts with your last settings, so tell the participants first.</span></span>
    </label>
    <label class="check">
      <input type="checkbox" checked={st.floating_bar !== false} data-testid="floating-bar-setting" onchange={(e) => void R.saveSettings({ floating_bar: (e.currentTarget as HTMLInputElement).checked })} />
      <span><b>Show the floating bar while recording</b><br /><span class="hint">A small bar above your other windows with the level, pause, stop and a menu (including “Mute my side”). It shows nothing but the recording's own state and goes away when you stop.</span></span>
    </label>
    <label class="check">
      <input type="checkbox" checked={!!st.mute_shortcut} data-testid="mute-shortcut-setting" onchange={(e) => void R.saveSettings({ mute_shortcut: (e.currentTarget as HTMLInputElement).checked })} />
      <span><b>⌃⌥⌘M mutes and unmutes your side</b><br /><span class="hint">From any app, while recording. It is CanonGraph's own mute: it records your side as silence and does not touch your Mac's volume or the call app. Off by default.</span></span>
    </label>
    <label class="check">
      <input type="checkbox" checked={st.mic_offer} onchange={(e) => void R.saveSettings({ mic_offer: (e.currentTarget as HTMLInputElement).checked })} />
      <span><b>Offer to record when a call starts</b><br /><span class="hint">When another app has used your microphone for 15 seconds, a small pop-up offers to record. It only checks whether the microphone is in use, never what it hears, and it never records by itself.</span></span>
    </label>
<label class="check">
      <input type="checkbox" checked={st.calendar} onchange={(e) => void R.saveSettings({ calendar: (e.currentTarget as HTMLInputElement).checked })} />
      <span><b>Use my calendar for meetings</b><br /><span class="hint">When a meeting with other people or a video link starts, CanonGraph offers to record it, and a recording you start inside a meeting picks up its title and who was invited (invited is not proof they were there). It never records by itself. macOS asks for calendar access once; the calendar is read on this Mac only.</span></span>
    </label>
    <label class="check">
      <input type="checkbox" checked={st.keep_audio} onchange={(e) => void R.saveSettings({ keep_audio: (e.currentTarget as HTMLInputElement).checked })} />
      <span><b>Keep the audio after transcribing</b><br /><span class="hint">Off (the default): the recording is deleted from this Mac as soon as its transcript is saved.</span></span>
    </label>

    <h3 id="summaries">Summaries</h3>
    <p class="hint" data-testid="writer-intro">Summaries are written by:</p>
    <div class="radio" data-testid="summary-writer">
      {#each readers as p (p.id)}
        <label class="check" data-testid={`sum-reader-${p.id}`}>
          <input type="radio" name="sum-writer" checked={value === p.id} onchange={() => choose(p.id)} />
          <span><b>{p.label}</b> <span class="hint">— who receives the text: {p.receiver}.
            {#if p.ready}Ready.{:else}Not available now: {p.why ?? "not ready"}.{/if}</span></span>
        </label>
      {/each}
      <label class="check" data-testid="sum-reader-rules">
        <input type="radio" name="sum-writer" checked={value === "rules"} onchange={() => choose("rules")} />
        <span><b>{BUILTIN_LABEL}</b> <span class="hint">— figures, decisions, action items and questions picked out by rule. Nothing leaves the Mac.</span></span>
      </label>
    </div>
    {#if st.writer.choice === null}
      <p class="hint" data-testid="writer-default">{st.writer.provider ? `You have not chosen yet: ${st.writer.label} is used until you do.` : "You have not chosen yet, and no model is available on this Mac, so the built-in summary is used."}</p>
    {/if}
    {#if pending && pendingDisclosure}
      <div class="consent" data-testid="writer-disclosure">
        <b>{pendingProvider?.label ?? "This provider"} would write your summaries</b>
        <p class="hint">{pendingDisclosure.text}</p>
        <div class="row">
          <button type="button" class="btn btn--primary btn--sm" data-testid="writer-continue" onclick={() => void agree()}>Continue</button>
          <button type="button" class="btn btn--sm" data-testid="writer-builtin" onclick={() => { pending = null; void R.saveSettings({ summary_writer: "rules" }); }}>Use built-in instead</button>
        </div>
      </div>
    {:else if st.writer.provider && needsAgreement(st, st.writer.provider)}
      <p class="hint" data-testid="writer-needs-agreement">Nothing is sent until you have read what {st.writer.label} receives: you will be asked on the first call.</p>
    {/if}
    <div class="radio" data-testid="summary-model">
      <p class="hint">How carefully a summary is written:</p>
      {#each MODEL_CHOICES as m (m.key)}
        <label class="check" data-testid={`sum-model-${m.key}`}>
          <input type="radio" name="sum-model" checked={modelChoice(st) === m.key} onchange={() => void R.saveSettings({ summary_model: m.value })} />
          <span><b>{m.label}</b></span>
        </label>
      {/each}
      <p class="hint" data-testid="sum-model-hint">This chooses between Claude Code's capable and quick models. Codex, the model on this Mac and a command use their own model.</p>
    </div>
    <p class="hint" data-testid="writer-limit">{st.sent_line}</p>
    <div class="memsw" data-testid="memory-no-model">
      <label class="check">
        <input type="checkbox" checked={st.memory.no_model} onchange={(e) => void R.saveSettings({ memory_no_model: (e.currentTarget as HTMLInputElement).checked })} />
        <span><b>No model for this project</b><br /><span class="hint">For a sensitive project: its calls always get the built-in summary, whoever is chosen above. A summary already written is kept.</span></span>
      </label>
    </div>
    {#if st.unfiled.no_model}
      <div class="memsw" data-testid="unfiled-no-model">
        <p class="hint">You had turned written summaries off for calls you have not filed yet, so they still get the built-in summary.</p>
        <button type="button" class="btn btn--sm" data-testid="unfiled-no-model-clear" onclick={() => void R.saveSettings({ unfiled_no_model: false })}>Write them with the model</button>
      </div>
    {/if}
    <label class="field">
      <span><b>Default layout in this project</b></span>
      <select class="input" value={st.memory.layout} onchange={(e) => void R.saveSettings({ layout: (e.currentTarget as HTMLSelectElement).value as LayoutKey })}>
        {#each LAYOUTS as l (l.key)}<option value={l.key}>{l.label} — {l.hint}</option>{/each}
      </select>
    </label>
    <label class="field">
      <span><b>Custom instructions for this project's summaries</b><br /><span class="hint">E.g. "Always list customer concentration and key-person risks." Used by written summaries.</span></span>
      <textarea class="input" rows="3" maxlength="2000" value={instr ?? st.memory.instructions}
        oninput={(e) => (instr = (e.currentTarget as HTMLTextAreaElement).value)}
        onblur={() => { if (instr != null && instr !== st.memory.instructions) void R.saveSettings({ instructions: instr }); }}></textarea>
    </label>

    <h3>Permissions</h3>
    <ul class="perms">
      <li><span>Microphone</span><span class="faint">{permWord(R.perms?.microphone)}</span>
        <button type="button" class="link" onclick={() => void recApi.openSettings("microphone")}>Open System Settings</button></li>
      <li><span>System Audio Recording (the other side of the call)</span><span class="faint">{R.perms?.system_audio_supported === false ? "needs macOS 14.4+" : "asked at the first recording"}</span>
        <button type="button" class="link" onclick={() => void recApi.openSettings("system_audio")}>Open System Settings</button></li>
      {#if st.calendar}<li><span>Calendars</span><span class="faint">{permWord(R.perms?.calendar)}</span>
        <button type="button" class="link" onclick={() => void recApi.openSettings("calendars")}>Open System Settings</button></li>{/if}
    </ul>
    <p class="hint">macOS remembers these against this copy of CanonGraph. After an update it may ask again.</p>
  {/if}
{/if}

<style>
  h2 { font-size: var(--fs-16, 16px); font-weight: 600; margin: 30px 0 8px; }
  h3 { font-size: var(--fs-13); font-weight: 600; margin: 22px 0 6px; }
  .card { border: 1px solid var(--line); border-radius: var(--r-panel); background: var(--bg-1); padding: 14px; display: grid; gap: 12px; max-width: 640px; }
  .top { display: flex; align-items: center; gap: 12px; }
  .t { display: grid; gap: 2px; flex: 1; min-width: 0; font-size: var(--fs-12); color: var(--text-1); }
  .t b { color: var(--text-0); font-size: var(--fs-13); }
  .consent { display: grid; gap: 8px; border-top: 1px solid var(--line); padding-top: 10px; font-size: var(--fs-13); }
  .consent ul { margin: 0; padding-left: 18px; display: grid; gap: 6px; color: var(--text-1); line-height: 1.5; }
  .row { display: flex; gap: 8px; }
  .check { display: flex; gap: 10px; align-items: flex-start; margin-top: 14px; max-width: 640px; font-size: var(--fs-13); }
  .radio .check { margin-top: 8px; }
  .memsw { margin-top: 14px; display: grid; gap: 4px; max-width: 640px; }
  .memsw .check { margin-top: 0; }
  .field { display: grid; gap: 6px; margin-top: 14px; max-width: 640px; font-size: var(--fs-13); }
  .perms { list-style: none; margin: 0; padding: 0; display: grid; gap: 6px; max-width: 640px; font-size: var(--fs-12); }
  .perms li { display: grid; grid-template-columns: minmax(0, 1fr) auto auto; gap: 12px; align-items: baseline; }
  .perms li > .faint, .perms li > .link { white-space: nowrap; }
  .hint { font-size: var(--fs-12); color: var(--text-2); line-height: 1.5; margin: 0; max-width: 64ch; }
  .err { color: var(--danger); font-size: var(--fs-12); margin: 0; }
  .faint { color: var(--text-2); }
  .link { border: 0; background: transparent; padding: 0; font: inherit; color: var(--accent); cursor: pointer; text-decoration: underline dotted; text-underline-offset: 2px; }
</style>
