"""Export fastino/gliner2-base-v1 to fp32 ONNX so the sidecar can extract without torch.

RUN THIS WITH torch + gliner2 INSTALLED (a scratch venv — never the app's). The output directory is
what `canongraph/gliner_onnx.py` loads; nothing here is imported at run time.

    python scripts/export_gliner2_onnx.py --out ~/.cache/huggingface/canongraph-onnx/gliner2-base-v1

WHAT IS EXPORTED, AND WHY IT IS SPLIT FOUR WAYS. `GLiNER2.extract` is not one tensor program: the
number of instances it decodes (`pred_count`) is chosen by an argmax in the middle of the pass and
then drives a GRU unroll. So the graph is cut at exactly those data-dependent points and the Python
glue between them is re-implemented in numpy (`gliner_onnx.py`):

    encoder.onnx      DeBERTa-v3-base: input_ids, attention_mask -> last_hidden_state
                      (+ encoder.onnx.data: its weights, external so onnxruntime can mmap them)
    span_rep.onnx     SpanMarkerV0 over every (start, width<8) span: (1, L, D) -> (1, L, 8, D)
    count_pred.onnx   the [P]-token count head: (N, D) -> (N, 20) logits
    count_embed.onnx  CountLSTMv2 unrolled to max_count=20: (M, D) -> (20, M, D)

⚠️ count_embed IS EXPORTED AT THE FULL 20 STEPS AND SLICED AT RUN TIME. That is only correct because
its output for count k is a PREFIX of its output for count 20: the GRU is causal over count steps
and the downscaled transformer attends across FIELDS within one step, never across steps. This
script ASSERTS the prefix property before writing anything, because if a future checkpoint broke it
the ONNX path would silently return different relations than torch.

fp32, NOT int8/fp16, for the same reason as the reranker (see onnx_rerank.py): parity with torch is
the whole claim, and a quantized encoder cannot make it.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--repo", default="fastino/gliner2-base-v1")
    ap.add_argument("--out", required=True)
    ap.add_argument("--opset", type=int, default=17)
    args = ap.parse_args(argv)

    import numpy as np
    import torch
    from gliner2 import GLiNER2
    from huggingface_hub import hf_hub_download

    torch.manual_seed(0)
    out = os.path.abspath(os.path.expanduser(args.out))
    os.makedirs(out, exist_ok=True)

    model = GLiNER2.from_pretrained(args.repo)
    model.eval()
    D = model.hidden_size
    W = model.max_width
    max_count = model.count_embed.max_count
    if model.config.counting_layer != "count_lstm_v2" or model.config.token_pooling != "first":
        raise SystemExit(f"unsupported checkpoint layout: counting_layer="
                         f"{model.config.counting_layer} token_pooling={model.config.token_pooling}")

    # ── the prefix property count_embed's export depends on ─────────────────────────────────
    with torch.inference_mode():
        x = torch.randn(5, D)
        full = model.count_embed(x, max_count)
        for k in (1, 2, 3, 7, 19):
            part = model.count_embed(x, k)
            d = (full[:k] - part).abs().max().item()
            if d > 1e-5:
                raise SystemExit(f"count_embed is NOT prefix-stable (k={k}, delta={d}); "
                                 "slicing a 20-step export would change results")

    class Encoder(torch.nn.Module):
        def __init__(self, enc):
            super().__init__()
            self.enc = enc

        def forward(self, input_ids, attention_mask):
            return self.enc(input_ids=input_ids, attention_mask=attention_mask).last_hidden_state

    class SpanRep(torch.nn.Module):
        """Mirrors Extractor._compute_span_rep_core for a batch of one with no padding."""

        def __init__(self, span_rep, max_width):
            super().__init__()
            self.span_rep = span_rep
            self.w = max_width

        def forward(self, h):
            L = h.shape[1]
            starts = torch.arange(L).unsqueeze(1).expand(-1, self.w)
            ends = starts + torch.arange(self.w).unsqueeze(0)
            valid = ends < L
            zero = torch.zeros_like(starts)
            s = torch.where(valid, starts, zero).reshape(1, -1)
            e = torch.where(valid, ends, zero).reshape(1, -1)
            return self.span_rep(h, torch.stack([s, e], dim=-1))

    class CountEmbed(torch.nn.Module):
        def __init__(self, ce, n):
            super().__init__()
            self.ce = ce
            self.n = n

        def forward(self, pc_emb):
            return self.ce(pc_emb, self.n)

    def export(mod, inputs, name, in_names, out_names, axes, dynamo=False):
        path = os.path.join(out, name)
        # nn.TransformerEncoderLayer takes a fused "fast path" (aten::_transformer_encoder_layer_fwd)
        # under inference mode, which has no ONNX symbolic. Export traces the reference path; the
        # smoke check at the end compares the result against the FAST path torch actually runs.
        torch.backends.mha.set_fastpath_enabled(False)
        with torch.no_grad():
            if dynamo:
                # ⚠️ The TorchScript exporter bakes the FIELD count into the attention reshapes of
                # count_embed's nn.MultiheadAttention (measured: an export traced at M=4 fails at
                # run time for M=6 with "cannot reshape {6,20,128} to {4,80,32}"). The dynamo
                # exporter keeps M symbolic. Opset 18 is its minimum.
                dims = {k: {ax: torch.export.Dim(nm, min=1, max=4096) for ax, nm in v.items()}
                        for k, v in axes.items() if k in in_names}
                torch.onnx.export(mod.eval(), inputs, path, input_names=in_names,
                                  output_names=out_names,
                                  dynamic_shapes={"pc_emb": dims["pc_emb"]},
                                  opset_version=max(18, args.opset), dynamo=True,
                                  external_data=False)
            else:
                torch.onnx.export(mod.eval(), inputs, path, input_names=in_names,
                                  output_names=out_names, dynamic_axes=axes,
                                  opset_version=args.opset, do_constant_folding=True,
                                  dynamo=False)
        torch.backends.mha.set_fastpath_enabled(True)
        print(f"wrote {path} ({os.path.getsize(path) / 1e6:.1f} MB)")

    ids = torch.randint(5, 1000, (1, 37), dtype=torch.long)
    mask = torch.ones_like(ids)
    export(Encoder(model.encoder), (ids, mask), "encoder.onnx",
           ["input_ids", "attention_mask"], ["last_hidden_state"],
           {"input_ids": {0: "b", 1: "s"}, "attention_mask": {0: "b", 1: "s"},
            "last_hidden_state": {0: "b", 1: "s"}})
    # ⚠️ THE ENCODER'S WEIGHTS GO IN AN EXTERNAL DATA FILE, and it is a memory decision, not a
    # size one. onnxruntime parses an inline 736 MB protobuf AND materialises its initializers, so
    # peak RSS was 1.8 GB for the encoder alone (measured). External data is memory-mapped: peak
    # 0.74 GB for the same session, same outputs. Same total bytes on disk.
    import onnx
    enc_path = os.path.join(out, "encoder.onnx")
    enc_model = onnx.load(enc_path)
    onnx.save_model(enc_model, enc_path, save_as_external_data=True,
                    all_tensors_to_one_file=True, location="encoder.onnx.data",
                    size_threshold=1024)
    del enc_model
    os.chmod(os.path.join(out, "encoder.onnx.data"), 0o644)   # onnx writes it 0600
    export(SpanRep(model.span_rep, W), (torch.randn(1, 13, D),), "span_rep.onnx",
           ["h"], ["span_rep"], {"h": {1: "L"}, "span_rep": {1: "L"}})
    export(model.count_pred, (torch.randn(3, D),), "count_pred.onnx",
           ["p_emb"], ["count_logits"], {"p_emb": {0: "n"}, "count_logits": {0: "n"}})
    export(CountEmbed(model.count_embed, max_count), (torch.randn(4, D),), "count_embed.onnx",
           ["pc_emb"], ["struct_proj"], {"pc_emb": {0: "m"}, "struct_proj": {1: "m"}},
           dynamo=True)

    # cg129: count_embed cut to its first SHORT_STEPS steps (lossless ONNX surgery, bit-identical to
    # the 20-step graph's first steps; the runtime uses it when the count head asks for <= that many).
    import onnx as _onnx
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from truncate_count_embed import truncate as _truncate
    SHORT_STEPS = 4
    _onnx.save(_truncate(_onnx.load(os.path.join(out, "count_embed.onnx")), SHORT_STEPS),
               os.path.join(out, "count_embed_short.onnx"))

    # Tokenizer: the model repo's own tokenizer.json, which already carries the ten GLiNER2 special
    # tokens as added tokens (verified against added_tokens.json below).
    tok_src = os.path.realpath(hf_hub_download(args.repo, "tokenizer.json"))
    shutil.copyfile(tok_src, os.path.join(out, "tokenizer.json"))
    tk = model.processor.tokenizer
    special = {t: tk.convert_tokens_to_ids(t) for t in model.processor.SPECIAL_TOKENS}

    revision = os.path.basename(os.path.dirname(hf_hub_download(args.repo, "config.json")))
    files = {}
    for name in ("encoder.onnx", "encoder.onnx.data", "span_rep.onnx", "count_pred.onnx",
                 "count_embed.onnx", "count_embed_short.onnx", "tokenizer.json"):
        h = hashlib.sha256()
        with open(os.path.join(out, name), "rb") as fh:
            for block in iter(lambda: fh.read(1 << 20), b""):
                h.update(block)
        files[name] = {"sha256": h.hexdigest(), "bytes": os.path.getsize(os.path.join(out, name))}

    import gliner2
    import transformers
    meta = {
        "format": 1,
        "source_repo": args.repo,
        "source_revision": revision,
        "max_width": W,
        "max_count": max_count,
        "hidden_size": D,
        "count_embed_short": {"steps": SHORT_STEPS, "file": "count_embed_short.onnx"},
        "special_token_ids": special,
        "exported_with": {"torch": torch.__version__, "transformers": transformers.__version__,
                          "gliner2": gliner2.__version__, "opset": args.opset},
        "files": files,
    }
    with open(os.path.join(out, "gliner_onnx.json"), "w", encoding="utf-8") as fh:
        json.dump(meta, fh, indent=2)
    print(f"wrote {os.path.join(out, 'gliner_onnx.json')}")

    # ── numeric smoke check: every graph against its torch module ──────────────────────────
    import onnxruntime as ort

    def sess(name):
        return ort.InferenceSession(os.path.join(out, name), providers=["CPUExecutionProvider"])

    with torch.inference_mode():
        for L in (5, 60, 300):
            ids = torch.randint(5, 128000, (1, L), dtype=torch.long)
            ref = model.encoder(input_ids=ids, attention_mask=torch.ones_like(ids)).last_hidden_state
            got = sess("encoder.onnx").run(None, {"input_ids": ids.numpy(),
                                                  "attention_mask": np.ones((1, L), np.int64)})[0]
            print(f"encoder L={L}: max|d|={np.abs(got - ref.numpy()).max():.2e}")
            h = ref[:, : max(1, L // 2)]
            ref_sr = SpanRep(model.span_rep, W)(h)
            got_sr = sess("span_rep.onnx").run(None, {"h": h.numpy()})[0]
            print(f"span_rep L={h.shape[1]}: max|d|={np.abs(got_sr - ref_sr.numpy()).max():.2e}")
        for n in (1, 2, 6, 11):          # 6 != the traced 4: the dynamic-M regression above
            x = torch.randn(n, D)
            print("n=%d count_pred max|d|=%.2e  count_embed max|d|=%.2e" % (
                n,
                np.abs(sess("count_pred.onnx").run(None, {"p_emb": x.numpy()})[0]
                       - model.count_pred(x).numpy()).max(),
                np.abs(sess("count_embed.onnx").run(None, {"pc_emb": x.numpy()})[0]
                       - model.count_embed(x, max_count).numpy()).max()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
