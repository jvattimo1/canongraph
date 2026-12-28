#!/usr/bin/env python
"""Lossless ONNX surgery: cut count_embed.onnx (20 unrolled count steps) down to its first K steps.

CountLSTMv2 is a GRU over count steps (causal) followed by a transformer that attends across the
FIELDS of ONE step (steps are the batch axis), so the first K steps of the 20-step graph depend on
nothing past step K. The surgery keeps every weight and every kernel; it only (1) drops the GRU
steps >= K and the Concat inputs that stacked them, (2) rewrites the shape constants that baked in
"20 steps" (the Reshape/Expand targets) to K, (3) prunes the dead nodes and (4) fixes the declared
output shape. Usage:  truncate_count_embed.py SRC_DIR_OR_FILE OUT_FILE [K]
Verify with tests/test_count_embed_trunc.py (bit-identical to the 20-step graph's first K steps).
"""
from __future__ import annotations

import sys

import numpy as np
import onnx
from onnx import numpy_helper as nh

STEPS = 20


def truncate(model: onnx.ModelProto, k: int) -> onnx.ModelProto:
    m = onnx.ModelProto()
    m.CopyFrom(model)
    g = m.graph
    if not 1 <= k < STEPS:
        raise ValueError(f"k must be in 1..{STEPS - 1}")
    # 1. the stack of per-step GRU states: keep the first k Unsqueeze outputs
    stack = next(n for n in g.node if n.output and n.output[0] == "stack")
    if stack.op_type != "Concat" or len(stack.input) != STEPS:
        raise SystemExit("unexpected graph: 'stack' is not a 20-way Concat")
    kept = list(stack.input)[:k]
    del stack.input[:]
    stack.input.extend(kept)
    # 2. shape constants that baked in the step count
    # the position-embedding lookup indices (0..19) -> (0..k-1)
    for init in g.initializer:
        if init.name == "slice_1":
            a = nh.to_array(init)
            if a.tolist() != list(range(STEPS)):
                raise SystemExit("unexpected position index constant")
            init.CopyFrom(nh.from_array(a[:k].copy(), "slice_1"))
    want = {"val_85": [20], "val_271": [-1, 20, 3, 128], "val_272": [-1, 80, 32],
            "val_275": [20, 4, -1, 32], "val_279": [-1, 20, 128]}
    new = {"val_85": [k], "val_271": [-1, k, 3, 128], "val_272": [-1, 4 * k, 32],
           "val_275": [k, 4, -1, 32], "val_279": [-1, k, 128]}
    seen = set()
    for init in g.initializer:
        if init.name in want:
            a = nh.to_array(init)
            if a.tolist() != want[init.name]:
                raise SystemExit(f"unexpected constant {init.name}={a.tolist()}")
            init.CopyFrom(nh.from_array(np.array(new[init.name], dtype=a.dtype), init.name))
            seen.add(init.name)
    if seen != set(want):
        raise SystemExit(f"missing constants: {set(want) - seen}")
    # 3. dead-node pruning from the graph output
    prod = {o: n for n in g.node for o in n.output}
    live, todo = set(), [o.name for o in g.output]
    while todo:
        t = todo.pop()
        n = prod.get(t)
        if n is not None and id(n) not in live:
            live.add(id(n))
            todo.extend(n.input)
    keep = [n for n in g.node if id(n) in live]
    del g.node[:]
    g.node.extend(keep)
    used = {i for n in g.node for i in n.input}
    inits = [i for i in g.initializer if i.name in used]
    del g.initializer[:]
    g.initializer.extend(inits)
    # 4. declared output shape (k, m, 768)
    dim = g.output[0].type.tensor_type.shape.dim[0]
    dim.dim_value = k
    # 5. keep the shape annotations (ORT's SkipLayerNormalization fusion needs them to fire, and
    # without it the fused/unfused float rounding differs from the 20-step graph's by ~1e-5):
    # drop those of pruned tensors, and rescale the step axis (20 -> k) and the 4-heads x steps
    # axis (80 -> 4k); no other dimension of this graph is 20 or 80 (checked: 1,2,3,4,32,128,...).
    produced = {o for n in g.node for o in n.output}
    infos = [vi for vi in g.value_info if vi.name in produced]
    del g.value_info[:]
    for vi in infos:
        for d in vi.type.tensor_type.shape.dim:
            if d.HasField("dim_value") and d.dim_value in (STEPS, 4 * STEPS):
                d.dim_value = k if d.dim_value == STEPS else 4 * k
    g.value_info.extend(infos)
    onnx.checker.check_model(m)
    return m


if __name__ == "__main__":
    import os
    src, out = sys.argv[1], sys.argv[2]
    k = int(sys.argv[3]) if len(sys.argv) > 3 else 4
    if os.path.isdir(src):
        src = os.path.join(src, "count_embed.onnx")
    onnx.save(truncate(onnx.load(src), k), out)
    print(f"wrote {out} ({os.path.getsize(out)} bytes, {k} steps)")
