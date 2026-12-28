// The memory / engine store — the old app.js rail + lifecycle, as one runes class.
//
// It owns the four states the app must never lie about: engine STARTING (probing), engine
// STOPPED (the Rust side reported it), memory BUSY (409 memory_in_use — the engine is healthy,
// another process holds the lock), and a SWITCH in flight (a 409 then describes the target).

import { api, bumpEpoch, configureCall, shell } from "../api";
import { bus, EVENTS } from "../bus";
import { quiet, refreshOn, VISIBLE_MS } from "../quiet";
import { errorMessage, isEngineBusy, memoryInUseFrom, parseCallError } from "../errors";
import { QuietRetry } from "../calm";
import { transport } from "../transport";
import { warningLines } from "../newProject";
import type { AgentRow, ClientRow, EngineStatus, MemoryRow, MemoryStatus, Template } from "../types";

const ENGINE_STATUS_EVENT = "engine-status";
/** s8: how long the page keeps asking an engine the shell still calls "starting" before it says it cannot be reached */
export const STARTING_MAX_MS = 90_000;

export class MemoryStore {
  memories = $state<MemoryRow[]>([]);
  active = $state<string | null>(null);
  status = $state<MemoryStatus | null>(null);
  /** null while probing on boot */
  engineReachable = $state<boolean | null>(null);
  engine = $state<EngineStatus | null>(null);
  bootError = $state<string | null>(null);
  /** the HTTP status behind `bootError` (null = no answer at all) */
  bootErrorStatus = $state<number | null>(null);
  memoryInUse = $state<{ profile: string | null } | null>(null);
  switching = $state<string | null>(null);
  switchError = $state<string | null>(null);
  clients = $state<ClientRow[]>([]);
  clientsError = $state<string | null>(null);
  agents = $state<AgentRow[]>([]);
  agentsStatus = $state<"idle" | "loading" | "loaded" | "error">("idle");
  agentsError = $state<string | null>(null);
  templates = $state<Template[]>([]);
  restarting = $state(false);
  restartError = $state<string | null>(null);
  retrying = $state(false);
  /** cg151: the engine is alive but slow (an import is running). Not an error and never a reason to
   * restart it: the app waits and asks again by itself. */
  engineBusy = $state(false);
  private railRetry = new QuietRetry(() => this.loadRail());
  /** cg77: an action was refused because the engine is busy with an import; the app is asking
   * again (api.ts `call`). Said plainly, never "restart the engine". */
  busyWaiting = $state(false);

  constructor() {
    configureCall({
      onMemoryBusy: (busy) => {
        if (!this.memoryInUse) this.memoryInUse = busy;
      },
      isSwitching: () => !!this.switching,
      onBusyWait: (waiting) => {
        this.busyWaiting = waiting;
      },
    });
  }

  get activeRow(): MemoryRow | null {
    return this.memories.find((m) => m.name === this.active) ?? null;
  }

  /** s8 review: the shell says the engine is starting and nothing has answered yet: the window says so */
  get engineStarting(): boolean {
    return this.engineReachable === null && this.engine?.status === "starting";
  }

  get engineStopped(): boolean {
    return this.engine?.status === "stopped";
  }

  applyEngineStatus(payload: unknown) {
    const p = payload as EngineStatus | null;
    if (!p || typeof p.status !== "string") return;
    this.engine = p;
    if (p.status === "stopped") this.engineReachable = false;
  }

  async fetchEngineStatus(): Promise<EngineStatus | null> {
    try {
      return await shell.engineStatus();
    } catch {
      return null;
    }
  }

