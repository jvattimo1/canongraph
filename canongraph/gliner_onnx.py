"""GLiNER2 extraction without torch — onnxruntime + tokenizers + numpy.

WHY THIS EXISTS. The sidecar bundles torch (~437 MB) and transformers (~101 MB) for exactly one
reason: running `fastino/gliner2-base-v1` through the `gliner2` package. Nothing else in the engine
needs either. The reranker already made the same move (`onnx_rerank.py`); this is the spotter's
half, and with it torch, transformers and gliner2 can leave the bundle entirely.

═══ WHAT IS ONNX AND WHAT IS PYTHON ═══

`GLiNER2.extract` is not one tensor program. Halfway through it takes an ARGMAX (how many instances
of this relation/structure are in the text?) and that integer drives a GRU unroll. So the model is
cut at exactly those data-dependent points (see `scripts/export_gliner2_onnx.py`):

    encoder.onnx      DeBERTa-v3-base over the whole prompt+text sequence
    span_rep.onnx     a representation for every (start word, width < 8) span
    count_pred.onnx   the [P]-token "how many instances" head
    count_embed.onnx  CountLSTMv2 unrolled to its max of 20 steps, sliced here to the prediction

and everything between them — word splitting, the prompt the schema becomes, the special-token
routing, span decoding, thresholding, overlap removal, result formatting — is ported line-for-line
from gliner2 1.3.2 (`processor.py`, `inference/engine.py`). "Line-for-line" is deliberate: the
parity gate (`scripts/gliner2_onnx_parity.py`) compares this path to torch on real corpus text, and
every place this module is CLEVERER than gliner2 is a place the two can disagree.

═══ DYNAMIC SCHEMAS SURVIVE EXPORT ═══

GLiNER2 is zero-shot: entity types, relation names and structure fields are TEXT in the prompt, not
output heads. The encoder sees them as tokens, and the scoring is an einsum between span vectors and
the embeddings of the [E]/[R]/[C] marker tokens. Nothing about a topology is baked into a graph, so a
memory's own schema — built at run time from its YAML — works exactly as it does under torch.

═══ WHAT IS DELIBERATELY NOT SUPPORTED ═══

Classification tasks, structure fields with `choices`, and regex validators. The spotter uses none
of them; porting them would be unexercised code whose only effect is a wider surface for drift. They
raise NotImplementedError at SCHEMA-BUILD time rather than silently extracting nothing.

═══ OFFLINE ═══

Never downloads. Files are found in `CG_SPOTTER_ONNX_DIR`, else `$HF_HOME/canongraph-onnx/<model>`
(the frozen app points HF_HOME at its bundled cache, exactly as for the embedder and reranker).
"""
from __future__ import annotations

import copy
import json
import os
import re
import threading
from collections import OrderedDict
from functools import lru_cache
from typing import Any, Dict, Iterator, List, Optional, Tuple

MODEL_REPO = "fastino/gliner2-base-v1"
_DIR_ENV = "CG_SPOTTER_ONNX_DIR"
META_FILE = "gliner_onnx.json"
GRAPH_FILES = ("encoder.onnx", "span_rep.onnx", "count_pred.onnx", "count_embed.onnx")
# encoder.onnx.data holds the encoder's weights OUTSIDE the protobuf so onnxruntime memory-maps them:
# peak RSS 0.74 GB instead of 1.8 GB for the same session (measured; see the export script).
# cg129: OPTIONAL. count_embed cut to its first K steps (scripts/truncate_count_embed.py): bit-identical
# to the 20-step graph's first K steps, ~4x cheaper per call. Used when the count head asks for <= K
# instances (nearly always); absent file or CG_SPOTTER_COUNT_SHORT=off -> the 20-step graph, as before.
SHORT_COUNT_FILE = "count_embed_short.onnx"
OPTIONAL_FILES = (SHORT_COUNT_FILE,)
REQUIRED_FILES = GRAPH_FILES + ("encoder.onnx.data", "tokenizer.json", META_FILE)


# ── locating the files ────────────────────────────────────────────────────────────────────────

def model_dir() -> str:
    """Where the exported files are expected. An explicit env var wins; otherwise under HF_HOME, so
    the frozen app's existing "HF_HOME = bundled cache" arrangement covers this too."""
    explicit = os.getenv(_DIR_ENV)
    if explicit and explicit.strip():
        return os.path.expanduser(explicit.strip())
    hf_home = os.getenv("HF_HOME") or os.path.join(os.path.expanduser("~"), ".cache", "huggingface")
    return os.path.join(hf_home, "canongraph-onnx", MODEL_REPO.split("/")[-1])


