"""cg31 — extraction speed levers, each pinned to the behaviour it must not change.

* `GLiNER2Onnx.extract_many` batches the ENCODER over several texts (padding masked) and must
  return exactly what one `extract` per text returns, in order.
* `spotter.extract_many` runs the same two passes over a whole document's chunks and must equal
  `[spotter.extract(t) for t in texts]` — entities, relations, attached properties.
* `extract_cache`: a text the model already read under the same schema and threshold is answered
  from the cache; the key moves with the schema, the threshold, the text and the model; a reused
  answer cites the NEW chunk (offsets are chunk-relative until `to_proposals` shifts them).

Deliberate breaks (applied, seen to fail, reverted):
  * extract_many storing each result at its length-sorted position instead of its item index
    -> the order test fails;
  * dropping the attention mask in a batched call (mask all ones) -> the padding test fails
    (the toy encoder below lets padding leak into every real position when unmasked);
  * leaving the threshold out of `extract_cache.key` -> the key test fails;
  * spotter.extract_many attaching properties to the wrong text index -> the parity test fails;
  * `next_queued` ignoring `priority` with CG_EXTRACT_PRIORITY=on -> the queue test fails.
"""
import json

import pytest

np = pytest.importorskip("numpy")
pytest.importorskip("tokenizers")

from canongraph import extract_cache as XC  # noqa: E402
from canongraph import gliner_onnx as G  # noqa: E402
from canongraph import spotter as SP  # noqa: E402

D = 8
SPECIAL = ["[SEP_STRUCT]", "[SEP_TEXT]", "[P]", "[C]", "[E]", "[R]", "[L]", "[EXAMPLE]",
           "[OUTPUT]", "[DESCRIPTION]"]
WORDS = ["dana", "marcus", "acme", "joined", "leads", "the", "team", "at", "cto", "is", "and",
         "works", ".", ",", "(", ")", "entities", "person", "organization", "role", "knows",
         "works_at", "head", "tail", "a", "human", "company"]


def _tokenizer():
    from tokenizers import Tokenizer, models, pre_tokenizers
    vocab = {"[UNK]": 0}
    for w in WORDS:
        vocab.setdefault(w, len(vocab))
    tok = Tokenizer(models.WordLevel(vocab, unk_token="[UNK]"))
    tok.pre_tokenizer = pre_tokenizers.Whitespace()
    tok.add_special_tokens(SPECIAL)
    return tok, {t: tok.token_to_id(t) for t in SPECIAL}


HOT = {"dana": 0, "marcus": 0, "acme": 1, "cto": 2}


def _model(calls=None):
    """A content-dependent toy: a token's hidden state is a function of its own id, PLUS the mean
    of every unmasked token in its row times a small factor — so an unmasked pad would change
    every real position (which is how the padding test can fail), while a masked one cannot."""
    tok, special = _tokenizer()
    id_to_word = {v: k for k, v in tok.get_vocab().items()}

    def embed(i):
        v = np.zeros(D, np.float32)
        w = id_to_word.get(int(i), "")
        if w in HOT:
            v[HOT[w]] = 12.0
        v[7] = (int(i) % 5) * 0.01
        return v

    def encoder(ids, mask=None):
        if calls is not None:
            calls.append(ids.shape)
        mask = np.ones_like(ids) if mask is None else mask
        out = np.stack([np.stack([embed(i) for i in row]) for row in ids]).astype(np.float32)
        for b in range(ids.shape[0]):
            m = mask[b].astype(bool)
            ctx = out[b, m].mean(0) * 0.001
            out[b] = out[b] + ctx
        return out

    def span_rep(h):
        L = h.shape[1]
        out = np.zeros((1, L, 8, D), np.float32)
        out[0, :, 0, :] = h[0]
        return out

    def count_pred(x):
        logits = np.zeros((x.shape[0], 20), np.float32)
        logits[:, 1] = 1.0
        return logits

    def count_embed(x):
        m = x.shape[0]
        out = np.zeros((20, m, D), np.float32)
        for i in range(m):
            # two fields (person/organization, head/tail): dims 0 and 1; a one-field structure
            # (`role`): dim 2, the "cto" word
            out[:, i, 2 if m == 1 else i % 3] = 1.0
        return out

    return G.GLiNER2Onnx(G._Tokens(tok, special), encoder=encoder, span_rep=span_rep,
                         count_pred=count_pred, count_embed=count_embed)


