// The world's atmosphere, on a 2D canvas BEHIND the WebGL graph: backdrop gradient, grid, the
// signature ambient (Forerunner scan · Matrix rain · Westeros embers · Beach shimmer) and the
// calming falling layer (data-fall · snow · motes). Ported from the original viewer's drawBackdrop
// family, re-tuned for sigma: everything is deterministic per index (hash noise, no Math.random),
// so a paused frame is exactly reproducible — reduced motion draws ONE static frame.
//
// Budget: ≤ ~2 ms/frame. Matrix rain draws pre-rendered glyph sprites (drawImage, not fillText),
// the loop runs at 30 fps, stops when the tab is hidden, and never runs with motion off.

import { hexA, rgba, rgb, type World } from "../worlds";

const GLYPHS = "ｱｲｳｴｵｶｷｸｹｺｻｼｽｾｿﾊﾋﾌﾍﾎﾏﾐﾑﾒﾓ0123456789Z:=*+<>";
const frac = (v: number) => v - Math.floor(v);
const hash = (i: number, k: number) => frac(Math.sin(i * k) * 43758.5453);

export interface AmbientStats {
  world: string;
  frames: number;
  /** mean draw time over the last ~60 frames (ms) */
  ms: number;
  /** worst frame over the same window */
  maxMs: number;
  running: boolean;
}

export class AmbientLayer {
  private ctx: CanvasRenderingContext2D;
  private w = 0;
  private h = 0;
  private dpr = 1;
  private world: World;
  private raf = 0;
  private last = 0;
  private t0 = performance.now();
  private running = false;
  private glyphs: HTMLCanvasElement[] = [];
  private glyphsHead: HTMLCanvasElement[] = [];
  private glow: HTMLCanvasElement | null = null;
  private base: HTMLCanvasElement | null = null;
  private baseFor = "";
  /** hex-lattice vertices (x, y pairs) — the scan lights them */
  private lattice: number[] = [];
  private times: number[] = [];
  private frames = 0;
  private onVis = () => {
    if (document.hidden) this.pause();
    else if (this.wantRun) this.play();
  };
  private wantRun = false;

  constructor(private canvas: HTMLCanvasElement, world: World) {
    this.ctx = canvas.getContext("2d", { alpha: false })!;
    this.world = world;
    document.addEventListener("visibilitychange", this.onVis);
    this.buildGlyphs();
  }

  setWorld(w: World) {
    const was = this.world.id;
    this.world = w;
    if (was !== w.id) {
      this.buildGlyphs();
      this.baseFor = "";
    }
    this.drawFrame(this.now());
  }

  /** the pane's size changed */
  resize(width: number, height: number) {
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    this.w = width;
    this.h = height;
    this.dpr = dpr;
    this.canvas.width = Math.max(1, Math.round(width * dpr));
    this.canvas.height = Math.max(1, Math.round(height * dpr));
    this.canvas.style.width = width + "px";
    this.canvas.style.height = height + "px";
    this.baseFor = "";
    this.drawFrame(this.now());
  }

  /** start or stop the animation (motion off → one static frame) */
  setMotion(on: boolean) {
    this.wantRun = on && this.world.ambient !== "none";
    if (this.wantRun && !document.hidden) this.play();
    else {
      this.pause();
      this.drawFrame(this.now());
    }
  }

  stats(): AmbientStats {
    const n = this.times.length || 1;
    return {
      world: this.world.id,
      frames: this.frames,
      ms: Math.round((this.times.reduce((a, b) => a + b, 0) / n) * 100) / 100,
      maxMs: Math.round(Math.max(0, ...this.times) * 100) / 100,
      running: this.running,
    };
  }

  destroy() {
    this.pause();
    document.removeEventListener("visibilitychange", this.onVis);
  }

  private now() {
    return (performance.now() - this.t0) / 1000;
  }

  private play() {
    if (this.running) return;
    this.running = true;
    const tick = (ts: number) => {
      if (!this.running) return;
      this.raf = requestAnimationFrame(tick);
      if (ts - this.last < 32) return; // ~30 fps is plenty for atmosphere
      this.last = ts;
      const a = performance.now();
      this.drawFrame(this.now());
      const d = performance.now() - a;
      this.times.push(d);
      if (this.times.length > 60) this.times.shift();
      this.frames++;
    };
    this.raf = requestAnimationFrame(tick);
  }

