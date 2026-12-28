"""The parity gate: torch gliner2 vs canongraph.gliner_onnx on real corpus text.

Run with torch + gliner2 installed AND an exported ONNX directory (scripts/export_gliner2_onnx.py):

    CG_SPOTTER_ONNX_DIR=/path/to/export python scripts/gliner2_onnx_parity.py
    python scripts/gliner2_onnx_parity.py --bench onnx     # load time / latency / peak RSS, alone
    python scripts/gliner2_onnx_parity.py --bench torch

WHAT "PARITY" MEANS HERE. For every (chunk, topology schema, threshold) the two backends must return
the SAME spans — identical character offsets, labels, instance/field placement, and ORDER — and the
confidences may differ only by float noise. Checked at three layers:

  1. input_ids      the prompt+text token sequence, exactly (tokenizers vs transformers);
  2. raw extract    `model.extract(..., include_spans=True, include_confidence=True)` at the
                    thresholds the spotter actually uses (0.6 entity+relation pass, 0.85 property
                    pass) and a 0.3 stress threshold that admits far more borderline spans;
  3. spotter        `spotter.extract` end to end (verification, nesting, endpoint typing).

The corpus is tests/eval's documents chunked exactly as ingest chunks them, against every bundled
topology in topologies/*.yaml (entities + relations + property structures via spotter_schema).
"""
from __future__ import annotations

import argparse
import glob
import os
import resource
import statistics
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def corpus():
    from canongraph.chunk import chunk_text
    from tests.eval import corpus as C
    out = []
    for group in (C.DOCUMENTS, C.TTA_NOTE_DOCUMENTS, C.TTA_LONG_DOCUMENTS, C.COMPONENT_CARDS):
        for item in group:
            for piece in chunk_text(item[1]):
                out.append((item[0], piece))
    return out


def topologies():
    from canongraph.topology import load_topology
    root = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "topologies")
    return [(os.path.basename(p), load_topology(p)) for p in sorted(glob.glob(root + "/*.yaml"))]


def flatten(raw):
    """Every returned span as (path, text, start, end) + confidence, in the model's own order."""
    items = []

    def span(path, d):
        items.append((path, d["text"], d["start"], d["end"], d["confidence"]))

    for key, val in raw.items():
        if key == "entities":
            for label, spans in val.items():
                for s in spans or []:
                    span(("entities", label), s)
        elif key == "relation_extraction":
            for rel, insts in val.items():
                for i, inst in enumerate(insts):
                    span(("rel", rel, i, "head"), inst["head"])
                    span(("rel", rel, i, "tail"), inst["tail"])
        else:
            for i, inst in enumerate(val if isinstance(val, list) else [val]):
                for field, v in inst.items():
                    for j, s in enumerate(v if isinstance(v, list) else [v]):
                        if isinstance(s, dict):
                            span(("struct", key, i, field, j), s)
    return items


def compare(a, b):
    """(identical?, max|conf diff|, {span kind: count})."""
    fa, fb = flatten(a), flatten(b)
    same = [x[:4] for x in fa] == [x[:4] for x in fb]
    diff = max((abs(x[4] - y[4]) for x, y in zip(fa, fb)), default=0.0)
    kinds = {}
    for x in fa:
        kinds[x[0][0]] = kinds.get(x[0][0], 0) + 1
    return same, diff, kinds