TEXTS = ["Dana joined Acme", "Marcus leads the team at Acme , and Dana is the CTO",
         "the team", "Acme", "Dana works at Acme and Marcus knows Dana"]


def _schema(m):
    return m.create_schema().entities({"person": "a human", "organization": "a company"}) \
        .relations(["works_at", "knows"])


@pytest.mark.parametrize("budget", [1, 10, 60, 10_000])
def test_extract_many_equals_one_extract_per_text_in_item_order(budget):
    calls = []
    m = _model(calls)
    s = _schema(m)
    want = [m.extract(t, s, threshold=0.6, include_spans=True, include_confidence=True)
            for t in TEXTS]
    calls.clear()
    got = m.extract_many([(t, s) for t in TEXTS], threshold=0.6, include_spans=True,
                         include_confidence=True, batch_tokens=budget)
    assert json.dumps(got, sort_keys=True) == json.dumps(want, sort_keys=True)
    assert sum(c[0] for c in calls) == len(TEXTS)          # every text encoded exactly once
    if budget == 10_000:
        assert len(calls) == 1                              # ...in one call


def test_a_batched_encoder_call_masks_its_padding():
    seen = []
    m = _model()
    real = m._encoder

    def spy(ids, mask=None):
        seen.append((ids.copy(), None if mask is None else mask.copy()))
        return real(ids, mask)
    m._encoder = spy
    s = _schema(m)
    m.extract_many([(t, s) for t in TEXTS], threshold=0.6, batch_tokens=10_000)
    ids, mask = seen[0]
    assert mask is not None and ids.shape == mask.shape
    lengths = mask.sum(1)
    assert len(set(lengths.tolist())) > 1                   # mixed lengths, so padding exists
    for row, n in zip(ids, lengths):
        assert (row[n:] == 0).all()


def test_batch_budget_env(monkeypatch):
    monkeypatch.delenv("CG_SPOTTER_BATCH_TOKENS", raising=False)
    assert G.batch_token_budget() == G._BATCH_TOKENS_DEFAULT
    monkeypatch.setenv("CG_SPOTTER_BATCH_TOKENS", "4096")
    assert G.batch_token_budget() == 4096
    monkeypatch.setenv("CG_SPOTTER_BATCH_TOKENS", "junk")
    assert G.batch_token_budget() == G._BATCH_TOKENS_DEFAULT


def _prop_schema(m):
    return m.create_schema().structure("person").field("role", dtype="str")


def test_spotter_extract_many_equals_extract_per_text(monkeypatch):
    m = _model()
    monkeypatch.setattr(SP, "model", lambda: m)
    monkeypatch.setenv("CG_SPOTTER_BATCH_TOKENS", "100000")
    s, ps = _schema(m), _prop_schema(m)
    ends = {"works_at": ("person", "organization"), "knows": ("person", "person")}
    texts = TEXTS + ["Dana is the CTO .\n\nMarcus leads the team at Acme"]
    want = [SP.extract(t, s, threshold=0.7, endpoints=ends, property_schema=ps) for t in texts]
    got = SP.extract_many(texts, s, threshold=0.7, endpoints=ends, property_schema=ps)
    assert json.dumps(got, sort_keys=True, default=list) == \
        json.dumps(want, sort_keys=True, default=list)
    assert any(e.get("properties") for f in want for e in f["entities"])  # the pass did attach


def test_a_failed_batch_falls_back_to_one_text_at_a_time(monkeypatch):
    m = _model()
    monkeypatch.setattr(SP, "model", lambda: m)

    def boom(*a, **k):
        raise RuntimeError("batch broke")
    m.extract_many = boom
    s = _schema(m)
    want = [SP.extract(t, s, threshold=0.7) for t in TEXTS]
    assert SP.extract_many(TEXTS, s, threshold=0.7) == want


# ── the content cache ───────────────────────────────────────────────────────────────────────