  /** The sidecar takes a moment to bind on a cold start — retry, but not past a held lock or a
   * child the shell already knows is dead. */
  private async probe(maxAttempts: number, delayMs: number) {
    let last: unknown;
    const began = Date.now();
    // s8: while the shell still says the engine is starting (it binds its port only after its native libraries load,
    // which can take a while on a loaded Mac), keep asking, up to STARTING_MAX_MS, instead of giving up after ~10 s
    const stillStarting = () => this.engine?.status === "starting" && Date.now() - began < STARTING_MAX_MS;
    for (let attempt = 1; attempt <= maxAttempts || stillStarting(); attempt++) {
      try {
        // s3a: the status already names the open project (the engine fills `profile.name` from the same
        // source as `/profiles`.active); ask `/profiles` only of an engine that does not say
        const status = await api.memoryStatus();
        const named = status?.profile?.name;
        const profiles = named ? { active: named } : await api.profiles();
        return { profiles, status };
      } catch (e) {
        last = e;
        const busy = memoryInUseFrom(e);
        if (busy) {
          this.memoryInUse = busy;
          break;
        }
        this.applyEngineStatus(await this.fetchEngineStatus());
        if (this.engineStopped) break;
        // alive but slow: asking again at once only adds work — the caller waits and retries quietly
        if (isEngineBusy(e)) break;
        // An engine that ANSWERS with a server error is up, not starting: a couple of retries cover
        // a race at boot, then say so instead of leaving every screen on skeletons for 10 s (2.3).
        if ((parseCallError(e).status ?? 0) >= 500 && attempt >= 3) break;
        if (attempt < maxAttempts || stillStarting()) await new Promise((r) => setTimeout(r, delayMs));
      }
    }
    throw last;
  }

  /** s2: bumped by every project switch; a rail read begun before it must not write the old project back */
  private railGen = 0;
  /** s2: the rail has been read at least once, and how many reads in a row have failed since */
  private railKnown = false;
  private railFailures = 0;

  /** s8 review: a second read while one is running (Try again, a refresh) joins it; a read begun before a project switch is not joined */
  private railFlight: { gen: number; p: Promise<void> } | null = null;

  loadRail(): Promise<void> {
    if (this.railFlight && this.railFlight.gen === this.railGen) return this.railFlight.p;
    const flight = { gen: this.railGen, p: Promise.resolve() };
    flight.p = this.readRail().finally(() => {
      if (this.railFlight === flight) this.railFlight = null;
    });
    this.railFlight = flight;
    return flight.p;
  }

  private async readRail() {
    const gen = this.railGen;
    try {
      const { profiles, status } = await this.probe(20, 500);
      if (gen !== this.railGen) return; // a switch landed meanwhile: the reload it started answers
      this.railKnown = true;
      this.railFailures = 0;
      this.engineReachable = true;
      this.memoryInUse = null;
      this.active = profiles?.active ?? null;
      this.status = status;
      this.memories = status?.memories ?? [];
      this.bootError = null;
      this.engineBusy = false;
      this.railRetry.reset();
    } catch (e) {
      if (gen !== this.railGen) return;
      // s2: one failed refresh while the person is working does not empty the project list or say the
      // engine is unreachable: keep the last good rail and ask again quietly (three in a row is a real outage)
      if (this.railKnown && !this.memoryInUse && !this.engineStopped && !isEngineBusy(e) && ++this.railFailures < 3) {
        this.railRetry.schedule();
        return;
      }
      if (!this.memoryInUse && !this.engineStopped && isEngineBusy(e)) {
        // alive but slow: keep whatever is known, say nothing alarming, ask again later
        this.engineBusy = true;
        if (this.engineReachable === null) this.engineReachable = true;
        this.bootError = null;
        this.railRetry.schedule();
        return;
      }
      this.engineBusy = false;
      this.memories = [];
      if (this.memoryInUse) {
        // The engine answered a considered 409 — it is UP. Not "unreachable".
        this.engineReachable = true;
        this.bootError = null;
        return;
      }
      this.engineReachable = false;
      this.bootErrorStatus = parseCallError(e).status;
      this.bootError = this.engineStopped ? null : errorMessage(e);
    }
  }

  async loadClients() {
    try {
      const res = await api.clients();
      this.clients = Array.isArray(res?.clients) ? res.clients : [];
      this.clientsError = null;
    } catch (e) {
      this.clients = [];
      this.clientsError = "Could not check connected clients — " + errorMessage(e);
    }
  }

  async loadAgents() {
    if (this.agentsStatus === "loading") return;
    this.agentsStatus = "loading";
    try {
      const res = await api.agents();
      this.agents = Array.isArray(res?.agents) ? res.agents : [];
      this.agentsStatus = "loaded";
      this.agentsError = null;
    } catch (e) {
      this.agents = [];
      this.agentsStatus = "error";
      this.agentsError = errorMessage(e);
    }
  }

