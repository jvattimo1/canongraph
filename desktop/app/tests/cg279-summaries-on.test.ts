// cg279 — written summaries are on by default: one choice, one disclosure, the notes' order, and the
// automatic writing the list shows. Invented names.
import { readFileSync } from "node:fs";
import { beforeEach, describe, expect, it } from "vitest";
import { resetFlights } from "../src/lib/api";
import { setTransport, type Transport } from "../src/lib/transport";
import { WRITING_LINE, queueLine, viewEmpty, type ListedCall, type SummaryView } from "../src/lib/calllist";
import { BUILTIN_LABEL, CHOOSE_LINE, boldParts, needsAgreement, writerValue, type RecSettings } from "../src/lib/recorder";
import { CallListStore } from "../src/lib/stores/callList.svelte";
import * as MOCK from "../src/mocks/recorder";

const src = (p: string) => readFileSync(p, "utf8");
const summary = src("src/components/CallSummary.svelte");
const settings = src("src/components/RecordingSettings.svelte");
const calls = src("src/screens/Calls.svelte");

describe("the summary page reads like meeting notes", () => {
  it("shows Action items first, then Context, Topics, Positions agreed and Open questions", () => {
    const at = ["sum-actions", "sum-context", "sum-topics", "sum-positions", "sum-questions"].map((t) => summary.indexOf(`data-testid="${t}"`));
    expect(at.every((i) => i > 0)).toBe(true);
    expect([...at].sort((a, b) => a - b)).toEqual(at);
    expect(summary).toContain("<h3>Positions agreed</h3>");
    expect(summary).toContain("<h3>Action items");
  });
  it("shows the owner and the real date of an action item, and what was said under it", () => {
    expect(summary).toContain('data-testid="action-due"');
    expect(summary).toMatch(/a\.due_said/);
    expect(summary).toMatch(/<b class="owner">\{a\.owner\}<\/b>/);
  });
  it("renders bold as text styling and never as markup", () => {
    expect(boldParts("Send it to **Fernley Mill** by **Friday**")).toEqual([
      { text: "Send it to ", bold: false }, { text: "Fernley Mill", bold: true }, { text: " by ", bold: false }, { text: "Friday", bold: true }]);
    expect(boldParts("a lone ** marker")).toEqual([{ text: "a lone ", bold: false }, { text: " marker", bold: false }]);
    expect(boldParts("<script>x</script>")).toEqual([{ text: "<script>x</script>", bold: false }]);
    expect(boldParts(null)).toEqual([]);
    for (const f of ["CallSummary", "RecordingSettings", "RecordPanel"]) expect(src(`src/components/${f}.svelte`)).not.toMatch(/\{@html/);
  });
  it("a summary with only notes sections is not empty", () => {
    const v = { decisions: [], action_items: [], open_questions: [], figures: [], topics: [], context: [{ text: "x", minute: "00:01" }], positions: [] } as unknown as SummaryView;
    expect(viewEmpty(v)).toBe(false);
  });
});

describe("one choice, one disclosure", () => {
  const settingsNow = () => MOCK.route("/api/v1/calls/recording/settings", undefined) as RecSettings;
  it("the default is a model, and the provider's disclosure is still to be agreed", () => {
    const st = settingsNow();
    expect(writerValue(st)).toBe("claude-code");
    expect(st.writer.choice).toBeNull();
    expect(needsAgreement(st, "claude-code")).toBe(true);
  });
  it("Continue records the agreement once; Use built-in instead chooses no model", () => {
    const ok = MOCK.route("/api/v1/calls/recording/settings", { summary_writer: "claude-code", agreed: "call-summary-1" }) as RecSettings;
    expect(needsAgreement(ok, "claude-code")).toBe(false);
    const off = MOCK.route("/api/v1/calls/recording/settings", { summary_writer: "rules" }) as RecSettings;
    expect(writerValue(off)).toBe("rules");
    expect(off.writer.label).toBe(BUILTIN_LABEL);
  });
  it("the call page and Settings both offer Continue and Use built-in instead", () => {
    for (const s of [summary, settings]) {
      expect(s).toContain("Continue");
      expect(s).toContain("Use built-in instead");
    }
    expect(summary).toMatch(/summary_writer: d\.provider, agreed: d\.version/);
    expect(settings).toMatch(/summary_writer: id, agreed: pendingDisclosure\.version/);
    expect(settings).toContain("BUILTIN_LABEL");
  });
  it("the one line before the first transcript is the engine's own", () => {
    expect(CHOOSE_LINE).toBe("A written summary is ready to be made: choose who writes it.");
  });
  it("Settings has one choice for the whole app, a no-model switch per project and no per-project provider", () => {
    expect(settings).toContain('data-testid="summary-writer"');
    expect(settings).toContain('data-testid="memory-no-model"');
    expect(settings).not.toMatch(/memory_summary_engine|unfiled_summaries/);
  });
});

describe("the list shows the automatic writing", () => {
  let posts: { path: string; body?: unknown }[] = [];
  let rows: ListedCall[] = [];
  let queue = { waiting: 3, paused: false, writing: false };
  const row = (o: Partial<ListedCall>): ListedCall => ({
    id: "a", key: "@a", doc_id: null, job_id: "a", title: "Call", started: "2026-12-03T09:15:00Z", duration_s: 1800, source: "recorded",
    participants: ["Hazel Birchfield"], participants_total: 1, project: null, filed: false, state: "ready", has_summary: false, action_items_open: null, ...o,
  });
  beforeEach(() => {
    resetFlights();
    posts = [];
    queue = { waiting: 3, paused: false, writing: false };
    rows = [row({ id: "u1", key: "@u1", job_id: "u1", writing: true })];
    const t: Transport = {
      kind: "mock",
      async invoke<T>(_c: string, args?: Record<string, unknown>) {
        const path = String(args?.path);
        const body = args?.body as { summary_catchup_paused?: boolean } | undefined;
        posts.push({ path, body });
        if (path.startsWith("/api/v1/calls/all")) return { calls: rows, total: rows.length, not_filed: 1, offset: 0, limit: 50, summary_queue: queue } as T;
        if (path.startsWith("/api/v1/calls/recording/settings")) {
          queue = { ...queue, paused: !!body?.summary_catchup_paused };
          return {} as T;
        }
        throw new Error(`unexpected ${path}`);
      },
      listen() {},
      onDragDrop() {},
    };
    setTransport(t);
  });
  it("a row being written says so and the list keeps looking until it is there", async () => {
    const L = new CallListStore();
    await L.load();
    expect(L.rows[0].writing).toBe(true);
    expect(L.inFlight).toBe(true);                               // the page polls: no reload needed
    rows = [row({ id: "u1", key: "@u1", job_id: "u1", has_summary: true, action_items_open: 2 })];
    await L.load();
    expect(L.rows[0].writing).toBeFalsy();
    expect(L.inFlight).toBe(false);
    expect(WRITING_LINE).toBe("Writing the summary…");
    expect(calls).toContain("WRITING_LINE");
    expect(calls).toContain('data-testid="row-writing"');
  });
  it("says how many wait and offers Pause, then Resume", async () => {
    const L = new CallListStore();
    await L.load();
    expect(queueLine(L.summaryQueue)).toBe("3 calls are waiting for a written summary.");
    await L.setCatchupPaused(true);
    expect(posts.some((p) => p.body && (p.body as { summary_catchup_paused?: boolean }).summary_catchup_paused === true)).toBe(true);
    expect(queueLine(L.summaryQueue)).toBe("Writing summaries is paused (3 waiting).");
    expect(queueLine({ waiting: 0, paused: false, writing: false })).toBe("");
    expect(queueLine({ waiting: 1, paused: false, writing: false })).toBe("1 call is waiting for a written summary.");
    expect(calls).toContain('data-testid="summary-queue-toggle"');
  });
});
