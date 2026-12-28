// cg83 — "Needs you" is gone; Conflicts is a call-out list; an entity may be "possibly the same as …".
//
// Deliberate-break checks performed (apply the break, run this file, see the named test fail, revert):
//   1. Rail.svelte: restored the "Needs you" item            → "the rail has no Needs you" failed.
//   2. store.check(): dropped keep_value from the request    → "checking 'A is right' sends the VALUE" failed.
//   3. Conflicts.svelte: rendered the explained list always  → "the explained differences stay collapsed" failed.
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { existsSync, readdirSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";
import { setTransport, type Transport } from "../src/lib/transport";
import { parseHash, SCREENS } from "../src/lib/stores/ui.svelte";
import { checkChoices, checkRequest, checkedLine, explainedLine, extraSources, issuesPath, markIssueValue, openAtLabel, sameInChip, valueLetter, type Issue } from "../src/lib/conflicts";
import { conflictsStore as C } from "../src/lib/stores/conflicts.svelte";
import { notesOf, possibleSamePath } from "../src/lib/possibleSame";
import * as CF from "../src/mocks/conflicts";

const root = join(__dirname, "..", "src");
const src = (f: string) => readFileSync(join(root, f), "utf8");
const LIVE = new Set(["e_org_6d3f0c1bd6", "e_org_7cb58c3851", "e_org_2b0fdd3079", "e_org_e362694388", "e_org_47129282d6", "e_org_eff5a70e15"]);

const calls: { path: string; body?: Record<string, unknown> }[] = [];
beforeEach(() => {
  calls.length = 0;
  setTransport({
    kind: "mock",
    async invoke<T>(_c: string, a?: Record<string, unknown>) {
      const path = String(a?.path ?? "");
      const body = a?.body as Record<string, unknown> | undefined;
      calls.push({ path, body });
      const u = new URL(path, "http://x");
      switch (u.pathname) {
        case "/api/v1/conflicts/issues": return CF.issues(u.searchParams, LIVE) as T;
        case "/api/v1/conflicts/check": return CF.check(body ?? {}) as T;
        case "/api/v1/conflicts/undo_batch": return CF.undoBatch(body ?? {}) as T;
        case "/api/v1/conflicts/undo": return CF.undo(body ?? {}) as T;
        case "/api/v1/conflicts": return CF.listing(u.searchParams, LIVE) as T;
        case "/api/v1/reliability": return CF.reliability() as T;
        case "/api/v1/possible_same": return CF.possibleSame(u.searchParams.get("entity_id")) as T;
        default: return {} as T;
      }
    },
    listen() {},
    onDragDrop() {},
  } as Transport);
});

function svelteFiles(dir: string): string[] {
  return readdirSync(dir).flatMap((f) => {
    const p = join(dir, f);
    return statSync(p).isDirectory() ? svelteFiles(p) : p.endsWith(".svelte") ? [p] : [];
  });
}

describe("Needs you is gone from the app", () => {
  it("the rail has no Needs you and no review item; the conflicts count is quiet", () => {
    const rail = src("components/Rail.svelte");
    expect(rail).not.toMatch(/Needs you/i);
    expect(rail).not.toContain('screen: "review"');
    // cg164b: Conflicts is off the rail altogether (lib/places.ts), so no count and no dot
    expect(src("lib/places.ts")).not.toContain('screen: "conflicts"');
    expect(rail).not.toContain("pendingCount");
    expect(rail).not.toContain("openIssueCount");
    expect(rail).not.toContain("conflicts-badge");
    expect(rail).not.toMatch(/need you|badge--conflict/i);
  });

  it("no screen or component says 'Needs you' to the person", () => {
    const hits: string[] = [];
    for (const f of svelteFiles(root)) {
      const text = readFileSync(f, "utf8")
        .replace(/<!--[\s\S]*?-->/g, "")
        .replace(/\/\*[\s\S]*?\*\//g, "")
        .split("\n")
        .filter((l) => !/^\s*\/\//.test(l))
        .join("\n");
      if (/needs? you/i.test(text.replace(/\bneeds_you\b/g, ""))) hits.push(f.replace(root, ""));
    }
    expect(hits).toEqual([]);
  });

  it("the palette, shortcuts, top bar and URL no longer reach it", () => {
    expect(src("components/CommandPalette.svelte")).not.toContain('s: "review"');
    expect(src("components/Shortcuts.svelte")).not.toMatch(/\["⌘", "5"\]/);
    expect(src("App.svelte")).not.toContain('"5": "review"');
    expect(src("components/TopBar.svelte")).not.toMatch(/review:/);
    expect(SCREENS).not.toContain("review");
    expect(parseHash("#/review").screen).toBe("ask");
  });

  it("the review desk, quick checks and the curator are deleted, not hidden", () => {
    for (const f of ["screens/Review.svelte", "components/SpotCheck.svelte", "components/SpotCheckNudge.svelte", "components/TrustMeters.svelte", "components/CuratorCard.svelte", "components/SubjectPrompt.svelte", "lib/curator.ts", "lib/stores/review.svelte.ts"]) {
      expect(existsSync(join(root, f)), f).toBe(false);
    }
    const settings = src("screens/Settings.svelte");
    expect(settings).not.toMatch(/review desk|Reset review queue|pendingCount/i);
    expect(src("App.svelte")).not.toMatch(/review\.load|loadChecks|SpotCheck/);
    expect(src("lib/stores/memory.svelte.ts")).not.toContain("pendingCount");
    expect(src("screens/Activity.svelte")).not.toMatch(/quick check|Spot-check|Help CanonGraph learn/i);
  });

  it("the Schema screen is reachable from Settings → Advanced but no longer sends findings to a queue", () => {
    const schema = src("screens/Schema.svelte");
    expect(schema).not.toMatch(/Review them|wait in Review|Design schema/);
    expect(src("screens/Settings.svelte")).toContain('ui.go("schema")');
  });

  it("the tour and checklist point at Conflicts", () => {
    const steps = src("lib/tutorial/steps.ts");
    expect(steps).toContain('label: "Check a disagreement in Conflicts"');
    expect(steps).not.toMatch(/Make a decision in Needs you/);
    expect(src("lib/tutorial/signals.ts")).toMatch(/\/api\/v1\/conflicts\/check"\) return "conflict-checked"/);
  });
});

describe("the issue helpers", () => {
  const issues = CF.issues(new URLSearchParams("status=open"), LIVE).issues;
  const three = issues.find((i) => i.id === "iss:nw-headcount")!;
  const two = issues.find((i) => i.id === "iss:nw-revenue")!;

  it("asks the engine for the issues listing", () => {
    expect(issuesPath()).toBe("/api/v1/conflicts/issues?status=open&limit=60");
    expect(issuesPath({ status: "checked", entity: "Meridian Bank" })).toBe("/api/v1/conflicts/issues?status=checked&limit=60&entity=Meridian%20Bank");
  });
  it("checking 'A is right' sends the VALUE that is right, a note only when written", () => {
    expect(checkRequest(two, "a", "  ")).toEqual({ entity_id: two.entity_id, aspect: "revenue", answer: "a", keep_value: "$41.0M" });
    expect(checkRequest(two, "b", "Board deck is the final plan")).toEqual({ entity_id: two.entity_id, aspect: "revenue", answer: "b", keep_value: "$39.5M", note: "Board deck is the final plan" });
    expect(checkRequest(two, "both")).not.toHaveProperty("keep_value");
    expect(checkRequest(two, "neither")).toEqual({ entity_id: two.entity_id, aspect: "revenue", answer: "neither" });
  });
  it("a three-way issue keeps A/B for the compared pair and labels by position", () => {
    expect(three.values.length).toBe(3);
    expect(three.difference!.between).toEqual([0, 2]);
    expect(checkChoices(three).map((c) => c.label)).toEqual(["Checked — A is right", "Checked — C is right", "Both valid", "Not a conflict"]);
    expect(checkRequest(three, "b").keep_value).toBe("410");
    expect([0, 1, 2].map(valueLetter)).toEqual(["A", "B", "C"]);
  });
  it("labels the open-at button with the page, cell or slide", () => {
    expect(openAtLabel({ where: "p.12" })).toBe("Open at p.12");
    expect(openAtLabel({ where: "Sheet!B7" })).toBe("Open at Sheet!B7");
    expect(openAtLabel({ where: "slide 4" })).toBe("Open at slide 4");
    expect(openAtLabel({ where: null })).toBe("Open");
  });
  it("marks the value in its quote as the person reads it", () => {
    const s = two.values[0].sources[0];
    const m = markIssueValue(s.quote, two.values[0]);
    expect(m.hit).toBe("$41.0M");
    expect(m.before + m.hit + m.after).toBe(s.quote);
  });
  it("shows 'same disagreement in N documents' only above two, and folds the rest", () => {
    expect(sameInChip({ same_in: 3 })).toBe("same disagreement in 3 documents");
    expect(sameInChip({ same_in: 2 })).toBeNull();
    expect(extraSources(two.values[0], 1).length).toBe(2);
  });
  it("explained differences are one quiet line", () => {
    expect(explainedLine(0)).toBeNull();
    expect(explainedLine(1)).toBe("1 explained difference");
    expect(explainedLine(4)).toBe("4 explained differences");
  });
  it("words a check", () => {
    expect(checkedLine({ answer: "a", kept: "$41.0M", note: null }, two)).toBe("Checked — $41.0M is right");
    expect(checkedLine({ answer: "both", kept: null, note: null }, two)).toBe("Checked — both valid");
    expect(checkedLine({ answer: "neither", kept: null, note: null }, two)).toBe("Checked — not a conflict");
  });
});

describe("the mock engine", () => {
  it("lists six fictional disagreements worth checking, ranked, one three-way, one already checked", () => {
    const o = CF.issues(new URLSearchParams("status=open"), LIVE);
    expect(o.open).toBe(6);
    expect(o.headline).toBe("6 disagreements worth checking");
    expect(o.issues.map((i) => i.rank)).toEqual([...o.issues.map((i) => i.rank)].sort((a, b) => b - a));
    expect(o.issues.some((i) => i.values.length === 3)).toBe(true);
    expect(o.explained).toBeGreaterThanOrEqual(1);
    expect(o.companies[0].entity).toBe("Northwind Mobility");
    expect(o.companies.reduce((n, c) => n + c.issues.length, 0)).toBe(6);
    const c = CF.issues(new URLSearchParams("status=checked"), LIVE);
    expect(c.issues.length).toBe(1);
    expect(c.issues[0].checked).toMatchObject({ answer: "a", kept: "214" });
  });
});

describe("the store", () => {
  afterEach(() => {
    // leave the shared mock as it was found
    for (const b of Object.values(C.checkBatches)) CF.undoBatch({ batch_id: b });
    C.checkBatches = {};
  });

  it("the rail count is the engine's open disagreements and nothing else", async () => {
    await C.loadOpen();
    expect(C.openIssueCount).toBe(6);
    expect(calls.some((c) => c.path.startsWith("/api/v1/conflicts/issues?status=open"))).toBe(true);
  });

  it("checking moves the item to Checked, sends the value and note, and Undo uses undo_batch", async () => {
    await C.load();
    const iss = C.issues!.issues.find((i) => i.id === "iss:nw-revenue")!;
    calls.length = 0;
    await C.check(iss, "a", "Matches the audited accounts");
    const post = calls.find((c) => c.path === "/api/v1/conflicts/check")!;
    expect(post.body).toEqual({ entity_id: iss.entity_id, aspect: "revenue", answer: "a", keep_value: "$41.0M", note: "Matches the audited accounts" });
    expect(C.issues!.issues.some((i) => i.id === iss.id)).toBe(false);
    expect(C.checkedIssues!.issues.some((i) => i.id === iss.id && i.checked?.note === "Matches the audited accounts")).toBe(true);
    expect(C.openIssueCount).toBe(5);

    const batch = C.checkBatches[iss.id];
    expect(batch).toBeTruthy();
    calls.length = 0;
    await C.undoCheck(C.checkedIssues!.issues.find((i) => i.id === iss.id)!);
    expect(calls[0]).toEqual({ path: "/api/v1/conflicts/undo_batch", body: { batch_id: batch } });
    await new Promise((r) => setTimeout(r, 30));   // the reload that follows
    expect(C.issues!.issues.some((i) => i.id === iss.id)).toBe(true);
    expect(C.openIssueCount).toBe(6);
  });

  it("a refused check puts the item back", async () => {
    await C.load();
    const iss = { ...C.issues!.issues.find((i) => i.id === "iss:mb-assets")!, aspect: "no_such_measure" };
    const before = C.issues!.issues.length;
    await C.check(iss, "both");
    expect(C.issues!.issues.length).toBe(before);
  });

  it("the explained differences load only when opened", async () => {
    C.explainedOpen = false;
    C.listing = null;
    calls.length = 0;
    await C.load();
    expect(calls.some((c) => c.path.includes("status=auto"))).toBe(false);
    C.toggleExplained();
    await new Promise((r) => setTimeout(r, 10));
    expect(calls.some((c) => c.path.includes("status=auto"))).toBe(true);
    C.explainedOpen = false;
  });
});

describe("the Conflicts page", () => {
  const page = src("screens/Conflicts.svelte");
  it("leads with the headline, then each disagreement in plain words, both quotes and open-at", () => {
    expect(page).toContain('data-testid="conflicts-headline"');
    expect(page).toContain("{L.headline}");
    expect(page).toContain('data-testid="issue-headline">{iss.headline}');
    expect(page).toContain("markIssueValue(s.quote, v)");
    expect(page).toContain("openAtLabel(s)");
    expect(page).toContain("openSource(s)");
    expect(page).toContain("sameInChip(iss)");
    expect(page).toContain("+ {extra.length} more document");
  });
  it("groups by company, most important first", () => {
    expect(page).toContain("{#each L.companies as co");
    expect(page).toContain("{#each co.issues as iss");
  });
  it("has no approve-primary, no recommendation, no per-kind dismiss, no verdict tabs", () => {
    for (const gone of ["Recommended:", "Keep this", "Dismiss all", "btn--primary", "CuratorQueueBar", "VERDICTS", "kind-chip", 'role="tab" aria-selected={C.status', "Resolved</button>"]) {
      expect(page, gone).not.toContain(gone);
    }
  });
  it("offers quiet, optional checks with a note", () => {
    expect(page).toContain("checkChoices(iss)");
    expect(page).toContain('placeholder="Add a note (optional)"');
    expect(page).toContain("C.check(issue, answer, note)");
  });
  it("Checked and the explained differences stay collapsed until opened", () => {
    expect(src("lib/stores/conflicts.svelte.ts")).toMatch(/checkedOpen = \$state\(false\)/);
    expect(src("lib/stores/conflicts.svelte.ts")).toMatch(/explainedOpen = \$state\(false\)/);
    expect(page).toContain("{#if C.checkedOpen}");
    expect(page).toContain("{#if C.explainedOpen}");
    expect(page).toContain('data-testid="explained-toggle"');
    expect(page).toContain("Undo</button>");
  });
  it("is empty-state honest and never writes user data as HTML", () => {
    expect(page).toContain('title="Your documents agree"');
    expect(page).not.toContain("innerHTML");
    expect(page).not.toContain("{@html");
  });
});

describe("the entity panel's 'possibly the same as …'", () => {
  it("asks for the selected entity's notes", () => {
    expect(possibleSamePath("e_org_6d3f0c1bd6")).toBe("/api/v1/possible_same?entity_id=e_org_6d3f0c1bd6");
    expect(notesOf(null)).toEqual([]);
    expect(notesOf({ notes: [{ proposal_id: "p", entity_id: "a", other_id: "b", other: "B", quote: null, document: null, doc_id: null }] }).length).toBe(1);
  });
  it("the mock engine has one pair, and a decision takes it away", () => {
    const n = CF.possibleSame("e_org_6d3f0c1bd6");
    expect(n.notes?.length).toBe(1);
    expect(n.notes![0]).toMatchObject({ other: "Northwind Mobility Inc.", proposal_id: "p_same_nw" });
    expect(CF.possibleSame("e_org_7cb58c3851").notes).toEqual([]);
    expect(CF.decidePair("p_same_nw", "rejected")).toBe(true);
    expect(CF.possibleSame("e_org_6d3f0c1bd6").notes).toEqual([]);
    // restore for later tests / screenshots
    (CF as unknown as { decidePair: (id: string, to: string) => boolean }).decidePair("p_same_nw", "accepted");
  });
  it("the panel shows the note as text with Merge (accept) and Keep apart (reject), then refreshes", () => {
    const c = src("components/PossibleSame.svelte");
    expect(c).toContain("Possibly the same as");
    expect(c).toContain("{n.quote}");
    expect(c).toContain(">Merge</button>");
    expect(c).toContain(">Keep apart</button>");
    expect(c).toContain("api.accept(n.proposal_id)");
    expect(c).toContain("api.reject(n.proposal_id)");
    expect(c).toContain("graph.select(n.other_id)");
    expect(c).toContain("EVENTS.GRAPH_CHANGED");
    expect(c).not.toContain("innerHTML");
    expect(c).not.toContain("{@html");
    expect(src("components/Dossier.svelte")).toContain("<PossibleSame {id} />");
  });
});
