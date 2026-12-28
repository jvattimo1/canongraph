// calls2b — the live recording, app-wide: the shell's status (levels, clock), the near-live
// transcript, the notes pad, the recordings waiting to be transcribed, and the three ways a
// recording starts besides the button (the ⌃⌥⌘R shortcut, the menu-bar item, the calendar offer).

import { bus, EVENTS } from "../bus";
import { errorMessage, isCancelled } from "../errors";
import { transport } from "../transport";
import {
  cannotRecord, defaultTitle, destinationOf, finishArgs, localDate, recApi, type LayoutKey, type LiveTranscript, type Meeting, type Permissions,
  type RecNote, type RecSettings, type RecStatus, type SessionManifest,
} from "../recorder";
import { callsStore } from "./calls.svelte";
import { ui } from "./ui.svelte";
import { usageEvent } from "../usageEvent";

const IDLE: RecStatus = {
  phase: "idle", session_id: null, title: null, memory: null, layout: null, consent_told: false, elapsed_s: 0,
  mic: null, system: null, notes: 0, shortcut: null, calendar: false,
};

export class RecorderStore {
  status = $state<RecStatus>(IDLE);
  settings = $state<RecSettings | null>(null);
  settingsError = $state<string | null>(null);
  perms = $state<Permissions | null>(null);
  live = $state<LiveTranscript | null>(null);
  notes = $state<RecNote[]>([]);
  pending = $state<SessionManifest[]>([]);
  busy = $state(false);
  error = $state<string | null>(null);
  /** the setup form; `memory` "" is "Decide later" (cg155: the default — no project decision needed) */
  draft = $state({ title: "", memory: "" as string, layout: "auto" as LayoutKey, attendees: "", told: false });
  /** the calendar's offer, shown as a banner until acted on */
  meeting = $state<Meeting | null>(null);
  /** the record panel is open in the Calls tab */
  panelOpen = $state(false);
  /** the first-use consent notice is showing */
  consentOpen = $state(false);
  private started = false;
  private liveTimer: ReturnType<typeof setTimeout> | null = null;

  get live_(): boolean {
    return this.status.phase === "recording" || this.status.phase === "paused";
  }
  get blocked(): string | null {
    return cannotRecord(this.settings, this.status.phase);
  }

  /** Once, at app start: listen to the shell and load what is waiting. */
  start() {
    if (this.started) return;
    this.started = true;
    void this.boot();
  }

  private async boot() {
    const t = transport();
    t.listen("rec://status", (p) => this.onStatus(p as RecStatus));
    t.listen("rec://stopped", (p) => void this.onStopped(p as SessionManifest));
    t.listen("rec://call-ended", () => ui.toast("ok", "The call ended", "The recording stopped by itself."));
    t.listen("rec://shortcut", () => void this.onShortcut());
    // cg212: "Open" on the floating bar after a recording was saved: the Calls screen
    t.listen("rec://show-calls", () => ui.go("calls"));
    t.listen("rec://meeting", (p) => this.onMeeting(p as Meeting));
    t.listen("rec://meeting-accept", (p) => this.openPanel((p as Meeting | null) ?? this.meeting));
    bus.on(EVENTS.MEMORY_SWITCHED, () => void this.loadSettings());
    try {
      this.status = await recApi.status();
    } catch {
      /* an older shell: no recorder */
    }
    await this.loadSettings();
    await this.loadPending();
    if (this.live_) {
      this.notes = await recApi.notes().catch(() => []);
      this.pollLive();
    }
  }

  async loadSettings() {
    try {
      this.settings = await recApi.settings();
      this.settingsError = null;
      if (!this.draft.layout || this.draft.layout === "auto") this.draft.layout = this.settings.memory.layout;
      // the shell's shortcut and calendar follow the settings (both off while recording is off)
      void recApi.shortcut(this.settings.enabled && this.settings.shortcut).catch(() => {});
      void recApi.calendar(this.settings.enabled && this.settings.calendar).catch(() => {});
      void recApi.micWatch(this.settings.enabled && this.settings.mic_offer).catch(() => {});
      void recApi.muteShortcut(this.settings.enabled && !!this.settings.mute_shortcut).catch(() => {});
    } catch (e) {
      this.settingsError = errorMessage(e);
    }
  }

