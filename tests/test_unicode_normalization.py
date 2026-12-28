"""Unicode NFKC + casefold identity normalization (pre-launch resolution-quality audit).

`LogStoreBase._normalize` underpins ALL identity derivation (derive_key / natural key), so a
precomposed accented name (NFC, "Café") and its decomposed form (NFD, "Café") — which
are byte-different but the SAME string to a human — must resolve to the SAME entity, or dedup
silently fails on international data. NFKC canonicalizes composition/compatibility; casefold is
the correct case-insensitive fold. Both the incremental (apply_incremental) and full-replay paths
key through the same `_normalize`, so this is a resolution-QUALITY improvement, not a divergence.
For ASCII the fold is a no-op (casefold==lower, NFKC==identity), so existing data is unaffected.
"""
import pytest

from canongraph.backends.log_base import LogStoreBase


def _company(name):
    return {"kind": "entity", "entity_type": "company",
            "payload": {"properties": {"name": name}}}


# ── unit: _normalize itself folds composition + compatibility + case ──────────────────────

def test_normalize_nfc_and_nfd_are_equal():
    nfc = "Café"        # é as a single precomposed code point (U+00E9)
    nfd = "Café"       # e + COMBINING ACUTE ACCENT (U+0301)
    assert nfc != nfd                                   # byte-different inputs …
    assert LogStoreBase._normalize(nfc) == LogStoreBase._normalize(nfd)   # … one identity


def test_normalize_folds_fullwidth_compatibility_variant():
    fullwidth = "ＡＣＭＥ"   # 'ACME' in fullwidth (compatibility) letters
    assert LogStoreBase._normalize(fullwidth) == LogStoreBase._normalize("ACME") == "acme"


def test_normalize_casefolds_beyond_lower():
    # German sharp s casefolds to 'ss' (str.lower leaves it as 'ß') — casefold is the correct fold.
    assert LogStoreBase._normalize("STRAßE") == LogStoreBase._normalize("strasse")


def test_normalize_ascii_unchanged():
    """ASCII must be byte-identical to the old lower()+whitespace-collapse behavior."""
    for s in ["Acme Inc", "  ACME   inc ", "deal-Alpha_1", "A B  C", "name=acme\x1fx=y"]:
        assert LogStoreBase._normalize(s) == " ".join(s.lower().split())


# ── both backends: NFC vs NFD resolve to the SAME entity (replay path) ────────────────────

def test_nfc_nfd_resolve_same_entity_replay(log_store):
    s = log_store
    nfc, nfd = "Café", "Café"
    s.append_events([_company(nfc)])
    s.replay()
    id_nfc = s.find_endpoint_id("company", nfc)
    id_nfd = s.find_endpoint_id("company", nfd)
    assert id_nfc is not None
    assert id_nfc == id_nfd, "NFC and NFD forms of the same name resolved to different entities"
    # A fullwidth/compatibility variant of an ASCII name folds onto that ASCII entity too.
    s.append_events([_company("ACME")])
    s.replay()
    ascii_id = s.find_endpoint_id("company", "ACME")
    assert ascii_id is not None
    assert s.find_endpoint_id("company", "ＡＣＭＥ") == ascii_id


def test_nfc_nfd_resolve_same_entity_incremental(log_store):
    """The incremental materialization path keys through the SAME _normalize, so a second
    (decomposed) ingest lands on the same entity_id — no divergence between the two write paths."""
    s = log_store
    nfc, nfd = "Café", "Café"
    s.append_events([_company(nfc)])
    s.apply_incremental()
    id_nfc = s.find_endpoint_id("company", nfc)
    assert id_nfc is not None
    # Re-ingest the decomposed form incrementally: it must resolve to the existing entity.
    s.append_events([_company(nfd)])
    s.apply_incremental()
    assert s.count_entities() == 1                      # NOT a second, duplicate company
    assert s.find_endpoint_id("company", nfd) == id_nfc


def test_derive_key_nfc_nfd_identical(log_store):
    s = log_store
    k_nfc = s.derive_key("company", {"name": "Café"})
    k_nfd = s.derive_key("company", {"name": "Café"})
    assert k_nfc == k_nfd