def parity(args):
    import numpy as np
    import torch
    from gliner2 import GLiNER2
    from canongraph import gliner_onnx, spotter as SP, spotter_schema as SS

    torch_model = GLiNER2.from_pretrained(gliner_onnx.MODEL_REPO)
    torch_model.eval()
    onnx_model = gliner_onnx.load()
    chunks = corpus()
    topos = topologies()
    print(f"corpus: {len(chunks)} chunks x {len(topos)} topologies")

    # 1. input_ids
    proc = torch_model.processor
    proc.change_mode(False)
    id_checked = id_bad = 0
    for _, text in chunks:
        for _, topo in topos:
            for build in (SS.build_schema, SS.build_property_schema):
                ts, os_ = build(torch_model, topo), build(onnx_model, topo)
                t = text if text.endswith((".", "!", "?")) else text + "."
                rec = proc.transform_and_format(t, ts.build())
                sch_tokens, _ = gliner_onnx.schema_prompts(os_.build())
                words = [w for w, _, _ in gliner_onnx.split_words(t)]
                enc = onnx_model._tokens.encode(sch_tokens, words)
                id_checked += 1
                if (list(rec.input_ids) != enc.input_ids
                        or rec.text_word_first_positions != enc.text_word_first_positions
                        or rec.schema_special_positions != enc.schema_special_positions):
                    id_bad += 1
    print(f"[1] input_ids/routing identical: {id_checked - id_bad}/{id_checked}")

    # 2. raw extract
    rows = []
    worst = (0.0, None)
    for doc, text in chunks:
        for tname, topo in topos:
            passes = [("main", SS.build_schema, [0.6, 0.3]),
                      ("props", SS.build_property_schema, [0.85, 0.3])]
            for pname, build, ths in passes:
                if pname == "props" and not SS.has_properties(topo):
                    continue
                ts, os_ = build(torch_model, topo), build(onnx_model, topo)
                for th in ths:
                    with torch.inference_mode():
                        a = torch_model.extract(text, ts, threshold=th, include_spans=True,
                                                include_confidence=True)
                    b = onnx_model.extract(text, os_, threshold=th, include_spans=True,
                                           include_confidence=True)
                    same, diff, n = compare(a, b)
                    rows.append((th, pname, same, diff, n))
                    if diff > worst[0]:
                        worst = (diff, (doc, tname, pname, th))
                    if not same:
                        print(f"  MISMATCH {doc} {tname} {pname} th={th}")
                        print("    torch:", [x[:4] for x in flatten(a)])
                        print("    onnx: ", [x[:4] for x in flatten(b)])
    for th, pname in sorted({(r[0], r[1]) for r in rows}):
        sel = [r for r in rows if r[0] == th and r[1] == pname]
        kinds = {}
        for r in sel:
            for k, v in r[4].items():
                kinds[k] = kinds.get(k, 0) + v
        print(f"[2] {pname:5s} th={th}: identical {sum(r[2] for r in sel)}/{len(sel)} calls, "
              f"spans {kinds}, max|conf diff|={max(r[3] for r in sel):.2e}")
    print(f"    worst diff {worst[0]:.2e} at {worst[1]}")

    # 3. spotter end to end
    ok = total = 0
    for _, text in chunks:
        for _, topo in topos:
            outs = []
            for m in (torch_model, onnx_model):
                SP._reset_for_tests()
                SP._MODEL = m
                prop = SS.build_property_schema(m, topo) if SS.has_properties(topo) else None
                with torch.inference_mode():
                    outs.append(SP.extract(text, SS.build_schema(m, topo),
                                           threshold=SP.find_threshold(),
                                           endpoints=SS.relationship_endpoints(topo),
                                           property_schema=prop))
            strip = lambda o: ([(e["entity_type"], e["start"], e["end"], e["basis"],
                                 sorted((e.get("properties") or {}).items()))
                                for e in o["entities"]],
                               [(r["rel_key"], r["head"]["start"], r["tail"]["start"])
                                for r in o["relations"]])
            total += 1
            ok += strip(outs[0]) == strip(outs[1])
    SP._reset_for_tests()
    print(f"[3] spotter.extract identical (entities, types, basis, properties, relations): "
          f"{ok}/{total}")
    return 0 if (id_bad == 0 and all(r[2] for r in rows) and ok == total) else 1


def bench(which):
    """Fresh process, one backend: load time, per-chunk latency (main + property pass), peak RSS."""
    from canongraph import spotter_schema as SS
    chunks = corpus()
    _, topo = [t for t in topologies() if t[0] == "personal.yaml"][0]
    t0 = time.perf_counter()
    if which == "torch":
        import torch
        from gliner2 import GLiNER2
        m = GLiNER2.from_pretrained("fastino/gliner2-base-v1")
        m.eval()
        ctx = torch.inference_mode
    else:
        from contextlib import nullcontext
        from canongraph import gliner_onnx
        m = gliner_onnx.load()
        ctx = nullcontext
    load_s = time.perf_counter() - t0
    main, prop = SS.build_schema(m, topo), SS.build_property_schema(m, topo)
    with ctx():
        m.extract(chunks[0][1], main, threshold=0.6, include_spans=True, include_confidence=True)
        lat = []
        for _, text in chunks:
            t = time.perf_counter()
            m.extract(text, main, threshold=0.6, include_spans=True, include_confidence=True)
            m.extract(text, prop, threshold=0.85, include_spans=True, include_confidence=True)
            lat.append(time.perf_counter() - t)
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    rss_mb = rss / 1e6 if sys.platform == "darwin" else rss / 1e3
    lat.sort()
    print(f"{which}: load {load_s:.2f}s | per chunk (2 passes) mean {statistics.mean(lat)*1e3:.0f} "
          f"ms p50 {lat[len(lat)//2]*1e3:.0f} ms p95 {lat[int(len(lat)*.95)]*1e3:.0f} ms "
          f"(n={len(lat)}, mean {statistics.mean(len(c[1]) for c in chunks):.0f} chars) | "
          f"peak RSS {rss_mb:.0f} MB")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--bench", choices=["onnx", "torch"])
    a = ap.parse_args()
    if a.bench:
        bench(a.bench)
        sys.exit(0)
    sys.exit(parity(a))
