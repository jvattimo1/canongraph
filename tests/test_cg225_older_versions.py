"""cg225: the Overview names an older version that holds figures its latest version does not, with
the ids of both documents so the page can open either; a count, never a figure (invented names)."""
import json
import os

import jsonschema

from canongraph.overview import keydocs as K

SCHEMA = json.load(open(os.path.join(os.path.dirname(__file__), "fixtures", "overview.schema.json")))


class _Store:
    def __init__(self, docs):
        self.docs = docs          # doc_id -> (source, text)

    def query(self, sql, params=()):
        return [{"doc_id": d, "source": self.docs[d][0], "text": self.docs[d][1]} for d in params if d in self.docs]


def test_a_pair_carries_both_ids_and_names_and_fits_the_schema(monkeypatch):
    monkeypatch.setattr(K, "_families", lambda store: [("d-old", "d-new")])
    st = _Store({"d-old": ("Larch plan v1.xlsx", "sales 1,018 and 2,500 and 640"),
                 "d-new": ("Larch plan v2.xlsx", "sales 1,027 and 2,500")})
    got = K.older_version_only(st)
    assert got == [{"document": "Larch plan v1.xlsx", "latest": "Larch plan v2.xlsx", "facts": 2,
                    "doc_id": "d-old", "latest_id": "d-new"}]
    jsonschema.validate({"older_version_only": got}, SCHEMA["properties"]["left_out"])
    assert "1,018" not in json.dumps(got) and "640" not in json.dumps(got)      # a count, never a figure


def test_no_pair_is_an_empty_list_that_fits_the_schema(monkeypatch):
    monkeypatch.setattr(K, "_families", lambda store: [])
    assert K.older_version_only(_Store({})) == []
    jsonschema.validate({"older_version_only": []}, SCHEMA["properties"]["left_out"])