  async saveSettings(body: Parameters<typeof recApi.saveSettings>[0]) {
    this.settingsError = null;
    try {
      this.settings = await recApi.saveSettings(body);
      void recApi.shortcut(this.settings.enabled && this.settings.shortcut).catch(() => {});
      void recApi.micWatch(this.settings.enabled && this.settings.mic_offer).catch(() => {});
      // cg220: a mute shortcut that cannot be registered (taken by another app) is said, not swallowed
      const muteRefused = recApi.muteShortcut(this.settings.enabled && !!this.settings.mute_shortcut).then(() => null, (e) => errorMessage(e));
      // the bar follows its switch while a call records (off: closed now; on: opened again)
      if (this.live_ && typeof body.floating_bar === "boolean") void recApi.bar(body.floating_bar).catch(() => {});
      const cal = await recApi.calendar(this.settings.enabled && this.settings.calendar).catch(() => "unknown");
      if (this.settings.calendar && cal === "denied") ui.toast("warn", "Calendar access is off", "Allow CanonGraph under System Settings › Privacy & Security › Calendars.");
      const why = await muteRefused;
      if (why && body.mute_shortcut === true) this.settingsError = why;
    } catch (e) {
      this.settingsError = errorMessage(e);
    }
  }

  async loadPerms() {
    try {
      this.perms = await recApi.permissions();
    } catch {
      this.perms = null;
    }
  }

  async loadPending() {
    try {
      const rows = await recApi.pending();
      this.pending = rows.filter((m) => m.id !== this.status.session_id);
    } catch {
      this.pending = [];
    }
  }

  private onStatus(s: RecStatus) {
    const wasLive = this.live_;
    this.status = s;
    if (!wasLive && this.live_) this.pollLive();
  }

  /** Open the panel ready to record, the form prefilled (from a calendar offer when there is one). */
  openPanel(m?: Meeting | null) {
    this.panelOpen = true;
    if (m) {
      this.draft.title = m.title;
      this.draft.attendees = m.attendees.join(", ");
    }
    void this.loadPerms();
    if (this.settings && !this.settings.consent_ack_at) this.consentOpen = true;
    ui.go("calls");
  }

  async acknowledgeConsent() {
    await this.saveSettings({ consent_ack: true });
    this.consentOpen = false;
  }

  async record() {
    if (this.busy) return; // s2: a second press while the first start is still going (a permission prompt, say) is no second start
    const why = this.blocked;
    if (why) {
      this.error = why;
      if (this.settings?.enabled && !this.settings.consent_ack_at) this.consentOpen = true;
      return;
    }
    this.busy = true;
    this.error = null;
    try {
      const perms = await recApi.permissions().catch(() => null);
      if (perms?.microphone === "not_determined") await recApi.requestMic().catch(() => null);
      const attendees = this.draft.attendees.split(/[,;\n]/).map((s) => s.trim()).filter(Boolean);
      const title = this.draft.title.trim() || defaultTitle(attendees, this.meeting?.title);
      this.status = await recApi.start({
        title, ...destinationOf(this.draft.memory), layout: this.draft.layout,
        user_name: this.settings?.user_name ?? "", consent_told: this.draft.told, attendees, local_date: localDate(),
        show_bar: this.settings?.floating_bar !== false,
      });
      usageEvent("recording_started");
      this.draft.title = title;
      this.meeting = null;
      this.notes = [];
      this.live = null;
      this.pollLive();
      void this.loadPerms();
    } catch (e) {
      // s2: "a recording is already running" means a start did land: read the state, show no error
      if (/already running/i.test(errorMessage(e))) this.onStatus(await recApi.status().catch(() => this.status));
      else this.error = errorMessage(e);
    } finally {
      this.busy = false;
    }
  }

