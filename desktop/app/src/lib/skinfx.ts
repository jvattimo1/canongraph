// The app skin's ambient layer: a faint, cheap animation drawn on ONE 2D canvas behind every panel
// (components/SkinBackdrop.svelte). Only two worlds draw here — Matrix code rain and Westeros
// embers; Forerunner's scan and Beach's glitter are a CSS transform (compositor only, no canvas).
//
// Budget (this runs for the life of the window, behind everything):
//   · low frame rate — rain 15 fps (a stepped terminal feel), embers 20 fps;
//   · a 1× backing store (the layer is faint and soft; retina pixels buy nothing);
//   · rain fades the previous frame and draws ONE pre-rendered glyph per live column (drawImage,
//     never fillText in the loop); embers are ~30 pre-rendered sprites;
//   · it stops — no rAF at all — when the window is hidden, when motion is reduced, or when the
//     screen on top covers it (the Graph screen draws its own atmosphere).
// Colours come from tokens (--fx-ink via getComputedStyle), never from code.

export type FxKind = "none" | "rain" | "embers";

export interface SkinFxStats {
  kind: FxKind;
  running: boolean;
  frames: number;
  /** mean draw time over the last ~60 frames (ms) */
  ms: number;
  maxMs: number;
  /** target frames per second */
  fps: number;
}

const GLYPHS = "ｱｲｳｴｵｶｷｸｹｺｻｼｽｾｿﾊﾋﾌﾍﾎﾏﾐﾑﾒﾓ0123456789Z:=*+<>";
const FPS: Record<FxKind, number> = { none: 0, rain: 15, embers: 20 };
const COL = 18; // rain column pitch (px)

const frac = (v: number) => v - Math.floor(v);
const hash = (i: number, k: number) => frac(Math.sin(i * 12.9898 + k * 78.233) * 43758.5453);

export class SkinFx {
  private ctx: CanvasRenderingContext2D | null;
  private kind: FxKind = "none";
  private ink = "";
  private w = 0;
  private h = 0;
  private raf = 0;
  private last = 0;
  private frames = 0;
  private times: number[] = [];
  private want = false;
  private sprites: HTMLCanvasElement[] = [];
  private heads: HTMLCanvasElement[] = [];
  private drops: { y: number; speed: number; live: boolean }[] = [];
  private embers: { x: number; y: number; vx: number; vy: number; r: number; life: number; seed: number }[] = [];
  private tick = 0;
  private onVis = () => this.sync();

  constructor(private canvas: HTMLCanvasElement) {
    this.ctx = canvas.getContext("2d");
    document.addEventListener("visibilitychange", this.onVis);
  }

  /** what to draw and in which ink; `on` = motion allowed AND nothing opaque covers the layer */
  set(kind: FxKind, ink: string, on: boolean) {
    const changed = kind !== this.kind || ink !== this.ink;
    this.kind = kind;
    this.ink = ink;
    this.want = on && kind !== "none";
    if (changed) {
      this.build();
      this.clear();
    }
    if (!this.want) this.clear();
    this.sync();
  }

  resize(width: number, height: number) {
    this.w = Math.max(1, Math.round(width));
    this.h = Math.max(1, Math.round(height));
    this.canvas.width = this.w;
    this.canvas.height = this.h;
    this.seed();
  }

  stats(): SkinFxStats {
    const n = this.times.length || 1;
    return {
      kind: this.kind,
      running: this.raf !== 0,
      frames: this.frames,
      ms: Math.round((this.times.reduce((a, b) => a + b, 0) / n) * 1000) / 1000,
      maxMs: Math.round(Math.max(0, ...this.times) * 1000) / 1000,
      fps: FPS[this.kind],
    };
  }

  destroy() {
    this.stop();
    document.removeEventListener("visibilitychange", this.onVis);
  }

  private sync() {
    if (this.want && !document.hidden) this.start();
    else this.stop();
  }

  private start() {
    if (this.raf) return;
    this.last = 0;
    const loop = (t: number) => {
      this.raf = requestAnimationFrame(loop);
      const step = 1000 / FPS[this.kind];
      if (this.last && t - this.last < step - 1) return;
      this.last = t;
      const t0 = performance.now();
      this.draw();
      this.times.push(performance.now() - t0);
      if (this.times.length > 60) this.times.shift();
      this.frames++;
    };
    this.raf = requestAnimationFrame(loop);
  }

  private stop() {
    if (this.raf) cancelAnimationFrame(this.raf);
    this.raf = 0;
  }

