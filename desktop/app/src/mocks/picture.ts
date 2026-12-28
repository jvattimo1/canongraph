// cg380 — the content behind the README's pictures (?picture, preview only: lib/pictureMode.ts). One invented project,
// "Larch", on every screen, agreeing with mocks/overview.ts; a healthy state. Nobody and nothing here is real, and no
// speed or accuracy figure is claimed.
import { pictureMode } from "../lib/pictureMode";
import type { SummaryView } from "../lib/calllist";
import type { CallLine } from "../lib/calls";

export const on = pictureMode();
export const PROJECT = "larch";

type Ent = [id: string, type: string, name: string];
const ENTS: Ent[] = [
  ["pl_co", "organization", "Larch Holdings"], ["pl_div", "organization", "Fasteners division"], ["pl_adv", "organization", "Eastgate Advisory"],
  ["pl_fj", "organization", "Fjord Cloud"], ["pl_van", "organization", "Vantage Software"], ["pl_hal", "organization", "Halvorsen Automotive Group"],
  ["pl_ana", "person", "Ana Ruiz"], ["pl_tom", "person", "Tom Berg"], ["pl_marek", "person", "Marek Holm"], ["pl_ilse", "person", "Ilse Varnholt"], ["pl_siv", "person", "Siv Lund"],
  ["pl_erp", "product", "Vantage ERP"], ["pl_ode", "location", "Odense"], ["pl_vas", "location", "Västerås"], ["pl_tar", "location", "Tartu"],
];
export const entities = ENTS.map(([id, type, name]) => ({ id, type, name, props: { name } }));
export const relationships = ([
  ["pl_ana", "pl_co", "works_at"], ["pl_tom", "pl_co", "works_at"], ["pl_marek", "pl_div", "works_at"], ["pl_ilse", "pl_co", "works_at"], ["pl_siv", "pl_co", "works_at"],
  ["pl_div", "pl_co", "part_of"], ["pl_adv", "pl_co", "advises"], ["pl_fj", "pl_co", "supplies"], ["pl_van", "pl_erp", "makes"], ["pl_co", "pl_erp", "uses"], ["pl_hal", "pl_co", "buys_from"],
  ["pl_div", "pl_ode", "located_in"], ["pl_div", "pl_vas", "located_in"], ["pl_div", "pl_tar", "located_in"],
] as const).map(([from, to, rel]) => ({ from, to, rel }));

/** name, pages, KB, day it was added (December 2026), its passages: [page, heading, text] */
type D = [name: string, pages: number, kb: number, day: number, passages: [number, string, string][]];
const DOCS: D[] = [
  ["Information Memorandum.pdf", 64, 5120, 1, [
    [3, "The business", "Larch Holdings makes industrial fasteners in three plants, in Odense, Västerås and Tartu. The seller is carving out the Fasteners division."],
    [22, "Customers", "Halvorsen Automotive Group is the largest customer, at 18% of revenue, followed by Brightwater Machinery at 12%."],
  ]],
  ["Management Presentation.pdf", 41, 7340, 1, [
    [9, "Sites", "Odense is the largest plant, with 620 staff, and houses the main data centre."],
    [26, "Technology", "Tom Berg leads a central IT team. The plants run Vantage ERP on servers the group owns, so the division needs its own copy after the sale."],
  ]],
  ["Financial Model.xlsx", 1, 890, 1, [[1, "Summary", "Standalone IT run cost after separation, by year, with the transition service charges shown on their own line."]]],
  ["Process Letter.pdf", 6, 210, 1, [[3, "Timetable", "Non-binding offers are due on 12 January 2027. Questions go to Ilse Varnholt at Larch Holdings."]]],
  ["Separation Playbook.pdf", 38, 2260, 2, [
    [14, "Transition services", "Larch Holdings will provide transition services for twelve months after completion. They cover ERP hosting, payroll and the wide-area network."],
    [16, "Leaving the services", "The Fasteners division can leave each transition service on 60 days' notice. The ERP service ends last, once the new system is live in all three plants."],
  ]],
  ["IT Inventory.xlsx", 1, 340, 2, [[1, "Contracts", "Fjord Cloud hosts the ERP and data warehouse. The contract renews on 31 March 2027 and can be assigned with the seller's consent."]]],
  ["Transition Services Agreement (draft).docx", 19, 180, 3, [
    [4, "Services and term", "The transition services run for twelve months from completion. The buyer may extend ERP hosting once, by up to six months."],
    [7, "Charges", "Transition services are charged at cost, monthly in arrears. Each service has a named owner on both sides."],
  ]],
  ["Customer Contracts Summary.docx", 12, 96, 3, [[2, "Notice", "The Halvorsen contract runs for five years with twelve months' notice."]]],
  ["Org Chart.pdf", 3, 120, 3, [[1, "Leadership", "Ana Ruiz is Chief Financial Officer, Marek Holm is Chief Operating Officer of the Fasteners division and Siv Lund is Head of People."]]],
];