  private pause() {
    this.running = false;
    if (this.raf) cancelAnimationFrame(this.raf);
    this.raf = 0;
  }

  private buildGlyphs() {
    this.glyphs = [];
    this.glyphsHead = [];
    this.glow = null;
    const P = this.world;
    if (P.ambient === "rain") {
      const make = (ch: string, color: string, blur: number) => {
        const c = document.createElement("canvas");
        c.width = c.height = 32;
        const x = c.getContext("2d")!;
        x.font = `20px ${'ui-monospace, "SF Mono", Menlo, monospace'}`;
        x.textAlign = "center";
        x.textBaseline = "middle";
        x.fillStyle = color;
        if (blur) {
          x.shadowColor = rgb(P.accent);
          x.shadowBlur = blur;
        }
        x.fillText(ch, 16, 17);
        return c;
      };
      for (const ch of GLYPHS) {
        this.glyphs.push(make(ch, rgb(P.accent), 0));
        // the lead glyph: pale, with a green glow — the head of every stream
        this.glyphsHead.push(make(ch, rgb(P.sel), 7));
      }
    }
    // a soft round glow sprite (embers, motes, data-streak heads) — drawImage beats a gradient per particle
    const col = P.ambient === "embers" ? P.sel : P.accentSoft;
    const c = document.createElement("canvas");
    c.width = c.height = 32;
    const x = c.getContext("2d")!;
    const g = x.createRadialGradient(16, 16, 0, 16, 16, 16);
    g.addColorStop(0, rgba(col, 1));
    g.addColorStop(0.35, rgba(col, 0.35));
    g.addColorStop(1, rgba(col, 0));
    x.fillStyle = g;
    x.fillRect(0, 0, 32, 32);
    this.glow = c;
  }

  /** The still part of a world — backdrop, grid, vignette, horizon glow — painted once per size. */
  private buildBase() {
    const { w: W, h: H, dpr, world: P } = this;
    if (!W || !H) return;
    const c = this.base ?? document.createElement("canvas");
    c.width = Math.round(W * dpr);
    c.height = Math.round(H * dpr);
    const ctx = c.getContext("2d")!;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    if (P.bgMode === "linear") {
      const lg = ctx.createLinearGradient(0, 0, 0, H);
      lg.addColorStop(0, P.bg0);
      lg.addColorStop(0.55, P.bg0);
      lg.addColorStop(1, P.bg1);
      ctx.fillStyle = lg;
    } else {
      const g = ctx.createRadialGradient(W / 2, H * 0.46, 60, W / 2, H * 0.5, Math.max(W, H) * 0.75);
      g.addColorStop(0, P.bg0);
      g.addColorStop(1, P.bg1);
      ctx.fillStyle = g;
    }
    ctx.fillRect(0, 0, W, H);
    this.grid(ctx);
    if (P.id === "beach") {
      // the dusk: a low sun on the horizon, warm light spilling up the sky
      const sy = H * 0.8;
      const sun = ctx.createRadialGradient(W * 0.5, sy, 0, W * 0.5, sy, Math.max(W, H) * 0.55);
      sun.addColorStop(0, rgba(P.accentSoft, 0.42));
      sun.addColorStop(0.25, rgba(P.accent, 0.2));
      sun.addColorStop(1, rgba(P.accent, 0));
      ctx.fillStyle = sun;
      ctx.fillRect(0, 0, W, H);
      const disc = ctx.createRadialGradient(W * 0.5, sy, 0, W * 0.5, sy, 70);
      disc.addColorStop(0, rgba(P.sel, 0.5));
      disc.addColorStop(1, rgba(P.sel, 0));
      ctx.fillStyle = disc;
      ctx.fillRect(W * 0.5 - 70, sy - 70, 140, 140);
      // the sea below the horizon, a shade darker
      const sea = ctx.createLinearGradient(0, sy, 0, H);
      sea.addColorStop(0, rgba([0, 0, 0], 0));
      sea.addColorStop(1, rgba([0, 0, 0], 0.28));
      ctx.fillStyle = sea;
      ctx.fillRect(0, sy, W, H - sy);
    }
    if (P.id === "westeros") {
      // hearth-light from below
      const hg = ctx.createRadialGradient(W * 0.5, H * 1.05, 0, W * 0.5, H * 1.05, H * 0.9);
      hg.addColorStop(0, rgba(P.sel, 0.16));
      hg.addColorStop(1, rgba(P.sel, 0));
      ctx.fillStyle = hg;
      ctx.fillRect(0, 0, W, H);
    }
    if (P.id === "forerunner") this.hudFrame(ctx);
    if (P.grid === "speckle") this.vignette(ctx, 0.42);
    else if (P.id === "matrix") this.vignette(ctx, 0.5);
    else if (P.bgMode === "linear") this.vignette(ctx, 0.14);
    else if (P.ambient !== "none") this.vignette(ctx, 0.3);
    this.base = c;
  }