def files_present(path: Optional[str] = None) -> bool:
    """All required files exist AND the metadata says they were exported from the model the
    spotter is configured to use. Cheap: stats files and reads one small JSON; loads nothing.

    The source check matters for `CG_SPOTTER_BACKEND=auto`: someone pointing CG_SPOTTER_MODEL at a
    different checkpoint must not be silently served the base model's ONNX export."""
    d = path or model_dir()
    if not all(os.path.isfile(os.path.join(d, f)) for f in REQUIRED_FILES):
        return False
    try:
        with open(os.path.join(d, META_FILE), encoding="utf-8") as fh:
            meta = json.load(fh)
    except (OSError, ValueError):
        return False
    want = os.getenv("CG_SPOTTER_MODEL", MODEL_REPO)
    return meta.get("source_repo") == want


def available() -> bool:
    """onnxruntime, tokenizers and numpy importable. Does NOT check for the files (see
    `files_present`) and does not load anything."""
    try:
        import numpy  # noqa: F401
        import onnxruntime  # noqa: F401
        import tokenizers  # noqa: F401
    except Exception as exc:  # noqa: BLE001
        if os.getenv("CG_DEBUG"):
            print(f"[canongraph] ONNX spotter unavailable: {type(exc).__name__}: {exc}")
        return False
    return True


def bundle_manifest(path: Optional[str] = None) -> List[Tuple[str, str]]:
    """(source, destination_dir) pairs for PyInstaller.

    Plain files in a plain directory — unlike the HF cache there are no blob symlinks to
    dereference and no refs/ to carry, so nothing needs staging. Destination mirrors `model_dir()`
    relative to HF_HOME, which the sidecar sets to `<bundle>/hf`. Raises when a file is missing so
    the spec can decide whether that is fatal."""
    d = path or model_dir()
    missing = [f for f in REQUIRED_FILES if not os.path.isfile(os.path.join(d, f))]
    if missing:
        raise FileNotFoundError(f"ONNX spotter files missing from {d}: {missing}")
    dest = os.path.join("hf", "canongraph-onnx", MODEL_REPO.split("/")[-1])
    staged = REQUIRED_FILES + tuple(f for f in OPTIONAL_FILES if os.path.isfile(os.path.join(d, f)))
    return [(os.path.join(d, f), dest) for f in staged]


# ── the schema builder (torch-free port of gliner2.inference.schema) ──────────────────────────

class StructureBuilder:
    """Port of gliner2's StructureBuilder, minus choices and validators."""

    def __init__(self, schema: "Schema", parent: str):
        self.schema = schema
        self.parent = parent
        self.fields: "OrderedDict[str, Any]" = OrderedDict()
        self.descriptions: "OrderedDict[str, str]" = OrderedDict()
        self.field_order: List[str] = []
        self._finished = False

    def field(self, name: str, dtype: str = "list", choices=None, description=None,
              threshold=None, validators=None) -> "StructureBuilder":
        if choices:
            raise NotImplementedError("gliner_onnx: structure fields with `choices` are not "
                                      "supported (the spotter does not use them)")
        if validators:
            raise NotImplementedError("gliner_onnx: field validators are not supported")
        self.fields[name] = ""
        self.field_order.append(name)
        if description:
            self.descriptions[name] = description
        self.schema._store_field_metadata(self.parent, name, dtype, threshold)
        return self

    def _auto_finish(self):
        if not self._finished:
            self.schema._field_orders[self.parent] = self.field_order
            self.schema.schema["json_structures"].append({self.parent: self.fields})
            if self.descriptions:
                self.schema.schema.setdefault("json_descriptions", {})[self.parent] = \
                    self.descriptions
            self._finished = True

    def __getattr__(self, name):
        if hasattr(self.schema, name):
            self._auto_finish()
            return getattr(self.schema, name)
        raise AttributeError(f"'{type(self).__name__}' has no attribute '{name}'")