def test_cache_key_moves_with_every_input():
    base = XC.key("m", "sig", 0.6, "text")
    assert base == XC.key("m", "sig", 0.6, "text")
    for other in (XC.key("m2", "sig", 0.6, "text"), XC.key("m", "sig2", 0.6, "text"),
                  XC.key("m", "sig", 0.85, "text"), XC.key("m", "sig", 0.6, "text ")):
        assert other != base


def test_schema_signature_moves_with_the_schema():
    m = _model()
    a = XC.schema_signature(_schema(m))
    assert a == XC.schema_signature(_schema(m))
    b = XC.schema_signature(m.create_schema().entities({"person": "a person"})
                            .relations(["works_at", "knows"]))
    c = XC.schema_signature(m.create_schema().entities({"person": "a human",
                                                        "organization": "a company"})
                            .relations(["works_at"]))
    assert len({a, b, c}) == 3


def test_a_cached_answer_replaces_the_model_and_equals_it(tmp_path, monkeypatch):
    calls = []
    m = _model(calls)
    monkeypatch.setattr(SP, "model", lambda: m)
    cache = XC.Cache(str(tmp_path / XC.FILE))
    s, ps = _schema(m), _prop_schema(m)
    first_stats, second_stats = {}, {}
    first = SP.extract_many(TEXTS, s, threshold=0.7, property_schema=ps, cache=cache,
                            stats=first_stats)
    n = len(calls)
    assert n > 0 and first_stats.get("chunks_reused", 0) == 0
    second = SP.extract_many(TEXTS, s, threshold=0.7, property_schema=ps, cache=cache,
                             stats=second_stats)
    assert len(calls) == n                                    # the model was not asked again
    assert second_stats["chunks_reused"] == first_stats["chunks_read"] == len(TEXTS)
    assert second_stats["paragraphs_reused"] == first_stats["paragraphs_read"] > 0
    assert second_stats.get("chunks_read", 0) == second_stats.get("paragraphs_read", 0) == 0
    assert json.dumps(second, sort_keys=True, default=list) == \
        json.dumps(first, sort_keys=True, default=list)
    # a different threshold is a different question
    SP.extract_many(TEXTS[:1], s, threshold=0.5, cache=cache)  # main pass runs at min(0.5, 0.6)
    assert len(calls) > n


def test_a_reused_answer_cites_the_new_document(tmp_path, monkeypatch):
    m = _model()
    monkeypatch.setattr(SP, "model", lambda: m)
    cache = XC.Cache(str(tmp_path / XC.FILE))
    s = _schema(m)
    text = "Dana joined Acme"
    [a] = SP.extract_many([text], s, threshold=0.7, cache=cache)
    [b] = SP.extract_many([text], s, threshold=0.7, cache=cache)      # from the cache
    doc_b = "Intro line.\n" + text
    chunk_b = {"chunk_id": "c-b", "char_start": len("Intro line.\n"), "text": text}
    props = SP.to_proposals("doc-b", chunk_b, b)
    ents = [p for p in props if p["change"]["kind"] == "entity"]
    assert ents
    for p in ents:
        [ev] = p["evidence"][:1]
        assert ev["doc_id"] == "doc-b" and ev["chunk_id"] == "c-b"
        assert doc_b[ev["char_start"]:ev["char_end"]] == p["change"]["entity_key"]


def test_cache_is_bounded_and_disposable(tmp_path, monkeypatch):
    monkeypatch.setenv("CG_EXTRACT_CACHE_MAX", "1000")
    cache = XC.Cache(str(tmp_path / XC.FILE))
    cache.put_many({f"k{i}": {"i": i} for i in range(1500)})
    n = cache._conn.execute("SELECT COUNT(*) FROM raw").fetchone()[0]
    assert n == 1000
    assert cache.get_many(["k1499"]) == {"k1499": {"i": 1499}}
    assert cache.get_many(["k0"]) == {}                       # oldest went first
    monkeypatch.setenv("CG_EXTRACT_CACHE", "off")
    assert XC.for_data_dir(str(tmp_path)) is None


# ── through the real per-document pass ──────────────────────────────────────────────────────

from canongraph import server as S  # noqa: E402
from canongraph import extraction_jobs as XJ  # noqa: E402