export const docs = DOCS.map(([name, pages, kb, day, ps]) => {
  let text = `${name.replace(/\.[a-z]+$/, "")}\n\n`;
  const chunks = ps.map(([page, heading, t], i) => {
    const start = text.length;
    text += `${t}\n\n`;
    return { chunk_id: `chunk:docver:${name}:v1:${String(i).padStart(6, "0")}:picture`, start, end: start + t.length, text: t, page, heading_path: heading, entities: ENTS.filter((e) => t.includes(e[2])).map((e) => e[0]) };
  });
  return {
    doc_id: name, source: name, document_version_id: `docver:${name}:v1`, asset_id: `asset:sha256:${name.length}`, name, pages, text, chunks,
    links: [...new Set(chunks.flatMap((c) => c.entities))], observed_at: new Date(2026, 11, day, 9, 10 + name.length).toISOString(), byte_size: kb * 1024,
    chunkCount: Math.max(ps.length, pages * 2), extraction_requested_at: null, extraction_requested_agent: null,
  };
});

/** the files dropped for the Documents picture */
export const IMPORTED = ["Supplier Contracts.pdf", "Site Visit Notes.docx", "Cost Baseline.xlsx"];

export const QUESTION = "How long do the transition services run, and what do they cover?";
/** the written answer: each sentence cites the passages it rests on, found by document and page */
const ANSWER: [string, [string, number][]][] = [
  ["The transition services run for twelve months from completion.", [["Separation Playbook.pdf", 14], ["Transition Services Agreement (draft).docx", 4]]],
  ["They cover ERP hosting, payroll and the wide-area network.", [["Separation Playbook.pdf", 14]]],
  ["The buyer may extend ERP hosting once, by up to six months.", [["Transition Services Agreement (draft).docx", 4]]],
  ["Each service can be left on 60 days' notice, with ERP last.", [["Separation Playbook.pdf", 16]]],
];
export function answer(passages: { doc_id?: string; page?: number | null }[]) {
  const at = ([d, p]: [string, number]) => passages.findIndex((x) => x.doc_id === d && x.page === p) + 1;
  return ANSWER.map(([text, cites]) => ({ text, citations: cites.map(at).filter((n) => n > 0), grounded: true })).filter((s) => s.citations.length);
}

