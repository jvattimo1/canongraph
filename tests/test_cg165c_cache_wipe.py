"""cg165c: answers from a reading pass that began before a wipe (a redaction, a purge) are never
written to the extraction cache after it, from this process or another. Invented data only."""
import os

from canongraph import extract_cache as XC


def _cache(tmp_path):
    d = tmp_path / "larch"
    d.mkdir()
    return XC.Cache(str(d / XC.FILE)), str(d)


def test_a_pass_that_began_before_a_wipe_writes_nothing_after_it(tmp_path):
    cache, _ = _cache(tmp_path)
    reading = cache.pinned()                       # a document's pass begins
    reading.put_many({"k1": {"entities": ["Larch Holdings"]}})
    assert cache.get_many(["k1"]) == {"k1": {"entities": ["Larch Holdings"]}}
    cache.wipe()                                   # the document is redacted
    assert cache.get_many(["k1"]) == {}
    reading.put_many({"k2": {"entities": ["Larch Holdings"]}})   # an answer still coming in
    assert cache.get_many(["k2"]) == {}
    after = cache.pinned()                         # a pass that begins after the wipe
    after.put_many({"k3": {"entities": ["Alder Works"]}})
    assert cache.get_many(["k3"]) == {"k3": {"entities": ["Alder Works"]}}


def test_a_wipe_from_another_process_is_seen_by_the_writer(tmp_path):
    cache, d = _cache(tmp_path)
    reading = cache.pinned()
    other = XC.Cache(os.path.join(d, XC.FILE))     # another connection: the API process
    other.wipe()
    other.close()
    reading.put_many({"k": {"entities": ["Larch Holdings"]}})
    assert cache.get_many(["k"]) == {}
    assert cache.generation() == 1


def test_the_generation_survives_reopening_and_counts_each_wipe(tmp_path):
    cache, d = _cache(tmp_path)
    assert cache.generation() == 0
    cache.wipe()
    cache.wipe()
    cache.close()
    assert XC.Cache(os.path.join(d, XC.FILE)).generation() == 2


def test_an_unpinned_write_still_works_and_a_pinned_cache_reads_and_counts(tmp_path):
    cache, _ = _cache(tmp_path)
    cache.put_many({"a": {"x": 1}})
    p = cache.pinned()
    assert p.get_many(["a", "b"]) == {"a": {"x": 1}}
    assert p.hits == 1 and p.misses == 1


def test_the_reading_pass_takes_its_cache_pinned_before_it_reads():
    import inspect
    from canongraph import server
    src = inspect.getsource(server._spotter_pass)
    assert src.index("_xcache_pin = _c0.pinned()") < src.index("for chunk in (chunks or [])")
    assert "xcache = _xcache_pin" in src
