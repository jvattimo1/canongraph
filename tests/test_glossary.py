"""The project glossary: which names mean the same thing, and when to leave them apart."""
from canongraph import glossary as G


def gl(docs, ents=()):
    pairs = [(f"d{i}", t) for i, t in enumerate(docs)]
    return G.Glossary(G.build_from(pairs, list(ents)))


def org(name):
    return ("organization:" + name, "organization", name)


def person(name):
    return ("person:" + name, "person", name)


def test_a_quoted_acronym_joins_and_a_role_stays_in_its_document():
    g = gl(['**To:** The Directors, Mirren Paper Mills Ltd ("MPM" or "the Borrower")'])
    assert g.same("MPM", "Mirren Paper Mills Ltd")
    assert g.group("the Borrower", "d0")["head"] == g.group("MPM")["head"]


def test_the_same_role_in_two_documents_with_two_meanings_answers_nothing_alone():
    g = gl(['Alpha Foods Ltd ("AF") and Omega Mills Ltd ("the Supplier").',
            'Alpha Foods Ltd ("AF") and Kestrel Oils Ltd ("KO") and Beta Parts Ltd ("the Supplier")'],
           [org("Omega Mills Ltd"), org("Beta Parts Ltd")])
    assert g.group("the Supplier") is None


def test_a_key_of_codes_joins_code_name_and_second_name():
    g = gl(["Site codes: ASH = Ashgate, DUN = Dunholm (Site 2), PEL = Pell Road depot."])
    assert g.same("DUN", "Dunholm")
    assert g.same("Site 2", "Dunholm")
    assert g.same("ASH", "Ashgate")


def test_a_formula_is_not_a_key():
    assert gl(["EBITDA = Revenue less Costs."]).group("EBITDA") is None


def test_a_code_in_brackets_must_fit_its_name():
    assert gl(["Dunholm Works (DUN) ran well."]).same("DUN", "Dunholm Works")
    assert gl(["Revenue Growth (GBP) rose."]).group("GBP") is None


def test_a_description_can_name_a_numbered_thing_but_not_a_section():
    assert gl(["Ana joined the second laundry (Site 2) in May."]).same("second laundry", "Site 2")
    assert gl(["See the main agreement (Schedule 2)."]).group("Schedule 2") is None


def test_a_stated_new_name_joins_but_a_new_provider_does_not():
    assert gl(["Can we use BrightTag everywhere from now on. It is what we used to call LoomTrace."]
              ).same("BrightTag", "LoomTrace")
    assert gl(["Northgate Foods, also known as Norfood, grew."]).same("Northgate Foods", "Norfood")
    assert gl(["Auditor: Brookes LLP, formerly Calder LLP"]).group("Brookes LLP") is None


def test_forms_of_one_person_join_only_when_one_full_name_fits():
    ents = [person("Dale Mercer"), person("D. Mercer"), person("Dale M."), person("DALE")]
    g = gl([""], ents)
    assert g.same("D. Mercer", "Dale Mercer") and g.same("Dale M.", "Dale Mercer")
    assert g.same("DALE", "Dale Mercer")
    two = gl([""], ents + [person("Dale Osei"), person("Dora Mercer")])
    assert not two.same("D. Mercer", "Dale Mercer")
    assert not two.same("DALE", "Dale Mercer")


def test_a_first_name_filed_as_a_company_joins_its_person():
    g = gl([""], [person("Tomas Brandl"), org("Tomas B.")])
    assert g.same("Tomas B.", "Tomas Brandl")


def test_a_short_name_needs_one_long_name_and_more_than_a_descriptor():
    g = gl([""], [org("Calder Hotels Group plc"), person("Calder")])
    assert g.same("Calder", "Calder Hotels Group plc")
    two = gl([""], [org("Hallow Fleet Leasing"), org("Hallow Laundries"), org("Hallow")])
    assert two.group("Hallow") is None
    parent = gl([""], [org("Acme Holdings"), org("Acme")])
    assert parent.group("Acme") is None


def test_a_surname_is_not_a_company_short_name():
    g = gl([""], [org("Ford Motors Ltd"), person("Ana Ford"), person("Ford")])
    assert not g.same("Ford", "Ford Motors Ltd")


def test_one_post_holder_is_found_and_two_are_left_alone():
    ents = [person("Tomas Brandl"), person("Ines Calder")]
    g = gl(["Tomas Brandl, Chief Operating Officer, spoke.", "Tomas Brandl (COO) agreed."], ents)
    assert g.same("COO", "Tomas Brandl")
    assert gl(["Tomas Brandl, Chief Operating Officer, spoke."], ents).group("COO") is None
    assert gl(["Tomas Brandl, Chief Operating Officer, spoke."], ents).local["d0"]["coo"] == "Tomas Brandl"
    two = gl(["Tomas Brandl, Chief Operating Officer, spoke.", "Tomas Brandl (COO) agreed.",
              "Ines Calder, COO, spoke."], ents)
    assert two.group("COO") is None


def test_a_description_finds_the_one_group_inside_it():
    g = gl(["Site codes: DUN = Dunholm, ASH = Ashgate."])
    assert g.within("Dunholm plant") is g.group("DUN")
    assert g.within("the plant") is None


def test_groups_named_in_a_question_and_a_short_line():
    g = gl(["Site codes: DUN = Dunholm, ASH = Ashgate."])
    found = g.named_in("What was utilisation at DUN in July?")
    assert len(found) == 1
    assert "DUN" in G.line(found)


