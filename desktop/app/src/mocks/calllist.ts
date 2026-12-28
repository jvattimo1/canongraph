// cg211 — the mock engine's running call list (fictional people and companies only).
//   ?calls=empty   no calls          ?calls=few (default)   five calls: one waits to be filed
//   ?calls=many    200 calls, long titles, paging      ?calls=live   a recording going, one transcribing, one failed
//   ?calls=imported   calls from other platforms with a long source address
import type { CallDetail, CallLine } from "../lib/calls";
import type { CallListPage, ListedCall, SummaryView, ViewAction } from "../lib/calllist";
import * as PIC from "./picture";
import { sinceLast } from "./workspace329";

const PEOPLE = ["Mara Lind", "Pat Okoro", "Dana Kline", "Ilan Brook", "Nora Vance", "Rhea Okafor", "Gus Ferro", "Tess Aldous"];
const PROJECTS = ["project-beacon", "personal", "aldermoor-rfp"];

interface MockCall extends ListedCall {
  lines: CallLine[];
  suggestion?: string;
  platform?: string;
  address?: string;
  claude?: boolean;
}

export const L = { scenario: "few", rows: [] as MockCall[], ticks: {} as Record<string, boolean>, seeded: "" };

const L1 = (n: number, s: number, speaker: string, text: string): CallLine => {
  const ts = `${String(Math.floor(s / 60)).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`;
  return { n, ts, start_s: s, speaker, text, locator: `${ts} · ${speaker}` };
};

function lines(people: string[]): CallLine[] {
  const t = [
    "Thanks for joining. I would like to start with where the Larch rollout stands before we get to the budget.",
    "We are about two thirds through the sites. Eleven of seventeen are live and the rest follow in January.",
    "Revenue grew eight percent over the prior quarter, which is ahead of the plan we agreed in October.",
    "I will send the revised forecast to the board by Monday and Pat will own the budget line.",
    "Can we confirm who is covering the Alder contract renewal while Gus is away?",
    "Mara will cover it. We decided to hold the price for the existing customers until March.",
    "The cloud bill is the main open question. It came in at 3.4 million dollars against 2.9 in the plan.",
    "Let us take that offline. I will schedule a review with the finance team this week.",
    "One more thing: the pilot with Aspen needs a named owner on our side before the end of the month.",
    "Agreed. We will pick it up in the next call and close the action list then.",
  ];
  return t.map((x, i) => L1(i + 1, 5 + i * 47, people[i % people.length], x));
}

function make(i: number, o: Partial<MockCall>): MockCall {
  const people = [PEOPLE[i % 8], PEOPLE[(i + 3) % 8], PEOPLE[(i + 5) % 8]].slice(0, 2 + (i % 2));
  const d = new Date(2026, 11, 3 - Math.floor(i / 2));
  const day = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
  const started = `${day}T${String(9 + (i % 8)).padStart(2, "0")}:${i % 2 ? "30" : "00"}:00Z`;
  const base: MockCall = {
    id: `c${i}`, key: "", doc_id: `call-${i}`, job_id: null, title: `Larch weekly check-in ${i + 1}`, started,
    duration_s: 1200 + (i % 7) * 420, source: i % 3 === 0 ? "recorded" : i % 3 === 1 ? "file" : "Larch Meet",
    participants: people, participants_total: people.length + (i % 4 === 0 ? 3 : 0), project: PROJECTS[i % 3], filed: true,
    state: "ready", has_summary: i % 2 === 0, action_items_open: i % 2 === 0 ? 2 : null, lines: lines(people),
  };
  const r = { ...base, ...o };
  r.filed = r.project !== null;
  r.key = r.project ? `${r.project}/${r.doc_id}` : `@${r.id}`;
  if (!r.project) r.doc_id = null;
  return r;
}

