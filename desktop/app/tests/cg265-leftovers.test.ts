// cg265 — the Overview opens a vendor's page only for the same vendor.
import { describe, expect, it } from "vitest";
import { nameWords, pageForVendor, type PageRow } from "../src/lib/pages";
import { isAnySample } from "../src/lib/tutorial/sample";
import { memory } from "../src/lib/stores/memory.svelte";

const row = (id: string, title: string): PageRow => ({ id, kind: "vendor", title, facts: 1, documents: 1, questions: 0 });

describe("the page of a supplier row", () => {
  const rows = [row("vendor:oak", "Oak"), row("vendor:larch", "Larch"), row("vendor:larch-services", "Larch Services Ltd"), row("vendor:elm-ash", "Elm & Ash")];
  it("is the page of the same vendor, with legal forms and '&' / 'and' ignored", () => {
    expect(pageForVendor("Larch Services GmbH", rows)?.id).toBe("vendor:larch-services");
    expect(pageForVendor("Larch", rows)?.id).toBe("vendor:larch");
    expect(pageForVendor("Elm and Ash Ltd", rows)?.id).toBe("vendor:elm-ash");
    expect(nameWords("Elm & Ash")).toEqual(["elm", "ash"]);
  });
  it("is none for a name that only begins with a page's name (a model-found Oak Valley Farms)", () => {
    expect(pageForVendor("Oak Valley Farms", rows)).toBeNull();
    expect(pageForVendor("Larch Timber", rows)).toBeNull();
  });
});

describe("the rail's Sample badge", () => {
  it("is shown for the engine's own sample project (its row carries the flag), not for other projects", () => {
    memory.memories = [{ name: "Sample-Linden", entities: 0, relationships: 0, documents: 0, sample: true }, { name: "Mine", entities: 0, relationships: 0, documents: 0 }] as never;
    expect(isAnySample("Sample-Linden")).toBe(true);
    expect(isAnySample("Mine")).toBe(false);
    expect(isAnySample(null)).toBe(false);
  });
});