class Schema:
    """Port of gliner2's Schema: `.entities()`, `.relations()`, `.structure().field()`, `.build()`.

    The internal dict has the SAME SHAPE as gliner2's, because the preprocessing below reads it the
    same way gliner2's processor does — including its quirks (see `_process_json_structures`)."""

    def __init__(self):
        self.schema = {
            "json_structures": [], "classifications": [], "entities": OrderedDict(),
            "relations": [], "json_descriptions": {}, "entity_descriptions": OrderedDict(),
        }
        self._field_metadata: Dict[str, Dict] = {}
        self._entity_metadata: Dict[str, Dict] = {}
        self._relation_metadata: Dict[str, Dict] = {}
        self._field_orders: Dict[str, List[str]] = {}
        self._entity_order: List[str] = []
        self._relation_order: List[str] = []
        self._active_builder: Optional[StructureBuilder] = None

    @staticmethod
    def _check(threshold):
        if threshold is not None and not 0 <= threshold <= 1:
            raise ValueError(f"Threshold must be 0-1, got {threshold}")

    def _store_field_metadata(self, parent, field, dtype, threshold):
        self._check(threshold)
        self._field_metadata[f"{parent}.{field}"] = {"dtype": dtype, "threshold": threshold}

    def _finish_builder(self):
        if self._active_builder:
            self._active_builder._auto_finish()
            self._active_builder = None

    def structure(self, name: str) -> StructureBuilder:
        if self._active_builder:
            self._active_builder._auto_finish()
        self._active_builder = StructureBuilder(self, name)
        return self._active_builder

    def classification(self, *a, **k):
        raise NotImplementedError("gliner_onnx: classification tasks are not supported "
                                  "(the spotter does not use them)")

    def entities(self, entity_types, dtype: str = "list", threshold=None) -> "Schema":
        self._finish_builder()
        if isinstance(entity_types, str):
            parsed = {entity_types: {}}
        elif isinstance(entity_types, list):
            parsed = {n: {} for n in entity_types}
        elif isinstance(entity_types, dict):
            parsed = {}
            for n, cfg in entity_types.items():
                parsed[n] = ({"description": cfg} if isinstance(cfg, str)
                             else cfg if isinstance(cfg, dict) else {})
        else:
            raise ValueError("Invalid entity_types format")
        for name, cfg in parsed.items():
            self.schema["entities"][name] = ""
            if name not in self._entity_order:
                self._entity_order.append(name)
            t = cfg.get("threshold", threshold)
            self._check(t)
            self._entity_metadata[name] = {"dtype": cfg.get("dtype", dtype), "threshold": t}
            if "description" in cfg:
                self.schema["entity_descriptions"][name] = cfg["description"]
        return self

    def relations(self, relation_types, threshold=None) -> "Schema":
        """⚠️ gliner2 1.3.2 STORES a relation's description and then NEVER PUTS IT IN THE PROMPT:
        `_process_relations` calls `_transform_schema` with no label_descriptions. The model sees
        only the relation KEY. Ported faithfully — changing it here would break parity."""
        self._finish_builder()
        if isinstance(relation_types, str):
            rels = {relation_types: {}}
        elif isinstance(relation_types, list):
            rels = {n: {} for n in relation_types}
        elif isinstance(relation_types, dict):
            rels = {n: ({"description": c} if isinstance(c, str)
                        else c if isinstance(c, dict) else {})
                    for n, c in relation_types.items()}
        else:
            raise ValueError("Invalid relation_types format")
        for name, cfg in rels.items():
            self.schema["relations"].append({name: {"head": "", "tail": ""}})
            if name not in self._relation_order:
                self._relation_order.append(name)
            self._field_orders[name] = ["head", "tail"]
            t = cfg.get("threshold", threshold)
            self._check(t)
            self._relation_metadata[name] = {"threshold": t}
        return self

    def build(self) -> Dict[str, Any]:
        self._finish_builder()
        return self.schema


# ── preprocessing (port of gliner2.processor.SchemaTransformer, inference mode only) ──────────

_WORD = re.compile(
    r"""(?:https?://[^\s]+|www\.[^\s]+)
    |[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}
    |@[a-z0-9_]+
    |\w+(?:[-_]\w+)*
    |\S""",
    re.VERBOSE | re.IGNORECASE,
)

SEP_STRUCT, SEP_TEXT = "[SEP_STRUCT]", "[SEP_TEXT]"
P_TOKEN, C_TOKEN, E_TOKEN, R_TOKEN, L_TOKEN = "[P]", "[C]", "[E]", "[R]", "[L]"
DESC_TOKEN = "[DESCRIPTION]"


def split_words(text: str) -> Iterator[Tuple[str, int, int]]:
    """gliner2's WhitespaceTokenSplitter (lower=True). Offsets index the ORIGINAL text, which is
    what makes the returned spans citable."""
    for m in _WORD.finditer(text.lower()):
        yield m.group(), m.start(), m.end()


# cg36: how a structure's fields are ordered in the prompt (part of the extract cache key)
FIELD_ORDER = "sorted"


def _transform_schema(parent: str, fields: List[str], child_prefix: str,
                      label_descriptions: Optional[Dict[str, str]] = None,
                      example_mode: str = "both") -> List[str]:
    prompt_str = parent
    if example_mode in ("descriptions", "both") and label_descriptions:
        for label, desc in [(l, d) for l, d in label_descriptions.items() if l in fields]:
            prompt_str += f" {DESC_TOKEN} {label}: {desc}"
    tokens = ["(", P_TOKEN, prompt_str, "("]
    for f in fields:
        tokens.extend([child_prefix, f])
    tokens.extend([")", ")"])
    return tokens


