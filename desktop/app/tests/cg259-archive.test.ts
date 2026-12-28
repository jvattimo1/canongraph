// cg259 — Archive a project that is not open: what the page says, what it asks, what it refuses to offer.
import { readFileSync } from "node:fs";
import { describe, expect, it, vi, beforeEach } from "vitest";
import { archiveBlockedReason, archivedCallsText, archivedOn, bytesText, jobFraction, jobText, sizeChange, type ArchiveJob } from "../src/lib/archive";

const src = (p: string) => readFileSync(new URL(p, import.meta.url), "utf8");
const job = (o: Partial<ArchiveJob>): ArchiveJob => ({ kind: "archive", name: "Larch", state: "running", phase: "packing", bytes_done: 0, bytes_total: 0, ...o });

describe("the tray line", () => {
  it("shows bytes done of total while packing, checking and unpacking", () => {
    expect(jobText(job({ bytes_done: 3 * 1024 ** 3, bytes_total: 9 * 1024 ** 3 }))).toBe("Archiving Larch · Packing · 3.0 GB of 9.0 GB");
    expect(jobText(job({ phase: "checking", bytes_done: 1024 ** 2 * 5, bytes_total: 1024 ** 2 * 10 }))).toContain("Checking the archive against the folder · 5.0 MB of 10 MB");
    expect(jobText(job({ kind: "restore", phase: "unpacking", bytes_done: 1024, bytes_total: 2048 }))).toBe("Restoring Larch · Unpacking · 1.0 KB of 2.0 KB");
  });
  it("says how it ended, in words: done, renamed, cancelled (nothing changed), failed with the engine's reason", () => {
    expect(jobText(job({ state: "done" }))).toBe("Archived Larch");
    expect(jobText(job({ kind: "restore", state: "done", result: { restored: "Larch", as: "Larch-2", renamed: true } }))).toBe("Restored Larch as Larch-2 (the name was taken)");
    // cg265: a finished archive whose last mark could not be written says what is true, not "failed"
    expect(jobText(job({ state: "done", result: { archived: "Larch", warning: "the disk is full; it is completed at the next start" } }))).toBe("Archived Larch. the disk is full; it is completed at the next start");
    expect(jobText(job({ state: "cancelled" }))).toContain("nothing changed");
    expect(jobText(job({ state: "failed", error: "open another project first" }))).toBe("Could not archive Larch: open another project first");
  });
  it("has a progress fraction only while running with a known total", () => {
    expect(jobFraction(job({ bytes_done: 1, bytes_total: 4 }))).toBe(0.25);
    expect(jobFraction(job({ bytes_total: 0 }))).toBeNull();
    expect(jobFraction(job({ state: "done", bytes_done: 4, bytes_total: 4 }))).toBeNull();
  });
});

describe("the Archived group's facts", () => {
  it("shows size before and after, date, and the calls count as a count", () => {
    expect(sizeChange({ bytes_before: 4 * 1024 ** 3, bytes_after: 1024 ** 3 })).toBe("4.0 GB to 1.0 GB");
    expect(archivedOn({ archived_at: "2026-12-01T10:00:00+00:00" })).not.toBe("");
    expect(archivedOn({ archived_at: null })).toBe("");
    expect(archivedCallsText(0)).toBeNull();
    expect(archivedCallsText(1)).toBe("1 call is in an archived project");
    expect(archivedCallsText(1234)).toBe("1,234 calls are in archived projects");
    expect(bytesText(null)).toBe("");
  });
});

describe("what the page offers", () => {
  it("never offers Archive for the open project or the default one, or while a job runs", () => {
    expect(archiveBlockedReason("Larch", "Larch", false)).toBe("Open another project first");
    expect(archiveBlockedReason("default", "Larch", false)).toContain("default");
    expect(archiveBlockedReason("Alder", "Larch", true)).toContain("running");
    expect(archiveBlockedReason("Alder", "Larch", false)).toBeNull();
  });
  it("Settings: the open project's Archive button is disabled; the others open the engine's preview, then confirm", () => {
    const s = src("../src/screens/Settings.svelte");
    expect(s).toContain("Open another project first");
    expect(s).toContain("AR.startPreview(m.name)");
    expect(s).toContain("AR.confirm()");
    expect(s).toContain('data-testid="archived-group"');
    expect(s).toContain("AR.restore(r.id)");
    expect(s).toContain("AR.deleteArchive(r.id)");
    expect(s).not.toContain("innerHTML");
  });
  it("the tray is mounted once and has a Cancel while running", () => {
    expect(src("../src/App.svelte")).toContain("<ArchiveTray />");
    const t = src("../src/components/ArchiveTray.svelte");
    expect(t).toContain("A.cancel()");
    expect(t).toContain('role="progressbar"');
  });
  it("the Calls screen says how many calls are in archived projects", () => {
    expect(src("../src/screens/Calls.svelte")).toContain("archivedCallsText(L.archivedCalls)");
  });
});

vi.mock("../src/lib/api", () => ({
  api: {
    archiveInfo: vi.fn(),
    archivePreview: vi.fn(),
    archiveStart: vi.fn(),
    archiveRestore: vi.fn(),
    archiveDelete: vi.fn(),
    archiveCancel: vi.fn(),
  },
}));
vi.mock("../src/lib/stores/memory.svelte", () => ({ memory: { reloadAll: vi.fn(async () => {}), active: "Larch" } }));
vi.mock("../src/lib/stores/ui.svelte", () => ({ ui: { toast: vi.fn() } }));

describe("the store", () => {
  beforeEach(() => vi.clearAllMocks());
  it("previews from the engine, then starts only on confirm; a refusal stays on the panel with the engine's words", async () => {
    const { archiveStore: A } = await import("../src/lib/stores/archive.svelte");
    const { api } = await import("../src/lib/api");
    (api.archivePreview as any).mockResolvedValue({ name: "Alder", bytes: 100, files: 3, documents: 2, calls: 0, confirm_required: true });
    await A.startPreview("Alder");
    expect(A.preview?.data?.bytes).toBe(100);
    expect(api.archiveStart).not.toHaveBeenCalled();
    (api.archiveStart as any).mockRejectedValue(new Error("a call is being recorded"));
    await A.confirm();
    expect(A.preview?.error).toContain("recorded");
    (api.archiveStart as any).mockResolvedValue({ kind: "archive", name: "Alder", state: "running", phase: "packing", bytes_done: 0, bytes_total: 10 });
    await A.confirm();
    expect(A.preview).toBeNull();
    expect(A.running).toBe(true);
  });
  it("cancel asks the engine and reloads", async () => {
    const { archiveStore: A } = await import("../src/lib/stores/archive.svelte");
    const { api } = await import("../src/lib/api");
    (api.archiveCancel as any).mockResolvedValue({ cancelled: true });
    (api.archiveInfo as any).mockResolvedValue({ archived: [], job: { kind: "archive", name: "Alder", state: "cancelled", phase: "cancelled", bytes_done: 0, bytes_total: 0 }, archived_calls: 0 });
    await A.cancel();
    expect(api.archiveCancel).toHaveBeenCalled();
    expect(A.job?.state).toBe("cancelled");
  });
});