class _Fake:
    """Types every known name; counts how many texts the 'model' was asked to read."""
    NAMES = {"person": ("Daniel Ferreira", "Maya Okonkwo"),
             "organization": ("Harbor Analytics", "Cortland Freight")}

    def __init__(self):
        self.calls = 0

    def create_schema(self):
        return self

    def __getattr__(self, name):
        return lambda *a, **k: self

    def extract(self, text, schema, **kw):
        self.calls += 1
        ents = {}
        for t, names in self.NAMES.items():
            ents[t] = [{"text": n, "start": text.index(n), "end": text.index(n) + len(n),
                        "confidence": 0.99} for n in names if n in text]
        return {"entities": ents, "relation_extraction": {}}


@pytest.fixture()
def mem(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_AUTO_ACCEPT_MIN", "CG_AUTH_TOKEN", "CG_TOKENS", "CG_EXTRACT_CACHE"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("CG_SPOTTER", "on")
    monkeypatch.setenv("CG_EXTRACTION_MODE", "inline")
    from canongraph import profile as P
    P.create_profile("xc", topology_src="topologies/tech-diligence.yaml")
    P.set_active_profile("xc")
    S._reset_backend()
    SP._reset_for_tests()
    XC._reset_for_tests()
    yield S
    S._reset_backend()
    SP._reset_for_tests()
    XC._reset_for_tests()


TEXT = ("Daniel Ferreira is the Chief Financial Officer of Harbor Analytics.\n\n"
        "Maya Okonkwo founded Cortland Freight in 2017.")


def test_a_copy_is_answered_from_the_cache_and_cites_itself(mem, monkeypatch):
    fake = _Fake()
    monkeypatch.setattr(SP, "model", lambda: fake)
    mem.ingest_document("orig.md", TEXT, source="orig.md")
    first = fake.calls
    assert first > 0
    mem.ingest_document("copy.md", "Preface.\n\n" + TEXT, source="copy.md")
    rep = mem._job_store().get("copy.md")["report"]
    assert rep["reused"]["chunks_reused"] >= 0          # a different chunking may miss: fine
    mem.ingest_document("copy2.md", TEXT, source="copy2.md")
    rep2 = mem._job_store().get("copy2.md")["report"]
    assert rep2["reused"]["chunks_read"] == 0 and rep2["reused"]["chunks_reused"] >= 1
    assert rep2["reused"]["near_duplicate"] is True
    # every finding of the copy cites the copy
    s = mem._store()
    props = [p for p in s.query("SELECT payload FROM event_log WHERE kind='proposal_created'")]
    cites = [json.loads(p["payload"]) for p in props]
    ev = [e for c in cites for e in (c.get("evidence") or []) if e.get("doc_id") == "copy2.md"]
    assert ev, "the copy's findings must cite the copy"
    doc = s.get_document("copy2.md")["text"]
    for e in ev:
        assert doc[e["char_start"]:e["char_end"]].strip()


def test_switching_the_cache_off_reads_everything(mem, monkeypatch):
    monkeypatch.setenv("CG_EXTRACT_CACHE", "off")
    fake = _Fake()
    monkeypatch.setattr(SP, "model", lambda: fake)
    mem.ingest_document("a.md", TEXT, source="a.md")
    n = fake.calls
    mem.ingest_document("b.md", TEXT, source="b.md")
    assert fake.calls == 2 * n
    assert "reused" not in (mem._job_store().get("b.md")["report"] or {})


# ── which document runs next ────────────────────────────────────────────────────────────────

from canongraph import extract_priority as XP  # noqa: E402


@pytest.mark.parametrize("name,cls", [
    ("2025 Technology Strategy Overview.docx", XP.SUBJECT),
    ("Board Meeting Q3 - FINAL.pdf", XP.SUBJECT),
    ("Battle Cards - Copy.pptx", XP.COPY),
    ("Battle Cards - Copy 1.pptx", XP.COPY),
    ("Deck (1).pptx", XP.COPY),
    ("Annual Leave Policy.pdf", XP.LOW_VALUE),
    ("Website Terms and Conditions.docx", XP.LOW_VALUE),
    ("Mutual NDA.pdf", XP.LOW_VALUE),
    ("Pipeline report 260703.xlsx", XP.ORDINARY),
    ("Copywriting guide.docx", XP.ORDINARY),
])
def test_classify_by_name(name, cls):
    assert XP.classify(name)["class"] == cls


def test_text_opening_marks_boilerplate_and_recency_orders_within_a_class():
    assert XP.classify("doc.pdf", "PRIVACY NOTICE\nThis Privacy Policy sets out")["class"] == \
        XP.LOW_VALUE
    newer = XP.classify("a.pdf", None, 24300)["priority"]
    older = XP.classify("b.pdf", None, 24200)["priority"]
    undated = XP.classify("c.pdf")["priority"]
    assert newer > older > undated
    assert XP.classify("Strategy.pdf")["priority"] > XP.classify("x.pdf", None, 99999)["priority"]
    assert XP.classify("x.pdf")["priority"] > XP.classify("y - Copy.pdf", None, 24300)["priority"]


def test_the_queue_runs_the_highest_priority_first_and_can_be_switched_off(tmp_path, monkeypatch):
    js = XJ.JobStore(str(tmp_path / "jobs.sqlite"))
    js.enqueue("old-policy", "v", priority=XP.classify("Leave Policy.pdf")["priority"])
    js.enqueue("strategy", "v", priority=XP.classify("Strategy Overview.pdf")["priority"],
               priority_meta={"class": "subject", "why": ["name"]})
    js.enqueue("plain", "v", priority=XP.classify("notes.pdf")["priority"])
    monkeypatch.delenv("CG_EXTRACT_PRIORITY", raising=False)
    assert js.next_queued()["doc_id"] == "old-policy"          # off by default: oldest first
    monkeypatch.setenv("CG_EXTRACT_PRIORITY", "on")
    assert js.next_queued()["doc_id"] == "strategy"
    assert json.loads(js.next_queued()["priority_meta"])["class"] == "subject"
    monkeypatch.setenv("CG_EXTRACT_PRIORITY", "off")
    assert js.next_queued()["doc_id"] == "old-policy"          # oldest request first, as before
    monkeypatch.setenv("CG_EXTRACT_PRIORITY", "on")
    js.claim("strategy", "v", "me:1")
    assert js.next_queued()["doc_id"] == "plain"


def test_an_old_job_table_gains_the_priority_columns(tmp_path):
    import sqlite3
    p = str(tmp_path / "old.sqlite")
    c = sqlite3.connect(p)
    c.execute("CREATE TABLE extraction_job (doc_id TEXT PRIMARY KEY, version_id TEXT, state TEXT "
              "NOT NULL, requested_at TEXT, started_at TEXT, finished_at TEXT, owner TEXT, "
              "attempts INTEGER NOT NULL DEFAULT 0, reason TEXT, report TEXT)")
    c.execute("INSERT INTO extraction_job (doc_id, version_id, state, requested_at) VALUES "
              "('d', 'v', 'queued', '2026-01-01')")
    c.commit()
    c.close()
    js = XJ.JobStore(p)
    row = js.next_queued()
    assert row["doc_id"] == "d" and row["priority"] == 0


def test_a_redaction_wipes_the_remembered_answers(mem, monkeypatch):
    """The cache holds document words (entity names, roles). Forgetting a document must not leave
    them in extract_cache.sqlite. DELIBERATE-BREAK (applied, failed, restored): dropping the
    `_xc.wipe` call from `server._scrub_graph` — the rows survived the redaction."""
    import os
    import sqlite3
    fake = _Fake()
    monkeypatch.setattr(SP, "model", lambda: fake)
    mem.ingest_document("secret.md", TEXT, source="secret.md")
    path = os.path.join(mem._resolved().data_dir, XC.FILE)

    def rows():
        c = sqlite3.connect(path)
        try:
            return c.execute("SELECT COUNT(*) FROM raw").fetchone()[0]
        finally:
            c.close()
    assert rows() > 0
    mem.redact("secret.md")
    assert rows() == 0
    with open(path, "rb") as fh:
        assert b"Harbor Analytics" not in fh.read()