  /** cg212: mute / unmute my side (CanonGraph's own mute: the microphone track is written as silence) */
  async setMuted(muted: boolean) { await this.act(() => recApi.setMicMuted(muted)); }
  async pause() { await this.act(() => recApi.pause()); }
  async resume() { await this.act(() => recApi.resume()); }

  private async act(fn: () => Promise<RecStatus>) {
    this.error = null;
    try {
      this.status = await fn();
    } catch (e) {
      this.error = errorMessage(e);
    }
  }

  /** Stop: the shell closes the tracks and emits rec://stopped, which hands it to the engine. */
  async stop() {
    this.busy = true;
    this.error = null;
    try {
      await recApi.stop();
    } catch (e) {
      this.error = errorMessage(e);
    } finally {
      this.busy = false;
    }
  }

  private finishing = new Set<string>();

  private async onStopped(m: SessionManifest) {
    usageEvent("recording_finished");
    this.status = { ...this.status, phase: "idle", session_id: null };
    this.panelOpen = false;                      // the saved call shows up in the list when transcribed
    if (this.liveTimer) clearTimeout(this.liveTimer);
    await this.finish(m.id, finishArgs(m));
  }

  /** Hand a stopped recording to the engine: it becomes a transcription job in the Calls queue. */
  async finish(id: string, extra: { title?: string; memory?: string | null; layout?: LayoutKey; unsorted?: boolean } = {}) {
    if (this.finishing.has(id)) return;
    this.finishing.add(id);
    try {
      await recApi.finish(id, extra);
      ui.toast("ok", "Recording saved", extra.unsorted
        ? "It is being transcribed on this Mac — then it waits in Calls › To sort for you to file it."
        : "It is being transcribed on this Mac — it appears in Calls when done.");
      void callsStore.loadTx();
    } catch (e) {
      ui.toast("warn", "The recording is kept on this Mac", errorMessage(e), 8000);
    } finally {
      this.finishing.delete(id);
      void this.loadPending();
    }
  }

  async discard(id: string) {
    try {
      await recApi.discard(id);
    } catch (e) {
      // Cancel in the system dialog: keep the recording, and do NOT fall through to the local delete.
      if (isCancelled(e)) return;
      await recApi.discardLocal(id).catch(() => {});
    }
    await this.loadPending();
  }

  private pollLive() {
    if (this.liveTimer) clearTimeout(this.liveTimer);
    const tick = async () => {
      const sid = this.status.session_id;
      if (!sid || !this.live_) return;
      try {
        this.live = await recApi.live(sid);
      } catch {
        /* the engine is busy or restarting: the next tick tries again */
      }
      this.liveTimer = setTimeout(() => void tick(), 4000);
    };
    this.liveTimer = setTimeout(() => void tick(), 1500);
  }

  async addNote(text: string, atS?: number) {
    const t = text.trim();
    if (!t || !this.live_) return false;
    try {
      const n = await recApi.note(t, atS);
      this.notes = [...this.notes, n].sort((a, b) => a.at_s - b.at_s);
      return true;
    } catch (e) {
      this.error = errorMessage(e);
      return false;
    }
  }

  async editNote(id: string, text: string | null) {
    try {
      this.notes = await recApi.noteEdit(id, text);
    } catch (e) {
      this.error = errorMessage(e);
    }
  }

  async update(body: { title?: string; memory?: string; unsorted?: boolean; layout?: LayoutKey; consent_told?: boolean }) {
    await this.act(() => recApi.update(body));
  }

  private async onShortcut() {
    if (this.busy) return; // s2: a start (or stop) is already in progress
    if (this.live_) {
      await this.stop();
      return;
    }
    if (!this.blocked) {
      this.panelOpen = true;
      ui.go("calls");
      await this.record();
    } else {
      this.openPanel();
    }
  }

  private onMeeting(m: Meeting) {
    if (this.live_) return;
    this.meeting = m;
  }

  dismissMeeting() {
    this.meeting = null;
  }
}

export const recorder = new RecorderStore();
