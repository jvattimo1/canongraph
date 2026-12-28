// cg355 - two more scenarios for the project map's fake engine (invented names only).
//   wide: 14 projects arranged like the Network mock-up. many: 60 projects, to check the page at that size.
import type { MapGroup, MapProject, Pt } from "../lib/projectmap";

export interface Scenario {
  projects: MapProject[];
  positions: Record<string, Pt>;
  groups: MapGroup[];
  use: { a: string; b: string; uses_30d: number }[];
}

const ago = (days: number): string => new Date(Date.now() - days * 86400000).toISOString();
const P = (name: string, kind: string | null, over: Partial<MapProject> = {}): MapProject => ({
  name, kind, kind_by: kind ? "person" : null, status: "active", note: "", share: "linked", links: [], reads: [], read_by: [], broken: [], active: false, read: true, documents: 12, ...over,
});
/** the card's top left for a circle centred at (cx, cy) */
const at = (cx: number, cy: number): Pt => ({ x: Math.round(cx - 100), y: Math.round(cy - 52) });

const TD = "Technology due diligence", CO = "Carve-out / separation", CT = "Cost take-out", MP = "Methods and playbooks";

export function wide(): Scenario {
  const projects = [
    P("Larch", TD, { documents: 640, last_used: ago(0.2), links: ["Alder"], active: true }),
    P("Alder", TD, { documents: 410, last_used: ago(1), links: ["Larch", "Juniper"] }),
    P("Juniper", TD, { documents: 220, last_used: ago(2), links: ["Alder"] }),
    P("Hazel", TD, { documents: 60, last_used: ago(40) }),
    P("Aspen", TD, { documents: 120, last_used: ago(3), reads: ["Hawthorn"] }),
    P("Sorrel", CO, { documents: 95, share: "off", last_used: ago(4), links: ["Linden"], note: "Separate client. Keep apart." }),
    P("Linden", CO, { documents: 480, last_used: ago(1), reads: ["Hawthorn"], links: ["Sorrel"] }),
    P("Rowan", CO, { documents: 150, last_used: ago(30), reads: ["Hawthorn"] }),
    P("Cedar", CO, { documents: 12, last_used: ago(100) }),
    P("Tamarisk", CT, { documents: 260, last_used: ago(2), reads: ["Hawthorn"] }),
    P("Birch", CT, { documents: 90, status: "closed", last_used: ago(200), note: "Finished in spring." }),
    P("Willow", CT, { documents: 75, last_used: ago(25), reads: ["Hawthorn"], links: ["Elder"] }),
    P("Elder", CT, { documents: 35, last_used: ago(150), links: ["Willow"] }),
    P("Hawthorn", MP, { documents: 1500, last_used: ago(2), read_by: ["Aspen", "Linden", "Rowan", "Tamarisk", "Willow"], note: "Playbooks that feed the client engagements." }),
  ];
  const positions: Record<string, Pt> = {
    Larch: at(276, 271), Alder: at(575, 221), Juniper: at(862, 322), Hazel: at(276, 731), Aspen: at(667, 667), Sorrel: at(1690, 1196),
    Linden: at(1472, 345), Rowan: at(1690, 616), Cedar: at(1426, 966), Tamarisk: at(759, 1161), Birch: at(1070, 1300), Willow: at(402, 1012),
    Elder: at(218, 1253), Hawthorn: at(1047, 771),
  };
  const groups: MapGroup[] = [{ id: "g-client", name: "Retail client", x: 150, y: 120, w: 840, h: 280, members: ["Larch", "Alder", "Juniper"] }];
  const use = [
    { a: "Alder", b: "Larch", uses_30d: 47 }, { a: "Alder", b: "Juniper", uses_30d: 12 }, { a: "Linden", b: "Sorrel", uses_30d: 0 }, { a: "Elder", b: "Willow", uses_30d: 2 },
    { a: "Linden", b: "Hawthorn", uses_30d: 86 }, { a: "Tamarisk", b: "Hawthorn", uses_30d: 58 }, { a: "Rowan", b: "Hawthorn", uses_30d: 14 },
    { a: "Aspen", b: "Hawthorn", uses_30d: 3 }, { a: "Willow", b: "Hawthorn", uses_30d: 5 },
  ];
  return { projects, positions, groups, use };
}

