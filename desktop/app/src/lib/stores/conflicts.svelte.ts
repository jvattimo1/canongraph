// CG 2.3 — the Conflicts screen, the rail badge, the graph's conflict markers and the reliability
// numbers the Library shows. One store: the open conflicts are loaded once and shared.
import { bus, EVENTS } from "../bus";
import { conflictsShown } from "../features";
import { clearPoll, pollTimeout } from "../visibleTimer";
import { HIDDEN_MS, quiet, windowFor } from "../quiet";
import { shown, buildingDelayMs, isBuilding, checkRequest, checkedLine, clusterRequest, conflictedEntities, conflictsApi, issuesApi, issuesForDocument, keepOlderRequest, keptOlder, issuePlace, putBackIssue, putBackQuestion, type Conflict, type Issue, type IssueAnswer, type IssueListing, type ConflictListing, type ConflictQuestion, type QuestionAction, type Resolution, type SourceReliability, type Verdict } from "../conflicts";
import { errorMessage, parseCallError } from "../errors";
import { ui } from "./ui.svelte";
import { usageEvent } from "../usageEvent";
import { failureOf, isUpdating, NOTE_STILL, NOTE_UPDATING, QuietRetry } from "../calm";

type Load = "idle" | "loading" | "loaded" | "error";
export type Choice = Resolution | "pick0" | "pick1" | "outdated0" | "outdated1";

/** PURE. A UI choice → the engine's resolution + its side argument. */
export function choiceToRequest(choice: Choice): { resolution: Resolution; pick?: 0 | 1; outdated?: 0 | 1 } {
  if (choice === "pick0" || choice === "pick1") return { resolution: "pick", pick: choice === "pick0" ? 0 : 1 };
  if (choice === "outdated0" || choice === "outdated1") return { resolution: "source_outdated", outdated: choice === "outdated0" ? 0 : 1 };
  return { resolution: choice };
}

/** PURE. The listing narrowed to conflicts one document takes part in (Activity / tray links). */
export function forDocument(l: ConflictListing | null, docId: string | null): ConflictListing | null {
  if (!l || !docId) return l;
  const groups = l.groups
    .map((g) => ({ ...g, conflicts: g.conflicts.filter((c) => c.sides.some((s) => s.doc_id === docId)) }))
    .filter((g) => g.conflicts.length);
  const count = groups.reduce((n, g) => n + g.conflicts.length, 0);
  return { ...l, groups, count, total: count };
}

/** PURE. 2.7 the Updated view's rows: the engine's open updates in its order, with any update kept
 * older this session in place (the listing's copy replaced by the kept one), and kept ones the
 * listing no longer returns first — so "Kept older · Undo" stays where the person clicked. */
export function updateRows(l: ConflictListing | null, kept: Conflict[]): Conflict[] {
  const byId = new Map(kept.map((k) => [k.id, k]));
  const listed = (l?.groups ?? []).flatMap((g) => g.conflicts);
  const seen = new Set(listed.map((c) => c.id));
  const rows = listed.map((c) => (keptOlder(c) ? c : byId.get(c.id) ?? c));
  return [...kept.filter((k) => !seen.has(k.id)), ...rows];
}

class ConflictsStore {
  // the screen
  verdict = $state<Verdict>("conflict");
  /** K1: "auto" lists what the classification resolved by itself (superseded, different basis …) */
  status = $state<"open" | "resolved" | "auto">("open");
  entity = $state<string | null>(null);
  doc = $state<string | null>(null);
  listing = $state<ConflictListing | null>(null);
  load_ = $state<Load>("idle");
  error = $state<string | null>(null);
  /** cg151: busy with nothing to show yet (calm waiting state); `note`: quiet line over the last known list */
  waiting = $state(false);
  note = $state<string | null>(null);
  private retry = new QuietRetry(() => this.load());
  /** s2: bumped on a project switch; a reply that began before it is dropped by every loader here */
  private sw = 0;