export function seed(scn: string, active: string) {
  const key = `${scn}|${active}`;
  if (L.seeded === key) return;
  L.seeded = key;
  L.scenario = scn;
  L.ticks = {};
  const act = active || PROJECTS[0];
  const rows: MockCall[] = [];
  if (scn === "empty") {
    L.rows = [];
    return;
  }
  if (PIC.on) {
    L.rows = PIC.CALLS.map((c, i) => make(i, { ...c, project: act, doc_id: `call-${c.id}`, participants_total: c.participants.length, lines: PIC.lines() }));
    return;
  }
  if (scn === "many") {
    for (let i = 0; i < 200; i++) {
      rows.push(make(i, {
        title: i % 11 === 0 ? `Quarterly planning session with the Larch and Alder leadership teams about the 2027 budget and hiring plan ${i}` : `Larch weekly check-in ${i + 1}`,
        project: i % 4 === 0 ? null : (i % 4 === 1 ? act : PROJECTS[i % 3]), job_id: i % 4 === 0 ? `job${i}` : null,
      }));
    }
  } else {
    rows.push(make(0, { id: "u1", title: "Call with Nora Vance and Ilan Brook", project: null, source: "recorded", suggestion: "aldermoor-rfp", started: "2026-12-03T10:30:00Z", job_id: "u1" }));
    rows.push(make(1, { title: "Larch rollout review", project: act, started: "2026-12-03T08:00:00Z", has_summary: true, action_items_open: 3 }));
    rows.push(make(2, { id: "u2", title: "Aspen pilot kickoff", project: null, source: "Larch Meet", platform: "Larch Meet", address: ["https:", "", "larch.example", "meetings/aspen-pilot-kickoff/transcript?workspace=alder&view=full&token=abc123def456"].join("/"), started: "2026-12-02T15:00:00Z", job_id: "u2", claude: false }));
    rows.push(make(3, { title: "Alder contract renewal", project: PROJECTS[2], started: "2026-12-01T11:00:00Z", has_summary: true, action_items_open: 0 }));
    rows.push(make(4, { title: "Weekly check-in", project: act, started: "2026-11-24T09:00:00Z" }));
  }
  if (scn === "live") {
    rows.unshift(make(10, { id: "t1", title: "Beacon steering call", project: null, state: "transcribing", progress: 0.42, started: "2026-12-03T11:00:00Z", job_id: "t1" }));
    rows.push(make(11, { id: "f1", title: "Standup recording", project: null, state: "failed", error: "The recording had no sound.", started: "2026-12-02T08:00:00Z", job_id: "f1" }));
  }
  if (scn === "imported") {
    rows.length = 0;
    for (let i = 0; i < 4; i++) {
      rows.push(make(i, { id: `u${i}`, project: i === 0 ? act : null, title: ["Aspen pilot kickoff", "Larch board prep", "Tidewater diligence call", "Copperline pricing"][i],
        source: ["Larch Meet", "Birch Notes", "Larch Meet", "Cedar Calls"][i], platform: ["Larch Meet", "Birch Notes", "Larch Meet", "Cedar Calls"][i],
        address: ["https:", "", `${["larch", "birch", "larch", "cedar"][i]}.example`, `notes/${i}/transcript?workspace=alder&view=full&token=abc123def456abc123def456`].join("/"), job_id: `u${i}` }));
    }
  }
  rows.sort((a, b) => String(b.started).localeCompare(String(a.started)));
  L.rows = rows;
}

function pub(r: MockCall): ListedCall {
  const { lines: _l, suggestion: _s, platform: _p, address: _a, claude: _c, ...rest } = r;
  void _l; void _s; void _p; void _a; void _c;
  return rest;
}

const err = (status: number, code: string) => new Error(`${status}: ${JSON.stringify({ error: code, code })}`);

export function find(key: string): MockCall | undefined {
  return L.rows.find((r) => r.key === key);
}

export function owns(p: string): boolean {
  return p === "/api/v1/calls/all" || p === "/api/v1/calls/file" || p === "/api/v1/calls/unfile" || p === "/api/v1/calls/summary/tick" || p === "/api/v1/calls/title";
}

export function all(q: URLSearchParams, active: string): CallListPage {
  let rows = L.rows;
  const filed = q.get("filed");
  if (filed === "not") rows = rows.filter((r) => r.project === null);
  const proj = q.get("project");
  if (proj) rows = rows.filter((r) => r.project === proj);
  const text = (q.get("query") ?? "").trim().toLowerCase();
  if (text) rows = rows.filter((r) => r.title.toLowerCase().includes(text) || r.participants.some((n) => n.toLowerCase().includes(text)));
  const offset = Number(q.get("offset") ?? 0);
  const notFiled = L.rows.filter((r) => r.project === null && r.state === "ready").length;
  void active;
  return { calls: rows.slice(offset, offset + 50).map(pub), total: rows.length, not_filed: notFiled, offset, limit: 50 };
}

export function file(body: Record<string, unknown> | undefined, projects: string[]): unknown {
  const ids = (body?.ids as string[]) ?? [];
  const project = String(body?.project ?? "");
  if (!ids.length) throw err(400, "bad_body");
  const results = ids.map((id) => {
    const r = L.rows.find((x) => x.id === id && x.project === null);
    if (!r) return { id, ok: false, code: "not_found", error: "no such call" };
    if (!projects.includes(project)) return { id, ok: false, code: "no_such_project", error: "there is no project with that name" };
    r.project = project; r.filed = true; r.doc_id = `call-${r.id}`; r.key = `${project}/${r.doc_id}`;
    return { id, ok: true, doc_id: r.doc_id };
  });
  return { project, results, filed: results.filter((x) => x.ok).length, failed: results.filter((x) => !x.ok).length };
}