  /** one frame at time t (seconds) */
  drawFrame(t: number) {
    const { ctx, w: W, h: H, world: P } = this;
    if (!W || !H) return;
    if (!this.base || this.base.width !== Math.round(W * this.dpr) || this.baseFor !== P.id) {
      this.buildBase();
      this.baseFor = P.id;
    }
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    if (this.base) ctx.drawImage(this.base, 0, 0);
    ctx.setTransform(this.dpr, 0, 0, this.dpr, 0, 0);
    // A static frame (reduced motion / motion off) still shows the world's atmosphere, frozen.
    const tt = this.running ? t : 11.3;
    if (P.ambient === "rain") this.rain(tt);
    else if (P.ambient === "embers") this.embers(tt);
    else if (P.ambient === "shimmer") this.shimmer(tt);
    if (P.fall === "snow") this.snow(tt);
    else if (P.fall === "dataFall") this.dataFall(tt);
    else if (P.fall === "motes") this.motes(tt);
    if (P.ambient === "scan") this.scan(tt);
  }

  private grid(ctx: CanvasRenderingContext2D) {
    const { w: W, h: H, world: P } = this;
    const gap = 46;
    this.lattice = [];
    if (P.grid === "columns") {
      ctx.strokeStyle = rgba(P.accent, 0.04);
      ctx.lineWidth = 1;
      ctx.beginPath();
      for (let x = 9; x < W; x += 18) {
        ctx.moveTo(Math.round(x) + 0.5, 0);
        ctx.lineTo(Math.round(x) + 0.5, H);
      }
      ctx.stroke();
      return;
    }
    if (P.grid === "speckle") {
      for (let x = 0; x < W; x += gap)
        for (let y = 0; y < H; y += gap) {
          const h = frac(Math.sin(x * 12.9898 + y * 78.233) * 43758.5453);
          if (h < 0.5) continue;
          ctx.fillStyle = rgba(P.accent, 0.04 + h * 0.05);
          ctx.fillRect(x + (frac(h * 7) - 0.5) * gap * 0.4, y + (frac(h * 13) - 0.5) * gap * 0.4, 1.4, 1.4);
        }
      return;
    }
    if (P.grid === "hexdot") {
      // a real hex lattice: faint cell edges, brighter vertices (the scan lights them as it passes)
      const R = 26;
      const hw = Math.sqrt(3) * R;
      ctx.strokeStyle = rgba(P.accent, 0.055);
      ctx.lineWidth = 1;
      ctx.beginPath();
      for (let row = 0, y = 0; y < H + R * 2; row++, y += R * 1.5) {
        for (let x = row % 2 ? hw / 2 : 0; x < W + hw; x += hw) {
          for (let i = 0; i < 6; i++) {
            const a0 = Math.PI / 6 + (i * Math.PI) / 3;
            const a1 = a0 + Math.PI / 3;
            if (i > 2) continue; // each edge once (neighbours draw the rest)
            ctx.moveTo(x + Math.cos(a0) * R, y + Math.sin(a0) * R);
            ctx.lineTo(x + Math.cos(a1) * R, y + Math.sin(a1) * R);
          }
          this.lattice.push(x, y);
        }
      }
      ctx.stroke();
      ctx.fillStyle = rgba(P.accent, 0.16);
      for (let i = 0; i < this.lattice.length; i += 2) ctx.fillRect(this.lattice[i] - 0.75, this.lattice[i + 1] - 0.75, 1.5, 1.5);
      return;
    }
    if (P.grid === "softdot") {
      ctx.fillStyle = rgba(P.accentSoft, 0.07);
      for (let x = 0; x < W * 1.01; x += gap) for (let y = 0; y < H * 0.78; y += gap) ctx.fillRect(x, y, 1.8, 1.8);
    }
  }

