"""The torch-free GLiNER2 path — the Python half, with fake graphs and no weights.

Numeric parity with torch is measured by `scripts/gliner2_onnx_parity.py` (it needs torch AND the
~800 MB export, so it is not a CI test). What CAN be pinned without weights is everything between
the graphs — the prompt a schema becomes, the special-token routing, span decoding and result
shape — which is also where the two backends could quietly drift apart.
"""
import json
import os

import pytest

np = pytest.importorskip("numpy")
tokenizers = pytest.importorskip("tokenizers")

from canongraph import gliner_onnx as G  # noqa: E402
from canongraph import spotter as SP  # noqa: E402


# ── prompt construction ─────────────────────────────────────────────────────────────────────

def test_word_offsets_slice_the_original_text_even_though_matching_is_lowercased():
    text = "Dana Reyes joined ACME-Corp (dana@acme.io)."
    for word, s, e in G.split_words(text):
        assert text[s:e].lower() == word


def test_entity_descriptions_go_in_the_prompt_in_declaration_order():
    sch = G.Schema().entities({"person": "a human", "project": "a named effort"}).build()
    prompts, types = G.schema_prompts(sch)
    assert types == ["entities"]
    assert prompts[0] == ["(", "[P]", "entities [DESCRIPTION] person: a human "
                          "[DESCRIPTION] project: a named effort", "(",
                          "[E]", "person", "[E]", "project", ")", ")"]


def test_relation_descriptions_never_reach_the_prompt_matching_gliner2():
    """gliner2 1.3.2 stores a relation's description and drops it — the model sees the KEY only.
    Pinned because "fixing" it here would silently break parity with torch."""
    sch = G.Schema().relations({"works_for": "is employed by"}).build()
    prompts, types = G.schema_prompts(sch)
    assert types == ["relations"]
    assert prompts[0] == ["(", "[P]", "works_for", "(", "[R]", "head", "[R]", "tail", ")", ")"]


def test_task_order_is_structures_then_entities_then_relations():
    s = G.Schema().entities(["person"]).relations(["knows"])
    s = s.structure("person").field("role", dtype="str")
    _, types = G.schema_prompts(s.build())
    assert types == ["json_structures", "entities", "relations"]


@pytest.mark.parametrize("build", [
    lambda: G.Schema().classification("sentiment", ["pos", "neg"]),
    lambda: G.Schema().structure("p").field("x", choices=["a", "b"]),
])
def test_unsupported_features_refuse_at_schema_time(build):
    with pytest.raises(NotImplementedError):
        build()


# ── files ───────────────────────────────────────────────────────────────────────────────────

def _fake_export(d, source=G.MODEL_REPO):
    for f in G.REQUIRED_FILES:
        with open(os.path.join(d, f), "w") as fh:
            fh.write("{}")
    with open(os.path.join(d, G.META_FILE), "w") as fh:
        json.dump({"source_repo": source}, fh)


def test_files_present_needs_every_file(tmp_path):
    assert not G.files_present(str(tmp_path))
    _fake_export(str(tmp_path))
    assert G.files_present(str(tmp_path))
    os.remove(tmp_path / "encoder.onnx.data")
    assert not G.files_present(str(tmp_path))


def test_an_export_of_a_different_checkpoint_is_not_used(tmp_path, monkeypatch):
    _fake_export(str(tmp_path), source="fastino/gliner2-large-v1")
    monkeypatch.delenv("CG_SPOTTER_MODEL", raising=False)
    assert not G.files_present(str(tmp_path))


def test_model_dir_follows_hf_home_so_the_frozen_app_finds_its_bundle(monkeypatch):
    monkeypatch.delenv("CG_SPOTTER_ONNX_DIR", raising=False)
    monkeypatch.setenv("HF_HOME", "/bundle/hf")
    assert G.model_dir() == "/bundle/hf/canongraph-onnx/gliner2-base-v1"


def test_bundle_manifest_lands_where_model_dir_will_look(tmp_path):
    _fake_export(str(tmp_path))
    pairs = G.bundle_manifest(str(tmp_path))
    assert {os.path.basename(s) for s, _ in pairs} == set(G.REQUIRED_FILES)
    assert {d for _, d in pairs} == {os.path.join("hf", "canongraph-onnx", "gliner2-base-v1")}


def test_bundle_manifest_raises_on_a_missing_file(tmp_path):
    with pytest.raises(FileNotFoundError):
        G.bundle_manifest(str(tmp_path))


# ── decoding, end to end through fake graphs ────────────────────────────────────────────────

