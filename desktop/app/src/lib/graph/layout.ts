// The supervisor for fa2.worker.ts: ships byte arrays to the worker, applies positions back on the
// main thread (cheap: one pass over a Float32Array), and STOPS once the layout has settled so an
// idle graph costs nothing.
import type Graph from "graphology";
import helpers from "graphology-layout-forceatlas2/helpers.js";

export interface LayoutOptions {
  settings?: Record<string, unknown>;
  iterationsPerTick?: number;
  /** Stop once relative displacement stays under this for `quietTicks` ticks. */
  settleThreshold?: number;
  quietTicks?: number;
  maxMs?: number;
  onTick?: (info: { displacement: number; elapsed: number; ticks: number }) => void;
  onSettled?: (info: { elapsed: number; ticks: number; reason: "settled" | "timeout" | "stopped" }) => void;
}

export function inferSettings(order: number, size = order): Record<string, unknown> {
  // A sparse graph (a fresh memory: mostly isolated entities) has nothing pulling it together, so
  // plain gravity lets repulsion scatter it across the screen and the few real edges become specks.
  const sparse = size < order * 0.6;
  return {
    barnesHutOptimize: order > 400,
    barnesHutTheta: 0.6,
    strongGravityMode: sparse,
    gravity: sparse ? 3 : order > 1000 ? 0.5 : 1,
    scalingRatio: order > 1000 ? 4 : 8,
    slowDown: 1 + Math.log(Math.max(2, order)),
    adjustSizes: false,
    linLogMode: true,
    outboundAttractionDistribution: false,
    edgeWeightInfluence: 1,
  };
}

export class LayoutRunner {
  private worker: Worker | null = null;
  private matrices: { nodes: Float32Array; edges: Float32Array } | null = null;
  private running = false;
  private started = 0;
  private ticks = 0;
  private quiet = 0;
  private opts: Required<Omit<LayoutOptions, "onTick" | "onSettled" | "settings">> & LayoutOptions;

  constructor(
    private graph: Graph,
    opts: LayoutOptions = {},
  ) {
    // `undefined` in opts must not override a default (a caller passing `maxMs: undefined` once
    // disabled the time cap entirely and a 3,000-node layout ran for 30 s).
    const given = Object.fromEntries(Object.entries(opts).filter(([, v]) => v !== undefined));
    this.opts = {
      iterationsPerTick: graph.order > 1500 ? 4 : 5,
      settleThreshold: 0.0009,
      quietTicks: 4,
      maxMs: graph.order > 1500 ? 8000 : 5000,
      ...given,
    };
  }

  get isRunning(): boolean {
    return this.running;
  }

  start(): void {
    if (this.running) return;
    if (!this.worker) {
      this.worker = new Worker(new URL("./fa2.worker.ts", import.meta.url), { type: "module" });
      this.worker.onmessage = (e) => this.handle(e.data);
      this.worker.onerror = (e) => {
        console.error("layout worker failed", e);
        this.finish("stopped");
      };
    }
    this.matrices = helpers.graphToByteArrays(this.graph, (_e: string, attr: { weight?: number }) => attr?.weight ?? 1);
    this.running = true;
    this.started = performance.now();
    this.ticks = 0;
    this.quiet = 0;
    this.ask(true);
  }

  private settings(): Record<string, unknown> {
    return { ...inferSettings(this.graph.order, this.graph.size), ...(this.opts.settings ?? {}) };
  }

  private ask(withEdges: boolean): void {
    if (!this.worker || !this.matrices) return;
    const payload: Record<string, unknown> = {
      settings: this.settings(),
      nodes: this.matrices.nodes.buffer,
      iterations: this.opts.iterationsPerTick,
    };
    const transfer: ArrayBuffer[] = [this.matrices.nodes.buffer as ArrayBuffer];
    if (withEdges) {
      payload.edges = this.matrices.edges.buffer;
      transfer.push(this.matrices.edges.buffer as ArrayBuffer);
    }
    this.worker.postMessage(payload, transfer);
  }

  private handle(data: { nodes: ArrayBuffer; displacement: number }): void {
    if (!this.running || !this.matrices) return;
    const nodes = new Float32Array(data.nodes);
    // ONE batched update instead of helpers.assignLayoutChanges' per-node merge: each per-node
    // event made the renderer re-index, which dominated the main thread at a few thousand nodes.
    let i = 0;
    this.graph.updateEachNodeAttributes(
      (_node, attr) => {
        attr.x = nodes[i * 10];
        attr.y = nodes[i * 10 + 1];
        i++;
        return attr;
      },
      { attributes: ["x", "y"] },
    );
    this.matrices.nodes = nodes;
    this.ticks++;
    const elapsed = performance.now() - this.started;
    this.opts.onTick?.({ displacement: data.displacement, elapsed, ticks: this.ticks });
    this.quiet = data.displacement < this.opts.settleThreshold ? this.quiet + 1 : 0;
    if (this.quiet >= this.opts.quietTicks && this.ticks > 8) return this.finish("settled");
    if (elapsed > this.opts.maxMs) return this.finish("timeout");
    this.ask(false);
  }

  private finish(reason: "settled" | "timeout" | "stopped"): void {
    const was = this.running;
    this.running = false;
    if (was) this.opts.onSettled?.({ elapsed: performance.now() - this.started, ticks: this.ticks, reason });
  }

  stop(): void {
    this.finish("stopped");
  }

  kill(): void {
    this.running = false;
    this.worker?.terminate();
    this.worker = null;
    this.matrices = null;
  }
}
