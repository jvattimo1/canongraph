// s3a item 3: the launch path does not ask for /profiles (the status names the project) or /clients (nobody draws them first).
import { beforeEach, describe, expect, it } from "vitest";
import { resetFlights } from "../src/lib/api";
import { setTransport } from "../src/lib/transport";
import { memory } from "../src/lib/stores/memory.svelte";

function rig(named: boolean) {
  const seen: string[] = [];
  setTransport({
    kind: "mock", onDragDrop() {}, listen() {},
    async invoke<T>(c: string, args?: Record<string, unknown>) {
      const p = String(args?.path ?? "");
      if (!p) return (c === "engine_status" ? { status: "running" } : {}) as T;
      seen.push(p.split("?")[0]);
      if (p.startsWith("/api/v1/profiles")) return { active: "Larch", profiles: [] } as T;
      if (p.startsWith("/api/v1/memory_status")) return { ...(named ? { profile: { name: "Larch" } } : {}), memories: [{ name: "Larch", status: "open" }] } as T;
      if (p.startsWith("/api/v1/clients")) return { clients: [] } as T;
      return {} as T;
    },
  });
  return seen;
}

describe("s3a launch requests", () => {
  beforeEach(() => { resetFlights(); });

  it("boot asks the status only: no /profiles, no /clients, and the open project is still known", async () => {
    const seen = rig(true);
    await memory.boot();
    expect(seen).toContain("/api/v1/memory_status");
    expect(seen).not.toContain("/api/v1/profiles");
    expect(seen).not.toContain("/api/v1/clients");
    expect(memory.active).toBe("Larch");
  });

  it("an engine whose status does not name the project is still asked /profiles", async () => {
    const seen = rig(false);
    resetFlights();
    await memory.loadRail();
    expect(seen).toContain("/api/v1/profiles");
    expect(memory.active).toBe("Larch");
  });
});