  /** a project switch: forget everything that belonged to the previous project */
  forgetProject() {
    this.sw++;
    this.retry.cancel();
    clearPoll(this.updatesTimer);
    this.updatesTimer = null;
    this.open = null;
    this.reliability = {};
    this.queue = null;
    this.tab = "conflicts";
    this.explainedOpen = false;
    this.checkedOpen = false;
    this.mentions = false;
    this.verdict = "conflict";
    this.status = "open";
    this.busy = null;
    this.error = null;
    this.waiting = false;
    this.note = null;
  }
  supported = $state<boolean | null>(null);
  busy = $state<string | null>(null);
  /** resolved in this session — shown with Undo until the screen is left (`batch`: a decision
   * that covered several conflicts, undone together) */
  recent = $state<{ conflict: Conflict; label: string; batch?: string | null; count?: number }[]>([]);
  /** cg31: one measure only ("status", "arr") — what "dismiss all of this kind" acts on */
  aspect = $state<string | null>(null);
  /** cg31: the kind a person asked to dismiss, waiting for the confirming second click */
  confirmKind = $state<string | null>(null);

  // cg83 — the call-out list: genuine disagreements the engine states in plain words
  issues = $state<IssueListing | null>(null);
  checkedIssues = $state<IssueListing | null>(null);
  issuesLoad = $state<Load>("idle");
  /** the "Checked" section and the "N explained differences" line are collapsed until opened */
  checkedOpen = $state(false);
  explainedOpen = $state(false);
  /** the open count for the rail badge (genuine disagreements only) and the page headline */
  openIssues = $state<{ open: number; headline: string } | null>(null);
  /** checks made in this session: issue id → the batch that recorded it (Undo = undo_batch) */
  checkBatches = $state<Record<string, string>>({});

  // 2.7 the "Updated" view: newer-source updates, calm, never blocking
  tab = $state<"conflicts" | "updates">("conflicts");
  updates = $state<ConflictListing | null>(null);
  updatesLoad = $state<Load>("idle");
  private updatesTimer: ReturnType<typeof setTimeout> | null = null;
  /** updates a person reverted ("Keep older") in this session — shown in place with Undo, even once
   * the engine's updates listing (open = not reverted) no longer returns them */
  kept = $state<Conflict[]>([]);

  /** cg34: with the background curator on, the PERSON's conflicts (what it held for them, with
   * its recommendation); "doubts" are the ones it has not read. null = the curator is off. */
  queue = $state<"person" | "doubts" | null>(null);

  /** Graph 2.0 D2: also list the conflicts about mentions (names that are not graph nodes) —
   * out of the default list and of every count, shown here with their own count */
  mentions = $state(false);

  setQueue(q: "person" | "doubts" | null) {
    if (this.queue === q) return;
    this.queue = q;
    this.listing = null;
    void this.load();
    void this.loadOpen();
  }

  // shared: the open conflicts (badge, graph markers)
  open = $state<ConflictListing | null>(null);
  reliability = $state<Record<string, SourceReliability>>({});

  get openCount(): number {
    return this.open?.total ?? 0;
  }
  /** cg83: the quiet rail count — genuine open disagreements only */
  get openIssueCount(): number {
    return this.openIssues?.open ?? 0;
  }
  get issuesShown(): IssueListing | null {
    return issuesForDocument(this.issues, this.doc);
  }
  get openEntities(): Set<string> {
    return conflictedEntities(this.open);
  }
  get shown(): ConflictListing | null {
    return forDocument(this.listing, this.doc);
  }
  /** 2.7: open updates — from any listing's `updates`, else the updates listing's own count */
  get updatesCount(): number {
    return this.open?.updates ?? this.listing?.updates ?? this.updates?.total ?? 0;
  }
  /** 2.7: the Updated view's rows — the engine's open updates, plus the ones kept older this session
   * (in place, marked), newest decision first */
  get updateRows(): Conflict[] {
    return updateRows(this.updates, this.kept);
  }

  async loadOpen() {
    if (!conflictsShown()) return; // switched off (lib/features.ts): no request
    const sw = this.sw;
    try {
      const o = await conflictsApi.list({ limit: 500, queue: this.queue === "person" ? "person" : null });
      if (sw !== this.sw) return;
      // cg163: a `building` answer knows nothing yet — keep the markers we have, never "none"
      if (!isBuilding(o)) this.open = o;
      this.supported = true;
    } catch (e) {
      if (sw !== this.sw) return;
      if (parseCallError(e).status === 404) this.supported = false;
      this.open = null;
    }
    // cg83: the badge counts the engine's genuine open disagreements (issues.open), nothing else
    try {
      const r = await issuesApi.list({ status: "open", limit: 1 });
      if (sw !== this.sw) return;
      if (!isBuilding(r)) this.openIssues = { open: r.open, headline: r.headline };
    } catch {
      if (sw === this.sw) this.openIssues = null;
    }
  }

