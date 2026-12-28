<script lang="ts">
  // cg344 - Projects: a map of every project. Cards on a canvas the person arranges; open one, set its
  // kind, status and a short note; draw named groups round some of them; draw a line between two projects
  // to link them (today's link: searches in each also look in the other).
  //
  // A LINE IS A PERMISSION; A GROUP IS A PICTURE. Nothing about a group (making, moving, renaming,
  // deleting one, or dropping a card into it) ever links or unlinks anything or changes sharing: the
  // group functions in lib/projectmap.ts do not know about links. Text is always set as text.
  import { untrack, onMount, tick } from "svelte";
  import Icon from "../components/Icon.svelte";
  import RemoveAskBar from "../components/RemoveAskBar.svelte";
  import { RemoveAsk } from "../lib/removeAsk.svelte";
  import { projectMap as M } from "../lib/stores/projectmap.svelte";
  import { memory } from "../lib/stores/memory.svelte";
  import { ui } from "../lib/stores/ui.svelte";
  import { openingScreen } from "../lib/briefing";
  import {
    CARD_H, CARD_W, KIND_MAX, NO_FILTER, NOTE_MAX, ONE_PROJECT, STATUS_WORD, WALLED, arrowMove, canLink, clampZoom, containMembers, countLine,
    dropCard, fitView, freeCardSpot, freeGroupSpot, hiddenLinkCount, hiddenLinkNote, isClosed, isWalled, kindOptions, kindsInUse, lineIsMuted,
    LINK_QUESTION, brokenWords, linkChoices, linkedToWords, linePath, linkQuestion, moveGroup, newGroup, notInUseNote, oneLine, oneWayPairs, readsLabel, replacesNote, unreadQuestion,
    pairs, removeGroup, renameGroup, resizeGroup, shareWords, snap, unlinkQuestion, visibleProjects, zoomAt,
    type LinkChoice, type MapGroup, type MapProject, type Pt, type View,
  } from "../lib/projectmap";
  import {
    activityOf, arrangeAround, arrangeByKind, arrangeSettled, colourOf, defaultCentre, frameNetwork, headPath, kindColours, lastUsedWords, layoutAt, placedByHand, quantK,
    subLineOf, tintOf, truncateName, usageIndex, STEP_FROM, placeHoverName,
    TIERS, type NamePlan, type NetIn, type NetLayout, type NetLink, type Rect,
  } from "../lib/network";
  import { makeMeasure, pageContext, familyOf } from "../lib/measure";

  $effect(() => {
    void memory.active;
    untrack(() => void M.load());
  });

  const data = $derived(M.data);
  const all = $derived(data?.projects ?? []);
  const shown = $derived(visibleProjects(all, M.filters));
  const shownNames = $derived(new Set(shown.map((p) => p.name)));
  const groups = $derived(data?.groups ?? []);
  // A project the engine has not placed yet gets a free spot, so it never lands on another card or a group.
  const basePositions = $derived.by(() => {
    const have = { ...(data?.positions ?? {}) };
    for (const p of all) if (!have[p.name]) have[p.name] = freeCardSpot({ x: 0, y: 0 }, have, groups);
    return have;
  });
  // cg359: a fresh map (no project placed by hand) opens in the "By kind" arrangement. It is only drawn: nothing is saved until the person
  // moves something or uses Arrange, so the Cards view keeps its own positions.
  const positions = $derived.by(() => (autoOn ? { ...basePositions, ...autoPos } : basePositions));
  const lines = $derived(pairs(all).filter(([a, b]) => shownNames.has(a) && shownNames.has(b) && positions[a] && positions[b]));
  const oneWay = $derived(oneWayPairs(all).filter((o) => shownNames.has(o.source) && shownNames.has(o.reader) && positions[o.source] && positions[o.reader]));
  // the plain label of a one-way line on hover or focus
  let tip = $state<{ text: string; x: number; y: number } | null>(null);
  const sel = $derived(all.find((p) => p.name === M.selected) ?? null);
  const kinds = $derived(data?.kinds ?? []);
  const starter = $derived(new Set(data?.starter_kinds ?? []));
  const mine = $derived(kinds.filter((k) => !starter.has(k)));
  const inUse = $derived(kindsInUse(all));

  let view = $state<View>({ x: 0, y: 0, k: 1 });
  // ── the network view (cg355) ──────────────────────────────────────────────────────────────────
  // A project is a circle at the middle of the card the Cards view draws at the same saved position: one layout, two pictures.
  const netOn = $derived(M.view === "map" && M.layoutMode === "network");
  const colours = $derived(kindColours(kinds, inUse));
  const usage = $derived(usageIndex(data?.link_use, data?.link_use_since, all));
  // names are measured in the font the label is drawn in, and again whenever the theme or the font changes
  let fontTick = $state(0);
  const measure = makeMeasure(pageContext, () => familyOf(vp ?? (typeof document !== "undefined" ? document.body : null)));
  onMount(() => {
    const bump = () => { fontTick++; };
    const mo = new MutationObserver(bump);
    mo.observe(document.documentElement, { attributes: true, attributeFilter: ["data-world", "data-theme", "class", "style", "data-font"] });
    document.fonts?.addEventListener?.("loadingdone", bump);
    void document.fonts?.ready?.then(bump);
    return () => { mo.disconnect(); document.fonts?.removeEventListener?.("loadingdone", bump); };
  });
  const mfn = (s: string, size: number, bold = false): number => { void fontTick; return measure(s, size, bold); };
  const netIn = $derived<NetIn>({ projects: all, shown, positions, groups, usage, selected: M.selected, inUse, measure: mfn });
  const kq = $derived(quantK(view.k));                           // names and circles change size only in steps, so panning costs nothing
  const EMPTY: NetLayout = { sf: 1, tf: 1, fs: 12.5, fs2: 10.5, centres: {}, radii: {}, links: [], walls: {}, regions: [], plan: { labels: new Map(), tier: 0, kinds: [], hidden: 0, hiddenNames: [] } };
  const lay = $derived<NetLayout>(netOn ? layoutAt(netIn, kq) : EMPTY);
  const sf = $derived(lay.sf);
  const tf = $derived(lay.tf);
  const fs = $derived(lay.fs);
  const fs2 = $derived(lay.fs2);
  const centres = $derived(lay.centres);
  const radii = $derived(lay.radii);
  const drawnLinks = $derived([...lay.links].sort((a, b) => a.step - b.step));
  const subLine = subLineOf;
  const wallBox = (p: MapProject): Rect => lay.walls[p.name];
  const place = $derived<NamePlan>(lay.plan);
  // a name that had to be hidden is still shown while the project is hovered or has the keyboard
  let nameFor = $state<string | null>(null);
  const hoverName = $derived.by(() => {
    const n = nameFor;
    if (!n || !netOn || !centres[n] || lay.walls[n]) return null;
    const lab = place.labels.get(n) ?? null;
    // a name drawn whole needs no second copy; one that was cut, or hidden, is shown in full beside the circle but clear of the label already there
    if (lab && truncateName(n, TIERS[lab.tier ?? 0].chars) === n) return null;
    const w = mfn(n, fs, true) + 6 * tf, h = fs * 1.25;
    const others = [...place.labels.values()].filter((x): x is NonNullable<typeof x> => !!x).map((x) => x.rect);
    const at = placeHoverName(centres[n], radii[n], w, h, lab?.rect ?? null, others);
    return { name: n, x: at.x, y: at.y, anchor: at.anchor, rect: at.rect };
  });
  let netTip = $state<{ text: string; x: number; y: number } | null>(null);
  const tipAt = (l: NetLink) => (netTip = { text: l.label, x: l.mid.x, y: l.mid.y });
  /** searches in the last 30 days across a link, for the side panel ("" with no count) */
  function usesNote(reader: string, other: string, kind: "both" | "one"): string {
    if (!usage.known) return "";
    const n = kind === "one" ? usage.one.get(`${reader}\u0000${other}`) : usage.both.get(`${reader}\u0000${other}`);
    return n === undefined ? "" : ` · ${n === 0 ? "no searches in the last 30 days" : n === 1 ? "1 search in the last 30 days" : `${n.toLocaleString("en-US")} searches in the last 30 days`}`;
  }

  // Arrange: "Around a project…" puts the projects that read one project on a ring round it, and so on; "By kind" gathers each kind
  // into its own cluster. Both move only what the person did not place, and both can be undone.
  type How = "around" | "kind";
  let arrangeAsk = $state<{ how: How; centre: string; hand: string[] } | null>(null);
  let arrangedNote = $state<{ how: How; centre: string; moved: number; kept: number } | null>(null);
  let menuOpen = $state(false);
  let menuEl = $state<HTMLDivElement | undefined>();
  function menuKey(e: KeyboardEvent) {
    const items = [...(menuEl?.querySelectorAll<HTMLElement>("button") ?? [])];
    const i = items.indexOf(document.activeElement as HTMLElement);
    if (e.key === "Escape") { e.preventDefault(); menuOpen = false; (menuEl?.parentElement?.querySelector("[data-testid=arrange]") as HTMLElement | null)?.focus(); }
    else if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); items[(i + (e.key === "ArrowDown" ? 1 : items.length - 1)) % items.length]?.focus(); }
  }
  const handSet = $derived(placedByHand(all.map((p) => p.name), data?.placed, new Set(M.arranged)));
  // the first look of a map nobody has arranged: by kind, drawn but not saved
  const autoOn = $derived.by(() => netOn && all.length >= 2 && handSet.size === 0 && !groups.some((g) => g.members.length));
  const autoPos = $derived.by<Record<string, Pt>>(() => {
    if (!autoOn) return {};
    void fontTick;
    const aspect = vpW > 0 && vpH > 0 ? vpW / vpH : 1.7;
    const make = (textScale: number) => arrangeByKind({ projects: all, positions: basePositions, groups, hand: new Set<string>(), everything: true, aspect, textScale, measure: mfn });
    return arrangeSettled(make, (res) => frameNetwork({ projects: all, shown, positions: { ...basePositions, ...res.positions }, groups, usage, selected: null, inUse, measure: mfn }, vpW, vpH).view.k).positions;
  });
  /** the person is about to move something: keep the picture they see, as arranged (not as placed by hand), so nothing jumps */
  function commitAuto() {
    if (!autoOn || !Object.keys(autoPos).length) return;
    const prev: Record<string, Pt> = {};
    for (const n of Object.keys(autoPos)) prev[n] = basePositions[n];
    M.applyArrange("", { ...autoPos }, prev, []);
    M.lastArrange = null;
  }
  function startArrange(how: How) {
    menuOpen = false;
    if (all.length < 2) return;
    arrangedNote = null;
    notice = "";
    let centre = "";
    if (how === "around") {
      if (sel && isWalled(sel)) { notice = `${sel.name} is set to "${WALLED}", so nothing is arranged round it. Choose another project.`; return; }
      centre = sel?.name ?? defaultCentre(all) ?? "";
      if (!centre) return;
    }
    const inGroup = new Set(groups.flatMap((g) => g.members));
    const hand = [...handSet].filter((n) => !inGroup.has(n));
    if (hand.length) arrangeAsk = { how, centre, hand };
    else runArrange(how, centre, false);
  }
  function runArrange(how: How, centre: string, everything: boolean) {
    arrangeAsk = null;
    const aspect = vpW > 0 && vpH > 0 ? vpW / vpH : 1.7;
    const make = (textScale: number) => {
      const o = { projects: all, positions, groups, hand: handSet, everything, aspect, textScale, measure: mfn };
      return how === "around" ? arrangeAround({ ...o, centre }) : arrangeByKind(o);
    };
    // names keep their size on screen, so how much room they need depends on the zoom the result is fitted at: settle on both
    const r = arrangeSettled(make, (res) => frameNetwork({ ...netIn, positions: { ...positions, ...res.positions } }, vpW, vpH).view.k);
    if (!r.moved.length) { notice = "Nothing to move: every project is where you put it or inside a group."; return; }
    const prev: Record<string, Pt> = {};
    for (const n of r.moved) prev[n] = positions[n];
    M.applyArrange(centre, r.positions, prev, r.moved.filter((n) => handSet.has(n)));
    arrangedNote = { how, centre, moved: r.moved.length, kept: r.kept.length };
    announce = how === "around" ? `Arranged ${r.moved.length} projects around ${centre}.` : `Arranged ${r.moved.length} projects by kind.`;
    if (how === "around") M.selected = centre;
    fit();
    refit();                                                            // the note above the picture has just made it shorter
  }
  function undoArrange() {
    if (M.undoArrange()) { arrangedNote = null; announce = "Put the projects back where they were."; fit(); refit(); }
  }

  // ── the canvas ────────────────────────────────────────────────────────────────────────────────
  let vpW = $state(0);
  let vpH = $state(0);
  let vp = $state<HTMLDivElement | undefined>();
  let fitted = false;
  let notice = $state("");
  let announce = $state("");

  const refit = () => requestAnimationFrame(() => requestAnimationFrame(fit));
  function fit() {
    if (M.layoutMode === "network") {
      // the circles, the boxes round projects not used by other projects, the groups and every name that is shown, with room to spare
      view = frameNetwork(netIn, vpW, vpH, 32).view;
      return;
    }
    view = fitView(shown.map((p) => positions[p.name]).filter(Boolean), groups, vpW, vpH, 40);
  }
  $effect(() => {
    if (M.view === "map" && data && vpW > 0 && !fitted) {
      fitted = true;
      untrack(fit);
    }
  });
  $effect(() => {
    if (M.view !== "map") fitted = false;
  });
  // the key is open the first time the person sees the Network, then closed unless they open it (remembered)
  $effect(() => { if (netOn && M.legendOpen) untrack(() => M.markLegendSeen()); });
  // Network and Cards leave the picture a different height (the legend): frame it again when the person switches
  $effect(() => {
    void M.layoutMode;
    if (!fitted) return;
    untrack(() => requestAnimationFrame(() => requestAnimationFrame(fit)));
  });

  function onWheel(e: WheelEvent) {
    if (!vp) return;
    e.preventDefault();
    const r = vp.getBoundingClientRect();
    view = zoomAt(view, view.k * Math.exp(-e.deltaY * 0.0015), e.clientX - r.left, e.clientY - r.top);
  }
  $effect(() => {
    const el = vp;
    if (!el) return;
    el.addEventListener("wheel", onWheel, { passive: false });
    return () => el.removeEventListener("wheel", onWheel);
  });
  const zoomBy = (f: number) => (view = zoomAt(view, clampZoom(view.k * f), vpW / 2, vpH / 2));

  type Drag =
    | { kind: "pan"; sx: number; sy: number; vx: number; vy: number }
    | { kind: "card"; name: string; sx: number; sy: number; at: Pt; moved: boolean }
    | { kind: "group"; id: string; sx: number; sy: number; lastX: number; lastY: number; moved: boolean }
    | { kind: "size"; id: string; sx: number; sy: number; w: number; h: number }
    | { kind: "line"; from: string; moved: boolean };
  let drag: Drag | null = null;
  let tempEnd = $state<Pt | null>(null);
  let linkFrom = $state<string | null>(null);

  const world = (e: PointerEvent): Pt => {
    const r = vp!.getBoundingClientRect();
    return { x: (e.clientX - r.left - view.x) / view.k, y: (e.clientY - r.top - view.y) / view.k };
  };

  function startPan(e: PointerEvent) {
    if ((e.target as HTMLElement).closest("[data-card],[data-group],[data-line],button")) return;
    drag = { kind: "pan", sx: e.clientX, sy: e.clientY, vx: view.x, vy: view.y };
    (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
    if (linkFrom) linkFrom = null;
  }
  function startCard(e: PointerEvent, p: MapProject) {
    if ((e.target as HTMLElement).closest("button")) return;
    drag = { kind: "card", name: p.name, sx: e.clientX, sy: e.clientY, at: positions[p.name], moved: false };
    (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
    M.selected = p.name;
  }
  function startGroup(e: PointerEvent, g: MapGroup) {
    if ((e.target as HTMLElement).closest("button,input")) return;
    drag = { kind: "group", id: g.id, sx: e.clientX, sy: e.clientY, lastX: 0, lastY: 0, moved: false };
    (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
  }
  function startSize(e: PointerEvent, g: MapGroup) {
    drag = { kind: "size", id: g.id, sx: e.clientX, sy: e.clientY, w: g.w, h: g.h };
    (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
    e.stopPropagation();
  }
  function startLine(e: PointerEvent, p: MapProject) {
    e.stopPropagation();
    if (isWalled(p)) return;
    drag = { kind: "line", from: p.name, moved: false };
    linkFrom = p.name;
    tempEnd = world(e);
    (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
  }

  function onMove(e: PointerEvent) {
    const d = drag;
    if (!d) return;
    if (d.kind === "pan") view = { ...view, x: d.vx + e.clientX - d.sx, y: d.vy + e.clientY - d.sy };
    else if (d.kind === "card") {
      const dx = (e.clientX - d.sx) / view.k, dy = (e.clientY - d.sy) / view.k;
      if (!d.moved && Math.hypot(dx, dy) * view.k < 4) return;
      if (!d.moved) commitAuto();
      d.moved = true;
      M.layout({ positions: { [d.name]: { x: snap(d.at.x + dx), y: snap(d.at.y + dy) } } });
    } else if (d.kind === "group") {
      const dx = snap((e.clientX - d.sx) / view.k), dy = snap((e.clientY - d.sy) / view.k);
      if (dx === d.lastX && dy === d.lastY) return;
      const r = moveGroup(groups, positions, d.id, dx - d.lastX, dy - d.lastY);
      d.lastX = dx; d.lastY = dy; d.moved = true;
      M.layout({ groups: r.groups, positions: r.positions });
    } else if (d.kind === "size") {
      M.layout({ groups: resizeGroup(groups, d.id, d.w + (e.clientX - d.sx) / view.k, d.h + (e.clientY - d.sy) / view.k) });
    } else if (d.kind === "line") {
      d.moved = true;
      tempEnd = world(e);
    }
  }

  function onUp(e: PointerEvent) {
    const d = drag;
    drag = null;
    if (!d) return;
    if (d.kind === "card" && d.moved) {
      if (arrangedNote) { arrangedNote = null; M.lastArrange = null; }      // moved by hand since: Undo would fight it
      const pos = positions[d.name];
      if (pos) M.layout({ groups: containMembers(dropCard(groups, d.name, pos), positions) });       // a picture: no link changes
    }
    if (d.kind === "line") {
      tempEnd = null;
      if (d.moved) {
        const hit = document.elementFromPoint(e.clientX, e.clientY)?.closest<HTMLElement>("[data-card]");
        const to = hit?.dataset.card;
        linkFrom = null;
        if (to) tryLink(d.from, to);
      }                                  // a plain click leaves linkFrom set: click a second project to link
    }
  }

  // ── keys on a card ────────────────────────────────────────────────────────────────────────────
  function cardKey(e: KeyboardEvent, p: MapProject) {
    if (e.target !== e.currentTarget) return;
    const m = arrowMove(positions[p.name], e.key, e.shiftKey);
    if (m) {
      commitAuto();
      e.preventDefault();
      M.layout({ positions: { [p.name]: { x: snap(m.x), y: snap(m.y) } } });
      M.layout({ groups: containMembers(dropCard(groups, p.name, { x: snap(m.x), y: snap(m.y) }), { ...positions, [p.name]: { x: snap(m.x), y: snap(m.y) } }) });
      announce = `${p.name} moved.`;
    } else if (e.key === "Enter") {
      e.preventDefault();
      if (linkFrom && linkFrom !== p.name) { const f = linkFrom; linkFrom = null; tryLink(f, p.name); }
      else void openProject(p.name);
    } else if (e.key === "l" || e.key === "L") {
      e.preventDefault();
      if (isWalled(p)) notice = `${p.name} is set to "${WALLED}", so a line cannot start there.`;
      else linkFrom = linkFrom === p.name ? null : p.name;
    } else if (e.key === "Escape") linkFrom = null;
  }
  function groupKey(e: KeyboardEvent, g: MapGroup) {
    if (e.target !== e.currentTarget) return;
    const m = arrowMove({ x: 0, y: 0 }, e.key, false);
    if (!m) return;
    e.preventDefault();
    if (e.shiftKey) M.layout({ groups: resizeGroup(groups, g.id, g.w + m.x, g.h + m.y) });
    else { const r = moveGroup(groups, positions, g.id, m.x, m.y); M.layout({ groups: r.groups, positions: r.positions }); }
    announce = `${g.name} ${e.shiftKey ? "resized" : "moved"}.`;
  }

  // ── lines: ask once ───────────────────────────────────────────────────────────────────────────
  // `oneWay`: taking away a one-way link, where a is the project that reads and b the one it reads.
  let ask = $state<{ on: boolean; a: string; b: string; oneWay?: boolean } | null>(null);

  function tryLink(a: string, b: string) {
    const c = canLink(a, b, all);
    if (!c.ok) { notice = c.reason; return; }
    notice = "";
    ask = { on: true, a, b };
  }
  function tryUnlink(a: string, b: string) {
    notice = "";
    ask = { on: false, a, b };
  }
  function tryUnread(reader: string, source: string) {
    notice = "";
    ask = { on: false, a: reader, b: source, oneWay: true };
  }
  async function choose(c: LinkChoice) {
    const q = ask;
    if (!q) return;
    ask = null;
    const ok = await M.link(c.from, c.other, true, c.direction);
    if (ok) announce = c.direction === "both" ? `${q.a} and ${q.b} are linked both ways.` : `${readsLabel(c.from, c.other)}.`;
  }
  async function confirmAsk() {
    const q = ask;
    if (!q) return;
    ask = null;
    const ok = await M.link(q.a, q.b, q.on, q.oneWay ? "reads" : "both");
    if (ok) announce = q.oneWay ? `${q.a} no longer reads ${q.b}.` : q.on ? `${q.a} and ${q.b} are linked.` : `The link between ${q.a} and ${q.b} is removed.`;
  }

  // ── opening ───────────────────────────────────────────────────────────────────────────────────
  async function openProject(name: string) {
    if (name !== memory.active) await memory.switchMemory(name);
    if (memory.active === name) ui.go(openingScreen(memory.activeRow?.documents));
  }
  async function changeSharing(name: string) {
    if (name !== memory.active) await memory.switchMemory(name);
    if (memory.active === name) ui.go("settings", "project");
  }

  // ── groups (pictures only) ────────────────────────────────────────────────────────────────────
  let renaming = $state<string | null>(null);
  let renameText = $state("");
  function addGroup() {
    commitAuto();
    const want = { x: (vpW / 2 - view.x) / view.k - 240, y: (vpH / 2 - view.y) / view.k - 140 };
    const g = newGroup(freeGroupSpot(want, 480, 280, positions, groups), groups.length);
    M.layout({ groups: [...groups, g] });
    renaming = g.id;
    renameText = g.name;
  }
  function commitRename(id: string) {
    if (renaming !== id) return;
    renaming = null;
    M.layout({ groups: renameGroup(groups, id, renameText) });
  }

  // ── kinds ─────────────────────────────────────────────────────────────────────────────────────
  const ADD = "__add__";
  // cg370: the field for a new kind opens right under the list it was chosen in. It used to open in
  // a strip at the top of the page while the list went on reading "Add a kind…", so nothing seemed to happen.
  let adder = $state<{ name: string; text: string; where: "side" | "list" } | null>(null);
  let renKind = $state<{ from: string; to: string } | null>(null);
  // Removing a kind word asks once, naming the word; nothing goes until it is confirmed.
  const kindAsk = new RemoveAsk({
    remove: (word) => M.removeKind(word),
    restoreFocus: (opener) => void tick().then(() => (opener?.isConnected ? opener : document.querySelector<HTMLElement>("[data-testid=my-kinds]")?.closest("details")?.querySelector("summary"))?.focus()),
  });

  function pickKind(p: MapProject, v: string, where: "side" | "list", el?: HTMLSelectElement) {
    if (v === ADD) {
      if (el) el.value = p.kind ?? "";          // the list goes back to what the project has; the field takes over
      adder = { name: p.name, text: "", where };
      return;
    }
    adder = null;
    void M.setFacts(p.name, { kind: v || null });
  }
  function focusOnMount(el: HTMLElement) {
    el.focus();
  }

  // ── a new project, from the map (cg370) ─────────────────────────────────────────────────────────
  let maker = $state<{ name: string; kind: string; linkTo: string; direction: "reads" | "both"; busy: boolean; error: string | null } | null>(null);
  function startMaker() {
    const s0 = sel && !isWalled(sel) ? sel.name : "";
    maker = { name: "", kind: "", linkTo: s0, direction: "reads", busy: false, error: null };
  }
  async function saveMaker() {
    const m = maker;
    if (!m || m.busy) return;
    const name = m.name.trim();
    if (!name) return;
    m.busy = true;
    m.error = null;
    const made = await memory.createProject({ name });
    if (made.error) { m.busy = false; m.error = made.error; return; }
    await M.load();
    const left: string[] = [];
    if (m.kind && !(await M.setFacts(name, { kind: m.kind }))) left.push("its kind");
    if (m.linkTo && !(await M.link(name, m.linkTo, true, m.direction))) left.push(`its link to ${m.linkTo}`);
    maker = null;
    M.selected = name;
    if (left.length) notice = `${name} was created, but ${left.join(" and ")} could not be saved. Set ${left.length > 1 ? "them" : "it"} here.`;
    else ui.toast("ok", `Created ${name}`, "It is on the map. Open it from the project menu when you want to work in it.");
  }
  async function saveAdder() {
    const a = adder;
    if (!a) return;
    const t = oneLine(a.text, KIND_MAX);
    if (!t) return;
    if (await M.addKind(t)) {
      adder = null;
      await M.setFacts(a.name, { kind: t });
    }
  }
  async function saveRename() {
    const r = renKind;
    if (!r || !oneLine(r.to, KIND_MAX)) return;
    if (await M.renameKind(r.from, r.to)) renKind = null;
  }

  function noteCommit(p: MapProject, v: string) {
    const t = oneLine(v, NOTE_MAX);
    if (t !== p.note) void M.setFacts(p.name, { note: t });
  }
  const linkable = (p: MapProject) => all.filter((o) => o.name !== p.name && !p.links.includes(o.name) && !(p.reads ?? []).includes(o.name) && !(p.read_by ?? []).includes(o.name) && !isWalled(o) && !isWalled(p));
  let linkPick = $state("");
</script>

<div class="pm" data-testid="projects-screen">
  <header class="head">
    <h1>Projects</h1>
    <p class="line" data-testid="count-line">{countLine(shown.length, all.length)}</p>
    <div class="tools" role="group" aria-label="Map tools">
      <div class="seg" role="group" aria-label="How to draw the map">
        <button type="button" class="btn btn--sm" class:on={M.layoutMode === "network"} aria-pressed={M.layoutMode === "network"} onclick={() => { M.setLayoutMode("network"); M.setView("map"); }} data-testid="layout-network">Network</button>
        <button type="button" class="btn btn--sm" class:on={M.layoutMode === "cards"} aria-pressed={M.layoutMode === "cards"} onclick={() => { M.setLayoutMode("cards"); M.setView("map"); }} data-testid="layout-cards">Cards</button>
      </div>
      <div class="seg" role="group" aria-label="How to show projects">
        <button type="button" class="btn btn--sm" class:on={M.view === "map"} aria-pressed={M.view === "map"} onclick={() => M.setView("map")} data-testid="view-map">Map</button>
        <button type="button" class="btn btn--sm" class:on={M.view === "list"} aria-pressed={M.view === "list"} onclick={() => M.setView("list")} data-testid="view-list">List</button>
      </div>
      <label>Kind
        <select class="input sm" value={M.filters.kind} onchange={(e) => (M.filters = { ...M.filters, kind: e.currentTarget.value })} data-testid="kind-filter">
          <option value="">All kinds</option>
          {#each inUse as k (k)}<option value={k}>{k}</option>{/each}
        </select>
      </label>
      <label>Status
        <select class="input sm" value={M.filters.status} onchange={(e) => (M.filters = { ...M.filters, status: e.currentTarget.value as "all" | "active" | "closed" })} data-testid="status-filter">
          <option value="all">All</option>
          <option value="active">Active</option>
          <option value="closed">Closed</option>
        </select>
      </label>
      {#if M.view === "map"}
        <button type="button" class="btn btn--sm btn--primary" onclick={startMaker} aria-expanded={!!maker} data-testid="map-new-project"><Icon name="plus" size={12} /> New project</button>
        <button type="button" class="btn btn--sm" onclick={addGroup} data-testid="add-group"><Icon name="plus" size={12} /> Add a group</button>
        {#if netOn}
          <div class="menuwrap">
            <button type="button" class="btn btn--sm" aria-haspopup="menu" aria-expanded={menuOpen} disabled={all.length < 2} title="Arrange the projects: round one project, or by kind" data-testid="arrange"
              onclick={() => { menuOpen = !menuOpen; if (menuOpen) queueMicrotask(() => menuEl?.querySelector<HTMLElement>("button")?.focus()); }}>Arrange <span aria-hidden="true">▾</span></button>
            {#if menuOpen}
              <!-- svelte-ignore a11y_interactive_supports_focus -->
              <div class="menu" role="menu" aria-label="Arrange" bind:this={menuEl} data-testid="arrange-menu" onkeydown={menuKey}>
                <button type="button" role="menuitem" class="btn btn--sm btn--ghost" onclick={() => startArrange("around")} title="Put the project you chose in the middle, the projects that read it round it, and the rest farther out" data-testid="arrange-around">Around a project…</button>
                <button type="button" role="menuitem" class="btn btn--sm btn--ghost" onclick={() => startArrange("kind")} title="Gather the projects of each kind into their own cluster" data-testid="arrange-kind">By kind</button>
              </div>
            {/if}
          </div>
        {/if}
        <div class="seg" role="group" aria-label="Zoom">
          <button type="button" class="btn btn--sm btn--ghost" onclick={() => zoomBy(1 / 1.25)} aria-label="Zoom out" title="Zoom out">−</button>
          <button type="button" class="btn btn--sm btn--ghost" onclick={() => zoomBy(1.25)} aria-label="Zoom in" title="Zoom in">+</button>
          <button type="button" class="btn btn--sm btn--ghost" onclick={fit} aria-label="Fit to screen" title="Fit to screen" data-testid="fit">Fit</button>
        </div>
      {/if}
      <details class="mine">
        <summary>Your kinds</summary>
        <div class="mine-body" data-testid="my-kinds">
          {#if !mine.length}<p class="faint">You have not added a kind yet. Choose "Add a kind…" in a project's Kind list.</p>{/if}
          {#each mine as k (k)}
            <div class="krow">
              {#if renKind?.from === k}
                <input class="input sm" type="text" maxlength={KIND_MAX} bind:value={renKind.to} aria-label="New name for {k}" onkeydown={(e) => { if (e.key === "Enter") void saveRename(); if (e.key === "Escape") renKind = null; }} />
                <button type="button" class="btn btn--sm" onclick={() => void saveRename()}>Save</button>
                <button type="button" class="btn btn--sm btn--ghost" onclick={() => (renKind = null)}>Cancel</button>
              {:else}
                <span class="kname">{k}</span>
                <button type="button" class="btn btn--sm btn--ghost" onclick={() => (renKind = { from: k, to: k })}>Rename</button>
                <button type="button" class="btn btn--sm btn--ghost" data-testid="remove-kind" aria-label="Remove the word {k}" onclick={(e) => kindAsk.open(k, "Remove word", e.currentTarget)} title="Projects that use it keep showing the word until you change them.">Remove</button>
              {/if}
              {#if kindAsk.state?.what === k}
                <RemoveAskBar testid="remove-kind-ask" question="{RemoveAsk.question('word', k)} Projects that use it keep showing the word until you change them." verb={kindAsk.state.verb} onconfirm={() => void kindAsk.confirm()} oncancel={() => kindAsk.cancel()} />
              {/if}
            </div>
          {/each}
        </div>
      </details>
    </div>
  </header>

  {#snippet kindAdder()}
    {#if adder}
      <form class="adder" onsubmit={(e) => { e.preventDefault(); void saveAdder(); }} data-testid="kind-adder">
        <input class="input sm" type="text" maxlength={KIND_MAX} bind:value={adder.text} placeholder="Name the new kind" aria-label="New kind for {adder.name}" use:focusOnMount onkeydown={(e) => { if (e.key === "Escape") adder = null; }} data-testid="kind-new" />
        <button type="submit" class="btn btn--sm btn--primary" disabled={!oneLine(adder.text, KIND_MAX)}>Add</button>
        <button type="button" class="btn btn--sm btn--ghost" onclick={() => (adder = null)}>Cancel</button>
      </form>
    {/if}
  {/snippet}
  {#if maker}
    <form class="maker" onsubmit={(e) => { e.preventDefault(); void saveMaker(); }} aria-label="New project" data-testid="map-maker">
      <label>Name
        <input class="input sm" type="text" bind:value={maker.name} placeholder="e.g. project-atlas" autocomplete="off" spellcheck="false" use:focusOnMount data-testid="maker-name" />
      </label>
      <label>Kind
        <select class="input sm" bind:value={maker.kind} data-testid="maker-kind">
          <option value="">Not set yet</option>
          {#each kindOptions(kinds, null) as k (k)}<option value={k}>{k}</option>{/each}
        </select>
      </label>
      <label>Link it to
        <select class="input sm" bind:value={maker.linkTo} data-testid="maker-link">
          <option value="">No project</option>
          {#each all.filter((o) => !isWalled(o)) as o (o.name)}<option value={o.name}>{o.name}</option>{/each}
        </select>
      </label>
      {#if maker.linkTo}
        <label>How
          <select class="input sm" bind:value={maker.direction} data-testid="maker-direction">
            <option value="reads">The new project reads {maker.linkTo}</option>
            <option value="both">Both read each other</option>
          </select>
        </label>
      {/if}
      <button type="submit" class="btn btn--sm btn--primary" disabled={maker.busy || !maker.name.trim()}>{maker.busy ? "Creating…" : "Create"}</button>
      <button type="button" class="btn btn--sm btn--ghost" onclick={() => (maker = null)}>Cancel</button>
      {#if maker.error}<p class="note" role="alert">{maker.error}</p>{/if}
    </form>
  {/if}
  {#if notice}<p class="note" role="alert" data-testid="notice">{notice}</p>{/if}
  {#if M.error}<p class="note" role="alert">{M.error}</p>{/if}
  {#if linkFrom && !netOn}
    <p class="note info" role="status" data-testid="linking">Linking from {linkFrom}. Choose a second project (click it, or press Enter on it). Escape cancels.</p>
  {/if}
  {#if ask}
    {#if ask.on}
      {@const choices = linkChoices(ask.a, ask.b, all)}
      <div class="ask pick" role="alertdialog" aria-label={LINK_QUESTION} data-testid="ask-how">
        <span class="q">{LINK_QUESTION}</span>
        {#each choices as c, ki (c.direction + c.from + "#" + ki)}
          <div class="choice">
            <button type="button" class="btn btn--sm" onclick={() => void choose(c)} data-testid="choice-{c.direction === 'both' ? 'both' : 'reads'}" data-from={c.from}>{c.text}</button>
            {#if replacesNote(c.from, c.other, c.direction, all)}<span class="faint small" data-testid="replaces">{replacesNote(c.from, c.other, c.direction, all)}</span>{/if}
          </div>
        {/each}
        <button type="button" class="btn btn--sm btn--ghost" onclick={() => (ask = null)} data-testid="ask-no">Cancel</button>
      </div>
    {:else}
      <div class="ask" role="alertdialog" aria-label="Confirm" data-testid="ask">
        <span>{ask.oneWay ? unreadQuestion(ask.a, ask.b) : unlinkQuestion(ask.a, ask.b)}</span>
        <button type="button" class="btn btn--sm btn--primary" onclick={() => void confirmAsk()} data-testid="ask-yes">Remove link</button>
        <button type="button" class="btn btn--sm btn--ghost" onclick={() => (ask = null)} data-testid="ask-no">Cancel</button>
      </div>
    {/if}
  {/if}
  {#if arrangeAsk}
    <div class="ask" role="alertdialog" aria-label="Rearrange everything?" data-testid="arrange-ask">
      <span><b>Rearrange everything?</b> {arrangeAsk.hand.length} {arrangeAsk.hand.length === 1 ? "project" : "projects"} you placed yourself will stay where {arrangeAsk.hand.length === 1 ? "it is" : "they are"} unless you say yes. A project inside a group always stays in it.</span>
      <button type="button" class="btn btn--sm btn--primary" onclick={() => arrangeAsk && runArrange(arrangeAsk.how, arrangeAsk.centre, true)} data-testid="arrange-all">Yes, rearrange everything</button>
      <button type="button" class="btn btn--sm" onclick={() => arrangeAsk && runArrange(arrangeAsk.how, arrangeAsk.centre, false)} data-testid="arrange-rest">No, keep the ones I placed</button>
      <button type="button" class="btn btn--sm btn--ghost" onclick={() => (arrangeAsk = null)}>Cancel</button>
    </div>
  {/if}
  {#if arrangedNote}
    <p class="note info" role="status" data-testid="arranged">Arranged {arrangedNote.moved} {arrangedNote.moved === 1 ? "project" : "projects"} {arrangedNote.how === "kind" ? "by kind" : `around ${arrangedNote.centre}`}.{arrangedNote.kept ? ` ${arrangedNote.kept} stayed where ${arrangedNote.kept === 1 ? "it was" : "they were"}.` : ""}
      <button type="button" class="btn btn--sm" onclick={undoArrange} data-testid="arrange-undo">Undo</button></p>
  {/if}
  <p class="sr-only" role="status" aria-live="polite">{announce}</p>

  {#if M.status === "loading" && !data}
    <p class="faint pad">Looking…</p>
  {:else if M.status === "error"}
    <p class="faint pad">Could not read the map. {M.error ?? ""} <button type="button" class="btn btn--sm" onclick={() => void M.load()}>Try again</button></p>
  {:else if data}
    {#if all.length <= 1}<p class="empty" data-testid="empty">{ONE_PROJECT}</p>{/if}
    <div class="body">
      <div class="main">
        {#if M.view === "map"}
          <!-- svelte-ignore a11y_no_static_element_interactions -->
          <div class="vp" bind:this={vp} bind:clientWidth={vpW} bind:clientHeight={vpH}
            onpointerdown={startPan} onpointermove={onMove} onpointerup={onUp} onpointercancel={onUp}
            data-testid="canvas" aria-label="Map of your projects">
            <div class="world" style="transform: translate({view.x}px, {view.y}px) scale({view.k})">
              {#each groups as g (g.id)}
                <div class="group" class:netgroup={M.layoutMode === "network"} style="left:{g.x}px; top:{g.y}px; width:{g.w}px; height:{g.h}px; --sf:{M.layoutMode === "network" ? tf : 1}" data-group={g.id} data-testid="group">
                  <!-- svelte-ignore a11y_no_static_element_interactions -->
                  <div class="ghead" role="button" tabindex="0" aria-label="Group {g.name}. Arrow keys move it, Shift with arrow keys resizes it."
                    onpointerdown={(e) => startGroup(e, g)} onkeydown={(e) => groupKey(e, g)}>
                    {#if renaming === g.id}
                      <input class="input sm" type="text" maxlength={KIND_MAX} bind:value={renameText} aria-label="Group name" data-testid="group-name-input"
                        onblur={() => commitRename(g.id)} onkeydown={(e) => { e.stopPropagation(); if (e.key === "Enter") commitRename(g.id); if (e.key === "Escape") renaming = null; }} />
                    {:else}
                      <span class="gname">{g.name}</span>
                      <button type="button" class="btn btn--sm btn--ghost" aria-label="Rename group {g.name}" onclick={() => { renaming = g.id; renameText = g.name; }} data-testid="group-rename">Rename</button>
                      <button type="button" class="btn btn--sm btn--ghost" aria-label="Delete group {g.name}" title="Delete this group. Links are not affected." onclick={() => M.layout({ groups: removeGroup(groups, g.id) })} data-testid="group-delete"><Icon name="x" size={12} /></button>
                    {/if}
                  </div>
                  <!-- svelte-ignore a11y_no_static_element_interactions -->
                  <div class="gsize" onpointerdown={(e) => startSize(e, g)}></div>
                </div>
              {/each}
              {#if M.layoutMode === "network"}
              <svg class="net" data-testid="network" aria-label="Network of your projects">
                <defs>
                  <radialGradient id="pm-halo"><stop offset="0" style="stop-color: var(--accent)" stop-opacity="0.55" /><stop offset="0.55" style="stop-color: var(--accent)" stop-opacity="0.18" /><stop offset="1" style="stop-color: var(--accent)" stop-opacity="0" /></radialGradient>
                  <pattern id="pm-hatch" width="8" height="8" patternUnits="userSpaceOnUse" patternTransform="rotate(45)"><line x1="0" y1="0" x2="0" y2="8" class="hatch" /></pattern>
                </defs>
                {#each place.kinds as k, ki (k.kind + "#" + ki)}
                  <text class="kindname" x={k.rect.x} y={k.rect.y + fs2} font-size={fs2} data-testid="kind-name">{k.kind}</text>
                {/each}
                {#each shown as p (p.name)}
                  {#if centres[p.name] && activityOf(p.last_used) === "recent" && !isClosed(p)}
                    <circle class="halo" cx={centres[p.name].x} cy={centres[p.name].y} r={radii[p.name] * 2.3} fill="url(#pm-halo)" data-testid="halo" />
                  {/if}
                {/each}
                {#each shown as p (p.name)}
                  {#if centres[p.name] && isWalled(p)}
                    {@const b = wallBox(p)}
                    <rect class="wallbox" x={b.x} y={b.y} width={b.w} height={b.h} rx={14 * sf} fill="url(#pm-hatch)" stroke-width={1.4 * sf} stroke-dasharray="{6 * sf} {4 * sf}" data-testid="wall-box" />
                  {/if}
                {/each}
                {#each drawnLinks as l (l.key)}
                  {@const hot = !!M.selected && (l.from === M.selected || l.to === M.selected)}
                  <path class="nl" class:off={l.muted} class:hot d={l.d} fill="none" stroke-width={l.width} stroke-linecap="round" stroke-dasharray={l.muted ? `${5 * sf} ${5 * sf}` : undefined} data-step={l.step} data-curved={l.curved} data-testid="net-line" />
                  {#if l.head}
                    <path class="nh" class:hot d={headPath(l.head.size)} transform="translate({l.head.tip.x} {l.head.tip.y}) rotate({l.head.angle})" data-testid="arrowhead" />
                  {/if}
                  <!-- svelte-ignore a11y_no_noninteractive_tabindex -->
                  <path class="hit" d={l.d} fill="none" stroke-width={16 * sf} role="button" tabindex="0" data-line={l.key} data-testid={l.kind === "one" ? "line-one-way" : "line"}
                    aria-label="{l.label}. Press Enter to remove it."
                    onmouseenter={() => tipAt(l)} onmouseleave={() => (netTip = null)} onfocus={() => tipAt(l)} onblur={() => (netTip = null)}
                    onclick={() => (l.kind === "one" ? tryUnread(l.to, l.from) : tryUnlink(l.from, l.to))}
                    onkeydown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); if (l.kind === "one") tryUnread(l.to, l.from); else tryUnlink(l.from, l.to); } }} />
                {/each}
                {#if linkFrom && tempEnd && centres[linkFrom]}
                  <line class="ln-temp" x1={centres[linkFrom].x} y1={centres[linkFrom].y} x2={tempEnd.x} y2={tempEnd.y} stroke-width={2 * sf} stroke-dasharray="{6 * sf} {4 * sf}" />
                {/if}
                {#each shown as p (p.name)}
                  {#if centres[p.name]}
                    {@const c = centres[p.name]}
                    {@const r = radii[p.name]}
                    {@const lab = place.labels.get(p.name)}
                    {@const act = activityOf(p.last_used)}
                    {@const colour = colourOf(p.kind, colours)}
                    <!-- svelte-ignore a11y_no_noninteractive_tabindex -->
                    <g class="pnode" class:sel={M.selected === p.name} class:closed={isClosed(p)} class:stale={act === "stale"} class:walled={isWalled(p)} class:from={linkFrom === p.name} class:cur={p.active}
                      role="button" tabindex="0" data-card={p.name} data-testid="network-node" data-activity={act}
                      aria-label="{p.name}. {p.kind ?? 'Kind not set'}. {STATUS_WORD[p.status]}.{typeof p.documents === 'number' ? ' ' + p.documents + ' documents.' : ''}{isWalled(p) ? ' ' + WALLED + '.' : ''} Press Enter to open. Arrow keys move it. L starts a link."
                      onpointerdown={(e) => startCard(e, p)} onfocus={() => { M.selected = p.name; nameFor = p.name; }} onblur={() => { if (nameFor === p.name) nameFor = null; }} onkeydown={(e) => cardKey(e, p)}
                      onpointerenter={() => (nameFor = p.name)} onpointerleave={() => { if (nameFor === p.name) nameFor = null; }}
                      ondblclick={() => void openProject(p.name)}
                      onclick={() => { if (linkFrom && linkFrom !== p.name) { const f = linkFrom; linkFrom = null; tryLink(f, p.name); } }}>
                      <circle class="grab" cx={c.x} cy={c.y} r={r + 8 * sf} fill="transparent" />
                      {#if M.selected === p.name}<circle class="selring" cx={c.x} cy={c.y} r={r + 5 * sf} fill="none" stroke-width={2 * sf} />{/if}
                      <circle class="focusring" cx={c.x} cy={c.y} r={r + 8 * sf} fill="none" stroke-width={2 * sf} />
                      {#if isWalled(p)}<circle class="wallring" cx={c.x} cy={c.y} r={r + 5 * sf} fill="none" stroke-width={1.4 * sf} />{/if}
                      <circle class="dot" cx={c.x} cy={c.y} r={r} fill={tintOf(colour)} stroke={colour} stroke-width={1.7 * sf} stroke-dasharray={isClosed(p) ? `${3 * sf} ${3 * sf}` : undefined} />
                      {#if isWalled(p)}
                        <g class="lock" transform="translate({c.x - 6 * sf} {c.y - 6 * sf}) scale({sf})" fill="none" stroke-linecap="round" stroke-width="1.6"><rect x="1.5" y="6" width="9" height="7" rx="1.5" /><path d="M3.5 6V4.2a2.5 2.5 0 0 1 5 0V6" /></g>
                      {/if}
                      {#if p.active}<circle class="now" cx={c.x - (r + 1) * 0.72} cy={c.y - (r + 1) * 0.72} r={3.4 * sf} data-testid="open-now" />{/if}
                      {#if isWalled(p)}
                        {@const b = wallBox(p)}
                        <text class="pname" x={c.x} y={b.y + 14 * sf + 2 * r + 10 * sf + fs} text-anchor="middle" font-size={fs}>{truncateName(p.name)}</text>
                        <text class="pcount" text-anchor="middle" font-size={fs2} data-testid="walled-words"><tspan x={c.x} y={b.y + 14 * sf + 2 * r + 10 * sf + fs + fs2 * 1.4}>Not used by</tspan><tspan x={c.x} y={b.y + 14 * sf + 2 * r + 10 * sf + fs + fs2 * 2.6}>other projects</tspan></text>
                      {:else if lab}
                        {@const t = TIERS[lab.tier ?? 0]}
                        <text class="pname" x={lab.x} y={lab.rect.y + fs * t.font} text-anchor={lab.anchor} font-size={fs * t.font} data-testid="project-name">{truncateName(p.name, t.chars)}</text>
                        {#if t.sub}<text class="pcount" x={lab.x} y={lab.rect.y + fs * t.font + fs2 * t.font * 1.3} text-anchor={lab.anchor} font-size={fs2 * t.font}>{subLine(p)}</text>{/if}
                      {:else if hoverName?.name === p.name}
                        <text class="pname hover" x={hoverName.x} y={hoverName.y} text-anchor={hoverName.anchor} font-size={fs} data-testid="hover-name">{p.name}</text>
                      {/if}
                      {#if !isWalled(p)}
                        <!-- svelte-ignore a11y_click_events_have_key_events -->
                        <circle class="handle" cx={c.x + (r + 3 * sf) * 0.72} cy={c.y - (r + 3 * sf) * 0.72} r={4.6 * sf} stroke-width={1.6 * sf} role="button" tabindex="-1" aria-label="Draw a link from {p.name}" data-testid="handle"
                          onpointerdown={(e) => startLine(e, p)} onclick={(e) => { e.stopPropagation(); linkFrom = linkFrom === p.name ? null : p.name; }}><title>Drag to another project to link them</title></circle>
                      {/if}
                    </g>
                  {/if}
                {/each}
              </svg>
              {:else}
              <svg class="lines" aria-hidden="false">
                <defs>
                  <marker id="pm-arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="9" markerHeight="9" orient="auto"><path class="arrow" d="M0,0 L10,5 L0,10 z" /></marker>
                </defs>
                {#each lines as [a, b], ki (a + "|" + b + "#" + ki)}
                  {@const l = linePath(positions[a], positions[b])}
                  <line class="ln" class:off={lineIsMuted(a, b, all)} x1={l.x1} y1={l.y1} x2={l.x2} y2={l.y2} />
                  <!-- svelte-ignore a11y_no_noninteractive_tabindex -->
                  <line class="hit" x1={l.x1} y1={l.y1} x2={l.x2} y2={l.y2} role="button" tabindex="0" data-line="{a}|{b}" data-testid="line"
                    aria-label="Link between {a} and {b}. Press Enter to remove it."
                    onclick={() => tryUnlink(a, b)} onkeydown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); tryUnlink(a, b); } }} />
                {/each}
                {#each oneWay as o, ki (o.source + ">" + o.reader + "#" + ki)}
                  {@const l = linePath(positions[o.source], positions[o.reader])}
                  <line class="ln one" class:off={lineIsMuted(o.source, o.reader, all)} x1={l.x1} y1={l.y1} x2={l.x2} y2={l.y2} marker-end="url(#pm-arrow)" />
                  <!-- svelte-ignore a11y_no_noninteractive_tabindex -->
                  <line class="hit" x1={l.x1} y1={l.y1} x2={l.x2} y2={l.y2} role="button" tabindex="0" data-line="{o.source}>{o.reader}" data-testid="line-one-way"
                    aria-label="{readsLabel(o.reader, o.source)}. Press Enter to remove it."
                    onmouseenter={() => (tip = { text: readsLabel(o.reader, o.source), x: (l.x1 + l.x2) / 2, y: (l.y1 + l.y2) / 2 })} onmouseleave={() => (tip = null)}
                    onfocus={() => (tip = { text: readsLabel(o.reader, o.source), x: (l.x1 + l.x2) / 2, y: (l.y1 + l.y2) / 2 })} onblur={() => (tip = null)}
                    onclick={() => tryUnread(o.reader, o.source)} onkeydown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); tryUnread(o.reader, o.source); } }} />
                {/each}
                {#if linkFrom && tempEnd && positions[linkFrom]}
                  {@const c = { x: positions[linkFrom].x + CARD_W / 2, y: positions[linkFrom].y + CARD_H / 2 }}
                  <line class="ln temp" x1={c.x} y1={c.y} x2={tempEnd.x} y2={tempEnd.y} />
                {/if}
                {#if tip}<text class="tip" x={tip.x} y={tip.y - 8} text-anchor="middle" data-testid="line-tip">{tip.text}</text>{/if}
              </svg>
              {#each shown as p (p.name)}
                {#if positions[p.name]}
                  <!-- svelte-ignore a11y_no_noninteractive_tabindex -->
                  <div class="card" class:sel={M.selected === p.name} class:closed={isClosed(p)} class:walled={isWalled(p)} class:from={linkFrom === p.name} class:cur={p.active}
                    style="left:{positions[p.name].x}px; top:{positions[p.name].y}px; width:{CARD_W}px; height:{CARD_H}px"
                    role="button" tabindex="0" data-card={p.name} data-testid="project-card"
                    aria-label="{p.name}. {p.kind ?? 'Kind not set'}. {STATUS_WORD[p.status]}.{isWalled(p) ? ' ' + WALLED + '.' : ''} Press Enter to open. Arrow keys move it. L starts a link."
                    onpointerdown={(e) => startCard(e, p)} onfocus={() => (M.selected = p.name)} onkeydown={(e) => cardKey(e, p)}
                    ondblclick={() => void openProject(p.name)}
                    onclick={() => { if (linkFrom && linkFrom !== p.name) { const f = linkFrom; linkFrom = null; tryLink(f, p.name); } }}>
                    <span class="cname">{p.name}</span>
                    <span class="ckind">{p.kind ?? "Kind not set"}</span>
                    <span class="cmeta">
                      {isClosed(p) ? "Closed" : "Active"}{p.active ? " · open now" : ""}
                    </span>
                    {#if isWalled(p)}<span class="wall" data-testid="walled-label">{WALLED}</span>{/if}
                    {#if hiddenLinkCount(p, all, shownNames) > 0}
                      <button type="button" class="hid" title="Show every project again" onclick={(e) => { e.stopPropagation(); M.filters = { ...NO_FILTER }; }} data-testid="hidden-links">{hiddenLinkNote(hiddenLinkCount(p, all, shownNames))}</button>
                    {/if}
                    {#if isClosed(p)}
                      <button type="button" class="btn btn--sm reopen" onclick={() => void M.setFacts(p.name, { status: "active" })} data-testid="card-reopen">Reopen</button>
                    {/if}
                    {#if !isWalled(p)}
                      <button type="button" class="handle" aria-label="Draw a link from {p.name}" title="Drag to another project to link them" onpointerdown={(e) => startLine(e, p)}
                        onclick={(e) => { e.stopPropagation(); linkFrom = linkFrom === p.name ? null : p.name; }} data-testid="handle"></button>
                    {/if}
                  </div>
                {/if}
              {/each}
              {/if}
            </div>
            {#if netOn && linkFrom}
              <!-- over the picture, not above it: a note that pushes the picture down would move the project the line is being drawn to -->
              <p class="linkhint" role="status" data-testid="linking">Linking from {linkFrom}. Choose a second project (click it, or press Enter on it). Escape cancels.</p>
            {/if}
            {#if netOn && netTip}
              <div class="nettip" style="left: {netTip.x * view.k + view.x}px; top: {netTip.y * view.k + view.y}px" role="status" data-testid="line-tip">{netTip.text}</div>
            {/if}
            {#if netOn && place.hidden > 0}
              <p class="namehint" data-testid="names-hidden">{place.hidden} {place.hidden === 1 ? "name is" : "names are"} hidden at this zoom. Zoom in to see {place.hidden === 1 ? "it" : "them"}.</p>
            {/if}
          </div>
        {:else}
          <div class="tablewrap">
            <table class="tbl" data-testid="list">
              <thead><tr><th>Project</th><th>Kind</th><th>Status</th><th>Note</th><th>Sharing</th><th>Linked to</th></tr></thead>
              <tbody>
                {#each shown as p (p.name)}
                  <tr class:closed={isClosed(p)} data-testid="list-row">
                    <th scope="row"><button type="button" class="linkbtn" onclick={() => void openProject(p.name)}>{p.name}</button>{#if p.active}<span class="faint now">open now</span>{/if}</th>
                    <td>
                      <select class="input sm" aria-label="Kind of {p.name}" value={p.kind ?? ""} onchange={(e) => pickKind(p, e.currentTarget.value, "list", e.currentTarget)}>
                        <option value="">Not set yet</option>
                        {#each kindOptions(kinds, p.kind) as k (k)}<option value={k}>{k}</option>{/each}
                        <option value={ADD}>Add a kind…</option>
                      </select>
                      {#if adder?.where === "list" && adder.name === p.name}{@render kindAdder()}{/if}
                    </td>
                    <td>
                      <select class="input sm" aria-label="Status of {p.name}" value={p.status} onchange={(e) => void M.setFacts(p.name, { status: e.currentTarget.value as "active" | "closed" })}>
                        <option value="active">Active</option><option value="closed">Closed</option>
                      </select>
                    </td>
                    <td><input class="input sm" type="text" maxlength={NOTE_MAX} value={p.note} aria-label="Note for {p.name}" onchange={(e) => noteCommit(p, e.currentTarget.value)} /></td>
                    <td>{shareWords(p.share)}</td>
                    <td>
                      {linkedToWords(p)}{#if !linkedToWords(p)}<span class="faint">None</span>{/if}
                    </td>
                  </tr>
                {/each}
              </tbody>
            </table>
          </div>
        {/if}
      </div>

      <aside class="side" aria-label="Selected project" data-testid="side">
        {#if sel}
          <h2 data-testid="side-name">{sel.name}</h2>
          <div class="field">
            <label for="pm-kind">Kind</label>
            <select class="input" id="pm-kind" value={sel.kind ?? ""} onchange={(e) => pickKind(sel, e.currentTarget.value, "side", e.currentTarget)} data-testid="side-kind">
              <option value="">Not set yet</option>
              {#each kindOptions(kinds, sel.kind) as k (k)}<option value={k}>{k}</option>{/each}
              <option value={ADD}>Add a kind…</option>
            </select>
            {#if adder?.where === "side" && adder.name === sel.name}{@render kindAdder()}{/if}
          </div>
          <div class="field">
            <label for="pm-status">Status</label>
            <select class="input" id="pm-status" value={sel.status} onchange={(e) => void M.setFacts(sel.name, { status: e.currentTarget.value as "active" | "closed" })} data-testid="side-status">
              <option value="active">Active</option><option value="closed">Closed</option>
            </select>
            <p class="faint small">{isClosed(sel) ? "Closed projects stay on the map, keep their links, and are left out of the project list at the top. Reopen it any time." : "Closing a project only hides it from the project list at the top. Nothing is removed and its links keep working."}</p>
          </div>
          <div class="field">
            <label for="pm-note">Note</label>
            {#key sel.name}
              <textarea class="input" id="pm-note" rows="3" maxlength={NOTE_MAX} value={sel.note} onblur={(e) => noteCommit(sel, e.currentTarget.value)} data-testid="side-note"></textarea>
            {/key}
          </div>
          <div class="field">
            <span class="lab">Holds</span>
            <p class="small" data-testid="side-holds">{typeof sel.documents === "number" ? `${sel.documents.toLocaleString("en-US")} ${sel.documents === 1 ? "document" : "documents"} · ` : ""}last used {lastUsedWords(sel.last_used)}</p>
          </div>
          <div class="field">
            <span class="lab">Sharing</span>
            <p class="small" data-testid="side-share">{shareWords(sel.share)}</p>
            <button type="button" class="btn btn--sm btn--ghost" onclick={() => void changeSharing(sel.name)}>Change this in the project panel</button>
          </div>
          {#if netOn && hiddenLinkCount(sel, all, shownNames) > 0}
            <button type="button" class="hid side-hid" title="Show every project again" onclick={() => (M.filters = { ...NO_FILTER })} data-testid="hidden-links">{hiddenLinkNote(hiddenLinkCount(sel, all, shownNames))}</button>
          {/if}
          <div class="field">
            <span class="lab">Linked both ways</span>
            {#if sel.links.length}
              <ul class="links" data-testid="side-links">
                {#each sel.links as o (o)}
                  <li><span>{o}<span class="faint small" data-testid="uses-note">{usesNote(sel.name, o, "both")}</span>{#if notInUseNote(sel.name, o, all)}<span class="faint small off-note" data-testid="not-in-use">{notInUseNote(sel.name, o, all)}</span>{/if}</span> <button type="button" class="btn btn--sm btn--ghost" onclick={() => tryUnlink(sel.name, o)}>Remove link</button></li>
                {/each}
              </ul>
            {:else if !(sel.reads?.length || sel.read_by?.length)}<p class="faint small">None yet. Drag from the dot on a {netOn ? "project" : "card"} to another project, or choose one here.</p>
            {:else}<p class="faint small">None.</p>{/if}
            <span class="lab">Reads</span>
            {#if sel.reads?.length}
              <ul class="links" data-testid="side-reads">
                {#each sel.reads as o (o)}
                  <li><span>{o}<span class="faint small" data-testid="uses-note">{usesNote(sel.name, o, "one")}</span>{#if notInUseNote(sel.name, o, all)}<span class="faint small off-note" data-testid="not-in-use">{notInUseNote(sel.name, o, all)}</span>{/if}</span> <button type="button" class="btn btn--sm btn--ghost" aria-label="Remove: {readsLabel(sel.name, o)}" onclick={() => tryUnread(sel.name, o)}>Remove</button></li>
                {/each}
              </ul>
            {:else}<p class="faint small">None. Searches here do not look in any project through a one-way link.</p>{/if}
            <span class="lab">Read by</span>
            {#if sel.read_by?.length}
              <ul class="links" data-testid="side-read-by">
                {#each sel.read_by as o (o)}
                  <li><span>{o}<span class="faint small" data-testid="uses-note">{usesNote(o, sel.name, "one")}</span>{#if notInUseNote(sel.name, o, all)}<span class="faint small off-note" data-testid="not-in-use">{notInUseNote(sel.name, o, all)}</span>{/if}</span> <button type="button" class="btn btn--sm btn--ghost" aria-label="Remove: {readsLabel(o, sel.name)}" onclick={() => tryUnread(o, sel.name)}>Remove</button></li>
                {/each}
              </ul>
            {:else}<p class="faint small">None. Searches in these projects never look here through a one-way link.</p>{/if}
            {#if sel.broken?.length}
              <ul class="links" data-testid="side-broken">
                {#each sel.broken as b, ki (b.name + b.side + "#" + ki)}
                  <li><span class="faint small">{brokenWords(sel.name, b)}</span> <button type="button" class="btn btn--sm btn--ghost" onclick={() => (b.side === "reads" ? tryUnread(sel.name, b.name) : tryUnread(b.name, sel.name))}>Remove</button></li>
                {/each}
              </ul>
            {/if}
            {#if isWalled(sel)}
              <p class="faint small">{WALLED}, so it cannot be linked.</p>
            {:else if linkable(sel).length}
              <div class="row">
                <select class="input" aria-label="Link {sel.name} to" bind:value={linkPick} data-testid="side-link-pick">
                  <option value="">Link to…</option>
                  {#each linkable(sel) as o (o.name)}<option value={o.name}>{o.name}</option>{/each}
                </select>
                <button type="button" class="btn btn--sm" disabled={!linkPick} onclick={() => { tryLink(sel.name, linkPick); linkPick = ""; }}>Link</button>
              </div>
            {/if}
          </div>
          <button type="button" class="btn btn--primary" onclick={() => void openProject(sel.name)} data-testid="side-open">Open this project</button>
        {:else}
          <p class="faint">Select a project to see and change its details.</p>
        {/if}
      </aside>
    </div>
    {#if netOn}
      <div class="legend" data-testid="legend">
        <button type="button" class="btn btn--sm btn--ghost legend-toggle" aria-expanded={M.legendOpen} aria-controls="pm-legend-body" onclick={() => M.setLegend(!M.legendOpen)} data-testid="legend-toggle">{M.legendOpen ? "Hide legend" : "Show legend"}</button>
        {#if M.legendOpen}
          <div class="legend-body" id="pm-legend-body" data-testid="legend-body">
            <span class="it"><svg width="26" height="18" viewBox="0 0 34 20" aria-hidden="true"><circle cx="7" cy="10" r="3.5" class="lg-stroke" /><circle cx="23" cy="10" r="7.5" class="lg-stroke" /></svg>Size: documents</span>
            <span class="it"><svg width="26" height="18" viewBox="0 0 34 20" aria-hidden="true"><circle cx="9" cy="10" r="9" fill="url(#pm-halo)" /><circle cx="9" cy="10" r="4" class="lg-stroke" /><circle cx="27" cy="10" r="4" class="lg-stroke lg-faded" /></svg>Glow: used this week. Faded: idle 90 days+</span>
            <span class="it"><svg width="26" height="18" viewBox="0 0 34 20" aria-hidden="true"><line x1="2" y1="4" x2="32" y2="4" class="lg-line" stroke-width="1.4" /><line x1="2" y1="10" x2="32" y2="10" class="lg-line" stroke-width="2.6" /><line x1="2" y1="17" x2="32" y2="17" class="lg-line" stroke-width="4.2" /></svg>
              {#if usage.known}Thicker line: more searches in 30 days ({STEP_FROM[2]}, {STEP_FROM[3]}+ curves){:else}Line: thicker will mean more searches. None counted yet{/if}</span>
            <span class="it"><svg width="26" height="18" viewBox="0 0 34 20" aria-hidden="true"><line x1="2" y1="10" x2="24" y2="10" class="lg-line" stroke-width="1.8" /><path d="M32 10 L22 5.5 L24 10 L22 14.5 Z" class="lg-head" /></svg>Arrow: reads the other</span>
            <span class="it"><svg width="26" height="18" viewBox="0 0 34 20" aria-hidden="true"><circle cx="17" cy="10" r="5.5" class="lg-stroke" stroke-dasharray="3 3" /></svg>Dashed circle: closed</span>
            <span class="it"><svg width="26" height="18" viewBox="0 0 34 20" aria-hidden="true"><rect x="10" y="3" width="14" height="14" rx="4" fill="url(#pm-hatch)" class="lg-wall" stroke-dasharray="4 3" /></svg>Hatched box: not used by other projects</span>
            {#if inUse.length}
              <span class="kindkey" data-testid="legend-kinds">Colour:
                {#each inUse as k (k)}<span class="kk"><i style="background: {colourOf(k, colours)}"></i>{k}</span>{/each}
              </span>
            {/if}
          </div>
        {/if}
      </div>
    {/if}
  {/if}
</div>

<style>
  .pm { display: flex; flex-direction: column; height: 100%; min-height: 0; padding: 16px 20px 12px; gap: 8px; color: var(--text-0); }
  .head { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 14px; min-width: 0; }
  .head h1, .head .line { flex: none; white-space: nowrap; }
  h1 { font-size: var(--fs-16, 16px); margin: 0; font-weight: 600; }
  .line { margin: 0; color: var(--text-2); font-size: var(--fs-12); }
  .tools { display: flex; flex-wrap: wrap; align-items: center; justify-content: flex-end; gap: 6px; margin-left: auto; min-width: 0; font-size: var(--fs-12); }
  .tools > * { flex: none; }
  .tools label { white-space: nowrap; }
  .tools select.input { max-width: 132px; text-overflow: ellipsis; }
  .menuwrap { position: relative; }
  .menu { position: absolute; right: 0; top: 100%; z-index: 6; margin-top: 4px; min-width: 170px; padding: 4px; display: grid; gap: 2px; background: var(--bg-2); border: 1px solid var(--line-strong); border-radius: 8px; box-shadow: var(--shadow-2); }
  .menu .btn { justify-content: flex-start; white-space: nowrap; }
  .tools .input { width: auto; }
  .tools label { display: inline-flex; gap: 6px; align-items: center; color: var(--text-1); }
  .seg { display: inline-flex; border: 1px solid var(--line-strong); border-radius: 8px; overflow: hidden; }
  .seg .btn { border: 0; border-radius: 0; }
  .seg .btn.on { background: var(--accent-soft); color: var(--text-0); }
  .mine { position: relative; }
  .mine summary { cursor: pointer; color: var(--text-1); }
  .mine-body { position: absolute; right: 0; z-index: 5; margin-top: 6px; min-width: 300px; padding: 10px; display: grid; gap: 6px; background: var(--bg-2); border: 1px solid var(--line-strong); border-radius: 8px; box-shadow: var(--shadow-2); }
  .krow { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }
  .kname { flex: 1; overflow-wrap: anywhere; }
  .adder { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; margin-top: 6px; font-size: var(--fs-12); }
  .adder .input { flex: 1 1 140px; min-width: 0; }
  .maker { display: flex; flex-wrap: wrap; gap: 10px; align-items: end; padding: 10px 12px; border: 1px solid var(--accent-ring); border-radius: 8px; background: var(--accent-softer); font-size: var(--fs-12); }
  .maker label { display: grid; gap: 4px; color: var(--text-1); }
  .maker .note { flex-basis: 100%; }
  .note { margin: 0; padding: 6px 10px; border-radius: 8px; background: var(--warn-soft); color: var(--text-0); font-size: var(--fs-12); }
  .note.info { background: var(--accent-softer); }
  .ask { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; padding: 8px 12px; border: 1px solid var(--accent-ring); border-radius: 8px; background: var(--accent-softer); font-size: var(--fs-13); }
  .ask span { flex: 1 1 320px; overflow-wrap: anywhere; }
  .ask.pick { align-items: flex-start; flex-direction: column; }
  .ask .q { flex: 0 0 auto; font-weight: 600; }
  .choice { display: grid; gap: 2px; }
  .choice .btn { white-space: normal; text-align: left; height: auto; }
  .empty { margin: 0; color: var(--text-1); font-size: var(--fs-13); }
  .faint { color: var(--text-2); margin: 0; }
  .now { margin-left: 8px; }
  .small { font-size: var(--fs-12); }
  .pad { padding: 12px 0; }
  .body { flex: 1; min-height: 0; display: flex; gap: 12px; }
  .main { flex: 1; min-width: 0; min-height: 0; display: flex; }
  .vp { position: relative; flex: 1; min-height: 0; overflow: hidden; border: 1px solid var(--line); border-radius: 10px; background: var(--bg-1); cursor: grab; touch-action: none;
    background-image: radial-gradient(var(--line) 1px, transparent 1px); background-size: 24px 24px; }
  .world { position: absolute; left: 0; top: 0; transform-origin: 0 0; width: 0; height: 0; }
  .lines { position: absolute; left: 0; top: 0; width: 1px; height: 1px; overflow: visible; pointer-events: none; }
  .ln { stroke: var(--text-2); stroke-width: 2; }
  .ln.off { stroke-dasharray: 6 5; opacity: 0.55; }
  .ln.one { stroke: var(--text-1); }
  .arrow { fill: var(--text-2); }
  .tip { fill: var(--text-0); font-size: 12px; paint-order: stroke; stroke: var(--bg-1); stroke-width: 4px; pointer-events: none; }
  .ln.temp { stroke: var(--accent); stroke-dasharray: 6 4; }
  .hit { stroke: transparent; stroke-width: 16; pointer-events: stroke; cursor: pointer; }
  .hit:hover { stroke: var(--accent-soft); }
  .hit:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
  .group { position: absolute; border: 1px dashed var(--line-strong); border-radius: 12px; background: var(--accent-softer); }
  .ghead { display: flex; align-items: center; gap: 4px; padding: 4px 6px 4px 10px; cursor: move; border-radius: 12px 12px 0 0; color: var(--text-1); font-size: var(--fs-12); }
  .ghead:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
  .ghead input { flex: 1; min-width: 0; }
  .gname { flex: 1; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-weight: 600; }
  .gsize { position: absolute; right: 0; bottom: 0; width: 18px; height: 18px; cursor: nwse-resize; border-right: 2px solid var(--line-strong); border-bottom: 2px solid var(--line-strong); border-radius: 0 0 10px 0; }
  .card { position: absolute; box-sizing: border-box; display: grid; align-content: start; gap: 2px; padding: 10px 12px; border: 1px solid var(--line-strong); border-radius: 10px; background: var(--bg-2); box-shadow: var(--shadow-1); cursor: grab; user-select: none; overflow: visible; }
  .card:hover { border-color: var(--line-hover); }
  .card:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
  .card.sel { border-color: var(--accent); background: var(--bg-3); }
  .card.cur .cname::before { content: ""; display: inline-block; width: 7px; height: 7px; border-radius: 50%; background: var(--ok); margin-right: 6px; }
  .card.from { border-color: var(--accent); box-shadow: var(--glow-focus); }
  .card.closed { opacity: 0.6; border-style: dashed; }
  .card.walled { border-color: var(--warn); }
  .cname { font-weight: 600; font-size: var(--fs-13); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .ckind { color: var(--text-1); font-size: var(--fs-12); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .cmeta { color: var(--text-2); font-size: var(--fs-12); }
  .hid { justify-self: start; padding: 0; color: var(--accent); font-size: var(--fs-11); line-height: 1.25; text-align: left; text-decoration: underline; max-width: 100%; }
  .hid:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
  .wall { color: var(--warn); font-size: var(--fs-12); }
  .reopen { position: absolute; right: 8px; bottom: 6px; }
  .handle { position: absolute; right: -7px; top: 50%; width: 14px; height: 14px; margin-top: -7px; padding: 0; border-radius: 50%; border: 2px solid var(--accent); background: var(--bg-1); cursor: crosshair; }
  .handle:hover, .handle:focus-visible { background: var(--accent); }
  .side { width: 300px; flex: none; overflow: auto; padding: 12px 14px; border: 1px solid var(--line); border-radius: 10px; background: var(--bg-1); display: grid; align-content: start; gap: 12px; }
  .side h2 { margin: 0; font-size: var(--fs-14, 14px); overflow-wrap: anywhere; }
  .field { display: grid; gap: 4px; }
  .field label, .lab { color: var(--text-1); font-size: var(--fs-12); font-weight: 600; }
  .field p { margin: 0; overflow-wrap: anywhere; }
  .field textarea { resize: vertical; font-family: inherit; font-size: var(--fs-12); }
  .links { list-style: none; margin: 0; padding: 0; display: grid; gap: 4px; }
  .links li { display: flex; align-items: center; justify-content: space-between; gap: 6px; overflow-wrap: anywhere; }
  .off-note { display: block; }
  .row { display: flex; gap: 6px; }
  .row select { flex: 1; min-width: 0; }
  .tablewrap { flex: 1; overflow: auto; border: 1px solid var(--line); border-radius: 10px; }
  .tbl { width: 100%; border-collapse: collapse; font-size: var(--fs-12); }
  .tbl th, .tbl td { text-align: left; padding: 6px 10px; border-bottom: 1px solid var(--line); vertical-align: middle; }
  .tbl thead th { color: var(--text-2); font-weight: 600; position: sticky; top: 0; background: var(--bg-1); }
  .tbl tr.closed { opacity: 0.65; }
  .tbl input[type="text"] { width: 100%; min-width: 160px; }
  .tbl .input { width: auto; max-width: 100%; }
  .tbl input.input { width: 100%; }
  .linkbtn { background: none; border: 0; padding: 0; color: var(--accent); cursor: pointer; font: inherit; font-weight: 600; text-align: left; }
  .linkbtn:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
  /* cg355: Network. Existing tokens only; nothing moves, so reduced motion needs nothing more. */
  .main { flex-direction: column; gap: 8px; }
  .net { position: absolute; left: 0; top: 0; width: 1px; height: 1px; overflow: visible; pointer-events: none; }
  .group.netgroup { border: 1px solid var(--accent-ring); border-radius: 36px; background: var(--accent-softer); }
  .group.netgroup .ghead { position: absolute; left: calc(22px * var(--sf)); top: 0; height: 26px; margin-top: -13px; width: max-content; max-width: calc(100% / var(--sf) - 40px); padding: 0 6px 0 12px; border: 1px solid var(--accent-ring); border-radius: 999px; background: var(--bg-1); color: var(--accent-strong); transform: scale(var(--sf)); transform-origin: 0 50%; }
  .group.netgroup .ghead .btn { display: none; }
  .group.netgroup .ghead:hover .btn, .group.netgroup .ghead:focus-within .btn { display: inline-flex; }
  .group.netgroup .gsize { opacity: 0; }
  .group.netgroup:hover .gsize, .group.netgroup:focus-within .gsize { opacity: 1; }
  .group.netgroup .gsize { width: 18px; height: 18px; border-radius: 0 0 34px 0; border-color: var(--accent-ring); transform: scale(var(--sf)); transform-origin: 100% 100%; }
  .kindname { fill: var(--text-3); font-weight: 600; paint-order: stroke; stroke: var(--bg-1); stroke-width: 4px; stroke-linejoin: round; pointer-events: none; user-select: none; }
  .nl { stroke: var(--graph-edge-hover); pointer-events: none; }
  .nl.off { opacity: 0.5; }
  .nl.hot { stroke: var(--accent); }
  .nh { fill: var(--text-1); pointer-events: none; }
  .nh.hot { fill: var(--accent); }
  .ln-temp { stroke: var(--accent); pointer-events: none; }
  .halo { pointer-events: none; }
  .hatch { stroke: var(--warn); stroke-opacity: 0.22; stroke-width: 1.5; }
  .wallbox { stroke: var(--warn); pointer-events: none; }
  .pnode { pointer-events: all; cursor: grab; outline: none; }
  .pnode text, .pnode .grab, .pnode .dot { pointer-events: all; }
  .pnode.closed { opacity: 0.6; }
  .pnode.stale { opacity: 0.55; }
  .pnode.closed.stale { opacity: 0.42; }
  .pname.hover { font-weight: 700; pointer-events: none; }
  .pname { fill: var(--text-0); font-weight: 600; paint-order: stroke; stroke: var(--bg-1); stroke-width: 4px; stroke-linejoin: round; user-select: none; }
  .pcount { fill: var(--text-2); font-weight: 500; paint-order: stroke; stroke: var(--bg-1); stroke-width: 4px; stroke-linejoin: round; user-select: none; }
  .pnode.sel .pname { fill: var(--accent-strong); }
  .selring { stroke: var(--accent); }
  .focusring { stroke: transparent; }
  .pnode:focus-visible .focusring { stroke: var(--accent); stroke-dasharray: 3 3; }
  .pnode.from .dot { stroke: var(--accent); }
  .wallring { stroke: var(--warn); }
  .lock { stroke: var(--warn); }
  .lock rect { fill: var(--bg-1); }
  .now { fill: var(--ok); stroke: var(--bg-1); stroke-width: 1.4; }
  .handle { fill: var(--bg-1); stroke: var(--accent); cursor: crosshair; opacity: 0; pointer-events: all; }
  .pnode:hover .handle, .pnode.sel .handle, .pnode:focus-visible .handle, .pnode.from .handle { opacity: 1; }
  .handle:hover { fill: var(--accent); }
  .nettip { position: absolute; transform: translate(-50%, calc(-100% - 12px)); max-width: 80%; padding: 6px 10px; border: 1px solid var(--line-strong); border-radius: 8px; background: var(--bg-1); color: var(--text-0); font-size: var(--fs-12); font-weight: 600; white-space: nowrap; box-shadow: var(--shadow-2); pointer-events: none; z-index: 3; }
  .linkhint { position: absolute; left: 50%; top: 10px; transform: translateX(-50%); margin: 0; padding: 6px 12px; max-width: 90%; border: 1px solid var(--accent-ring); border-radius: 8px; background: var(--bg-1); color: var(--text-0); font-size: var(--fs-12); box-shadow: var(--shadow-2); pointer-events: none; z-index: 3; }
  .namehint { position: absolute; left: 10px; bottom: 8px; margin: 0; padding: 3px 8px; border-radius: 6px; background: var(--bg-2); color: var(--text-2); font-size: var(--fs-11); pointer-events: none; }
  .hid.side-hid { justify-self: start; }
  .legend { flex: none; display: flex; align-items: flex-start; gap: 4px 12px; border: 1px solid var(--line); border-radius: 10px; background: var(--bg-1); padding: 1px 10px 2px; font-size: var(--fs-11); color: var(--text-1); }
  .legend-toggle { flex: none; padding-left: 0; margin-left: -4px; white-space: nowrap; }
  .legend-body { flex: 1; min-width: 0; display: flex; flex-wrap: wrap; align-items: center; gap: 2px 16px; padding: 4px 0; }
  .legend .it { display: inline-flex; align-items: center; gap: 5px; line-height: 1.25; }
  .legend svg { flex: none; }
  .lg-stroke { fill: none; stroke: var(--text-2); stroke-width: 1.5; }
  .lg-faded { opacity: 0.45; }
  .lg-line { stroke: var(--graph-edge-hover); }
  .lg-head { fill: var(--text-1); }
  .lg-wall { stroke: var(--warn); stroke-width: 1.2; }
  .kindkey { display: inline-flex; flex-wrap: wrap; gap: 2px 14px; align-items: center; color: var(--text-2); }
  .kk { display: inline-flex; align-items: center; gap: 5px; color: var(--text-1); }
  .kk i { width: 9px; height: 9px; border-radius: 50%; display: inline-block; }
  .sr-only { position: absolute; width: 1px; height: 1px; overflow: hidden; clip: rect(0 0 0 0); white-space: nowrap; }
  @media (max-width: 900px) { .body { flex-direction: column; } .side { width: auto; max-height: 40%; } }
</style>