  /** Forerunner: HUD corner brackets and a faint range ring around the centre */
  private hudFrame(ctx: CanvasRenderingContext2D) {
    const { w: W, h: H, world: P } = this;
    ctx.strokeStyle = rgba(P.accent, 0.28);
    ctx.lineWidth = 1.2;
    const m = 18;
    const L = 26;
    ctx.beginPath();
    for (const [x, y, sx, sy] of [[m, m, 1, 1], [W - m, m, -1, 1], [m, H - m, 1, -1], [W - m, H - m, -1, -1]]) {
      ctx.moveTo(x, y + sy * L);
      ctx.lineTo(x, y);
      ctx.lineTo(x + sx * L, y);
    }
    ctx.stroke();
    const r = Math.min(W, H) * 0.42;
    ctx.strokeStyle = rgba(P.accent, 0.06);
    ctx.setLineDash([2, 6]);
    ctx.beginPath();
    ctx.arc(W / 2, H / 2, r, 0, Math.PI * 2);
    ctx.stroke();
    ctx.setLineDash([]);
    // range ticks on the ring
    ctx.strokeStyle = rgba(P.accent, 0.14);
    ctx.beginPath();
    for (let i = 0; i < 48; i++) {
      const a = (i / 48) * Math.PI * 2;
      const k = i % 4 === 0 ? 9 : 4;
      ctx.moveTo(W / 2 + Math.cos(a) * r, H / 2 + Math.sin(a) * r);
      ctx.lineTo(W / 2 + Math.cos(a) * (r + k), H / 2 + Math.sin(a) * (r + k));
    }
    ctx.stroke();
  }

  private vignette(ctx: CanvasRenderingContext2D, a: number) {
    const { w: W, h: H } = this;
    const vg = ctx.createRadialGradient(W / 2, H * 0.5, Math.min(W, H) * 0.28, W / 2, H * 0.5, Math.max(W, H) * 0.72);
    vg.addColorStop(0, rgba([0, 0, 0], 0));
    vg.addColorStop(1, rgba([0, 0, 0], a));
    ctx.fillStyle = vg;
    ctx.fillRect(0, 0, W, H);
  }

  private rain(t: number) {
    const { ctx, w: W, h: H } = this;
    const step = 18;
    const cell = 17;
    const cols = Math.ceil(W / step) + 1;
    const n = this.glyphs.length;
    if (!n) return;
    for (let c = 0; c < cols; c++) {
      const seed = hash(c + 1, 12.9898);
      const seed2 = hash(c + 1, 78.233);
      // every ~2.6 s a few columns burst: faster, longer, brighter
      const epoch = Math.floor(t / 2.6 + seed * 7);
      const burst = hash(epoch * 31 + c, 7.77) > 0.93;
      const speed = (48 + seed * 96) * (burst ? 2.1 : 1);
      const len = 9 + Math.floor(seed2 * 15) + (burst ? 10 : 0);
      const cycle = H + len * cell + 80 + seed2 * H * 0.6;
      const head = ((t * speed + seed * cycle * 3) % cycle) - 20;
      const x = c * step + step / 2 - 8;
      for (let k = len - 1; k >= 0; k--) {
        const y = head - k * cell;
        if (y < -cell || y > H + cell) continue;
        const fade = 1 - k / len;
        const gi = (((Math.floor(t * (k === 0 ? 14 : 5) + c * 5 + k * 3)) % n) + n) % n;
        if (k === 0) {
          ctx.globalAlpha = burst ? 1 : 0.8;
          ctx.drawImage(this.glyphsHead[gi], x - 1, y - 9, 18, 18);
        } else {
          ctx.globalAlpha = (burst ? 0.5 : 0.3) * fade * fade + 0.03;
          ctx.drawImage(this.glyphs[gi], x, y - 8, 16, 16);
        }
      }
    }
    ctx.globalAlpha = 1;
  }