  /** cg83: the call-out list — the open disagreements (and, quietly, the checked ones). The old
   * per-finding listing is only loaded behind the "explained differences" line. */
  async load() {
    if (!conflictsShown()) return; // switched off (lib/features.ts): no request
    if (this.supported === false) return;
    this.issuesLoad = this.issues ? "loaded" : "loading";
    const sw = this.sw;
    try {
      const [open, checked] = await Promise.all([issuesApi.list({ status: "open", limit: 60, entity: this.entity }), issuesApi.list({ status: "checked", limit: 60, entity: this.entity })]);
      if (sw !== this.sw) return;
      if (isBuilding(open) || isBuilding(checked)) {
        // cg163: the engine is still finding the disagreements — an empty answer is "not known
        // yet", never "your documents agree": keep what is shown (quiet note) or wait calmly,
        // and ask again when the engine says to
        this.supported = true;
        this.error = null;
        if (this.issues) {
          this.issuesLoad = "loaded";
          this.note = NOTE_UPDATING;
        } else {
          this.issuesLoad = "loading";
          this.waiting = true;
        }
        this.retry.schedule(buildingDelayMs(isBuilding(open) ? open : checked));
        if (this.explainedOpen) void this.loadAuto();
        return;
      }
      this.issues = open;
      this.checkedIssues = checked;
      this.openIssues = { open: open.open, headline: open.headline };
      this.issuesLoad = "loaded";
      this.error = null;
      this.supported = true;
      this.waiting = false;
      this.note = isUpdating(open) || isUpdating(checked) ? NOTE_UPDATING : null;
      // cg163: made from an older base while the engine builds a newer one — ask again, quietly,
      // backing off (5 s, 10 s, 20 s, then every 30 s) until the answer is current
      if (this.note) this.retry.schedule();
      else this.retry.reset();
    } catch (e) {
      if (sw !== this.sw) return;
      if (parseCallError(e).status === 404) this.supported = false;
      const how = failureOf(e, !!this.issues);
      if (how === "keep") {
        this.issuesLoad = "loaded";
        this.note = NOTE_STILL;
        this.retry.schedule();
      } else if (how === "wait") {
        this.issuesLoad = "loading";
        this.waiting = true;
        this.error = null;
        this.retry.schedule();
      } else {
        this.issuesLoad = "error";
        this.error = errorMessage(e);
        this.waiting = false;
      }
    }
    if (this.explainedOpen) void this.loadAuto();
  }

  /** the "explained differences": what the classification resolved by itself, each with its reason */
  async loadAuto() {
    if (!conflictsShown()) return; // switched off (lib/features.ts): no request
    this.load_ = this.listing ? "loaded" : "loading";
    const sw = this.sw;
    try {
      const l = await conflictsApi.list({ verdict: "conflict", entity: this.entity, status: "auto", collapse: true, limit: 300 });
      if (sw !== this.sw) return;
      if (isBuilding(l)) {
        // cg163: not known yet — keep the last list (or the skeleton); the next load asks again
        this.load_ = this.listing ? "loaded" : "loading";
        return;
      }
      this.listing = l;
      this.load_ = "loaded";
    } catch (e) {
      if (sw !== this.sw) return;
      this.load_ = "error";
      this.error = errorMessage(e);
    }
  }

  retryNow() {
    this.retry.cancel();
    return this.load();
  }

  toggleExplained() {
    this.explainedOpen = !this.explainedOpen;
    if (this.explainedOpen) void this.loadAuto();
  }

