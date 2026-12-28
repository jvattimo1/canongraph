// cg171 — the Locations map. Drawn from data bundled with the app (world-atlas 110m countries,
// topojson-client, d3-geo): nothing is fetched at run time. PURE apart from the one-time decode of
// the bundled file (tests/cg171-map.test.ts).

import { geoMercator, geoNaturalEarth1, geoPath, geoBounds, geoCentroid, type GeoProjection } from "d3-geo";
import { feature } from "topojson-client";
import type { Feature, FeatureCollection, Geometry } from "geojson";
import world from "world-atlas/countries-110m.json";

export interface LatLon {
  /** null: the city is not certain in the place list, so the site has no dot */
  lat: number | null;
  lon: number | null;
}

export interface Country {
  name: string;
  d: string;
  /** centre of its drawn shape, for the label */
  cx: number;
  cy: number;
  /** width of its box on screen, so a label is only drawn where it fits */
  w: number;
}

let cache: Feature<Geometry, { name: string }>[] | null = null;
/** the 110m countries, decoded once */
export function countries(): Feature<Geometry, { name: string }>[] {
  if (!cache) {
    const topo = world as unknown as Parameters<typeof feature>[0] & { objects: { countries: Parameters<typeof feature>[1] } };
    const fc = feature(topo, topo.objects.countries) as unknown as FeatureCollection<Geometry, { name: string }>;
    cache = fc.features;
  }
  return cache;
}

/** the smallest box the map will zoom to (degrees): one site must not zoom to a pixel */
export const MIN_SPAN = 14;

/** PURE. The box that holds every site, never smaller than MIN_SPAN, as a polygon to fit to. */
export function boxOf(all: LatLon[]): { west: number; south: number; east: number; north: number } {
  const sites = all.filter((s): s is { lat: number; lon: number } => s.lat != null && s.lon != null);
  // cg186: nothing to place shows the whole world, never an empty Europe
  if (sites.length === 0) return { west: -180, south: -85, east: 180, north: 85 };
  const mp = { type: "MultiPoint" as const, coordinates: sites.map((s) => [s.lon, s.lat]) };
  const [[w, s], [e, n]] = geoBounds(mp);
  let west = w, east = e, south = s, north = n;
  const grow = (lo: number, hi: number) => (hi - lo < MIN_SPAN ? [(lo + hi) / 2 - MIN_SPAN / 2, (lo + hi) / 2 + MIN_SPAN / 2] : [lo, hi]);
  [west, east] = grow(west, east);
  [south, north] = grow(south, north);
  return { west, south, east, north };
}

/** PURE. A projection that fits every site in `width` x `height` with `pad` on each side. A wide
 * spread uses the Natural Earth world view; a regional one uses Mercator. */
export function fitProjection(sites: LatLon[], width: number, height: number, pad: number, extra: LatLon[] = []): GeoProjection {
  const all = [...sites, ...extra].filter((s) => s.lat != null && s.lon != null);
  if (all.length === 0) {
    const world = geoNaturalEarth1();
    world.fitExtent([[pad / 2, pad / 2], [width - pad / 2, height - pad / 2]], { type: "Sphere" });
    return world;
  }
  const b = boxOf(all);
  const wide = b.east - b.west > 100 || b.north - b.south > 70;
  const proj = wide ? geoNaturalEarth1() : geoMercator();
  // the four corners as points (a spherical polygon's winding would flip the fit)
  const corners = { type: "MultiPoint" as const, coordinates: [[b.west, b.south], [b.east, b.south], [b.east, b.north], [b.west, b.north]] };
  // fit the box of the sites (padded by 12% of its size on every side so dots are not on the edge)
  proj.fitExtent([[pad, pad], [width - pad, height - pad]], corners);
  return proj;
}

/** PURE. Pixel position of a site, or null when the projection cannot place it. */
export function place(proj: GeoProjection, s: { lat: number | null; lon: number | null }): [number, number] | null {
  if (s.lat == null || s.lon == null) return null;
  const p = proj([s.lon, s.lat]);
  return p && Number.isFinite(p[0]) && Number.isFinite(p[1]) ? [p[0], p[1]] : null;
}

/** The drawn countries (only those that touch the view), with the labels' positions. */
export function drawCountries(proj: GeoProjection, width: number, height: number): Country[] {
  const path = geoPath(proj);
  const out: Country[] = [];
  for (const f of countries()) {
    const [[x0, y0], [x1, y1]] = path.bounds(f);
    if (![x0, y0, x1, y1].every(Number.isFinite) || x1 < 0 || y1 < 0 || x0 > width || y0 > height) continue;
    const d = path(f);
    if (!d) continue;
    const [cx, cy] = path.centroid(f);
    out.push({ name: f.properties?.name ?? "", d, cx, cy, w: x1 - x0 });
  }
  return out;
}

/** PURE. One point (the centre of its shape) for every atlas country named in `names`: what the
 * map fits to for a country that is present without a city. */