  private embers(t: number) {
    const { ctx, w: W, h: H, world: P } = this;
    const glow = this.glow;
    if (!glow) return;
    for (let i = 0; i < 60; i++) {
      const s1 = hash(i + 1, 12.9898);
      const s2 = frac(Math.sin((i + 1) * 78.233) * 12543.987);
      const p = frac(t * (0.03 + s1 * 0.035) + s2);
      const y = H + 10 - p * H * 1.05;
      const x = s1 * W + Math.sin(t * (0.5 + s2) + i * 2.1) * (18 + s2 * 22) + p * 40 * (s2 - 0.5);
      const flick = 0.75 + 0.25 * Math.sin(t * (7 + s1 * 6) + i);
      const a = Math.sin(p * Math.PI) ** 0.7 * (0.45 + s1 * 0.5) * flick;
      if (a <= 0.01) continue;
      const r = 5 + s2 * 7;
      ctx.globalAlpha = Math.min(1, a * 0.9);
      ctx.drawImage(glow, x - r, y - r, r * 2, r * 2);
      ctx.globalAlpha = Math.min(1, a * 1.8);
      ctx.fillStyle = rgba(P.accentSoft, 1);
      ctx.fillRect(x - 0.9, y - 0.9, 1.8, 1.8);
    }
    ctx.globalAlpha = 1;
  }

  private shimmer(t: number) {
    const { ctx, w: W, h: H, world: P } = this;
    const hy = H * 0.8; // the horizon (the sun sits on it)
    const cy = hy + 6 + Math.sin(t * 0.25) * 6;
    ctx.save();
    ctx.globalCompositeOperation = "lighter";
    const band = 60;
    const g = ctx.createLinearGradient(0, cy - band, 0, cy + band);
    g.addColorStop(0, rgba(P.accentSoft, 0));
    g.addColorStop(0.5, rgba(P.accentSoft, 0.12 + 0.03 * Math.sin(t * 0.8)));
    g.addColorStop(1, rgba(P.accentSoft, 0));
    ctx.fillStyle = g;
    ctx.fillRect(0, cy - band, W, band * 2);
    // the sun's path on the water: glints that narrow toward the horizon and twinkle
    for (let i = 0; i < 80; i++) {
      const s = hash(i + 1, 91.7);
      const d = hash(i + 1, 7.3); // depth below the horizon (0 near, 1 far)
      const y = hy + 4 + d * d * (H - hy - 4);
      const spread = 40 + d * W * 0.34;
      const x = W / 2 + (s - 0.5) * 2 * spread + Math.sin(t * (0.6 + s) + i) * 8;
      const a = (0.12 + 0.28 * (0.5 + 0.5 * Math.sin(t * (1.6 + s * 2) + i * 2.2))) * (1 - d * 0.5) * (1 - Math.abs(s - 0.5) * 1.2);
      if (a <= 0.01) continue;
      ctx.fillStyle = rgba(i % 3 ? P.accentSoft : P.sel, a);
      ctx.fillRect(x, y, 6 + (1 - Math.abs(s - 0.5)) * 22 * (0.4 + d), 1.2);
    }
    // a slow band of light drifting across the sky
    const sx = frac(t * 0.012) * (W + 600) - 300;
    const sg = ctx.createLinearGradient(sx - 300, 0, sx + 300, 0);
    sg.addColorStop(0, rgba(P.accentSoft, 0));
    sg.addColorStop(0.5, rgba(P.accentSoft, 0.035));
    sg.addColorStop(1, rgba(P.accentSoft, 0));
    ctx.fillStyle = sg;
    ctx.fillRect(sx - 300, 0, 600, hy);
    ctx.restore();
  }

  private scan(t: number) {
    const { ctx, w: W, h: H, world: P } = this;
    const period = 6.5;
    const y = ((t % period) / period) * (H + 160) - 80;
    ctx.save();
    ctx.globalCompositeOperation = "lighter";
    const g = ctx.createLinearGradient(0, y - 120, 0, y + 4);
    g.addColorStop(0, rgba(P.accent, 0));
    g.addColorStop(1, rgba(P.accent, 0.13));
    ctx.fillStyle = g;
    ctx.fillRect(0, y - 120, W, 124);
    const lg = ctx.createLinearGradient(0, 0, W, 0);
    lg.addColorStop(0, rgba(P.accentSoft, 0.05));
    lg.addColorStop(0.5, rgba(P.accentSoft, 0.55));
    lg.addColorStop(1, rgba(P.accentSoft, 0.05));
    ctx.fillStyle = lg;
    ctx.fillRect(0, y, W, 1.2);
    // the lattice lights up as the sweep passes over it
    const L = this.lattice;
    for (let i = 0; i < L.length; i += 2) {
      const d = y - L[i + 1];
      if (d < -4 || d > 140) continue;
      const a = d < 0 ? 0.6 : 0.6 * (1 - d / 140);
      ctx.fillStyle = rgba(P.accentSoft, a);
      ctx.fillRect(L[i] - 1, L[i + 1] - 1, 2, 2);
    }
    ctx.restore();
  }

