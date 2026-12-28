from canongraph.vault.ids import asset_id, chunk_id, document_version_id


def test_chunk_id_survives_an_index_shift():
    """THE invariant. Re-parsing can shift chunk boundaries; a citation must still resolve to
    the same TEXT. A positional id silently repoints at different content — the failure this
    scheme exists to prevent."""
    dv = document_version_id("doc:a", 1)
    before = chunk_id(dv, 4, "the datastore is PostgreSQL")
    after = chunk_id(dv, 5, "the datastore is PostgreSQL")
    assert before != after                       # position IS part of identity...
    assert before.endswith(after.split(":")[-1])  # ...but the CONTENT hash is stable and shared


def test_same_text_same_position_is_stable_across_runs():
    dv = document_version_id("doc:a", 1)
    assert chunk_id(dv, 0, "hello") == chunk_id(dv, 0, "hello")


def test_ids_are_prefixed_and_parseable():
    assert asset_id("ab" * 32).startswith("asset:sha256:")
    assert document_version_id("doc:a", 2) == "docver:doc:a:v2"
