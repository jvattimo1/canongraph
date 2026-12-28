// cg366: Settings > Project showed "CanonGraph is not answering just now. It will try again on its
// own." in red, long after the engine was back: the list of archived projects had asked once while
// the engine was starting, never asked again, and never cleared the line.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { readFileSync } from "node:fs";

vi.mock("../src/lib/api", () => ({ api: { archiveInfo: vi.fn() } }));
vi.mock("../src/lib/stores/memory.svelte", () => ({ memory: { reloadAll: vi.fn(async () => {}), active: "Larch" } }));
vi.mock("../src/lib/stores/ui.svelte", () => ({ ui: { toast: vi.fn() } }));

const DOWN = new Error("sidecar unreachable: error sending request");
const OK = { archived: [], job: null, archived_calls: 0 };

describe("cg366 the archived list waits for the engine", () => {
  beforeEach(() => { vi.clearAllMocks(); vi.useFakeTimers(); });

  it("an engine that is not answering is asked again, with no red line meanwhile", async () => {
    const { archiveStore: A } = await import("../src/lib/stores/archive.svelte");
    const { api } = await import("../src/lib/api");
    A.error = null;
    (api.archiveInfo as any).mockRejectedValueOnce(DOWN).mockRejectedValueOnce(DOWN).mockResolvedValue(OK);
    await A.load();
    expect(A.error).toBeNull();
    await vi.advanceTimersByTimeAsync(6000);
    expect(api.archiveInfo).toHaveBeenCalledTimes(3);
    expect(A.error).toBeNull();
  });

  it("gives up after a few tries and says so; a later good load clears it", async () => {
    const { archiveStore: A } = await import("../src/lib/stores/archive.svelte");
    const { api } = await import("../src/lib/api");
    (api.archiveInfo as any).mockRejectedValue(DOWN);
    await A.load();
    await vi.advanceTimersByTimeAsync(60000);
    expect(api.archiveInfo).toHaveBeenCalledTimes(7);
    expect(A.error).toContain("not answering");
    (api.archiveInfo as any).mockResolvedValue(OK);
    await A.load();
    expect(A.error).toBeNull();
  });

  it("any other failure is shown at once", async () => {
    const { archiveStore: A } = await import("../src/lib/stores/archive.svelte");
    const { api } = await import("../src/lib/api");
    (api.archiveInfo as any).mockRejectedValue(new Error("500: {\"error\": \"internal error\"}"));
    await A.load();
    expect(api.archiveInfo).toHaveBeenCalledTimes(1);
    expect(A.error).toContain("internal error");
  });
});

describe("cg366 the project cards", () => {
  it("let their buttons wrap instead of running out of the card", () => {
    const css = readFileSync(new URL("../src/screens/Settings.svelte", import.meta.url), "utf8");
    expect(css).toMatch(/\.mem-actions \{[^}]*flex-wrap: wrap/);
  });
});
