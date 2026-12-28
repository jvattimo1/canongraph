// ForceAtlas2 in a SAME-ORIGIN module worker.
//
// graphology-layout-forceatlas2 ships its own worker, but it builds it from a `blob:` URL
// (helpers.createWorker), and the app's CSP is `script-src 'self'` with no worker-src — so that
// worker is refused inside the Tauri webview. This file runs the library's own `iterate` step, fed
// the same byte arrays its supervisor would send, from a file Vite emits next to the bundle.
import iterate from "graphology-layout-forceatlas2/iterate.js";

const STRIDE = 10; // graphology-layout-forceatlas2 PPN (properties per node)
let EDGES: Float32Array = new Float32Array(0);

interface Msg {
  settings: Record<string, unknown>;
  nodes: ArrayBuffer;
  edges?: ArrayBuffer;
  iterations: number;
}

self.onmessage = (e: MessageEvent<Msg>) => {
  const { settings, iterations } = e.data;
  const NODES = new Float32Array(e.data.nodes);
  if (e.data.edges) EDGES = new Float32Array(e.data.edges);
  const n = NODES.length / STRIDE;
  const before = new Float32Array(n * 2);
  for (let i = 0; i < n; i++) {
    before[i * 2] = NODES[i * STRIDE];
    before[i * 2 + 1] = NODES[i * STRIDE + 1];
  }
  for (let k = 0; k < iterations; k++) iterate(settings, NODES, EDGES);
  let moved = 0;
  let minX = Infinity;
  let maxX = -Infinity;
  let minY = Infinity;
  let maxY = -Infinity;
  for (let i = 0; i < n; i++) {
    const x = NODES[i * STRIDE];
    const y = NODES[i * STRIDE + 1];
    moved += Math.hypot(x - before[i * 2], y - before[i * 2 + 1]);
    if (x < minX) minX = x;
    if (x > maxX) maxX = x;
    if (y < minY) minY = y;
    if (y > maxY) maxY = y;
  }
  const extent = Math.max(1, maxX - minX, maxY - minY);
  // Mean displacement per node per iteration, relative to the drawing's size: scale-free.
  const displacement = n ? moved / n / Math.max(1, iterations) / extent : 0;
  (self as unknown as Worker).postMessage({ nodes: NODES.buffer, displacement }, [NODES.buffer]);
};