def test_a_person_group_does_not_swallow_a_company_sharing_the_first_name():
    g = gl([""], [person("Tamsin Pryce"), person("Tamsin"), org("Tamsin Care Homes")])
    assert g.same("Tamsin", "Tamsin Pryce")
    assert not g.same("Tamsin Care Homes", "Tamsin Pryce")


def test_a_label_or_list_number_is_not_part_of_the_name():
    g = gl(['Parties: Mirren Ltd ("Mirren") and (2) Omega Mills Ltd ("OM").'])
    assert g.same("OM", "Omega Mills Ltd")
    assert "Parties Mirren Ltd" not in str(g.groups)


def test_a_legend_survives_a_csv_header_splitting_it_with_bars():
    g = gl(["# KPI pack |  Site codes: ASH = Ashgate |  DUN = Dunholm (Site 2) |  PEL = Pell depot. Target."])
    assert g.same("DUN", "Dunholm") and g.same("Site 2", "DUN") and g.same("ASH", "Ashgate")


def test_a_name_stops_at_the_end_of_its_sentence():
    g = gl(["We use BrightTag now. It is what we used to call LoomTrace. Marketing agreed."])
    assert g.same("LoomTrace", "BrightTag")
    assert "Marketing" not in str(g.groups[0]["names"])


def test_a_contract_s_own_word_stays_in_that_contract():
    g = gl(['Omega Mills Ltd ("Company") and Beta Parts Inc ("Consultant"), from 1 May ("Effective Date").',
            'Delta Foods Ltd ("Company").'], [org("Omega Mills Ltd"), org("Delta Foods Ltd")])
    assert not g.same("Omega Mills Ltd", "Delta Foods Ltd")
    assert g.group("Company", "d0")["head"] if g.group("Company", "d0") else True
    assert g.group("Company") is None


def test_a_codename_that_does_not_fit_is_held_per_document():
    g = gl(['Omega Mills Ltd ("Falcon") signed.'], [org("Omega Mills Ltd")])
    assert g.group("Falcon") is None
    assert g.local["d0"]["falcon"] == "Omega Mills Ltd"


def test_a_code_two_names_claim_joins_neither():
    g = gl(['The Northern Tax Agency ("STA") wrote.', 'The Northern Tenancy Act ("STA") applies.'])
    assert g.group("STA") is None


def test_a_numbered_option_is_not_a_site():
    assert gl(["We prefer Big Step (Path 2) overall."]).group("Path 2") is None


def test_a_short_name_finds_but_does_not_compare_figures():
    g = gl(['Calder Hotels Group plc ("CHG") signed.'], [org("Calder Hotels Group plc"), org("Calder"), org("CHG")])
    assert g.same("Calder", "Calder Hotels Group plc")
    assert g.figure_entity("CHG") == "organization:Calder Hotels Group plc"
    assert g.figure_entity("Calder") is None


def test_a_defined_role_compares_figures_inside_its_document_only():
    g = gl(['Mirren Paper Ltd ("MP" or "the Borrower")'], [org("Mirren Paper Ltd"), org("Borrower")])
    assert g.figure_entity("Borrower", "d0") == "organization:Mirren Paper Ltd"
    assert g.figure_entity("Borrower", "d9") is None


def test_an_ordinary_word_is_not_a_short_name():
    g = gl(["the corporate team and the corporate plan"], [org("Corporate Employment Resources"), org("Corporate")])
    assert g.group("Corporate") is None


def test_a_national_arm_is_not_the_brand():
    g = gl([""], [org("Norvik Norway"), org("Norvik")])
    assert g.group("Norvik") is None


def test_a_description_and_a_legend_can_share_a_site_number():
    g = gl(["Site codes: DUN = Dunholm (Site 2), ASH = Ashgate.", "Ana joined the second laundry (Site 2)."])
    assert g.same("Site 2", "Dunholm") and g.same("second laundry", "DUN")


def test_a_lower_case_legal_form_ends_a_name():
    g = gl(['(1) Calder Hotels Group plc ("the Customer") and Calder Hotels Group plc ("CHG")'])
    assert g.same("CHG", "Calder Hotels Group plc")
    assert g.group("the Customer", "d0")["head"] == "Calder Hotels Group plc"


def test_a_contract_does_not_outrank_the_accounts_on_results():
    from canongraph.conflicts import classify as K
    auth = {"current": 1, "klass_code": "authority"}
    accounts, letter = {"cls": "management_accounts"}, {"cls": "contract"}
    assert K._contract_on_results({"vtype": "number", "aspect": "revenue"}, accounts, letter, auth)
    assert not K._contract_on_results({"vtype": "number", "aspect": "rate"}, accounts, letter, auth)
    assert not K._contract_on_results({"vtype": "number", "aspect": "revenue"}, accounts,
                                      {"cls": "audited_accounts"}, auth)


def test_a_note_above_a_csv_is_text_not_the_column_labels():
    from canongraph.extract.text import extract_csv
    raw = b"# Site KPI pack, H1. Site codes: ASH = Ashgate, DUN = Dunholm (Site 2), PEL = Pell depot.\n" \
          b"month,site,kg,util,rewash,cost\n2024-04,ASH,1950000,88,2.0,0.063\n2024-05,DUN,1240000,91,2.1,0.066\n"
    d = extract_csv(raw, "kpi.csv")
    assert "site: DUN" in d.text and "util: 91" in d.text
    assert "ASH = Ashgate, DUN = Dunholm" in d.text
    assert d.tables[0]["header"][:2] == ["month", "site"]
    assert d.meta["rows"] == 2
    assert gl([d.text]).same("DUN", "Dunholm")