  /** cg83: "Checked — A is right" / "Both valid" / "Not a conflict", with an optional note. The
   * item leaves the open list at once and appears under Checked; a refusal puts it back. */
  async check(issue: Issue, answer: IssueAnswer, note?: string) {
    this.busy = issue.id;
    const at = this.issues?.issues.findIndex((x) => x.id === issue.id) ?? 0;
    const place = issuePlace(this.issues, issue);
    const sw = this.sw;
    const entity = this.entity;
    const req = checkRequest(issue, answer, note);
    if (this.issues) {
      const rest = this.issues.issues.filter((x) => x.id !== issue.id);
      const companies = this.issues.companies.map((c) => ({ ...c, issues: c.issues.filter((x) => x.id !== issue.id) })).filter((c) => c.issues.length);
      this.issues = { ...this.issues, issues: rest, companies, count: rest.length, shown: rest.length, open: Math.max(0, this.issues.open - 1), checked: this.issues.checked + 1 };
      this.openIssues = { open: this.issues.open, headline: this.openIssues?.headline ?? "" };
    }
    try {
      const r = await issuesApi.check(req);
      this.checkBatches = { ...this.checkBatches, [issue.id]: r.batch_id };
      const kept = req.keep_value ?? null;
      const asChecked: Issue = { ...issue, checked: { answer, kept, note: req.note ?? null, by: "you", at: new Date().toISOString(), batch_id: r.batch_id } };
      if (this.checkedIssues) this.checkedIssues = { ...this.checkedIssues, issues: [asChecked, ...this.checkedIssues.issues.filter((x) => x.id !== issue.id)], count: this.checkedIssues.count + 1 };
      ui.toast("ok", checkedLine(asChecked.checked!, issue), "Undo it from Checked.");
      this.changed();
    } catch (e) {
      // s8: put back this one issue only; a decision made meanwhile stays recorded
      // s8 review: only into the list it was decided under (same project, same entity filter); else the next read shows it
      if (sw === this.sw && entity === this.entity) this.issues = putBackIssue(this.issues, issue, at, place);
      if (sw === this.sw && entity === this.entity && this.issues) this.openIssues = { open: this.issues.open, headline: this.openIssues?.headline ?? "" };
      ui.toast("danger", "Could not record that", errorMessage(e));
    } finally {
      if (this.busy === issue.id) this.busy = null; // s8: a later decision's busy mark is not cleared by this one
    }
  }

  /** Undo a check: the disagreement is open again (the session's batch, else each finding). */
  async undoCheck(issue: Issue) {
    this.busy = issue.id;
    try {
      const batch = this.checkBatches[issue.id] ?? issue.checked?.batch_id ?? null;
      if (batch) await conflictsApi.undoBatch(batch);
      else await Promise.all(issue.conflict_ids.map((id) => conflictsApi.undo(id)));
      const { [issue.id]: _gone, ...rest } = this.checkBatches;
      this.checkBatches = rest;
      ui.toast("ok", "Check undone", "The disagreement is listed again.");
      this.changed();
    } catch (e) {
      ui.toast("danger", "Could not undo", errorMessage(e));
    } finally {
      this.busy = null;
    }
  }

  async loadUpdates() {
    if (!conflictsShown()) return; // switched off (lib/features.ts): no request
    if (this.supported === false) return;
    this.updatesLoad = this.updates ? "loaded" : "loading";
    const sw = this.sw;
    try {
      const u = await conflictsApi.list({ status: "updates", limit: 300 });
      if (sw !== this.sw) return;
      this.supported = true;
      if (isBuilding(u)) {
        // cg163: not "Nothing updated" — not known yet; keep what is shown and ask again
        this.updatesLoad = this.updates ? "loaded" : "loading";
        clearPoll(this.updatesTimer);
        this.updatesTimer = pollTimeout(() => {
          this.updatesTimer = null;
          if (this.tab === "updates") void this.loadUpdates();
        }, buildingDelayMs(u));
        return;
      }
      this.updates = u;
      this.updatesLoad = "loaded";
    } catch (e) {
      if (sw !== this.sw) return;
      if (parseCallError(e).status === 404) this.supported = false;
      this.updatesLoad = "error";
      this.error = errorMessage(e);
    }
  }

  setTab(t: "conflicts" | "updates") {
    this.tab = t;
    if (t === "updates") void this.loadUpdates();
    else void this.load();
  }

  /** 2.7 "Keep older": revert a newer-source update — pick the older side (1 - current). */
  async keepOlder(c: Conflict) {
    this.busy = c.id;
    try {
      const r = keepOlderRequest(c);
      await conflictsApi.resolve(r.id, r.resolution, { pick: r.pick });
      const older = c.sides[r.pick];
      this.kept = [{ ...c, status: "resolved" as const, resolution: { resolution: "pick" as const, pick: r.pick } }, ...this.kept.filter((k) => k.id !== c.id)];
      ui.toast("ok", `Kept the older value “${shown(older)}”`, "Undo it from Updated.");
      this.changed();
    } catch (e) {
      ui.toast("danger", "Could not record that", errorMessage(e));
    } finally {
      this.busy = null;
    }
  }