def schema_prompts(schema: Dict[str, Any]) -> Tuple[List[List[str]], List[str]]:
    """(schema token lists, task types), in gliner2's order: structures, entities, relations.

    STRUCTURE FIELD ORDER IS SORTED (cg36). gliner2 presents a structure's fields in a Python
    set's iteration order (`common = list(all_fields)`), which for string keys depends on
    PYTHONHASHSEED: the same build gave a different prompt in every PROCESS, the model's scores
    depend on that order, and two rebuilds of one memory differed in 13-17 of ~1,220 proposals
    (docs/cg2/EXTRACT_PERF.md section 6). The fields are now presented in sorted order, so a rebuild
    yields the same graph in any process. This departs from the torch gliner2 package (which
    still uses the set order); `FIELD_ORDER` is part of the extract cache's model identity, so
    answers computed under the old order are never reused. Measured: docs/cg2/SOURCE_R1.md."""
    if schema.get("classifications"):
        raise NotImplementedError("gliner_onnx: classification tasks are not supported")
    schemas: List[List[str]] = []
    types: List[str] = []

    if "json_structures" in schema:
        json_descs = schema.get("json_descriptions", {})
        groups: Dict[str, List[Dict]] = {}
        for item in schema["json_structures"]:
            for parent, fields in item.items():
                groups.setdefault(parent, []).append(fields)
        for parent, occurrences in groups.items():
            all_fields = set()
            for occ in occurrences:
                all_fields.update(occ.keys())
            chosen = sorted(all_fields)          # cg36: deterministic (see the docstring)
            if not chosen:
                continue
            descs = json_descs.get(parent, {})
            schemas.append(_transform_schema(parent, chosen, C_TOKEN, label_descriptions=descs,
                                             example_mode="descriptions" if descs else "none"))
            types.append("json_structures")

    if "entities" in schema:
        chosen = list(schema["entities"].keys())
        if chosen:
            descs = schema.get("entity_descriptions", {})
            schemas.append(_transform_schema("entities", chosen, E_TOKEN, label_descriptions=descs,
                                             example_mode="descriptions" if descs else "none"))
            types.append("entities")

    if "relations" in schema:
        groups = {}
        for item in schema["relations"]:
            for parent, fields in item.items():
                groups.setdefault(parent, []).append(fields)
        for parent, occurrences in groups.items():
            field_names = list(occurrences[0].keys())
            if not any(all(f in occ for f in field_names) for occ in occurrences):
                continue
            schemas.append(_transform_schema(parent, field_names, R_TOKEN))
            types.append("relations")
    return schemas, types


class _Encoded:
    __slots__ = ("input_ids", "text_word_first_positions", "schema_special_positions")

    def __init__(self, ids, words, specials):
        self.input_ids = ids
        self.text_word_first_positions = words
        self.schema_special_positions = specials


class _Tokens:
    """`tokenizer.tokenize(piece)` + `convert_tokens_to_ids`, from `tokenizers` alone.

    gliner2 tokenizes each WORD and each prompt piece separately (never the joined string) and adds
    NO [CLS]/[SEP]. Reproduced exactly: encode each piece with add_special_tokens=False. The ten
    GLiNER2 markers are added tokens in the model repo's own tokenizer.json, so "[P]" -> 128003 and
    "entities [DESCRIPTION] person: ..." splits around the marker exactly as the slow path does."""

    def __init__(self, tokenizer, special_ids: Dict[str, int]):
        tokenizer.no_truncation()
        tokenizer.no_padding()
        self._tok = tokenizer
        self._ids = lru_cache(maxsize=50_000)(self._encode)
        self.routing_ids = frozenset(special_ids[t] for t in
                                     (P_TOKEN, C_TOKEN, E_TOKEN, R_TOKEN, L_TOKEN))

    def _encode(self, piece: str) -> Tuple[int, ...]:
        return tuple(self._tok.encode(piece, add_special_tokens=False).ids)

    def ids(self, piece: str) -> Tuple[int, ...]:
        return self._ids(piece)

    def encode(self, schema_tokens_list: List[List[str]], text_tokens: List[str]) -> _Encoded:
        """Port of `_format_input_with_mapping`."""
        combined: List[str] = []
        for struct in schema_tokens_list:
            combined.extend(struct)
            combined.append(SEP_STRUCT)
        if combined:
            combined.pop()
        combined.append(SEP_TEXT)
        combined.extend(text_tokens)

        ids: List[int] = []
        words: List[int] = []
        specials: List[List[int]] = [[] for _ in schema_tokens_list]
        current_schema, found_sep, last_text = 0, False, None
        for orig_idx, token in enumerate(combined):
            if token == SEP_TEXT:
                seg, found_sep = "sep", True
            elif not found_sep:
                seg, schema_idx = "schema", current_schema
                if token == SEP_STRUCT:
                    current_schema += 1
            else:
                seg = "text"
            pos = len(ids)
            sub = self.ids(token)
            ids.extend(sub)
            if seg == "text" and sub:
                if orig_idx != last_text:
                    words.append(pos)
                    last_text = orig_idx
            elif seg == "schema" and sub and sub[0] in self.routing_ids:
                specials[schema_idx].append(pos)
        return _Encoded(ids, words, specials)


# ── the model ─────────────────────────────────────────────────────────────────────────────────

def _sigmoid(x):
    import numpy as np
    with np.errstate(over="ignore"):
        return (1.0 / (1.0 + np.exp(-x))).astype(np.float32)