export function countryPoints(names: string[]): LatLon[] {
  const out: LatLon[] = [];
  for (const f of countries()) {
    if (!names.some((n) => sameCountry(n, f.properties?.name ?? ""))) continue;
    const [lon, lat] = geoCentroid(f);
    if (Number.isFinite(lat) && Number.isFinite(lon)) out.push({ lat, lon });
  }
  return out;
}

/** PURE. Is there anything to place? (a dot, or a country with a presence) */
export function nothingToPlace(sites: LatLon[], countryNames: string[]): boolean {
  return !sites.some((s) => s.lat != null && s.lon != null) && countryPoints(countryNames).length === 0;
}

// ── zoom and pan: a scale and a translate on a group inside the SVG ──────────────────────────
export interface View { k: number; x: number; y: number }
export const FIT: View = { k: 1, x: 0, y: 0 };
export const MAX_ZOOM = 24;

/** PURE. Keep the zoomed map covering the frame (at 1 it is the fit). */
export function clampView(v: View, w: number, h: number): View {
  const k = Math.min(MAX_ZOOM, Math.max(1, v.k));
  if (k === 1) return FIT;
  return { k, x: Math.min(0, Math.max(w * (1 - k), v.x)), y: Math.min(0, Math.max(h * (1 - k), v.y)) };
}
/** PURE. Zoom by `factor` keeping the screen point (px, py) where it is. */
export function zoomAt(v: View, factor: number, px: number, py: number, w: number, h: number): View {
  const k = Math.min(MAX_ZOOM, Math.max(1, v.k * factor));
  const r = k / v.k;
  return clampView({ k, x: px - (px - v.x) * r, y: py - (py - v.y) * r }, w, h);
}
/** PURE. Drag by (dx, dy) screen pixels. */
export function panBy(v: View, dx: number, dy: number, w: number, h: number): View {
  return clampView({ k: v.k, x: v.x + dx, y: v.y + dy }, w, h);
}
export const viewTransform = (v: View) => `translate(${v.x} ${v.y}) scale(${v.k})`;

/** PURE. The scale factor of a pinch from the change of the distance between two fingers. */
export function pinchFactor(d0: number, d1: number): number {
  return d0 > 0 && d1 > 0 ? d1 / d0 : 1;
}

/** PURE. Dot size: headcount when the site states one; else the number of table rows that name it;
 * else the small ring. `basis` says which, for the legend. */
export function dotSize(headcount: number | null, rows: number, maxHc: number, maxRows: number): { r: number; basis: "headcount" | "rows" | "none" } {
  if (headcount != null && maxHc > 0) return { r: dotRadius(headcount, maxHc), basis: "headcount" };
  if (rows > 0 && maxRows > 0) return { r: 5 + 9 * Math.sqrt(rows / maxRows), basis: "rows" };
  return { r: 5, basis: "none" };
}

/** PURE. The list beside the map: sites grouped by country (A to Z), the biggest first inside. */
export function groupByCountry<T extends { country: string; name: string; rows?: number }>(sites: T[]): { country: string; sites: T[]; rows: number }[] {
  const m = new Map<string, T[]>();
  for (const s of sites) m.set(s.country, [...(m.get(s.country) ?? []), s]);
  return [...m.entries()]
    .sort((a, b) => a[0].localeCompare(b[0]))
    .map(([country, list]) => ({ country, sites: [...list].sort((a, b) => (b.rows ?? 0) - (a.rows ?? 0) || a.name.localeCompare(b.name)), rows: list.reduce((n, x) => n + (x.rows ?? 0), 0) }));
}

const ALIASES: Record<string, string> = { usa: "united states of america", "united states": "united states of america", us: "united states of america", uk: "united kingdom", "czech republic": "czechia",
  // cg192: the gazetteer's spelling of a country (what the page is sent) -> the atlas's
  "bosnia and herzegovina": "bosnia and herz.", "central african republic": "central african rep.", "dominican republic": "dominican rep.",
  "congo (kinshasa)": "dem. rep. congo", "democratic republic of the congo": "dem. rep. congo", "congo (brazzaville)": "congo",
  "equatorial guinea": "eq. guinea", "ivory coast": "côte d'ivoire", "north macedonia": "macedonia", "east timor": "timor-leste",
  "the bahamas": "bahamas", "the gambia": "gambia", "guinea bissau": "guinea-bissau", "south sudan": "s. sudan",
  "western sahara": "w. sahara", "falkland islands": "falkland is.", "northern cyprus": "n. cyprus", "solomon islands": "solomon is." };
/** PURE. Does a site's country text name this country? */
export function sameCountry(site: string, atlas: string): boolean {
  const n = (x: string) => {
    const t = x.trim().toLowerCase();
    return ALIASES[t] ?? t;
  };
  return n(site) === n(atlas);
}

/** PURE. Dot radius (px) from headcount: area grows with the number; unknown is a small ring. */
export function dotRadius(headcount: number | null, max: number): number {
  if (headcount == null || max <= 0) return 5;
  return 5 + 9 * Math.sqrt(Math.max(0, headcount) / max);
}