  /** 2.7 Undo a "Keep older": the newer source's value is current again. */
  async undoKeep(c: Conflict) {
    this.busy = c.id;
    try {
      await conflictsApi.undo(c.id);
      this.kept = this.kept.filter((k) => k.id !== c.id);
      ui.toast("ok", "The newer value is current again");
      this.changed();
    } catch (e) {
      ui.toast("danger", "Could not undo", errorMessage(e));
    } finally {
      this.busy = null;
    }
  }

  /** K1 "Send to me": an auto-resolved disagreement goes back to the person (an event; Undo
   * from Open puts it back). */
  async reopen(c: Conflict) {
    this.busy = c.id;
    try {
      await conflictsApi.resolve(c.id, "reopen");
      ui.toast("ok", "Sent to you", "It is in Open now — the automatic reading is kept beside it.");
      this.changed();
    } catch (e) {
      ui.toast("danger", "Could not record that", errorMessage(e));
    } finally {
      this.busy = null;
    }
  }

  async loadReliability() {
    if (!conflictsShown()) return; // switched off (lib/features.ts): no request
    const sw = this.sw;
    try {
      const r = await conflictsApi.reliability();
      if (sw !== this.sw) return;
      this.reliability = Object.fromEntries(r.documents.map((d) => [d.doc_id, d]));
    } catch {
      /* an older engine: nothing to show */
    }
  }

  setFilter(p: { verdict?: Verdict; status?: "open" | "resolved" | "auto"; entity?: string | null; doc?: string | null; aspect?: string | null; mentions?: boolean }) {
    if (p.mentions !== undefined) this.mentions = p.mentions;
    if (p.verdict && p.verdict !== this.verdict) this.aspect = null;
    if (p.verdict) this.verdict = p.verdict;
    if (p.status) this.status = p.status;
    if (p.entity !== undefined) this.entity = p.entity;
    if (p.doc !== undefined) this.doc = p.doc;
    if (p.aspect !== undefined) this.aspect = p.aspect;
    this.confirmKind = null;
    void this.load();
  }

  /** cg31 — "Not a conflict" for EVERY open item of one kind (a measure), after the person saw
   * the count and confirmed. One decision, undone together. */
  async dismissKind(aspect: string, count: number) {
    this.busy = `kind:${aspect}`;
    try {
      const r = await conflictsApi.resolveBatch({ filter: { verdict: this.verdict, aspect, entity: this.entity }, resolution: "not_a_conflict" });
      const stub = { id: `kind:${aspect}`, entity: `All ${aspect.replace(/_/g, " ")}`, aspect, sides: [] } as unknown as Conflict;
      this.recent = [{ conflict: stub, label: `${r.resolved} marked not a conflict`, batch: r.batch_id, count: r.resolved }, ...this.recent].slice(0, 8);
      ui.toast("ok", `${r.resolved} marked not a conflict`, `Was ${count} shown. Undo it from the top of Conflicts.`);
      this.aspect = null;
      this.confirmKind = null;
      this.changed();
    } catch (e) {
      ui.toast("danger", "Could not record that", errorMessage(e));
    } finally {
      this.busy = null;
    }
  }

  /** From Activity / the import tray: the Conflicts screen, narrowed to one document. */
  showForDocument(docId: string) {
    usageEvent("conflict_opened");
    this.doc = docId;
    this.entity = null;
    this.verdict = "conflict";
    this.status = "open";
    this.tab = "conflicts";
    ui.go("conflicts");
    void this.load();
  }

  async resolve(c: Conflict, choice: Choice, label: string) {
    this.busy = c.id;
    try {
      const req = choiceToRequest(choice);
      // cg31: a near-duplicate cluster takes the decision as a whole (pick by the kept VALUE)
      const many = (c.similar ?? 0) > 0 ? clusterRequest(c, req.resolution, req.pick) : null;
      let batch: string | null = null;
      let n = 1;
      if (many) {
        const r = await conflictsApi.resolveBatch(many);
        batch = r.batch_id;
        n = r.resolved;
      } else {
        await conflictsApi.resolve(c.id, req.resolution, { pick: req.pick, outdated: req.outdated });
      }
      this.recent = [{ conflict: c, label: n > 1 ? `${label} · ${n} copies` : label, batch, count: n }, ...this.recent.filter((r) => r.conflict.id !== c.id)].slice(0, 8);
      ui.toast("ok", `Resolved: ${label}${n > 1 ? ` (${n} copies)` : ""}`, "Undo it from the top of Conflicts.");
      this.changed();
    } catch (e) {
      ui.toast("danger", "Could not record that", errorMessage(e));
    } finally {
      this.busy = null;
    }
  }