class GLiNER2Onnx:
    """Drop-in for the slice of `gliner2.GLiNER2` the spotter uses: `create_schema()` and
    `extract(text, schema, threshold, format_results, include_confidence, include_spans)`.

    The four graphs are passed in as callables rather than sessions so the Python half — which is
    where parity is won or lost — is testable with fakes and no weights (tests/test_gliner_onnx.py).
    """

    def __init__(self, tokens: _Tokens, encoder, span_rep, count_pred, count_embed,
                 max_width: int = 8, max_count: int = 20, count_embed_short=None,
                 short_steps: int = 0):
        self._tokens = tokens
        # ids (1,S) int64 -> (1,S,D). cg165: every encoder call passes ONE process-wide gate sized
        # by the read width (canongraph/readgate.py), whatever pool or nesting it comes from
        from . import readgate
        self._encoder = readgate.gated(encoder)
        self._span_rep = span_rep        # (1,L,D) -> (1,L,W,D)
        self._count_pred = count_pred    # (N,D) -> (N,20)
        self._count_embed = count_embed  # (M,D) -> (max_count,M,D)
        self._count_embed_short = count_embed_short   # (M,D) -> (short_steps,M,D), same values
        self.short_steps = short_steps if count_embed_short is not None else 0
        self.max_width = max_width
        self.max_count = max_count
        self.backend = "onnx"

    def create_schema(self) -> Schema:
        return Schema()

    # -- one sample -----------------------------------------------------------------------------

    def extract(self, text: str, schema, threshold: float = 0.5, format_results: bool = True,
                include_confidence: bool = False, include_spans: bool = False) -> Dict[str, Any]:
        import numpy as np

        st = self._prepare(text, schema)
        ids = np.asarray([st["enc"].input_ids], dtype=np.int64)
        hidden = self._encoder(ids)[0]                                   # (S, D)
        return self._finish(st, hidden, threshold, format_results, include_confidence,
                            include_spans)

    def extract_many(self, items: List[Tuple[str, Any]], threshold: float = 0.5,
                     format_results: bool = True, include_confidence: bool = False,
                     include_spans: bool = False, batch_tokens: Optional[int] = None,
                     on_result=None) -> List[Dict[str, Any]]:
        """`[extract(text, schema) for text, schema in items]`, with the ENCODER run over several
        samples per call (cg31). Samples are sorted by length and packed into batches of at most
        `batch_tokens` padded tokens (`CG_SPOTTER_BATCH_TOKENS`); padding is masked, so each
        sample's hidden states equal its single-sample run up to float rounding (measured ≤1e-5
        absolute on the encoder's output; tests/test_cg31_extract_perf.py pins the agreement).
        Everything after the encoder — span_rep, counting, decoding — is the per-sample code
        `extract` runs. Results come back in `items` order; `on_result(k, result)` (cg165) is
        called for each sample as soon as it is decoded, so a caller can keep it."""
        import numpy as np

        if batch_tokens is None:
            batch_tokens = batch_token_budget()
        states = [self._prepare(t, s) for t, s in items]
        order = sorted(range(len(states)), key=lambda i: len(states[i]["enc"].input_ids))
        results: List[Any] = [None] * len(states)

        def finish(k, h):
            # each sample is decoded as soon as its encoder output exists, and its (S, D) hidden
            # states dropped — holding them for a whole document cost ~3 MB per chunk (cg31,
            # measured: +1.4 GB peak RSS on a long document before this was per group)
            results[k] = self._finish(states[k], h, threshold, format_results,
                                      include_confidence, include_spans)
            states[k] = None
            if on_result is not None:   # cg165: the caller remembers each answer as it exists
                on_result(k, results[k])

        i = 0
        while i < len(order):
            longest = len(states[order[i]]["enc"].input_ids)
            group = [order[i]]
            j = i + 1
            while j < len(order):
                n = len(states[order[j]]["enc"].input_ids)   # sorted: n is the new longest
                if n * (len(group) + 1) > batch_tokens:
                    break
                group.append(order[j])
                longest = n
                j += 1
            if len(group) == 1:
                ids = np.asarray([states[group[0]]["enc"].input_ids], dtype=np.int64)
                finish(group[0], self._encoder(ids)[0])
            else:
                ids = np.zeros((len(group), longest), dtype=np.int64)
                mask = np.zeros((len(group), longest), dtype=np.int64)
                for r, k in enumerate(group):
                    seq = states[k]["enc"].input_ids
                    ids[r, :len(seq)] = seq
                    mask[r, :len(seq)] = 1
                out = self._encoder(ids, mask)
                for r, k in enumerate(group):
                    finish(k, out[r, :len(states[k]["enc"].input_ids)])
                del out
            i = j
        return results

    def _prepare(self, text: str, schema) -> Dict[str, Any]:
        """Everything before the encoder: the schema's metadata and prompt, the word split, ids."""
        if hasattr(schema, "build"):
            meta = {
                "field_metadata": schema._field_metadata,
                "entity_metadata": schema._entity_metadata,
                "relation_metadata": schema._relation_metadata,
                "field_orders": schema._field_orders,
                "entity_order": schema._entity_order,
                "relation_order": schema._relation_order,
            }
            schema_dict = copy.deepcopy(schema.build())
        else:
            raise TypeError("gliner_onnx.extract expects a Schema from create_schema()")

        # gliner2 appends a full stop to text that does not end a sentence. Offsets are unaffected
        # (it only ever appends), and the appended "." is a word the model sees.
        if text and not text.endswith((".", "!", "?")):
            text = text + "."
        elif not text:
            text = "."

        text_tokens, start_map, end_map = [], [], []
        for tkn, s, e in split_words(text):
            text_tokens.append(tkn)
            start_map.append(s)
            end_map.append(e)

        schema_tokens_list, task_types = schema_prompts(schema_dict)
        enc = self._tokens.encode(schema_tokens_list, text_tokens)
        return {"meta": meta, "text": text, "start_map": start_map, "end_map": end_map,
                "schema_tokens_list": schema_tokens_list, "task_types": task_types, "enc": enc}

    def _finish(self, st: Dict[str, Any], hidden, threshold: float, format_results: bool,
                include_confidence: bool, include_spans: bool) -> Dict[str, Any]:
        """Everything after the encoder, for one sample's (S, D) hidden states."""
        import numpy as np

        meta, text, enc = st["meta"], st["text"], st["enc"]
        start_map, end_map = st["start_map"], st["end_map"]
        schema_tokens_list, task_types = st["schema_tokens_list"], st["task_types"]
        pos = enc.text_word_first_positions
        token_embs = hidden[pos] if pos else np.zeros((0, hidden.shape[-1]), np.float32)
        schema_embs = [hidden[p] if p else None for p in enc.schema_special_positions]

        span_rep = None
        if any(t != "classifications" for t in task_types) and token_embs.shape[0] > 0:
            span_rep = self._span_rep(token_embs[None])[0]               # (L, W, D)

        text_len = len(start_map)
        results: Dict[str, Any] = {}
        for i, (stoks, ttype) in enumerate(zip(schema_tokens_list, task_types)):
            embs = schema_embs[i]
            if len(stoks) < 4 or embs is None:
                continue
            name = stoks[2].split(f" {DESC_TOKEN} ")[0]
            self._span_result(results, name, ttype, embs, span_rep, stoks, text_len, text,
                              start_map, end_map, threshold, meta, include_confidence,
                              include_spans)

        if not format_results:
            return results
        return _format_results(results, include_confidence, meta.get("relation_order", []))

    def _span_result(self, results, name, ttype, embs, span_rep, stoks, text_len, text,
                     start_map, end_map, threshold, meta, include_confidence, include_spans):
        import numpy as np

        field_names = [stoks[j + 1] for j in range(len(stoks) - 1)
                       if stoks[j] in (E_TOKEN, C_TOKEN, R_TOKEN)]
        if not field_names:
            results[name] = [] if name == "entities" else {}
            return

        pred_count = int(np.argmax(self._count_pred(embs[0:1]), axis=1)[0])
        if pred_count <= 0 or span_rep is None:
            results[name] = [] if name == "entities" or ttype == "relations" else {}
            return

        # count_embed is exported at the full 20 steps; its output for k steps is a prefix of that
        # (asserted at export time), so slicing reproduces gliner2's k-step unroll.
        n = min(pred_count, self.max_count)
        if n <= self.short_steps:
            # cg129: the K-step graph's rows are bit-identical to the 20-step graph's first K
            proj = self._count_embed_short(embs[1:])[:n]                 # (n, M, D)
        else:
            proj = self._count_embed(embs[1:])[:n]                       # (n, M, D)
        L, W, D = span_rep.shape
        # einsum('lkd,bpd->bplk') as one matmul
        logits = (proj.reshape(-1, D) @ span_rep.reshape(-1, D).T).reshape(n, proj.shape[1], L, W)
        scores = _sigmoid(logits)

        args = (text_len, text, start_map, end_map)
        if name == "entities":
            results[name] = _entities(field_names, scores, threshold, meta, include_confidence,
                                      include_spans, *args)
        elif ttype == "relations":
            results[name] = _relations(name, field_names, scores, n, threshold, meta,
                                       include_confidence, include_spans, *args)
        else:
            results[name] = _structures(name, field_names, scores, n, threshold, meta,
                                        include_confidence, include_spans, *args)