  private snow(t: number) {
    const { ctx, w: W, h: H, world: P } = this;
    ctx.fillStyle = rgb(P.aqua);
    for (let i = 0; i < 90; i++) {
      const s1 = hash(i + 1, 12.9898);
      const s2 = frac(Math.sin((i + 1) * 4.1414) * 24634.633);
      const near = s1 > 0.8; // a few big, close flakes
      const p = frac(t * (0.018 + s1 * 0.03) + s2);
      const y = p * (H + 24) - 12;
      const x = s2 * W + Math.sin(t * (0.2 + s1 * 0.2) + i * 1.7) * (14 + s1 * 18);
      const a = (0.16 + s1 * 0.34) * Math.min(1, Math.sin(p * Math.PI) * 3);
      if (a <= 0.01) continue;
      ctx.globalAlpha = a;
      ctx.beginPath();
      ctx.arc(x, y, near ? 1.8 + s2 : 0.8 + s1 * 1.1, 0, 7);
      ctx.fill();
    }
    ctx.globalAlpha = 1;
  }

  private dataFall(t: number) {
    const { ctx, w: W, h: H, world: P } = this;
    const glow = this.glow;
    for (let i = 0; i < 28; i++) {
      const s1 = hash(i + 1, 91.17);
      const s2 = frac(Math.sin((i + 1) * 33.7) * 9187.42);
      const speed = 70 + s1 * 120;
      const len = 24 + Math.floor(s2 * 46);
      const x = Math.round(s1 * W) + 0.5;
      const head = ((t * speed + s2 * H * 2) % (H + len + 40)) - 20;
      const g = ctx.createLinearGradient(0, head - len, 0, head);
      g.addColorStop(0, rgba(P.accent, 0));
      g.addColorStop(1, rgba(P.accent, 0.32));
      ctx.strokeStyle = g;
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(x, head - len);
      ctx.lineTo(x, head);
      ctx.stroke();
      if (glow) {
        ctx.globalAlpha = 0.5;
        ctx.drawImage(glow, x - 5, head - 5, 10, 10);
        ctx.globalAlpha = 1;
      }
    }
  }

  private motes(t: number) {
    const { ctx, w: W, h: H } = this;
    const glow = this.glow;
    if (!glow) return;
    for (let i = 0; i < 40; i++) {
      const s1 = hash(i + 1, 12.9898);
      const s2 = frac(Math.sin((i + 1) * 63.71) * 20218.51);
      // motes rise gently, like warm air over water
      const p = frac(t * (0.014 + s1 * 0.02) + s2);
      const y = H * 0.85 - p * H * 0.9;
      const x = s2 * W + Math.sin(t * (0.16 + s1 * 0.12) + i * 2.3) * 30;
      const tw = 0.6 + 0.4 * Math.sin(t * (0.8 + s1) + i * 3.1);
      const a = (0.25 + s1 * 0.35) * Math.sin(p * Math.PI) * tw;
      if (a <= 0.01) continue;
      const r = (1 + s2 * 1.4) * 5;
      ctx.globalAlpha = a;
      ctx.drawImage(glow, x - r, y - r, r * 2, r * 2);
    }
    ctx.globalAlpha = 1;
  }
}