  private clear() {
    this.ctx?.clearRect(0, 0, this.canvas.width, this.canvas.height);
  }

  /** pre-render the sprites in the current ink (once per world) */
  private build() {
    this.sprites = [];
    this.heads = [];
    if (!this.ink || this.kind === "none") return;
    if (this.kind === "rain") {
      for (const ch of GLYPHS) {
        for (const [list, alpha] of [[this.sprites, 0.55], [this.heads, 1]] as const) {
          const c = document.createElement("canvas");
          c.width = COL;
          c.height = COL;
          const x = c.getContext("2d")!;
          x.font = `${COL - 4}px "Geist Mono", ui-monospace, monospace`;
          x.textAlign = "center";
          x.textBaseline = "middle";
          x.globalAlpha = alpha;
          x.fillStyle = this.ink;
          x.fillText(ch, COL / 2, COL / 2 + 1);
          list.push(c);
        }
      }
    } else {
      const c = document.createElement("canvas");
      c.width = 24;
      c.height = 24;
      const x = c.getContext("2d")!;
      const g = x.createRadialGradient(12, 12, 0, 12, 12, 12);
      g.addColorStop(0, this.ink);
      g.addColorStop(0.25, this.ink);
      g.addColorStop(1, "transparent");
      x.fillStyle = g;
      x.fillRect(0, 0, 24, 24);
      this.sprites.push(c);
    }
    this.seed();
  }

  /** deterministic starting state for the current size */
  private seed() {
    const cols = Math.ceil(this.w / COL);
    this.drops = Array.from({ length: cols }, (_, i) => ({
      y: hash(i, 1) * this.h,
      speed: 0.6 + hash(i, 2) * 0.9,
      // sparse: about a third of the columns rain at once
      live: hash(i, 3) < 0.34,
    }));
    const n = Math.min(34, Math.round((this.w * this.h) / 45000));
    this.embers = Array.from({ length: n }, (_, i) => this.ember(i, hash(i, 4) * this.h));
  }

  private ember(i: number, y: number) {
    return { x: hash(i, 5) * this.w, y, vx: (hash(i, 6) - 0.5) * 0.4, vy: 0.5 + hash(i, 7) * 0.9, r: 1.5 + hash(i, 8) * 2.5, life: 0, seed: i };
  }

  private draw() {
    const ctx = this.ctx;
    if (!ctx || !this.sprites.length) return;
    this.tick++;
    if (this.kind === "rain") {
      // fade what is there (trails), then one glyph per live column
      ctx.globalCompositeOperation = "destination-out";
      // destination-out erases by the paint's alpha only, so the ink's hue is irrelevant here
      ctx.fillStyle = this.ink;
      ctx.globalAlpha = 0.14;
      ctx.fillRect(0, 0, this.w, this.h);
      ctx.globalAlpha = 1;
      ctx.globalCompositeOperation = "source-over";
      const n = GLYPHS.length;
      this.drops.forEach((d, i) => {
        if (!d.live) {
          // a quiet column occasionally wakes up
          if (hash(i, this.tick) < 0.002) d.live = true;
          return;
        }
        const y = Math.floor(d.y / COL) * COL;
        const g = Math.floor(hash(i, this.tick) * n);
        ctx.drawImage(this.heads[g], i * COL, y);
        d.y += COL * d.speed;
        if (d.y > this.h + COL * 4) {
          d.y = -COL * Math.floor(hash(i, this.tick + 1) * 20);
          d.live = hash(i, this.tick + 2) < 0.5;
        }
      });
      return;
    }
    // embers: rise, sway, fade out near the top
    ctx.clearRect(0, 0, this.w, this.h);
    const sprite = this.sprites[0];
    for (const e of this.embers) {
      e.life++;
      e.y -= e.vy;
      e.x += e.vx + Math.sin((e.life + e.seed * 13) * 0.05) * 0.35;
      if (e.y < -10) Object.assign(e, this.ember(e.seed + this.tick, this.h + 10));
      const k = Math.max(0, Math.min(1, e.y / this.h)); // 1 at the bottom → 0 at the top
      const flicker = 0.7 + 0.3 * Math.sin((e.life + e.seed * 7) * 0.3);
      ctx.globalAlpha = k * flicker;
      const s = e.r * 4;
      ctx.drawImage(sprite, e.x - s / 2, e.y - s / 2, s, s);
    }
    ctx.globalAlpha = 1;
  }
}
