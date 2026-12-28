"""The graph ranking hint read and decoded every entity and relationship on every search
(field test follow-up, 21 Dec). They are kept until the event log's head moves."""
import canongraph.server as S


class _Store:
    def __init__(self):
        self.head, self.reads = 7, 0

    def head_event_id(self):
        return self.head

    def current_entities(self):
        self.reads += 1
        return [{"entity_id": f"e{self.head}"}]

    def current_relationships(self):
        self.reads += 1
        return [{"rel_key": f"r{self.head}"}]


def test_kept_until_the_head_moves():
    st = _Store()
    a = S._prior_graph(st)
    assert st.reads == 2 and a == ([{"entity_id": "e7"}], [{"rel_key": "r7"}])
    assert S._prior_graph(st) == a and st.reads == 2          # same head: nothing read again
    st.head = 8                                               # an event landed
    b = S._prior_graph(st)
    assert st.reads == 4 and b == ([{"entity_id": "e8"}], [{"rel_key": "r8"}])


def test_a_write_during_the_read_is_not_kept():
    st = _Store()
    real = st.current_relationships

    def moving():
        out = real()
        st.head = 9
        return out
    st.current_relationships = moving
    S._prior_graph(st)
    assert getattr(st, "_cg_prior_graph", None) is None
    st.current_relationships = real
    assert S._prior_graph(st)[0] == [{"entity_id": "e9"}]


def test_a_store_without_a_head_reads_as_before():
    class Old:
        def current_entities(self):
            return ["e"]

        def current_relationships(self):
            return ["r"]
    assert S._prior_graph(Old()) == (["e"], ["r"])