D = 4
SPECIAL = {t: 100 + i for i, t in enumerate(
    ["[SEP_STRUCT]", "[SEP_TEXT]", "[P]", "[C]", "[E]", "[R]", "[L]", "[EXAMPLE]", "[OUTPUT]",
     "[DESCRIPTION]"])}


def _tokenizer():
    from tokenizers import Tokenizer, models, pre_tokenizers
    vocab = {"[UNK]": 0}
    tok = Tokenizer(models.WordLevel(vocab, unk_token="[UNK]"))
    tok.pre_tokenizer = pre_tokenizers.Whitespace()
    tok.add_special_tokens(list(SPECIAL))
    # ids assigned by add_special_tokens start after the vocab; remap SPECIAL to match
    return tok, {t: tok.token_to_id(t) for t in SPECIAL}


def _model(hot_word: int, count: int = 1, hot_field: int = 0, hot_score: float = 10.0):
    """Graphs rigged so exactly one (word, width 0) span fires for one field.

    count_embed gives field m the one-hot vector e_m; span_rep puts `hot_score` on dimension
    `hot_field` at (hot_word, width 0) and zeros elsewhere, so every other span scores sigmoid(0)
    = 0.5 — below a 0.6 threshold."""
    tok, special = _tokenizer()

    def span_rep(h):
        L = h.shape[1]
        out = np.zeros((1, L, 8, D), np.float32)
        if hot_word < L:
            out[0, hot_word, 0, hot_field] = hot_score
        return out

    def count_pred(x):
        logits = np.zeros((x.shape[0], 20), np.float32)
        logits[:, count] = 1.0
        return logits

    def count_embed(x):
        m = x.shape[0]
        out = np.zeros((20, m, D), np.float32)
        for i in range(m):
            out[:, i, i % D] = 1.0
        return out

    return G.GLiNER2Onnx(G._Tokens(tok, special),
                         encoder=lambda ids: np.zeros((1, ids.shape[1], D), np.float32),
                         span_rep=span_rep, count_pred=count_pred, count_embed=count_embed)


def test_an_entity_comes_back_with_offsets_that_slice_the_source():
    text = "Yesterday Dana joined"
    m = _model(hot_word=1)                         # "dana"
    out = m.extract(text, m.create_schema().entities({"person": "a human"}),
                    threshold=0.6, include_spans=True, include_confidence=True)
    [hit] = out["entities"]["person"]
    assert text[hit["start"]:hit["end"]] == "Dana" == hit["text"]
    assert hit["confidence"] == pytest.approx(1 / (1 + np.exp(-10.0)), abs=1e-6)


def test_a_zero_count_prediction_means_no_entities():
    m = _model(hot_word=1, count=0)
    out = m.extract("Yesterday Dana joined", m.create_schema().entities(["person"]),
                    threshold=0.6, include_spans=True, include_confidence=True)
    assert out == {"entities": {}}


def test_a_requested_relation_is_always_present_even_when_empty():
    m = _model(hot_word=1, count=0)
    s = m.create_schema().entities(["person"]).relations(["knows"])
    out = m.extract("Dana knows Marcus", s, threshold=0.6, include_spans=True,
                    include_confidence=True)
    assert out["relation_extraction"] == {"knows": []}


def test_a_relation_needs_both_ends():
    """Only the head field fires, so no instance is returned — gliner2's rule."""
    m = _model(hot_word=0, count=1, hot_field=0)
    s = m.create_schema().relations(["knows"])
    out = m.extract("Dana knows Marcus", s, threshold=0.6, include_spans=True,
                    include_confidence=True)
    assert out["relation_extraction"] == {"knows": []}


def test_the_onnx_model_drives_the_real_spotter_contract(monkeypatch):
    """Through `spotter.extract` — verification, basis, thresholds — not just the raw dict."""
    text = "Yesterday Dana joined"
    m = _model(hot_word=1)
    monkeypatch.setattr(SP, "model", lambda: m)
    found = SP.extract(text, m.create_schema().entities({"person": "a human"}), threshold=0.85)
    assert found["available"] is True
    [e] = found["entities"]
    assert (e["entity_type"], e["text"], e["basis"]) == ("person", "Dana", SP.BASIS_EXTRACTED)


def test_text_without_a_full_stop_gets_one_like_gliner2():
    """gliner2 appends '.', which becomes a word the model sees. Offsets are unaffected."""
    seen = {}
    m = _model(hot_word=99)

    def spy(h):
        seen["L"] = h.shape[1]
        return np.zeros((1, h.shape[1], 8, D), np.float32)

    m._span_rep = spy
    m.extract("Dana joined", m.create_schema().entities(["person"]))
    assert seen["L"] == 3                          # dana, joined, .