  /** cg31 — answer ONE question (every finding about an entity's measure). OPTIMISTIC: the card
   * leaves at once; a refusal puts it back with the reason. One batch, undone together. */
  async answer(q: ConflictQuestion, a: QuestionAction) {
    this.busy = q.id;
    const at = this.listing?.questions?.findIndex((x) => x.id === q.id) ?? 0;
    const sw = this.sw;
    const entity = this.entity;
    if (this.listing?.questions) {
      this.listing = { ...this.listing, questions: this.listing.questions.filter((x) => x.id !== q.id), question_total: Math.max(0, (this.listing.question_total ?? 1) - 1) };
    }
    try {
      const r = await conflictsApi.resolveQuestion(q, a.resolution, a.keepValue);
      const stub = { id: q.id, entity: q.entity, entity_id: q.entity_id, aspect: q.aspect, sides: [] } as unknown as Conflict;
      const label = a.keepValue != null ? `kept “${a.keepValue}”` : a.label.toLowerCase();
      this.recent = [{ conflict: stub, label: `${label} · ${r.resolved} finding${r.resolved === 1 ? "" : "s"}`, batch: r.batch_id, count: r.resolved }, ...this.recent.filter((x) => x.conflict.id !== q.id)].slice(0, 8);
      ui.toast("ok", `${q.entity ?? "Resolved"}: ${label}`, "Undo it from the top of Conflicts.");
      this.changed();
    } catch (e) {
      // s8: this one question only, and only into the list it was answered under
      if (sw === this.sw && entity === this.entity) this.listing = putBackQuestion(this.listing, q, at) as typeof this.listing;
      ui.toast("danger", "Could not record that", errorMessage(e));
    } finally {
      if (this.busy === q.id) this.busy = null;
    }
  }

  async undo(c: Conflict) {
    this.busy = c.id;
    try {
      const batch = this.recent.find((r) => r.conflict.id === c.id)?.batch;
      if (batch) await conflictsApi.undoBatch(batch);
      else await conflictsApi.undo(c.id);
      this.recent = this.recent.filter((r) => r.conflict.id !== c.id);
      ui.toast("ok", "Resolution undone", "The conflict is open again.");
      this.changed();
    } catch (e) {
      ui.toast("danger", "Could not undo", errorMessage(e));
    } finally {
      this.busy = null;
    }
  }

  private changed() {
    void this.load();
    if (this.tab === "updates" || this.updates) void this.loadUpdates();
    void this.loadOpen();
    void this.loadReliability();
    bus.emit(EVENTS.GRAPH_CHANGED);
    bus.emit(EVENTS.ACTIVITY_CHANGED);
  }

  /** Something was written somewhere — refresh the shared counts, debounced. */
  poke() {
    if (!conflictsShown()) return; // switched off (lib/features.ts): no request
    quiet("conflicts", () => {
      void this.loadOpen();
      if (this.issuesLoad !== "idle") void this.load();
      if (this.updatesLoad !== "idle") void this.loadUpdates();
    }, windowFor(ui.route.screen === "conflicts") === HIDDEN_MS ? HIDDEN_MS : 600);   // cg34: nobody is looking — wait out a burst
  }
}

export const conflictsStore = new ConflictsStore();

for (const ev of [EVENTS.GRAPH_CHANGED, EVENTS.PROPOSALS_CHANGED, EVENTS.DOCUMENTS_CHANGED, EVENTS.ACTIVITY_CHANGED]) bus.on(ev, () => conflictsStore.poke());
bus.on(EVENTS.MEMORY_SWITCHED, () => {
  conflictsStore.forgetProject();
  conflictsStore.listing = null;
  conflictsStore.issues = null;
  conflictsStore.checkedIssues = null;
  conflictsStore.openIssues = null;
  conflictsStore.issuesLoad = "idle";
  conflictsStore.checkBatches = {};
  conflictsStore.load_ = "idle";
  conflictsStore.recent = [];
  conflictsStore.updates = null;
  conflictsStore.updatesLoad = "idle";
  conflictsStore.kept = [];
  conflictsStore.doc = null;
  conflictsStore.entity = null;
  conflictsStore.aspect = null;
  conflictsStore.confirmKind = null;
  conflictsStore.poke();
});
