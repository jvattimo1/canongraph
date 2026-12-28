"""Duplicates: a name is not an identity, and neither is similar text."""
import pytest

from canongraph.families import detect as D, names as N
from tests import slim_fixture

CONTRACT = "Customer contract with Omega Mills covering a three year term and monthly invoices. " * 40
LEASE = "Lease of the warehouse at Pell Road where the rent is fixed each year by the landlord. " * 40


@pytest.fixture()
def S(tmp_path, monkeypatch):
    S = slim_fixture.build(tmp_path, monkeypatch)
    yield S
    monkeypatch.setenv("CG_MCP_TOOLS", "lean")
    S._register_read_tools()
    S._reset_backend()


def put(tmp_path, S, rel, text):
    p = tmp_path / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)
    return S.ingest_file(str(p))


def test_two_different_files_with_one_name_stay_two_documents(S, tmp_path):
    a = put(tmp_path, S, "sales/Agreement.txt", CONTRACT)
    b = put(tmp_path, S, "property/Agreement.txt", LEASE)
    assert a["doc_id"] == "Agreement.txt"
    assert b["doc_id"] == "Agreement (property).txt" and b["same_name_as"] == "Agreement.txt"
    s = S._store()
    assert "Omega" in s.get_document("Agreement.txt")["text"]
    assert "Pell Road" in s.get_document("Agreement (property).txt")["text"]
    assert len(s.document_versions("Agreement.txt")) == 1


def test_the_file_kept_apart_is_found_again_when_dropped_again(S, tmp_path):
    put(tmp_path, S, "sales/Agreement.txt", CONTRACT)
    put(tmp_path, S, "property/Agreement.txt", LEASE)
    again = put(tmp_path, S, "property/Agreement.txt", LEASE)
    assert again["doc_id"] == "Agreement (property).txt" and again.get("unchanged")


def test_an_edited_file_is_still_a_new_version(S, tmp_path):
    put(tmp_path, S, "sales/Agreement.txt", CONTRACT)
    b = put(tmp_path, S, "sales/Agreement.txt", CONTRACT + " The term is now four years.")
    assert b["doc_id"] == "Agreement.txt"
    assert len(S._store().document_versions("Agreement.txt")) == 2


def test_replacing_a_failed_short_read_is_still_a_new_version(S, tmp_path):
    put(tmp_path, S, "a/Report.txt", "Page one.")
    b = put(tmp_path, S, "a/Report.txt", LEASE)
    assert b["doc_id"] == "Report.txt"


def doc(name, chunks, marks, shas=()):
    return {"doc_id": name, "source": name, "shas": set(shas), "chunks": set(chunks), "marks": set(marks),
            "sheets": None, "date_key": None, "seq": 0, "parsed": N.parse(name)}


def families(*docs):
    return D.detect(list(docs), lambda a, b: 0.0)


def test_near_identical_text_is_a_copy_whatever_the_names():
    c = [f"c{i}" for i in range(20)]
    got = families(doc("msa.txt", c, {"Omega", "2024"}), doc("vendor_terms.txt", c[:19] + ["x"], {"Omega", "2024"}))
    assert got["families"][0]["kind"] == "copies"
    assert got["families"][0]["links"][0][2] == "near"


def test_two_contracts_from_one_template_are_not_copies():
    c = [f"c{i}" for i in range(20)]
    got = families(doc("nda_alpha.txt", c, {"Alpha", "2024"}), doc("nda_beta.txt", c[:19] + ["x"], {"Beta", "2024"}))
    assert not [f for f in got["families"] if "near" in str(f["links"])]


def test_the_same_text_with_a_changed_figure_is_not_a_copy():
    c = [f"c{i}" for i in range(20)]
    got = families(doc("a.txt", c, {"Omega", "48.2"}), doc("b.txt", c[:19] + ["x"], {"Omega", "47.6"}))
    assert got["families"] == []


def test_boilerplate_alone_links_nothing():
    c = [f"c{i}" for i in range(20)]
    got = families(doc("a.txt", c, {"Omega"}), doc("b.txt", c[:5] + [f"d{i}" for i in range(15)], {"Omega"}))
    assert got["families"] == []
