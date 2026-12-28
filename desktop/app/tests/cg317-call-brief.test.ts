// cg317 — "Before this call": the form's names, the sections of the page, the lines a recording card offers, the
// route it calls, Copy as text, and what the pages draw. Invented names.
import { readFileSync } from "node:fs";
import { beforeEach, describe, expect, it } from "vitest";
import { resetFlights } from "../src/lib/api";
import { setTransport, type Transport } from "../src/lib/transport";
import { briefApi, briefOffered, briefSections, chosenNames, figureLine, itemNote, lastCallLine, noCallLines, openMinute, splitNames, type BriefPage } from "../src/lib/brief";

const src = (p: string) => readFileSync(p, "utf8");
const comp = src("src/components/CallBrief.svelte");
const calls = src("src/screens/Calls.svelte");
const record = src("src/components/RecordPanel.svelte");

const call = { id: "c1", title: "Agreement markup", date: "2026-03-02" };
const page = (): BriefPage => ({
  with: ["Hazel Birchfield", "Alder Quince"],
  people: [{ name: "Hazel Birchfield", calls: 2, last_call: call }, { name: "Alder Quince", calls: 0, last_call: null }],
  last_call: call,
  open_items: [{ text: "Check the notice period", owner: "Rowan Fernley", status: "mentioned", side: "theirs", call, ts: "03:20", cite: "Agreement markup (2026-03-02) 03:20", due: "Tue 3 Mar", due_date: "2026-03-03" }],
  waiting_on_us: [], questions: [{ text: "Is the cap acceptable?", source: "call", call, ts: "02:00", cite: "Agreement markup (2026-03-02) 02:00" }],
  contradicted: [{ what: "revenue", said: "2.5 million", period: "FY2025", speaker: "Hazel Birchfield", documents_say: "2.1 million", document: "Larch CIM.pdf", call, ts: "03:00", cite: "x" }],
  lines: 3, text: "Before this call: Hazel Birchfield",
});

describe("who is on it", () => {
  it("cleans typed names: one of each, commas or semicolons, no empties, ten at most", () => {
    expect(splitNames(" Hazel  Birchfield,, rowan fernley ;Hazel Birchfield")).toEqual(["Hazel Birchfield", "rowan fernley"]);
    expect(splitNames(null)).toEqual([]);
    expect(splitNames(Array.from({ length: 30 }, (_, i) => `P${i}`).join(","))).toHaveLength(10);
  });
  it("the people picked and the one typed make one list", () => {
    expect(chosenNames(["Hazel Birchfield"], "Rowan Fernley, hazel birchfield")).toEqual(["Hazel Birchfield", "Rowan Fernley"]);
    expect(chosenNames([], "")).toEqual([]);
  });
  it("the recording card offers the brief only when there are names", () => {
    expect(briefOffered(["Hazel Birchfield"])).toBe(true);
    expect(briefOffered([])).toBe(false);
    expect(briefOffered(null)).toBe(false);
  });
});

describe("the page", () => {
  it("shows the sections that have lines, in reading order, and says who has no earlier call", () => {
    expect(briefSections(page()).map((s) => [s.key, s.count])).toEqual([["open_items", 1], ["questions", 1], ["contradicted", 1]]);
    expect(lastCallLine(page())).toBe("Last call: 2026-03-02, Agreement markup");
    expect(noCallLines(page())).toEqual(["No earlier call with Alder Quince in this project."]);
    const none = { ...page(), last_call: null, people: [{ name: "Alder Quince", calls: 0, last_call: null }], open_items: [], questions: [], contradicted: [] };
    expect(lastCallLine(none)).toBe("No earlier call with them in this project.");
    expect(briefSections(none)).toEqual([]);
    expect(briefSections(null)).toEqual([]);
  });
  it("an item says when it is due and where it stands; a figure names the document", () => {
    expect(itemNote(page().open_items[0])).toBe("due 2026-03-03 · mentioned since, no sign it is finished");
    expect(figureLine(page().contradicted[0])).toBe("Hazel Birchfield said revenue: 2.5 million (FY2025); Larch CIM.pdf says 2.1 million");
    expect(openMinute("03:20")).toBe("03:20");
    expect(openMinute(null)).toBeNull();
    expect(openMinute("Larch CIM.pdf")).toBeNull();
  });
});

describe("the route", () => {
  let sent: string[] = [];
  beforeEach(() => {
    resetFlights();
    sent = [];
    const t: Transport = {
      kind: "mock",
      async invoke<T>(_cmd: string, args?: Record<string, unknown>) {
        sent.push(String(args?.path));
        return (String(args?.path).includes("/people") ? { people: [{ name: "Hazel Birchfield", calls: 2, last: "2026-03-02" }] } : page()) as T;
      },
      listen() {},
      onDragDrop() {},
    };
    setTransport(t);
  });
  it("asks for the names, and the project only when it is not the open one", async () => {
    await briefApi.get(["Hazel Birchfield", "Rowan Fernley"], null);
    await briefApi.get(["Hazel Birchfield"], "project-beacon");
    await briefApi.people(null);
    expect(sent).toEqual([
      "/api/v1/calls/brief?with=Hazel%20Birchfield%2C%20Rowan%20Fernley",
      "/api/v1/calls/brief?with=Hazel%20Birchfield&project=project-beacon",
      "/api/v1/calls/brief/people",
    ]);
  });
  it("every route it uses is on the proxy's list", () => {
    const list = src("../src-tauri/allowed_routes.txt");
    expect(list).toMatch(/^GET \/api\/v1\/calls\/brief$/m);
    expect(list).toMatch(/^GET \/api\/v1\/calls\/brief\/people$/m);
  });
});

describe("the pages", () => {
  it("the Calls screen has a Prepare for a call button that opens the form", () => {
    expect(calls).toContain("Prepare for a call");
    expect(calls).toContain('data-testid="open-prepare"');
    expect(calls).toMatch(/\{#if prepOpen\}<CallBrief/);
  });
  it("the form picks people from the project's calls or takes a typed name, and Copy as text copies the engine's text", () => {
    expect(comp).toContain('data-testid="brief-people"');
    expect(comp).toContain('data-testid="brief-typed"');
    expect(comp).toContain("Copy as text");
    expect(comp).toMatch(/navigator\.clipboard\.writeText\(page\.text\)/);
  });
  it("every line shows where it comes from and opens the call", () => {
    expect((comp.match(/@render cite\(/g) ?? []).length).toBe(4);
    expect(comp).toContain('data-testid="brief-open"');
    expect(comp).not.toMatch(/\{@html/);
  });
  it("a recording with known attendees gets one line, Brief for this call, in its card; no timer, no notification", () => {
    expect(comp).toContain("Brief for this call");
    expect(record).toMatch(/briefOffered\(draftNames\)\}<CallBrief names=\{draftNames\}/);
    expect(record).toMatch(/<CallBrief names=\{st\.invited\}/);
    expect(comp).not.toMatch(/setTimeout|setInterval|Notification/);
  });
});