export function unfile(body: Record<string, unknown> | undefined): unknown {
  const id = String(body?.id ?? "");
  const r = L.rows.find((x) => x.id === id && x.project === String(body?.project));
  if (!r) throw err(404, "not_filed");
  r.project = null; r.filed = false; r.doc_id = null; r.key = `@${r.id}`; r.job_id = r.id;
  return { ok: true, job_id: r.id, project: body?.project, doc_id: `call-${r.id}` };
}

export function detail(key: string, active: string): CallDetail | undefined {
  const r = find(key);
  if (!r) return undefined;
  const imp = r.platform ? { platform: r.platform, url: r.address ?? null } : null;
  return {
    doc_id: r.key.startsWith("@") ? r.key : (r.doc_id as string), title: r.title, started_at: r.started, date: (r.started ?? "").slice(0, 10),
    date_day: (r.started ?? "").slice(0, 10), duration_s: r.duration_s, platform: r.platform ?? null, turns: r.lines.length, speakers: r.participants.length, timed: true,
    participants: r.participants.map((name, i) => ({ name, org: i === 0 && !PIC.on ? "Larch" : undefined, match: null, entity_id: null })),
    lines: r.lines, turns_total: r.lines.length, more: 0, imported_from: imp, project: r.project,
    job_id: r.job_id, recording: r.source === "recorded" ? { session: "s" } : undefined,
    suggestions: r.suggestion ? [{ project: r.suggestion, score: 6, reasons: ["2 people on the call are in this project: Nora Vance, Ilan Brook"] }] : [],
  } as CallDetail & { project?: string | null };
  void active;
}

export function summary(key: string): unknown {
  const r = find(key);
  if (!r) return undefined;
  const platform = !!r.platform && r.claude === false;
  const acts: ViewAction[] = [
    { id: "a1", text: "Send the revised forecast to the board", owner: r.participants[0], due: "Monday", done: false, minute: "02:21" },
    { id: "a2", text: "Schedule a review with the finance team", owner: r.participants[1], due: null, done: false, minute: "05:29" },
    { id: "a3", text: "Name an owner for the Aspen pilot on our side", owner: null, due: "end of month", done: false, minute: "06:16" },
  ].map((a) => ({ ...a, done: L.ticks[`${key}|${a.id}`] ?? a.done }));
  const view: SummaryView = {
    doc_id: r.key, kind: platform ? "platform" : r.claude ? "claude" : "rules",
    written_by: platform ? `Summary from ${r.platform}, not checked by CanonGraph` : r.claude ? "Written by Claude from the transcript" : "Written on this Mac by plain rules",
    what: {
      lines: [`${r.title} — with ${r.participants.join(", ")}`],
      highlights: [
        { text: "Eleven of the seventeen sites are live now.", minute: "00:42", speaker: r.participants[0] ?? null },
        { text: "Revenue grew eight percent over the prior quarter.", minute: "01:39", speaker: r.participants[1] ?? null },
      ],
    },
    takeaways: r.claude ? [{ text: "Eleven of seventeen sites are live; the rest follow this quarter.", minute: "00:42" }, { text: "The price holds for existing customers until March.", minute: "04:13" }] : [],
    context: [], positions: [],
    decisions: [{ text: "Hold the price for existing customers until March.", minute: "04:13", speaker: r.participants[0] }],
    action_items: acts,
    open_questions: [{ text: "Who covers the Alder contract renewal while Gus is away?", minute: "03:46" }],
    figures: [{ number: "8%", what: "revenue growth over the prior quarter", who: r.participants[1], minute: "01:39" }, { number: "$3.4 million", what: "cloud bill against 2.9 in the plan", who: r.participants[0], minute: "04:57" }],
    topics: r.claude ? [{ heading: "Rollout", points: [{ text: "Eleven of seventeen sites are live.", minute: "01:32" }] }] : [],
    attendees: r.participants.map((n, i) => ({ name: n, org: i === 0 ? "Larch" : null, share: [46, 31, 23][i] ?? null })),
    ...(L.scenario === "since" ? { since_last: sinceLast() } : {}),
  } as SummaryView;
  return { doc_id: r.key, engine: "rules", model: null, created_at: 1, stored: true, running: false, view: PIC.on ? PIC.summaryView(view) : view, summary: null, unfiled: r.project === null };
}

export function tick(body: Record<string, unknown> | undefined): unknown {
  L.ticks[`${String(body?.id)}|${String(body?.item)}`] = !!body?.done;
  return { doc_id: body?.id, item: body?.item, done: !!body?.done };
}

export function retitle(body: Record<string, unknown> | undefined): unknown {
  const id = String(body?.id ?? "");
  const r = L.rows.find((x) => x.key === id || x.doc_id === id || `@${x.id}` === id);
  if (!r) throw err(404, "not_found");
  r.title = String(body?.title ?? "").trim() || r.title;
  return { id, title: r.title };
}
