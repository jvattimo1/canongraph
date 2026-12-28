from canongraph.embed_cache import EmbedCache


class SpyEmbedder:
    """Deterministic fake embed_fn: records every batch of chunks it's asked to embed and
    returns a stable per-text vector, so tests can assert cache hits (not re-embedded) and
    identical-vector correctness."""

    def __init__(self):
        self.calls = []  # list of the chunk-lists it was asked to embed

    def embed(self, texts):
        texts = list(texts)
        self.calls.append(texts)
        return [[float(len(t)), float(ord(t[0]) if t else 0.0), 3.0] for t in texts]

    @property
    def embedded(self):
        """Flat list of every chunk this spy was ever asked to embed."""
        return [t for batch in self.calls for t in batch]


def test_cache_hit_miss_and_identical(tmp_path):
    path = str(tmp_path / "embed_cache.sqlite")
    spy = SpyEmbedder()
    cache = EmbedCache(path, "prov:model:3")

    first = cache.embed_cached(["a", "b"], spy.embed)
    assert len(first) == 2
    assert spy.calls == [["a", "b"]]  # both were misses, embedded in ONE batch

    second = cache.embed_cached(["a", "b", "c"], spy.embed)
    assert len(second) == 3
    # Only "c" was a miss; a,b served from cache.
    assert spy.calls == [["a", "b"], ["c"]]

    # Order preserved and cached vectors identical to fresh ones.
    assert second[0] == first[0]
    assert second[1] == first[1]
    cache.close()


def test_embedder_change_never_reuses_stale_vectors(tmp_path):
    """The same cache file opened with a DIFFERENT embedder_identity must NOT serve the first
    embedder's vectors (keys include the identity), so switching embedders never yields a
    wrong-dim/wrong-model vector from the cache."""
    path = str(tmp_path / "embed_cache.sqlite")

    # Populate under identity "a:m1:256" with a 256-dim-ish sentinel vector.
    class FirstEmbedder:
        def embed(self, texts):
            return [[1.0] * 4 for _ in texts]  # sentinel "first embedder" vectors

    c1 = EmbedCache(path, "a:m1:256")
    c1.embed_cached(["x"], FirstEmbedder().embed)
    c1.close()

    # Reopen SAME path with a DIFFERENT identity; "x" must be a miss (f gets called).
    c2 = EmbedCache(path, "b:m2:384")
    spy = SpyEmbedder()
    out = c2.embed_cached(["x"], spy.embed)
    assert spy.embedded == ["x"]          # cache MISS under the new identity — f was called
    assert out[0] != [1.0] * 4            # not the first embedder's stale vector
    c2.close()


def test_empty_chunks_returns_empty(tmp_path):
    cache = EmbedCache(str(tmp_path / "c.sqlite"), "prov:model:3")
    spy = SpyEmbedder()
    assert cache.embed_cached([], spy.embed) == []
    assert spy.calls == []
    cache.close()


def test_a_close_during_use_never_crashes_and_the_cache_then_acts_empty(tmp_path):
    """A backend reset closes the cache while an import on another thread still holds it. That
    used to close the connection in the middle of the other thread's query (a segfault on CI).
    Now close waits for the query, and afterwards a lookup is a miss and a write is dropped."""
    import threading
    from canongraph.embed_cache import EmbedCache

    cache = EmbedCache(str(tmp_path / "embed.sqlite"), "model-a")
    chunks = [f"passage number {i}" for i in range(200)]
    calls = []

    def embed(texts):
        calls.append(len(texts))
        return [[float(len(t))] for t in texts]

    assert len(cache.embed_cached(chunks, embed)) == 200
    stop, errors = threading.Event(), []

    def reader():
        while not stop.is_set():
            try:
                vecs = cache.embed_cached(chunks, embed)
                assert len(vecs) == 200
            except Exception as e:  # noqa: BLE001
                errors.append(e)
                return

    threads = [threading.Thread(target=reader) for _ in range(4)]
    for t in threads:
        t.start()
    cache.close()
    cache.close()                                   # twice is fine
    stop.set()
    for t in threads:
        t.join(10)
    assert not errors, errors
    before = len(calls)
    vecs = cache.embed_cached(chunks[:3], embed)    # closed: every key is a miss, nothing stored
    assert vecs == [[float(len(c))] for c in chunks[:3]] and len(calls) == before + 1
    assert cache.purge(chunks) == 0
    cache.secure_scrub()
