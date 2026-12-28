"""cg80 — the memory's subject is picked automatically when the documents make it clear, and the
person is asked only when it is not. Every name is invented (the fixture is test_subject_links')."""
from canongraph import server as S
from canongraph import subject_links as SL
from canongraph import subject_rest as SR
from tests.test_subject_links import mem, _live, _names  # noqa: F401 - the fixture


def _more_titles(n=2, define=True):
    for i in range(n):
        name = f"Tern Ocean Analytics update {i}.md"
        body = "Tern Ocean Analytics (TOA) reports." if define and i == 0 else "Seaquell was mentioned."
        S.ingest_document(name, f"Tern Ocean Analytics update {i}\n\n{body}\n", source=name)


def test_a_clear_subject_is_picked_without_asking_and_undo_is_sticky(mem):  # noqa: F811
    """DELIBERATE-BREAK (applied, failed, restored): skipping the `UNCONFIRMED` check re-picked
    the subject after the person's undo and the last assert failed."""
    _more_titles()
    rep = S._subject_auto_pick()
    assert rep.get("picked") and rep["subject"] == "Tern Ocean Analytics", rep
    # only forms that are the same company: the acronym, never a regional "<name> Global" the
    # prompt pre-ticks (review cg80 #3)
    assert "TOA" in rep["forms"] and "Tern Ocean Global" not in rep["forms"], rep
    assert rep["merged"] == 0
    st = SR._status(S, S._store())
    assert st["state"] == "confirmed" and st["confirmed_by"] == S.SUBJECT_AUTO_ACTOR
    assert S._subject_auto_pick() == {"skipped": "already confirmed"}
    # the person takes it back: the subject is asked again and never picked automatically again
    SL.unconfirm(S, "joe")
    assert SR._status(S, S._store())["state"] == "inferred"
    assert "taken back" in S._subject_auto_pick()["skipped"]


def test_an_unclear_subject_is_left_to_the_person(mem):  # noqa: F811
    # the fixture alone titles the subject in two documents: inferred, but not picked
    rep = S._subject_auto_pick()
    assert not rep.get("picked") and "too few" in rep["skipped"], rep
    assert SR._status(S, S._store())["state"] == "inferred"


def test_off_switch(mem, monkeypatch):  # noqa: F811
    _more_titles()
    monkeypatch.setenv("CG_SUBJECT_AUTO", "off")
    assert S._subject_auto_pick() == {"skipped": "CG_SUBJECT_AUTO=off"}


def test_a_brands_products_count_as_mentions_of_the_brand():
    """Once products are filed as products, a document naming only "Quarlon Route Planner" still
    names Quarlon (measured: a round 4 room lost its subject to the 1.5x margin without this).
    DELIBERATE-BREAK (applied, failed, restored): `infer` ignoring `family` returned None here."""
    from canongraph import subject as subj
    orgs = {"o1": ["Quarlon"], "o2": ["Brisvale"]}
    names = {"o1": "Quarlon", "o2": "Brisvale", "p1": "Quarlon Route Planner",
             "p2": "Quarlon Driver App", "p3": "Quarlonia Foods"}
    fam = subj.brand_family(orgs, names)
    assert sorted(fam["o1"]) == ["p1", "p2"] and "o2" not in fam
    docs = [{"doc_id": f"t{i}", "source": f"Quarlon board pack {i}.md", "text": "Quarlon board"}
            for i in range(3)] + \
           [{"doc_id": f"d{i}", "source": f"note{i}.md", "text": "Release notes\n\nQuarlon Route Planner shipped."}
            for i in range(6)] + \
           [{"doc_id": f"b{i}", "source": f"Brisvale {i}.md", "text": "Brisvale board"}
            for i in range(3)]
    by_doc = {f"t{i}": {"o1": 1} for i in range(3)}
    by_doc.update({f"d{i}": {"p1": 1} for i in range(6)})
    by_doc.update({f"b{i}": {"o2": 1} for i in range(3)})
    assert subj.infer(docs, orgs, by_doc) is None              # 12 vs 12: no clear subject
    got = subj.infer(docs, orgs, by_doc, fam)
    assert got and got["name"] == "Quarlon" and got["mentioned_documents"] == 9


def test_an_undefined_acronym_is_never_recorded_with_the_subject(mem):  # noqa: F811
    """Review cg80 M8: acronym forms pass the self-resolve rules (spelled out in a document)."""
    _more_titles(define=False)
    rep = S._subject_auto_pick()
    assert rep.get("picked") and "TOA" not in rep["forms"], rep


def test_an_investor_or_a_memory_about_many_companies_is_never_picked_alone():
    """Review cg80 I8."""
    from canongraph import subject as subj
    orgs = {"f": ["Harrowgate Capital"], "a": ["Brisolt"], "b": ["Ondrava"], "c": ["Quarlon"]}
    docs = [{"doc_id": f"m{i}", "source": f"Harrowgate Capital - IC memo - {t}.md",
             "text": f"Harrowgate Capital IC memo: {t}"}
            for i, t in enumerate(["Brisolt", "Ondrava", "Quarlon"])]
    s0 = {"entity_id": "f", "name": "Harrowgate Capital"}
    assert "investor" in subj.not_auto_subject(s0, docs, orgs)
    orgs["f"] = ["Harrowgate"]
    s0 = {"entity_id": "f", "name": "Harrowgate"}
    assert "other companies" in subj.not_auto_subject(s0, docs, orgs)
    assert "invests" in subj.not_auto_subject(s0, docs[:1], orgs, [("f", "invests_in", "a")])
    one = [{"doc_id": f"d{i}", "source": f"Harrowgate board pack {i}.md", "text": "Board"}
           for i in range(3)]
    assert subj.not_auto_subject(s0, one, orgs) is None
    # brand_family counts only what the server passes it (FAMILY_TYPES): never people
    assert "person" not in subj.FAMILY_TYPES and "organization" not in subj.FAMILY_TYPES