# ── decoding (port of gliner2.inference.engine) ───────────────────────────────────────────────

def _find_spans(scores, threshold, text_len, text, start_map, end_map):
    import numpy as np
    starts, widths = np.nonzero(scores >= threshold)       # row-major, same order as torch.where
    spans = []
    for start, width in zip(starts.tolist(), widths.tolist()):
        end = start + width + 1
        if 0 <= start < text_len and end <= text_len:
            try:
                cs, ce = start_map[start], end_map[end - 1]
                t = text[cs:ce].strip()
            except (IndexError, KeyError):
                continue
            if t:
                spans.append((t, float(scores[start, width]), cs, ce))
    return spans


def _format_spans(spans, include_confidence, include_spans):
    if not spans:
        return []
    selected = []
    for t, conf, s, e in sorted(spans, key=lambda x: x[1], reverse=True):
        if not any(not (e <= x[2] or s >= x[3]) for x in selected):
            selected.append((t, conf, s, e))
    if include_spans and include_confidence:
        return [{"text": x[0], "confidence": x[1], "start": x[2], "end": x[3]} for x in selected]
    if include_spans:
        return [{"text": x[0], "start": x[2], "end": x[3]} for x in selected]
    if include_confidence:
        return [{"text": x[0], "confidence": x[1]} for x in selected]
    return [x[0] for x in selected]


