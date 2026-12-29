// The 3D stack behind "Look inside". Draws only while it is on screen; the text and buttons are plain
// HTML and work without it. No wheel zoom and no vertical drag, so it never traps the page's scroll.
import * as T from "three";

const N = 6, W = 7.4, D = 4.6, GAP = 1.72;
const C = { cyan: 0x4de2ff, violet: 0xb9a3ff, green: 0x8fd18a, amber: 0xe6b85c, pink: 0xf09ad6, blue: 0x7fb4ff, red: 0xff9a8f, ink: 0x0d141d };
const PLATE = [0x7fb4ff, 0xb9a3ff, 0xe6b85c, 0x8fd18a, 0x4de2ff, 0xf2f6fb];

export function createStack(stage, labels, onPick) {
  const calm = matchMedia("(prefers-reduced-motion: reduce)").matches;
  const renderer = new T.WebGLRenderer({ antialias: true, alpha: true, powerPreference: "low-power" });
  renderer.setPixelRatio(Math.min(devicePixelRatio || 1, 2));
  renderer.domElement.setAttribute("aria-hidden", "true");
  stage.prepend(renderer.domElement);
  const scene = new T.Scene(), cam = new T.PerspectiveCamera(26, 1, 0.1, 100), root = new T.Group();
  scene.add(root, new T.HemisphereLight(0xcfe9ff, 0x0a1018, 1.5));
  const key = new T.DirectionalLight(0xffffff, 2.1); key.position.set(5, 11, 7); scene.add(key);
  const rim = new T.PointLight(C.cyan, 30, 24); rim.position.set(-6, 3, -5); scene.add(rim);

  // ---- helpers: every material belongs to a layer, so a layer can fade as one
  const groups = [], mats = Array.from({ length: N }, () => []);
  const keep = (i, m, o = 1) => { m.transparent = true; m.userData.o = o; mats[i].push(m); return m; };
  const solid = (i, color, o = 1, glow = 0.18) => keep(i, new T.MeshStandardMaterial({ color, roughness: 0.42, metalness: 0.08, emissive: color, emissiveIntensity: glow }), o);
  const add = (i, geo, mat, x = 0, y = 0, z = 0) => { const m = new T.Mesh(geo, mat); m.position.set(x, y, z); m.renderOrder = i * 10 + 3; groups[i].add(m); return m; };
  const box = (w, h, d, r = 0.05) => {
    const s = new T.Shape(), a = w / 2, b = d / 2; r = Math.min(r, a, b);
    s.moveTo(-a + r, -b); s.lineTo(a - r, -b); s.quadraticCurveTo(a, -b, a, -b + r); s.lineTo(a, b - r); s.quadraticCurveTo(a, b, a - r, b);
    s.lineTo(-a + r, b); s.quadraticCurveTo(-a, b, -a, b - r); s.lineTo(-a, -b + r); s.quadraticCurveTo(-a, -b, -a + r, -b);
    const g = new T.ExtrudeGeometry(s, { depth: h, bevelEnabled: false, curveSegments: 6 }); g.rotateX(-Math.PI / 2); return g;
  };
  const tex = (w, h, draw) => {
    const c = document.createElement("canvas"); c.width = w; c.height = h; draw(c.getContext("2d"), w, h);
    const t = new T.CanvasTexture(c); t.colorSpace = T.SRGBColorSpace; t.anisotropy = 8; return t;
  };
  const face = (i, w, d, draw, x, y, z, px = 220) => { // a flat picture lying on the plate
    const m = keep(i, new T.MeshBasicMaterial({ map: tex(Math.round(w * px), Math.round(d * px), draw), depthWrite: false }));
    const p = add(i, new T.PlaneGeometry(w, d), m, x, y, z); p.rotation.x = -Math.PI / 2; p.renderOrder = i * 10 + 5; return p;
  };
  const say = (i, text, x, z, size = 0.24, color = "#c9d5e4") => {
    const w = Math.max(1, text.length * size * 0.62);
    return face(i, w, size * 1.5, (g, a, b) => { g.font = `500 ${b * 0.62}px Geist, sans-serif`; g.fillStyle = color; g.textAlign = "center"; g.textBaseline = "middle"; g.fillText(text, a / 2, b / 2); }, x, 0.1, z);
  };
  const line = (i, pts, color, o = 0.6) => { const l = new T.Line(new T.BufferGeometry().setFromPoints(pts), keep(i, new T.LineBasicMaterial({ color }), o)); l.renderOrder = i * 10 + 2; groups[i].add(l); return l; };
  const hex = (n) => "#" + n.toString(16).padStart(6, "0");
  const moving = []; // (time, active layer) => void

  // ---- the plates
  const plates = [];
  for (let i = 0; i < N; i++) {
    const g = new T.Group(); groups.push(g); root.add(g);
    const m = keep(i, new T.MeshStandardMaterial({ color: 0x17222f, roughness: 0.28, metalness: 0.25, emissive: PLATE[i], emissiveIntensity: 0.04, depthWrite: false }), 0.8);
    const p = add(i, box(W, 0.13, D, 0.42), m, 0, -0.07, 0); p.renderOrder = i * 10; p.userData.layer = i; plates.push(p);
    const e = new T.LineSegments(new T.EdgesGeometry(p.geometry, 40), keep(i, new T.LineBasicMaterial({ color: PLATE[i] }), 0.7)); e.position.y = -0.07; e.renderOrder = i * 10 + 1; g.add(e);
  }

  // 1. files on the left, a call being recorded in the middle, other tools on the right
  [["PDF", C.red], ["XLSX", C.green], ["DOCX", C.blue], ["PPTX", C.amber]].forEach(([t, c], k) => {
    const x = -3.02 + (k % 2) * 1.16, z = k < 2 ? -1.05 : 0.55, g = new T.Group(); g.position.set(x, 0.08, z); g.rotation.y = ((k * 37) % 9 - 4) * 0.03; groups[0].add(g);
    const b = new T.Mesh(box(0.98, 0.08, 1.3, 0.09), solid(0, 0xe9eff7, 1, 0.05)); b.renderOrder = 3; g.add(b);
    const f = new T.Mesh(new T.PlaneGeometry(0.93, 1.25), keep(0, new T.MeshBasicMaterial({ map: tex(242, 325, (q) => {
      q.fillStyle = hex(c); q.beginPath(); q.roundRect(18, 20, 128, 60, 10); q.fill(); q.fillStyle = "#0b1119"; q.font = "700 35px Geist, sans-serif"; q.textBaseline = "middle"; q.textAlign = "center"; q.fillText(t, 82, 52);
      q.fillStyle = "#9fb0c4";
      if (t === "XLSX") for (let r = 0; r < 5; r++) for (let n = 0; n < 3; n++) q.fillRect(20 + n * 69, 112 + r * 38, 60, 26);
      else for (let r = 0; r < 6; r++) q.fillRect(20, 116 + r * 32, r % 3 === 2 ? 120 : 200, 12);
    }), depthWrite: false }))); f.rotation.x = -Math.PI / 2; f.position.y = 0.09; f.renderOrder = 5; g.add(f);
    moving.push((t2, a) => { g.position.y = 0.08 + (a === 0 ? 0.1 + Math.sin(t2 * 1.6 + k) * 0.07 : 0); });
  });
  add(0, box(2.1, 0.09, 2.9, 0.2), solid(0, 0x2a2036, 1, 0.12), 0.1, 0.02, -0.25);
  const mic = new T.Group(); mic.position.set(0.1, 0.12, -0.95); groups[0].add(mic);
  const micPart = (geo, m, y) => { const p = new T.Mesh(geo, m); p.position.y = y; p.renderOrder = 4; mic.add(p); return p; };
  micPart(new T.CylinderGeometry(0.34, 0.38, 0.08, 32), solid(0, 0x51627a), 0.04); micPart(new T.CylinderGeometry(0.05, 0.05, 0.4, 12), solid(0, 0x9fb0c4), 0.26); micPart(new T.CapsuleGeometry(0.2, 0.34, 8, 20), solid(0, C.pink, 1, 0.35), 0.75);
  const rec = add(0, new T.SphereGeometry(0.11, 18, 14), solid(0, 0xff4d4d, 1, 1.2), 0.86, 0.2, -1.36);
  moving.push((t) => { rec.scale.setScalar(calm ? 1 : 1 + 0.25 * Math.sin(t * 3)); });
  for (let k = 0; k < 13; k++) { // two voices
    const b = add(0, box(0.09, 0.34, 0.16, 0.03), solid(0, k % 5 < 3 ? C.pink : C.cyan, 1, 0.45), -0.74 + k * 0.14, 0.11, 0.62);
    moving.push((t, a) => { b.scale.y = 0.35 + Math.abs(Math.sin((calm ? 1 : t * 2.6) + k * 1.3)) * (a === 0 ? 1.9 : 1); });
  }
  [["Notion", 0xf2f6fb], ["Teams", C.violet], ["Otter", C.blue], ["Drive", C.green]].forEach(([t, c], k) => {
    const y = 0.04, b = add(0, box(1.72, 0.16, 0.56, 0.14), solid(0, 0x223042, 1, 0.1), 2.55, y, -1.42 + k * 0.72);
    const f = face(0, 1.6, 0.5, (q, w, h) => { q.fillStyle = hex(c); q.beginPath(); q.arc(44, h / 2, 15, 0, 7); q.fill(); q.fillStyle = "#f2f6fb"; q.font = `600 ${h * 0.5}px Geist, sans-serif`; q.textBaseline = "middle"; q.fillText(t, 78, h / 2 + 2); }, 2.55, y + 0.18, -1.42 + k * 0.72);
    moving.push((q, a) => { const up = a === 0 ? 0.06 + Math.sin(q * 1.8 + k * 0.9) * 0.05 : 0; b.position.y = y + up; f.position.y = y + 0.18 + up; });
  });
  say(0, "Files", -2.44, 1.75); say(0, "Calls", 0.1, 1.75); say(0, "Other tools", 2.55, 1.75);

  // 2. reading: a page on the left, passages in the middle, a table on the right
  add(1, box(1.7, 0.07, 2.7, 0.1), solid(1, 0xe9eff7, 1, 0.05), -2.45, 0.02, 0);
  face(1, 1.6, 2.6, (q, w, h) => { q.fillStyle = "#33465c"; q.fillRect(30, 36, 190, 22); for (let r = 0; r < 13; r++) { q.fillStyle = ["#b9a3ff", "#4de2ff", "#e6b85c"][Math.floor(r / 4.4)] + "aa"; q.fillRect(30, 90 + r * 35, r % 4 === 3 ? 170 : 290, 14); } }, -2.45, 0.1, 0);
  const scan = add(1, new T.BoxGeometry(1.75, 0.03, 0.05), solid(1, C.cyan, 1, 1.4), -2.45, 0.16, 0);
  moving.push((t, a) => { scan.position.z = Math.sin(t * 1.3) * 1.25; scan.visible = a === 1 || a < 0; });
  [C.violet, C.cyan, C.amber].forEach((c, r) => { for (let k = 0; k < 2; k++) { const m = add(1, box(0.86, 0.12, 0.62, 0.09), solid(1, c), -0.62 + k * 1.06, 0.03, -0.95 + r * 0.95); moving.push((t, a) => { m.position.y = 0.03 + (a === 1 ? Math.max(0, Math.sin(t * 1.8 - r - k * 0.5)) * 0.24 : 0); }); } });
  for (let r = 0; r < 5; r++) for (let k = 0; k < 3; k++) add(1, box(0.5, 0.08, 0.36, 0.04), solid(1, r === 0 ? C.green : 0x5d7389, 1, r === 0 ? 0.2 : 0.06), 1.75 + k * 0.58, 0.02, -0.98 + r * 0.46);
  say(1, "Passages", -0.09, 1.72); say(1, "Tables", 2.33, 1.72); say(1, "Page", -2.45, 1.72);

  // 3. memory: a running history along the back, three stores in front
  for (let k = 0; k < 13; k++) { const m = add(2, box(0.4, 0.2, 0.42, 0.06), solid(2, k % 4 === 0 ? C.amber : 0x6b7f95, 1, 0.12), -3 + k * 0.5, 0.02, -1.55); moving.push((t, a) => { m.scale.y = a === 2 ? 1 + 0.9 * Math.max(0, Math.sin(t * 2.4 - k * 0.5)) : 1; }); }
  [["Words", C.violet, -2.25], ["Meaning", C.cyan, 0], ["Tables", C.green, 2.25]].forEach(([t, c, x], s) => {
    for (let k = 0; k < 4; k++) { const m = add(2, new T.CylinderGeometry(0.72, 0.72, 0.13, 48), solid(2, c, 0.95, 0.16), x, 0.09 + k * 0.17, 0.3); moving.push((q, a) => { m.position.y = 0.09 + k * (a === 2 ? 0.2 + 0.03 * Math.sin(q * 2 + s) : 0.17); }); }
    say(2, t, x, 1.55);
  });
  say(2, "History", -2.55, -1.02, 0.2);

  // 4. graph
  const rnd = ((s) => () => (s = (s * 16807) % 2147483647) / 2147483647)(77), nodes = [];
  const kinds = [C.green, C.violet, C.blue, C.amber, C.pink];
  for (let k = 0; k < 30; k++) { let x, z, n = 0; do { x = (rnd() - 0.5) * 6.4; z = (rnd() - 0.5) * 3.7; } while (n++ < 60 && nodes.some((q) => Math.hypot(q.x - x, q.z - z) < 0.72)); nodes.push({ x, z, y: 0.24 + rnd() * 0.5, r: k < 4 ? 0.2 : 0.085 + rnd() * 0.06, c: kinds[k % 5] }); }
  const balls = nodes.map((n) => add(3, new T.SphereGeometry(n.r, 24, 18), solid(3, n.c, 1, 0.35), n.x, n.y, n.z));
  const near = (n) => nodes.map((q, j) => [Math.hypot(q.x - n.x, q.z - n.z), j]).sort((a, b) => a[0] - b[0]);
  const v = (n) => new T.Vector3(n.x, n.y, n.z);
  nodes.forEach((n, k) => near(n).slice(1, k < 4 ? 6 : 3).forEach(([, j]) => line(3, [v(n), v(nodes[j])], 0x8fb4c9, 0.45)));
  const walk = add(3, new T.SphereGeometry(0.1, 16, 12), solid(3, 0xffffff, 1, 1.6)), route = [0]; for (let k = 0; k < 7; k++) { const next = near(nodes[route[k]]).slice(1).find(([, j]) => !route.includes(j)); route.push(next[1]); }
  moving.push((t, a) => { walk.visible = a === 3; const p = (t * 0.9) % (route.length - 1), k = Math.floor(p); walk.position.lerpVectors(v(nodes[route[k]]), v(nodes[route[k + 1]]), p - k); balls.forEach((b, j) => b.scale.setScalar(a === 3 ? 1 + 0.18 * Math.max(0, Math.sin(t * 2 + j)) : 1)); });

  // 5. recall: three searches meet, then a ranked list
  [["Words", C.violet, -1.35], ["Meaning", C.cyan, 0], ["Links", C.green, 1.35]].forEach(([t, c, z], s) => {
    const curve = new T.CubicBezierCurve3(new T.Vector3(-2.3, 0.2, z), new T.Vector3(-0.9, 0.2, z), new T.Vector3(-0.9, 0.3, 0), new T.Vector3(0.35, 0.42, 0));
    add(4, new T.TubeGeometry(curve, 40, 0.045, 10), solid(4, c, 0.9, 0.35)); say(4, t, -2.85, z, 0.24, hex(c));
    for (let k = 0; k < 3; k++) { const b = add(4, new T.SphereGeometry(0.1, 14, 10), solid(4, c, 1, 0.9)); moving.push((q) => { const u = calm ? 0.2 + k * 0.3 : (q * 0.33 + k / 3 + s * 0.11) % 1; b.position.copy(curve.getPoint(u)); }); }
  });
  const ring = add(4, new T.TorusGeometry(0.42, 0.07, 16, 48), solid(4, 0xffffff, 1, 0.4), 0.5, 0.48, 0); ring.rotation.y = Math.PI / 2;
  for (let k = 0; k < 5; k++) { const w = 1.9 - k * 0.27, b = add(4, box(w, 0.15, 0.4, 0.07), solid(4, k === 0 ? C.cyan : 0x5f7d93, 1, k === 0 ? 0.55 : 0.1), 1.35 + w / 2, 0.02, -1.15 + k * 0.57); moving.push((t, a) => { b.position.y = 0.02 + (a === 4 && k === 0 ? 0.13 + Math.sin(t * 2.4) * 0.06 : 0); }); }

  // 6. the AI apps
  [["Chat", C.amber], ["Code", C.green], ["Terminal", C.blue], ["Agents", C.pink]].forEach(([t, c], k) => {
    const g = new T.Group(); g.position.set(-2.55 + k * 1.7, 0.04, 0.05); groups[5].add(g);
    const b = new T.Mesh(box(1.42, 0.22, 1.9, 0.2), solid(5, 0x223042, 1, 0.1)); b.renderOrder = 53; g.add(b);
    const f = new T.Mesh(new T.PlaneGeometry(1.36, 1.84), keep(5, new T.MeshBasicMaterial({ map: tex(300, 406, (q, w, h) => {
      q.fillStyle = hex(c); q.beginPath(); q.roundRect(34, 62, 232, 82, 26); q.fill(); q.beginPath(); q.moveTo(62, 138); q.lineTo(62, 176); q.lineTo(104, 138); q.fill();
      q.fillStyle = "#0b1119"; [0, 1, 2].forEach((n) => { q.beginPath(); q.arc(110 + n * 40, 103, 10, 0, 7); q.fill(); });
      q.fillStyle = "#ffffff1f"; q.beginPath(); q.roundRect(34, 200, 232, 58, 20); q.fill();
      q.fillStyle = "#f2f6fb"; q.font = "600 62px Geist, sans-serif"; q.textAlign = "center"; q.fillText(t, 150, 346);
    }), depthWrite: false }))); f.rotation.x = -Math.PI / 2; f.position.y = 0.23; f.renderOrder = 55; g.add(f);
    moving.push((q, a) => { g.position.y = 0.04 + (a === 5 ? 0.1 + Math.sin(q * 1.8 + k * 0.8) * 0.07 : 0); });
  });

  const ys = Array.from({ length: N }, (_, i) => (i - 2.5) * GAP), fade = Array(N).fill(1);
  // ---- what travels between the layers
  const dots = Array.from({ length: 14 }, (_, k) => { const m = new T.Mesh(new T.SphereGeometry(k % 3 ? 0.07 : 0.12, 14, 10), new T.MeshBasicMaterial({ color: k % 3 ? C.cyan : 0xffffff, transparent: true, depthTest: false })); m.renderOrder = 90; m.visible = false; root.add(m); return m; });
  let trip = null, bridge = 0, wantBridge = 0;
  // the bridge: an AI app carrying data from other tools down the outside of the stack
  const BN = 44, bridgeAt = (u, v3) => v3.set(W / 2 - 0.1 + Math.sin(u * Math.PI) * 1.15, ys[5] + 0.1 + (ys[0] - ys[5]) * u, 0.2);
  const tube = Array.from({ length: BN }, () => { const m = new T.Mesh(new T.SphereGeometry(0.035, 8, 6), new T.MeshBasicMaterial({ color: C.pink, transparent: true })); m.renderOrder = 80; root.add(m); return m; });
  const parcels = Array.from({ length: 4 }, () => { const m = new T.Mesh(box(0.26, 0.2, 0.26, 0.05), new T.MeshBasicMaterial({ color: 0xffd9f2, transparent: true })); m.renderOrder = 81; root.add(m); return m; });

  // ---- state
  let still = false, sway = 0;
  let active = -1, turn = -0.62, spin = 0, tilt = 0.5, drag = null, seen = false, raf = 0, clock = 0, last = 0, dist = 24;
  const wantY = (i) => (i - 2.5) * GAP + (active < 0 ? 0 : Math.sign(i - active) * 0.62);
  const corner = new T.Vector3();

  function place(dt) {
    const ease = calm ? 1 : 1 - Math.exp(-dt * 6);
    for (let i = 0; i < N; i++) {
      ys[i] += (wantY(i) - ys[i]) * ease; groups[i].position.y = ys[i];
      const f = active < 0 || active === i ? 1 : 0.3; fade[i] += (f - fade[i]) * ease;
      mats[i].forEach((m) => (m.opacity = m.userData.o * fade[i]));
    }
    root.rotation.y = turn + Math.sin(sway * 0.25) * 0.12;
    const lift = ys.reduce((a, y) => a + y, 0) / N - 0.55; // the middle of the open stack, a little high to clear the hint
    cam.position.set(0, Math.sin(tilt) * dist + lift, Math.cos(tilt) * dist); cam.lookAt(0, lift, 0);
  }
  function drawLabels() {
    const w = stage.clientWidth, h = stage.clientHeight; root.updateMatrixWorld(true); cam.updateMatrixWorld(true);
    labels.forEach((el, i) => {
      let best = null;
      for (const [x, z] of [[-W / 2, D / 2], [-W / 2, -D / 2], [W / 2, D / 2], [W / 2, -D / 2]]) { corner.set(x, 0, z).applyMatrix4(groups[i].matrixWorld).project(cam); if (!best || corner.x < best[0]) best = [corner.x, corner.y]; }
      const half = el.offsetWidth / 2, x = Math.max(half + 8, Math.min(w - half - 8, ((best[0] + 1) / 2) * w - half * 0.35)), y = ((1 - best[1]) / 2) * h;
      el.style.transform = `translate(${x - half}px, ${y - el.offsetHeight / 2}px)`;
    });
  }
  function frame(now) {
    raf = 0; const dt = Math.min(0.05, (now - last) / 1000 || 0.016); last = now; if (!calm) { clock += dt; if (!still && !drag && active < 0) sway += dt; }
    if (!drag && Math.abs(spin) > 0.0005) { turn += spin; spin *= 0.93; }
    place(dt); moving.forEach((f) => f(clock, active));
    bridge += (wantBridge - bridge) * (calm ? 1 : 1 - Math.exp(-dt * 5));
    tube.forEach((m, k) => { bridgeAt(k / (BN - 1), m.position); m.material.opacity = 0.16 + bridge * 0.84; m.scale.setScalar(1 + bridge * 0.7); });
    parcels.forEach((m, k) => { bridgeAt(calm ? (k + 0.5) / 4 : (clock * 0.22 + k / 4) % 1, m.position); m.material.opacity = bridge; m.visible = bridge > 0.02; });
    if (trip) {
      trip.t += dt / 1.15;
      dots.forEach((d, k) => { const u = Math.min(1, Math.max(0, trip.t * 1.5 - k * 0.035)), e = u * u * (3 - 2 * u), a = k * 2.4; d.visible = u > 0 && u < 1; const s = 0.3 + Math.sin(u * Math.PI) * 0.75; d.position.set(Math.cos(a) * s, ys[trip.a] + (ys[trip.b] - ys[trip.a]) * e + 0.25, Math.sin(a) * s); });
      if (trip.t >= 1) { trip = null; dots.forEach((d) => (d.visible = false)); }
    }
    renderer.render(scene, cam); drawLabels(); if (seen && !document.hidden && !calm) ask();
  }
  const ask = () => { if (!raf) raf = requestAnimationFrame(frame); };
  function size() {
    const w = stage.clientWidth, h = stage.clientHeight; if (!w || !h) return; renderer.setSize(w, h, false); cam.aspect = w / h;
    dist = Math.max(30, 22.5 / Math.min(1, cam.aspect * 1.02)) ; cam.updateProjectionMatrix(); ask();
  }
  new ResizeObserver(size).observe(stage);
  new IntersectionObserver(([e]) => { seen = e.isIntersecting; if (seen) { last = performance.now(); ask(); } }, { rootMargin: "80px" }).observe(stage);
  document.addEventListener("visibilitychange", () => { if (!document.hidden && seen) { last = performance.now(); ask(); } });

  // the slow sway stops while someone is pointing at or tabbing through the stack
  for (const [on, off] of [["pointerenter", "pointerleave"], ["focusin", "focusout"]]) { stage.addEventListener(on, () => { still = true; }); stage.addEventListener(off, () => { still = false; }); }

  // ---- drag sideways to turn, tap a layer to open it
  const ray = new T.Raycaster(), at = new T.Vector2();
  const hit = (e) => { const r = renderer.domElement.getBoundingClientRect(); at.set(((e.clientX - r.left) / r.width) * 2 - 1, 1 - ((e.clientY - r.top) / r.height) * 2); ray.setFromCamera(at, cam); return ray.intersectObjects(plates)[0]?.object.userData.layer ?? -1; };
  const el = renderer.domElement;
  el.addEventListener("pointerdown", (e) => { drag = { x: e.clientX, from: e.clientX, y: e.clientY }; spin = 0; el.setPointerCapture(e.pointerId); });
  el.addEventListener("pointermove", (e) => { if (!drag) { el.style.cursor = hit(e) >= 0 ? "pointer" : "grab"; return; } const dx = e.clientX - drag.x; drag.x = e.clientX; turn += dx * 0.008; spin = dx * 0.003; el.style.cursor = "grabbing"; ask(); });
  el.addEventListener("pointerup", (e) => { const tap = drag && Math.hypot(e.clientX - drag.from, e.clientY - drag.y) < 6; drag = null; if (tap) { const i = hit(e); if (i >= 0) onPick(i); } ask(); });
  el.addEventListener("pointercancel", () => { drag = null; });
  size();
  return {
    show(i, over = 0) { wantBridge = over; if (i !== active && active >= 0 && i >= 0 && !calm && over < 1) trip = { a: active, b: i, t: 0 }; active = i; ask(); },
    turnBy(a) { if (calm) turn += a; else spin = a * 0.07; ask(); },
  };
}