// ── calls ────────────────────────────────────────────────────────────────────────────────────
const TALK: [number, string, string][] = [
  [6, "Ana Ruiz", "Thanks for joining. Let us start with the separation plan, then the IT costs."],
  [41, "Tom Berg", "The plants share one ERP today. We need a copy for the division before the service ends."],
  [96, "Ilse Varnholt", "The draft agreement has twelve months of transition services, with one extension for ERP hosting."],
  [158, "Tom Berg", "Twelve months works if the new system starts in Tartu, because it is the smallest plant."],
  [214, "Ana Ruiz", "Agreed. Tartu goes first, then Västerås, and Odense last."],
  [271, "Ilse Varnholt", "I will send the revised service list to the advisers by Friday."],
  [322, "Ana Ruiz", "Who confirms with Fjord Cloud that the hosting contract can move across?"],
  [349, "Tom Berg", "I will ask them this week. It renews at the end of March."],
];
const ts = (s: number) => `${String(Math.floor(s / 60)).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`;
export const lines = (): CallLine[] => TALK.map(([s, speaker, text], i) => ({ n: i + 1, ts: ts(s), start_s: s, speaker, text, locator: `${ts(s)} · ${speaker}` }));
export const CALLS = [
  { id: "p1", title: "Separation planning with management", started: "2026-12-03T10:00:00Z", duration_s: 2460, participants: ["Ana Ruiz", "Tom Berg", "Ilse Varnholt"], source: "recorded", has_summary: true, action_items_open: 2 },
  { id: "p2", title: "IT cost walk-through", started: "2026-12-02T13:30:00Z", duration_s: 1980, participants: ["Tom Berg", "Marek Holm"], source: "recorded", has_summary: true, action_items_open: 1 },
  { id: "p3", title: "Process questions with the advisers", started: "2026-12-01T09:00:00Z", duration_s: 1500, participants: ["Ilse Varnholt", "Jonas Brandt"], source: "file", has_summary: true, action_items_open: 0 },
  { id: "p4", title: "People and team overview", started: "2026-11-26T14:00:00Z", duration_s: 2700, participants: ["Siv Lund", "Marek Holm"], source: "recorded", has_summary: true, action_items_open: 0 },
  { id: "p5", title: "First meeting with management", started: "2026-11-24T09:00:00Z", duration_s: 3300, participants: ["Ana Ruiz", "Tom Berg"], source: "recorded", has_summary: true, action_items_open: 0 },
];
export function summaryView(v: SummaryView): SummaryView {
  return {
    ...v,
    what: { lines: ["Separation planning with management — with Ana Ruiz, Tom Berg, Ilse Varnholt"], highlights: [
      { text: "The plants share one ERP today; the division needs its own copy.", minute: "00:41", speaker: "Tom Berg" },
      { text: "The draft agreement has twelve months of transition services.", minute: "01:36", speaker: "Ilse Varnholt" },
    ] },
    takeaways: [], topics: [],
    decisions: [{ text: "Move Tartu first, then Västerås, and Odense last.", minute: "03:34", speaker: "Ana Ruiz" }],
    action_items: [
      { id: "a1", text: "Send the revised service list to the advisers", owner: "Ilse Varnholt", due: "Friday", done: false, minute: "04:31" },
      { id: "a2", text: "Ask Fjord Cloud whether the hosting contract can move across", owner: "Tom Berg", due: null, done: false, minute: "05:49" },
    ],
    open_questions: [{ text: "Who confirms with Fjord Cloud that the hosting contract can move across?", minute: "05:22" }],
    figures: [{ number: "12 months", what: "transition services in the draft agreement", who: "Ilse Varnholt", minute: "01:36" }],
    attendees: [{ name: "Ana Ruiz", org: null, share: 38 }, { name: "Tom Berg", org: null, share: 35 }, { name: "Ilse Varnholt", org: null, share: 27 }],
  } as SummaryView;
}

// ── templates ────────────────────────────────────────────────────────────────────────────────
/** the parts of the sample deck: id, label, place, status, where it was found */
export const PARTS: [string, string, string, "found" | "none" | "skipped", [string, string]?][] = [
  ["s:1", "Quarterly board update", "Slide 1", "skipped"],
  ["s:2", "Separation plan", "Slide 2", "found", ["Separation Playbook.pdf", "p.14"]],
  ["s:3", "Milestones and dates", "Slide 3", "found", ["Process Letter.pdf", "p.3"]],
  ["s:4", "Transition services", "Slide 4", "found", ["Transition Services Agreement (draft).docx", "Services and term, para 4"]],
  ["s:5", "IT cost after separation", "Slide 5", "found", ["Financial Model.xlsx", "Summary"]],
  ["s:6", "Staff retention", "Slide 6", "none"],
];