def _single(spans, include_confidence, include_spans, empty):
    if not spans:
        return empty
    t, conf, s, e = spans[0]
    if include_spans and include_confidence:
        return {"text": t, "confidence": conf, "start": s, "end": e}
    if include_spans:
        return {"text": t, "start": s, "end": e}
    if include_confidence:
        return {"text": t, "confidence": conf}
    return t


def _entities(names, span_scores, threshold, meta, include_confidence, include_spans,
              text_len, text, start_map, end_map):
    scores = span_scores[0, :, -text_len:]
    out: "OrderedDict[str, Any]" = OrderedDict()
    for name in meta.get("entity_order", names):
        if name not in names:
            continue
        m = meta.get("entity_metadata", {}).get(name, {})
        t = m.get("threshold") if m.get("threshold") is not None else threshold
        spans = _find_spans(scores[names.index(name)], t, text_len, text, start_map, end_map)
        if m.get("dtype", "list") == "list":
            out[name] = _format_spans(spans, include_confidence, include_spans)
        else:
            out[name] = _single(spans, include_confidence, include_spans,
                                "" if not include_spans and not include_confidence else None)
    return [out] if out else []


def _relations(rel_name, names, span_scores, count, threshold, meta, include_confidence,
               include_spans, text_len, text, start_map, end_map):
    rt = threshold
    if rel_name in meta.get("relation_metadata", {}):
        mt = meta["relation_metadata"][rel_name].get("threshold")
        rt = mt if mt is not None else threshold
    ordered = meta.get("field_orders", {}).get(rel_name, names)
    out = []
    for inst in range(count):
        scores = span_scores[inst, :, -text_len:]
        values, data = [], []
        for fname in ordered:
            if fname not in names:
                continue
            spans = _find_spans(scores[names.index(fname)], rt, text_len, text, start_map,
                                end_map)
            if spans:
                t, conf, s, e = spans[0]
                values.append(t)
                data.append({"text": t, "confidence": conf, "start": s, "end": e})
            else:
                values.append(None)
                data.append(None)
        if len(values) == 2 and values[0] and values[1]:
            h, tl = data
            if include_spans and include_confidence:
                out.append({"head": h, "tail": tl})
            elif include_spans:
                out.append({"head": {k: h[k] for k in ("text", "start", "end")},
                            "tail": {k: tl[k] for k in ("text", "start", "end")}})
            elif include_confidence:
                out.append({"head": {k: h[k] for k in ("text", "confidence")},
                            "tail": {k: tl[k] for k in ("text", "confidence")}})
            else:
                out.append((values[0], values[1]))
    return out


def _structures(struct_name, names, span_scores, count, threshold, meta, include_confidence,
                include_spans, text_len, text, start_map, end_map):
    ordered = meta.get("field_orders", {}).get(struct_name, names)
    out = []
    for inst in range(count):
        scores = span_scores[inst, :, -text_len:]
        instance: "OrderedDict[str, Any]" = OrderedDict()
        for fname in ordered:
            if fname not in names:
                continue
            m = meta.get("field_metadata", {}).get(f"{struct_name}.{fname}", {})
            ft = m.get("threshold") if m.get("threshold") is not None else threshold
            spans = _find_spans(scores[names.index(fname)], ft, text_len, text, start_map,
                                end_map)
            if m.get("dtype", "list") == "list":
                instance[fname] = _format_spans(spans, include_confidence, include_spans)
            else:
                instance[fname] = _single(spans, include_confidence, include_spans, None)
        if any(v is not None and v != [] for v in instance.values()):
            out.append(instance)
    return out


def _dedup(items):
    """gliner2's _format_entity_dict / _format_struct list branch, dict/str cases."""
    unique, seen = [], set()
    for v in items:
        if isinstance(v, tuple):
            t, conf, s, e = v
            if t and (t.lower(), s, e) not in seen:
                seen.add((t.lower(), s, e))
                unique.append(t)
        elif isinstance(v, dict):
            t = v.get("text", "")
            if t and t.lower() not in seen:
                seen.add(t.lower())
                unique.append(v)
        else:
            if v and v.lower() not in seen:
                seen.add(v.lower())
                unique.append(v)
    return unique


def _format_struct(struct: Dict, include_confidence: bool) -> Dict:
    out = {}
    for f, v in struct.items():
        if isinstance(v, list):
            out[f] = _dedup(v)
        elif v:
            out[f] = v
        else:
            out[f] = None
    return out


