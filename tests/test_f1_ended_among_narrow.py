"""Every search decoded every relationship of the project to find the few between the entities its
passages name (field test follow-up, 21 Dec). It now asks the store for those entities' only."""
from canongraph.docdates import relations


class _Store:
    def __init__(self, rows):
        self.rows, self.asked, self.all_read = rows, [], 0

    def relationships_with_endpoints(self, ids):
        self.asked.append(set(ids))
        return [dict(r) for r in self.rows if r["from_entity_id"] in ids or r["to_entity_id"] in ids]

    def current_relationships(self):
        self.all_read += 1
        return [dict(r) for r in self.rows]


def test_only_the_named_entities_relationships_are_read(monkeypatch):
    rows = [{"rel_key": "works_at", "from_entity_id": "p1", "to_entity_id": "c1"},
            {"rel_key": "works_at", "from_entity_id": "p1", "to_entity_id": "c9"},     # one end outside
            {"rel_key": "owns", "from_entity_id": "c7", "to_entity_id": "c8"}]
    st = _Store(rows)
    seen = []
    monkeypatch.setattr(relations, "_names_of", lambda s, ids: {i: i for i in ids})
    monkeypatch.setattr(relations, "_texts", lambda s: {})
    monkeypatch.setattr(relations.F, "dates", lambda s: {})
    monkeypatch.setattr(relations, "edge_status",
                        lambda s, k, a, b, *rest: seen.append((k, a, b)) or {"text": "left"})
    out = relations.ended_among(st, {"p1", "c1", None})
    assert st.all_read == 0 and st.asked == [{"p1", "c1"}]
    assert seen == [("works_at", "p1", "c1")]
    assert [(e["rel_key"], e["from_id"], e["to_id"]) for e in out] == [("works_at", "p1", "c1")]


def test_a_store_without_the_narrow_read_still_works(monkeypatch):
    class Old:
        def current_relationships(self):
            return [{"rel_key": "works_at", "from_entity_id": "p1", "to_entity_id": "c1"}]
    monkeypatch.setattr(relations, "_names_of", lambda s, ids: {i: i for i in ids})
    monkeypatch.setattr(relations, "_texts", lambda s: {})
    monkeypatch.setattr(relations.F, "dates", lambda s: {})
    monkeypatch.setattr(relations, "edge_status", lambda *a: {"text": "left"})
    assert len(relations.ended_among(Old(), {"p1", "c1"})) == 1
