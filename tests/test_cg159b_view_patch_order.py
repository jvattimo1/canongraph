"""cg159b - the graph view's patch: a patch computed behind the request (cg159: started while only
another process had written) must not replace a NEWER patch computed on the request for this
process's own write when it finishes after it. Otherwise the person's accept shows once and then
disappears from the Graph tab until the next patch or rebuild. Invented data only."""
import threading
import time


class _Log:
    """A store-like log: `head` events, each an entity event; reads return what is there now."""

    def __init__(self, head):
        self.head = head

    def log_signature(self):
        return (self.head, self.head, 0, self.head, self.head)

    def query(self, sql, params=()):
        since = int(params[0])
        return [{"event_id": i, "kind": "entity", "entity_type": "organization",
                 "entity_key": f"k{i}", "payload": "{}"} for i in range(since + 1, self.head + 1)]

    def _compute_changed(self, rows):
        return {"upto": max((r["event_id"] for r in rows), default=0)}


def test_a_patch_finished_behind_never_replaces_a_newer_patch_of_the_persons_write(monkeypatch):
    import canongraph.server as srv
    from canongraph import derived, server_rest as R
    monkeypatch.setenv("CG_EXTRACTION_MODE", "process")
    monkeypatch.setattr(srv, "VIEW_PATCH_EVERY", 0.0)
    dd = "dd-cg159b-order"
    gate = threading.Event()
    behind_started = threading.Event()

    def apply(vb, s, ch, merged=False, head=None):
        if threading.current_thread().name == "cg-view-patch":
            behind_started.set()
            gate.wait(10)                       # the slow patch behind an import
        return {"patched_upto": ch["upto"]}
    monkeypatch.setattr(R, "_view_apply_changes", apply)
    with srv._VIEW_LOCK:
        srv._VIEW_PATCHED.pop(dd, None)
        srv._VIEW_PATCHING.discard(dd)
    vb = {"graph_base": {}}
    hit = ((5, 5, 0, 5, 5), time.monotonic(), vb)
    s = _Log(9)                                 # the import workers wrote events 6..9
    ext = {"v": True}
    monkeypatch.setattr(derived, "external_only", lambda *a, **k: ext["v"])

    assert R._view_patch(dd, hit, s, s.log_signature()) is vb      # served as is, patch behind
    assert behind_started.wait(5)
    s.head = 10                                 # the person's accept (this process): event 10
    ext["v"] = False
    mine = R._view_patch(dd, hit, s, s.log_signature())
    assert mine == {"patched_upto": 10}         # on the request: the person sees it
    gate.set()                                  # the older patch behind finishes after it
    end = time.monotonic() + 5
    while time.monotonic() < end and dd in srv._VIEW_PATCHING:
        time.sleep(0.02)
    assert dd not in srv._VIEW_PATCHING
    s.head = 11                                 # the import moves on; the next poll
    got = R._view_patch(dd, hit, s, s.log_signature())
    assert got["patched_upto"] >= 10, got       # the person's accept is still there
    end = time.monotonic() + 5                  # let the next patch behind finish
    while time.monotonic() < end and dd in srv._VIEW_PATCHING:
        time.sleep(0.02)
    with srv._VIEW_LOCK:
        srv._VIEW_PATCHED.pop(dd, None)