  async loadTemplates() {
    try {
      const res = await api.templates();
      this.templates = res?.templates ?? [];
    } catch {
      this.templates = [];
    }
  }

  async reloadAll() {
    await this.loadRail();
    if (this.engineStopped) return;
    // s3a: the clients list is read only where it is drawn: the "in use elsewhere" panel here, and
    // Ask, Settings and Connect when they open. The opening screen does not use it.
    if (this.memoryInUse) await this.loadClients();
  }

  async boot() {
    transport().listen(ENGINE_STATUS_EVENT, (p) => this.applyEngineStatus(p));
    this.applyEngineStatus(await this.fetchEngineStatus());
    // cg34: bursts of decisions fold into one refresh (see lib/quiet.ts)
    bus.on(EVENTS.GRAPH_CHANGED, () => quiet("rail", () => this.loadRail()));
    bus.on(EVENTS.DOCUMENTS_CHANGED, (d) => refreshOn("rail", () => this.loadRail(), VISIBLE_MS, d));
    await this.reloadAll();
  }

  /** All-or-nothing: the engine rolls back a switch into a held memory, so a failure leaves the app
   * on the memory it was on — and it must say so inline, not raise the full-window busy panel. */
  async switchMemory(name: string) {
    if (!name || this.switching || name === this.active) return;
    this.switching = name;
    this.switchError = null;
    let switched: string | null = null;
    let previous: string | null = null;
    try {
      const res = await api.useProfile(name);
      switched = res?.active || name;
      previous = res?.previous || this.active;
      this.active = switched;
      this.railGen++;
      bumpEpoch(); // s2: no read begun on the old project may answer one made on the new
    } catch (e) {
      const busy = memoryInUseFrom(e);
      this.switchError = busy
        ? `“${name}” is open in another CanonGraph process. Still using “${this.active}”.`
        : `Could not switch to “${name}” — ${errorMessage(e)}`;
    } finally {
      this.switching = null;
    }
    if (switched) {
      // Awaited: until every subscriber has refetched, the screen would show the OLD memory's
      // contents under the NEW memory's name.
      this.memoryInUse = null;
      await Promise.all([...bus.emit(EVENTS.MEMORY_SWITCHED, { from: previous, to: switched }), this.reloadAll()]);
    }
  }

  async createMemory(name: string, template?: string): Promise<string | null> {
    const n = name.trim();
    if (!n) return "Name the project first.";
    try {
      await api.createProfile(n, template);
      await this.loadRail();
      return null;
    } catch (e) {
      return errorMessage(e);
    }
  }

  /** cg149: create from the New project form. `warnings` = details the engine could not apply; the
   *  project is created whenever `error` is null. */
  async createProject(body: import("../newProject").CreateBody): Promise<{ error: string | null; warnings: string[] }> {
    if (!body.name.trim()) return { error: "Name the project first.", warnings: [] };
    try {
      const res = await api.createProfileWith(body);
      await this.loadRail();
      return { error: null, warnings: warningLines(res) };
    } catch (e) {
      return { error: errorMessage(e), warnings: [] };
    }
  }

  /** "Try again" on the waiting panel */
  retryBusy() {
    this.railRetry.cancel();
    return this.loadRail();
  }

  async retryMemory() {
    if (this.retrying) return;
    this.retrying = true;
    try {
      this.memoryInUse = null;
      await this.reloadAll();
      if (!this.memoryInUse) await Promise.all(bus.emit(EVENTS.MEMORY_SWITCHED, { from: this.active, to: this.active }));
    } finally {
      this.retrying = false;
    }
  }

  async restartEngine() {
    if (this.restarting) return;
    this.restarting = true;
    this.restartError = null;
    try {
      this.applyEngineStatus(await shell.restartEngine());
      await this.reloadAll();
      await Promise.all(bus.emit(EVENTS.MEMORY_SWITCHED, { from: this.active, to: this.active }));
    } catch (e) {
      this.applyEngineStatus(await this.fetchEngineStatus());
      this.restartError = "Restart failed — " + errorMessage(e);
    } finally {
      this.restarting = false;
    }
  }
}

export const memory = new MemoryStore();