/** Paint a still thumbnail of a world (the HUD's swatches): backdrop, atmosphere, a few nodes. */
export function paintPreview(canvas: HTMLCanvasElement, w: World, fallbackHues: string[]) {
  const W = canvas.clientWidth || 96;
  const H = canvas.clientHeight || 60;
  const layer = new AmbientLayer(canvas, w);
  layer.resize(W, H);
  layer.destroy();
  const ctx = canvas.getContext("2d")!;
  const pts = [
    [0.3, 0.42, 5], [0.55, 0.3, 4], [0.72, 0.58, 6], [0.45, 0.7, 3.5], [0.2, 0.7, 3], [0.82, 0.3, 3],
  ] as const;
  ctx.strokeStyle = w.edge || rgba(w.accent, 0.3);
  ctx.lineWidth = 1;
  ctx.beginPath();
  for (const [a, b] of [[0, 1], [1, 2], [0, 3], [2, 3], [0, 4], [1, 5]]) {
    ctx.moveTo(pts[a][0] * W, pts[a][1] * H);
    ctx.lineTo(pts[b][0] * W, pts[b][1] * H);
  }
  ctx.stroke();
  pts.forEach(([x, y, r], i) => {
    const hue = w.typeHues.length ? w.typeHues[i % w.typeHues.length] : fallbackHues[i % fallbackHues.length];
    drawNodeGlyph(ctx, w, x * W, y * H, r, hue, false);
  });
}

/** One node in a world's style (used by the preview; the live graph uses the same shapes). */
export function drawNodeGlyph(ctx: CanvasRenderingContext2D, w: World, x: number, y: number, r: number, hue: string, sel: boolean) {
  const hex = (rad: number) => {
    ctx.beginPath();
    for (let i = 0; i < 6; i++) {
      const a = Math.PI / 6 + (i * Math.PI) / 3;
      const px = x + Math.cos(a) * rad;
      const py = y + Math.sin(a) * rad;
      if (i) ctx.lineTo(px, py);
      else ctx.moveTo(px, py);
    }
    ctx.closePath();
  };
  ctx.save();
  switch (w.nodeStyle) {
    case "line":
      ctx.shadowColor = hue;
      ctx.shadowBlur = 6;
      hex(r);
      ctx.fillStyle = hexA(hue, 0.14);
      ctx.fill();
      ctx.lineWidth = 1.3;
      ctx.strokeStyle = hue;
      ctx.stroke();
      ctx.shadowBlur = 0;
      ctx.fillStyle = w.nodeDot;
      ctx.beginPath();
      ctx.arc(x, y, Math.max(1, r * 0.18), 0, 7);
      ctx.fill();
      break;
    case "glyph":
      ctx.shadowColor = hue;
      ctx.shadowBlur = 4;
      hex(r);
      ctx.fillStyle = hexA(hue, 0.08);
      ctx.fill();
      ctx.lineWidth = 1;
      ctx.strokeStyle = hue;
      ctx.stroke();
      ctx.shadowBlur = 0;
      ctx.fillStyle = w.nodeDot;
      ctx.fillRect(x - Math.max(1, r * 0.18), y - Math.max(1, r * 0.18), Math.max(2, r * 0.36), Math.max(2, r * 0.36));
      break;
    case "metallic":
      hex(r);
      ctx.fillStyle = hexA(hue, 0.12);
      ctx.fill();
      ctx.lineWidth = 1;
      ctx.translate(-0.7, -0.7);
      hex(r);
      ctx.strokeStyle = hexA(w.metalHi ?? w.label_, 0.6);
      ctx.stroke();
      ctx.translate(1.4, 1.4);
      hex(r);
      ctx.strokeStyle = hexA(w.metalLo ?? w.edge, 0.6);
      ctx.stroke();
      ctx.translate(-0.7, -0.7);
      hex(r);
      ctx.lineWidth = 1.3;
      ctx.strokeStyle = hue;
      ctx.stroke();
      break;
    case "bloom": {
      const g = ctx.createRadialGradient(x, y, 0, x, y, r * 2.6);
      g.addColorStop(0, hexA(hue, 0.55));
      g.addColorStop(1, hexA(hue, 0));
      ctx.fillStyle = g;
      ctx.fillRect(x - r * 2.6, y - r * 2.6, r * 5.2, r * 5.2);
      ctx.beginPath();
      ctx.arc(x, y, r, 0, 7);
      ctx.fillStyle = hexA(hue, 0.9);
      ctx.fill();
      break;
    }
    default:
      ctx.beginPath();
      ctx.arc(x, y, r, 0, 7);
      ctx.fillStyle = hue;
      ctx.fill();
  }
  if (sel) {
    ctx.strokeStyle = rgb(w.sel);
    ctx.lineWidth = 1.5;
    hex(r + 5);
    ctx.stroke();
  }
  ctx.restore();
}
