// cg48 — app bugs reported by the owner. One describe per bug; each was seen to FAIL first.
import { describe, expect, it } from "vitest";
import { extractDropPaths, classifyDrop } from "../src/lib/stores/importer.svelte";
import { fileUrlToPath, droppedFileNames } from "../src/lib/dropPaths";

describe("drops that carry file URLs instead of plain paths", () => {
  it("decodes file:// URLs (percent-encoding, spaces, unicode, localhost)", () => {
    expect(fileUrlToPath("file:///Users/a/My%20Folder/Q3%20%26%20Q4%20deck.pptx")).toBe("/Users/a/My Folder/Q3 & Q4 deck.pptx");
    expect(fileUrlToPath("file://localhost/Users/a/caf%C3%A9.pdf")).toBe("/Users/a/café.pdf");
    expect(fileUrlToPath("file:///Users/a/100%25.txt")).toBe("/Users/a/100%.txt");
  });
  it("refuses what is not a local file", () => {
    expect(fileUrlToPath("https://example.com/x.pdf")).toBeNull();
    expect(fileUrlToPath("file://server/share/x.pdf")).toBeNull();
    expect(fileUrlToPath("file:///Users/a/%00x")).toBeNull();
    expect(fileUrlToPath("file:///.file/id=6571367.1234")).toBeNull();
    expect(fileUrlToPath("")).toBeNull();
  });
  it("reads URL lists, url/uri fields and mixed arrays", () => {
    expect(extractDropPaths({ type: "drop", paths: ["file:///Users/a/One%20Drive/x.docx", "/Users/a/y.md"] })).toEqual(["/Users/a/One Drive/x.docx", "/Users/a/y.md"]);
    expect(extractDropPaths({ type: "drop", urls: ["file:///Users/a/x.csv"] })).toEqual(["/Users/a/x.csv"]);
    expect(extractDropPaths({ type: "drop", items: [{ path: "/Users/a/p.pdf" }, { url: "file:///Users/a/q.pdf" }, { uri: "file:///Users/a/r.pdf" }] })).toEqual(["/Users/a/p.pdf", "/Users/a/q.pdf", "/Users/a/r.pdf"]);
    expect(extractDropPaths({ type: "drop", "text/uri-list": "# c\r\nfile:///Users/a/a.txt\r\nfile:///Users/a/b%20b.txt\r\n" })).toEqual(["/Users/a/a.txt", "/Users/a/b b.txt"]);
    expect(extractDropPaths("file:///Users/a/solo.txt")).toEqual(["/Users/a/solo.txt"]);
  });
  it("drops duplicates and anything that is not an absolute path", () => {
    expect(extractDropPaths({ paths: ["/a/b.txt", "/a/b.txt", "relative.txt", "https://x/y", ""] })).toEqual(["/a/b.txt"]);
  });
  it("a drop that names only non-file URLs is an empty drop", () => {
    expect(classifyDrop({ type: "drop", paths: ["https://example.com/a.pdf"] })).toBe("drop-empty");
  });
  it("names the files of a path-less (promised) drop, from the HTML5 file list", () => {
    expect(droppedFileNames([{ name: "Offer.pdf", size: 3 }, { name: "", size: 1 }])).toEqual(["Offer.pdf"]);
  });
});

import { ImporterStore, bytesToBase64, EMPTY_DROP_TEXT } from "../src/lib/stores/importer.svelte";