def _format_results(results: Dict, include_confidence: bool,
                    requested_relations: List[str]) -> Dict[str, Any]:
    """Port of GLiNER2.format_results (no classification branch — unsupported here)."""
    formatted: Dict[str, Any] = {}
    relations: Dict[str, Any] = {}
    for key, value in results.items():
        is_relation = key in requested_relations or (
            isinstance(value, list) and value and (
                (isinstance(value[0], tuple) and len(value[0]) == 2)
                or (isinstance(value[0], dict) and "head" in value[0] and "tail" in value[0])))
        if is_relation:
            relations[key] = value if isinstance(value, list) else []
        elif isinstance(value, list):
            if not value:
                formatted[key] = {} if key == "entities" else value
            elif isinstance(value[0], dict):
                if key == "entities":
                    formatted[key] = _format_struct(value[0], include_confidence)
                else:
                    formatted[key] = [_format_struct(v, include_confidence) for v in value]
            else:
                formatted[key] = value
        elif isinstance(value, dict):
            formatted[key] = _format_struct(value, include_confidence)
        else:
            formatted[key] = value
    for rel in requested_relations:
        relations.setdefault(rel, [])
    if relations:
        formatted["relation_extraction"] = relations
    return formatted


def batch_token_budget() -> int:
    """Padded tokens per batched encoder call in `extract_many` (`CG_SPOTTER_BATCH_TOKENS`);
    1 (or anything below one sample) means one sample per call, exactly as `extract`."""
    try:
        return max(1, int(os.getenv("CG_SPOTTER_BATCH_TOKENS") or _BATCH_TOKENS_DEFAULT))
    except ValueError:
        return _BATCH_TOKENS_DEFAULT


_BATCH_TOKENS_DEFAULT = 1


# ── loading ───────────────────────────────────────────────────────────────────────────────────

_LOCK = threading.Lock()


def load(path: Optional[str] = None) -> GLiNER2Onnx:
    """Load the four sessions and the tokenizer. Raises on any failure; `spotter.model()` owns the
    retry/degrade policy, exactly as it does for the torch load."""
    import numpy as np
    import onnxruntime as ort
    from tokenizers import Tokenizer

    d = path or model_dir()
    if not files_present(d):
        missing = [f for f in REQUIRED_FILES if not os.path.isfile(os.path.join(d, f))]
        raise FileNotFoundError(f"ONNX spotter files not usable in {d} "
                                f"(missing: {missing or 'none — source_repo mismatch'})")
    with open(os.path.join(d, META_FILE), encoding="utf-8") as fh:
        meta = json.load(fh)

    opts = ort.SessionOptions()
    from . import spotter as _spotter
    threads = _spotter.intra_op_threads()          # cg31: sized to the concurrent reads
    if threads > 0:
        opts.intra_op_num_threads = threads
    # cg31: no memory-pattern planning. Every prompt+chunk has its own length, so the planned
    # pattern is re-made per shape and kept; measured (docs/cg2/EXTRACT_PERF.md) peak RSS
    # 4.8-5.2 GB -> 3.3-3.5 GB at six concurrent reads, same speed, bit-identical output.
    # `CG_SPOTTER_MEM_PATTERN=on` restores onnxruntime's default.
    if (os.getenv("CG_SPOTTER_MEM_PATTERN") or "off").strip().lower() not in ("1", "on", "true"):
        opts.enable_mem_pattern = False

    def session(name):
        return ort.InferenceSession(os.path.join(d, name), opts,
                                    providers=["CPUExecutionProvider"])

    short_path = os.path.join(d, SHORT_COUNT_FILE)
    short_steps = int((meta.get("count_embed_short") or {}).get("steps", 0))
    use_short = (os.path.isfile(short_path) and short_steps > 0
                 and (os.getenv("CG_SPOTTER_COUNT_SHORT") or "on").strip().lower()
                 not in ("0", "off", "false"))
    with _LOCK:
        enc, span, cpred, cemb = (session(n) for n in GRAPH_FILES)
        cshort = session(SHORT_COUNT_FILE) if use_short else None
        tokens = _Tokens(Tokenizer.from_file(os.path.join(d, "tokenizer.json")),
                         meta["special_token_ids"])

    def run_encoder(ids, mask=None):
        return enc.run(None, {"input_ids": ids,
                              "attention_mask": (np.ones_like(ids, dtype=np.int64)
                                                 if mask is None else mask)})[0]

    return GLiNER2Onnx(
        tokens,
        encoder=run_encoder,
        span_rep=lambda h: span.run(None, {"h": np.ascontiguousarray(h, np.float32)})[0],
        count_pred=lambda x: cpred.run(None, {"p_emb": np.ascontiguousarray(x, np.float32)})[0],
        count_embed=lambda x: cemb.run(None, {"pc_emb": np.ascontiguousarray(x, np.float32)})[0],
        max_width=int(meta.get("max_width", 8)),
        max_count=int(meta.get("max_count", 20)),
        count_embed_short=(None if cshort is None else
                           (lambda x: cshort.run(None, {"pc_emb": np.ascontiguousarray(x, np.float32)})[0])),
        short_steps=short_steps if cshort is not None else 0,
    )