const WORDS = ["Ashgrove", "Brindle", "Caraway", "Dunmore", "Elmwood", "Fennel", "Garnet", "Heather", "Ironbark", "Jasper", "Kestrel", "Lavender", "Marlow", "Nettle",
  "Oakmoor", "Pennant", "Quillon", "Redwood", "Saffron", "Thistle", "Umber", "Valerian", "Wren", "Yarrow", "Zephyr", "Amberley", "Bracken", "Clover", "Dogwood",
  "Eastcote", "Foxglove", "Greenhill", "Hollin", "Ivybridge", "Juniper Hill", "Kingsley", "Larkspur", "Mistral", "Northgate", "Orchard Lane", "Primrose",
  "Quarry Bank", "Ravenscar", "Sandpiper", "Tansy", "Upland", "Vervain", "Willowbrook", "Yewtree", "Ashby", "Barley", "Cinder", "Driftwood", "Emberly",
  "Fairlight", "Goldcrest", "Hawkshead", "Inglenook", "Jessamine", "Kingfisher"];
const KINDS = [TD, CO, CT, MP, "Merger integration", "Digital product build", "Security assessment"];

export function many(): Scenario {
  let s = 20260101;
  const rnd = (): number => { s = (s * 1664525 + 1013904223) % 4294967296; return s / 4294967296; };
  const names = WORDS.slice(0, 60);
  const projects = names.map((n, i): MapProject => P(n, i % 11 === 10 ? null : KINDS[Math.floor(rnd() * KINDS.length)], {
    documents: Math.floor(10 + rnd() * rnd() * 1800), last_used: i % 7 === 3 ? ago(100 + rnd() * 200) : i % 4 === 0 ? ago(rnd() * 6) : ago(8 + rnd() * 70),
    status: i % 13 === 5 ? "closed" : "active", share: i === 58 || i === 59 ? "off" : "linked", active: i === 0,
  }));
  const by = new Map(projects.map((p) => [p.name, p]));
  const use: Scenario["use"] = [];
  const two = new Set<string>();
  // links are mostly between projects that sit near each other, a few reach across the map
  for (let i = 0; i < 52; i++) {
    const ia = Math.floor(rnd() * 58);
    const ib = i % 9 === 0 ? Math.floor(rnd() * 58) : Math.max(0, Math.min(57, ia + [1, -1, 8, -8, 9, -7, 2][Math.floor(rnd() * 7)]));
    const a = names[ia], b = names[ib];
    const A = by.get(a)!, B = by.get(b)!;
    if (a === b || two.has(`${a}|${b}`) || two.has(`${b}|${a}`) || A.share === "off" || B.share === "off") continue;
    if (A.links.includes(b) || (A.reads ?? []).includes(b) || (B.reads ?? []).includes(a)) continue;
    two.add(`${a}|${b}`);
    const n = Math.floor(rnd() * rnd() * 90);
    if (i % 3 === 0) { A.reads!.push(b); B.read_by!.push(a); use.push({ a, b, uses_30d: n }); }
    else { A.links.push(b); B.links.push(a); use.push({ a: a.localeCompare(b) <= 0 ? a : b, b: a.localeCompare(b) <= 0 ? b : a, uses_30d: n }); }
  }
  const positions: Record<string, Pt> = {};
  names.forEach((n, i) => {
    const col = i % 8, row = Math.floor(i / 8);
    positions[n] = { x: Math.round(col * 300 + (rnd() - 0.5) * 50), y: Math.round(row * 170 + (col % 2) * 40 + (rnd() - 0.5) * 20) };
  });
  positions[names[58]] = { x: 2640, y: 40 };                 // the two that are not used by other projects sit apart
  positions[names[59]] = { x: 2640, y: 760 };
  return { projects, positions, groups: [], use };
}
