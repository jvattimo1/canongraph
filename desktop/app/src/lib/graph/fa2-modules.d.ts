declare module "graphology-layout-forceatlas2/iterate.js" {
  export default function iterate(
    settings: Record<string, unknown>,
    nodes: Float32Array,
    edges: Float32Array,
  ): void;
}

declare module "graphology-layout-forceatlas2/helpers.js" {
  import type Graph from "graphology";
  const helpers: {
    graphToByteArrays(
      graph: Graph,
      getEdgeWeight?: unknown,
    ): { nodes: Float32Array; edges: Float32Array };
    assignLayoutChanges(graph: Graph, nodes: Float32Array, reducer: unknown): void;
    assign<T>(target: T, ...src: unknown[]): T;
  };
  export default helpers;
}