describe("a promised (path-less) drop whose bytes the page holds", () => {
  it("round-trips bytes through base64 for any size", () => {
    const b = new Uint8Array(100_000).map((_, i) => i % 251);
    expect(Buffer.from(bytesToBase64(b), "base64").equals(Buffer.from(b))).toBe(true);
  });
  it("an empty native drop explains itself, naming the fix", () => {
    const s = new ImporterStore();
    s.handleDragPayload({ type: "drop", paths: [] }, true);
    expect(s.dropError).toBe(EMPTY_DROP_TEXT);
    expect(EMPTY_DROP_TEXT).toMatch(/Save it to a folder/);
    expect(Date.now() - s.lastEmptyDropAt).toBeLessThan(1000);
  });
  it("stages each file's bytes and imports the returned paths", async () => {
    const s = new ImporterStore();
    const seen: string[] = [];
    const f = (name: string, text: string) => new File([text], name);
    const staged = await s.stageFiles([f("Offer.pdf", "x"), f("", "y"), f("notes.txt", "z")], async (name, b64) => {
      seen.push(`${name}:${Buffer.from(b64, "base64").toString()}`);
      return `/Users/me/Library/Application Support/app/import-staging/ab/${name}`;
    });
    expect(staged).toBe(2);
    expect(seen).toEqual(["Offer.pdf:x", "notes.txt:z"]);
    expect(s.queue.map((q) => q.name)).toEqual(["Offer.pdf", "notes.txt"]);
  });
  it("a staging failure is said, not swallowed", async () => {
    const s = new ImporterStore();
    const n = await s.stageFiles([new File(["x"], "a.pdf")], async () => {
      throw "disk full";
    });
    expect(n).toBe(0);
    expect(s.dropError).toMatch(/a\.pdf/);
  });
  it("removes a staged copy once its import is done, and only then (fix round, M11)", async () => {
    const s = new ImporterStore();
    const removed: string[] = [];
    s.unstage = async (p) => {
      removed.push(p);
      return true;
    };
    const area = "/Users/me/Library/Application Support/app/import-staging";
    await s.stageFiles([new File(["x"], "Fictional offer.pdf"), new File(["y"], "Fictional notes.txt")], async (name) => `${area}/ab/${name}`);
    s.releaseStaged();
    expect(removed).toEqual([]); // still queued: the engine has not read it yet
    s.queue = s.queue.map((q) => (q.name === "Fictional offer.pdf" ? { ...q, status: "done" } : { ...q, status: "failed" }));
    s.releaseStaged();
    s.releaseStaged();
    await new Promise((r) => setTimeout(r, 0));
    expect(removed).toEqual([`${area}/ab/Fictional offer.pdf`]); // once; a failed one waits for a retry
    expect([...s.stagedPaths]).toEqual([`${area}/ab/Fictional notes.txt`]);
  });
  it("a path the person dropped from disk is never unstaged", async () => {
    const s = new ImporterStore();
    const removed: string[] = [];
    s.unstage = async (p) => removed.push(p);
    s.enqueue(["/Users/me/Documents/Fictional plan.docx"]);
    s.queue = s.queue.map((q) => ({ ...q, status: "done" }));
    s.releaseStaged();
    await new Promise((r) => setTimeout(r, 0));
    expect(removed).toEqual([]);
  });
});

import { BEATS, STEPS, isLastBeat } from "../src/lib/tutorial/steps";
import { SCREENS } from "../src/lib/stores/ui.svelte";
import { readFileSync } from "node:fs";

describe("the tour can always be moved past, and names the app as it is", () => {
  const tour = readFileSync(new URL("../src/components/tutorial/Tutorial.svelte", import.meta.url), "utf8");
  it("step 1 offers Next (no beat is a dead end)", () => {
    // the Next button renders for every non-final beat whether or not a fallback exists
    expect(tour).toMatch(/isLastBeat\(tutorial\.beatIndex\)/);
    expect(tour).toMatch(/>\{showFallback && beat\.fallback \? beat\.fallback\.label : "Next"\}</);
    expect(isLastBeat(0)).toBe(false);
    expect(isLastBeat(BEATS.length - 1)).toBe(true);
  });
  it("every step is on a screen that exists, and the tabs it names are the rail's", () => {
    for (const b of BEATS) expect(SCREENS).toContain(b.screen);
    // cg153: the rail draws its places from lib/places.ts
    const rail = readFileSync(new URL("../src/lib/places.ts", import.meta.url), "utf8");
    const tabs = [...rail.matchAll(/screen: "(\w+)", label: "([^"]+)"/g)].map((m) => [m[1], m[2]]);
    const visited = new Set(BEATS.map((b) => b.screen));
    for (const [screen] of tabs) {
      if (["ask", "activity", "library", "graph", "conflicts", "schema"].includes(screen)) expect(visited.has(screen as never), `the tour never visits ${screen}`).toBe(true);
    }
    expect(STEPS.map((s) => s.title)).toContain("See where documents disagree");
  });
  it("the old names are gone", () => {
    const copy = JSON.stringify(STEPS);
    expect(copy).not.toMatch(/Review tab|Home screen|Inbox tab/);
  });
});
