"""cg217 - follow-up to cg213 after its review. Invented data only; two examples per rule."""
import pytest

from canongraph.overview import subject as SJ


def _reg(name, head):
    return {"doc_id": name, "name": name, "head": head}


def _ctx(subject, docs, key_other=None):
    reg = [_reg(f"{subject} information memorandum.docx", f"{subject} information memorandum\n{subject} makes things.\n" * 3)] + docs
    recs = {}
    if key_other:
        recs = {key_other[0]: {"answers": [{"id": "company_name", "value": key_other[1]}]}}
    return SJ.analyse(reg, recs, {"name": subject}, {}, "")


# ── item 1: a document is set aside only on strong evidence ────────────────────────────────

@pytest.mark.parametrize("subject,name,head", [
    ("Maple Valves GmbH", "Alder Framework Agreement.docx",
     "Alder Framework Agreement\nbetween the Supplier and Alder Industrie.\n" + "Alder Industrie shall pay.\n" * 6),
    ("Nordic Tea Co", "Hartmann Foods Master Services Contract.pdf",
     "Hartmann Foods Master Services Contract\n" + "Hartmann Foods orders tea.\n" * 6)])
def test_the_subjects_contract_with_a_customer_is_not_set_aside(subject, name, head):
    ctx = _ctx(subject, [_reg(name, head)])
    assert ctx.kind(name) != "other" and ctx.other_ids() == set()


@pytest.mark.parametrize("name,head", [
    ("Alder Purchase Order 4411.pdf", "Alder Purchase Order\n" + "Alder Industrie Alder Industrie\n" * 4),
    ("Cedar Water Quotation.docx", "Cedar Water Quotation\n" + "Cedar Water offers pipes.\n" * 6),
    ("Dune Analytics Invoice 77.pdf", "Dune Analytics Invoice\n" + "Dune Analytics bills.\n" * 6),
    ("Birch Logistics Letter.docx", "Birch Logistics Letter\n" + "Birch Logistics writes.\n" * 6)])
def test_a_counterparty_document_is_never_set_aside_for_its_counterparty(name, head):
    assert _ctx("Maple Valves GmbH", [_reg(name, head)]).kind(name) != "other"


def test_a_competitor_profile_that_names_the_subject_once_is_not_set_aside():
    head = "Cedar Freight Competitor Profile\n" + "Cedar Freight is a rival.\n" * 6 + "Compared with Maple Valves.\n"
    assert _ctx("Maple Valves GmbH", [_reg("Cedar Freight Competitor Profile.docx", head)]).kind("Cedar Freight Competitor Profile.docx") != "other"
    head = "Dune Analytics Ltd Profile\n" + "Dune Analytics Ltd sells.\n" * 6 + "Nordic Tea Co is a client.\n"
    assert _ctx("Nordic Tea Co", [_reg("Dune Analytics Ltd Profile.docx", head)]).kind("Dune Analytics Ltd Profile.docx") != "other"


@pytest.mark.parametrize("subject,name,head,co", [
    ("Maple Valves GmbH", "Cedar Freight Technology Report.pptx", "Cedar Freight - Technology Report\n" + "Cedar Freight runs depots.\n" * 5, "Cedar Freight"),
    ("Nordic Tea Co", "Dune Analytics Ltd Annual Review.pdf", "Dune Analytics Ltd Annual Review\n" + "Dune Analytics Ltd grew.\n" * 5, "Dune Analytics Ltd")])
def test_the_other_companys_own_report_is_still_set_aside(subject, name, head, co):
    ctx = _ctx(subject, [_reg(name, head)])
    assert ctx.kind(name) == "other" and ctx.about[name]["company"] == co


def test_four_mentions_is_not_enough_and_a_benchmark_naming_both_is_not_other():
    # cg294: a name that STARTS the file name and the title needs two mentions (a deck titled with another company's
    # name); a name that does not start them still needs five
    four = "Quarterly note on Cedar Freight\n" + "Cedar Freight runs.\n" * 3
    assert _ctx("Maple Valves GmbH", [_reg("Quarterly note on Cedar Freight.pptx", four)]).kind("Quarterly note on Cedar Freight.pptx") != "other"
    titled = "Cedar Freight Technology Report\n" + "Cedar Freight runs.\n" * 3
    assert _ctx("Maple Valves GmbH", [_reg("Cedar Freight Technology Report.pptx", titled)]).kind("Cedar Freight Technology Report.pptx") == "other"
    bench = "Benchmark Maple vs Cedar\nMaple Valves and Cedar Freight\n" + "Cedar Freight x\n" * 6
    assert _ctx("Maple Valves GmbH", [_reg("Benchmark Maple vs Cedar.pptx", bench)]).kind("Benchmark Maple vs Cedar.pptx") != "other"


def test_a_name_learned_from_one_document_does_not_set_aside_another_by_its_first_word():
    rep = _reg("Cedar Freight Technology Report.pptx", "Cedar Freight Technology Report\n" + "Cedar Freight runs.\n" * 6)
    other = _reg("Cedar order forecast.xlsx", "Cedar order forecast\n" + "Cedar Cedar Cedar Cedar Cedar Cedar\n")
    ctx = _ctx("Maple Valves GmbH", [rep, other])
    assert ctx.kind("Cedar Freight Technology Report.pptx") == "other" and ctx.kind("Cedar order forecast.xlsx") != "other"


def test_a_company_known_from_a_key_document_still_sets_aside_by_the_cheap_rules():
    doc = _reg("Hartmann Foods site list.xlsx", "Hartmann Foods site list\n" + "Hartmann Foods plant\n" * 4)
    ctx = _ctx("Maple Valves GmbH", [doc, _reg("Hartmann Foods Profile.docx", "Hartmann Foods Profile\nHartmann Foods x\n")],
               key_other=("Hartmann Foods Profile.docx", "Hartmann Foods"))
    assert ctx.kind("Hartmann Foods site list.xlsx") == "other"


# ── item 2: versions versus scenarios ──────────────────────────────────────────────────────

from canongraph.overview import keydocs as K


@pytest.mark.parametrize("a,b,apart", [
    ("Linden Model base case.xlsx", "Linden Model downside case.xlsx", True),
    ("Cedar plan 2026 budget.xlsx", "Cedar plan 2026 forecast.xlsx", True),
    ("Cedar monthly pack March.xlsx", "Cedar monthly pack April.xlsx", True),
    ("Linden Financial Model v2.xlsx", "Linden Financial Model v3.xlsx", False),
    ("Cedar report final.docx", "Cedar report draft.docx", False)])
def test_a_scenario_word_makes_two_documents_not_two_versions(a, b, apart):
    assert K.scenario_apart(a, b) is apart


class _Fam:
    def __init__(self, texts):
        self.texts = texts

    def query(self, sql, params=()):
        return [{"doc_id": d, "source": d, "text": self.texts[d]} for d in params if d in self.texts]


@pytest.mark.parametrize("pairs,older", [
    ([("Model base.xlsx", "Model upside.xlsx")], []),
    ([("Plan v1.xlsx", "Plan v2.xlsx")], ["Plan v1.xlsx"])])
def test_only_real_versions_are_older_documents(monkeypatch, pairs, older):
    monkeypatch.setattr(K, "_families", lambda store: pairs)
    assert K.older_documents(object()) == older


def test_a_figure_only_the_older_version_holds_is_counted_not_shown(monkeypatch):
    monkeypatch.setattr(K, "_families", lambda store: [("Plan v1.xlsx", "Plan v2.xlsx")])
    st = _Fam({"Plan v1.xlsx": "revenue 1,018 and 2,500 and 77", "Plan v2.xlsx": "revenue 1,027 and 2,500"})
    got = K.older_version_only(st)
    assert got == [{"document": "Plan v1.xlsx", "latest": "Plan v2.xlsx", "facts": 1,
                    "doc_id": "Plan v1.xlsx", "latest_id": "Plan v2.xlsx"}]
    monkeypatch.setattr(K, "_families", lambda store: [("Case base.xlsx", "Case worst.xlsx")])
    assert K.older_version_only(st) == []
    st2 = _Fam({"Brief 2025.docx": "totals 9,100 and 4,400", "Brief 2026.docx": "totals 9,100"})
    monkeypatch.setattr(K, "_families", lambda store: [("Brief 2025.docx", "Brief 2026.docx")])
    assert K.older_version_only(st2)[0]["facts"] == 1


# ── item 3: two real sites in one city stay two ────────────────────────────────────────────

from canongraph.overview import page as PG


def _named(city, iso, country, lat, lon, names):
    site = {"city": city, "iso": iso, "country": country, "lat": lat, "lon": lon, "rows": 5, "tables": 1, "sources": []}
    return {"sites": [site], "named": [{"name": n, "iso": iso, "country": country, "lat": lat, "lon": lon, "rows": 2,
                                        "tables": 1, "placed_by": "name", "sources": []} for n in names]}


@pytest.mark.parametrize("city,iso,country,lat,lon,names", [
    ("Augsburg", "de", "Germany", 48.37, 10.9, ["Augsburg Plant 2", "Augsburg Office"]),
    ("Lyon", "fr", "France", 45.76, 4.84, ["Usine Lyon Nord", "Lyon Depot Sud"])])
def test_two_named_sites_in_one_city_are_two_listed_one_dot_and_counted(city, iso, country, lat, lon, names):
    out = PG.locations([], _named(city, iso, country, lat, lon, names))
    dots = [s for s in out if s["lat"] is not None]
    assert len(dots) == 1 and len(out) == 3
    under = [s for s in out if s.get("under")]
    assert sorted(s["name"] for s in under) == sorted(names)
    tile = PG.site_tile(out, PG.location_more(out, None))
    assert tile["value"] == "2"


@pytest.mark.parametrize("city,iso,country,lat,lon,name", [
    ("Augsburg", "de", "Germany", 48.37, 10.9, "Augsburg Plant 2"),
    ("Lyon", "fr", "France", 45.76, 4.84, "Usine Lyon Nord")])
def test_a_single_named_site_is_still_folded_into_its_city(city, iso, country, lat, lon, name):
    out = PG.locations([], _named(city, iso, country, lat, lon, [name]))
    assert len(out) == 1 and out[0]["label"] == name


# ── item 4: German and French cue words, and the rule line's style ─────────────────────────

from canongraph.overview import factsheet as F, summary as SM


@pytest.mark.parametrize("value,quote", [
    ("1.050", "Umsatz EUR 1.075 Mio.; zuvor berichtet EUR 1.050 Mio."),
    ("950", "CA 2025 : 980 M EUR ; précédemment publié à 950 M EUR"),
    ("720", "Der Umsatz wurde von 720 angepasst auf 735"),
])
def test_restatement_cues_in_german_and_french(value, quote):
    a = {"value": value, "quote": quote}
    assert F.restated_wording(a)


def test_an_old_german_or_french_figure_is_not_a_second_value():
    keys = [{"doc_id": "a", "name": "A", "priority": 0}, {"doc_id": "b", "name": "B", "priority": 1}]
    for old, q in (("EUR 1.050 Mio.", "Umsatz 2025 EUR 1.075 Mio.; zuvor berichtet EUR 1.050 Mio."),
                   ("EUR 950 M", "Chiffre d'affaires 2025 : 980 M EUR ; précédemment publié à 950 M EUR")):
        recs = {"a": {"answers": [{"id": "revenue", "value": "EUR 1.075 Mio.", "period": "2025", "basis": "actual", "quote": "Umsatz 2025 EUR 1.075 Mio.", "start": 0}]},
                "b": {"answers": [{"id": "revenue", "value": old, "period": "2025", "basis": "actual", "quote": q, "start": 3}]}}
        f = F.merge("deal", keys, recs)["revenue"]
        assert f["values"] == [] and f["also"] == []


@pytest.mark.parametrize("value,quote,label", [
    ("Verkauf", "Es handelt sich um den Verkauf der Gesellschaft durch die Eigentümer.", "sale"),
    ("Börsengang", "Der Börsengang ist für das zweite Halbjahr geplant.", "IPO"),
    ("cession", "Il s'agit de la cession de la filiale par le groupe.", "sale"),
    ("fusion", "La fusion des deux groupes est prévue.", "merger"),
    ("Refinanzierung", "Gegenstand ist die Refinanzierung der Bankdarlehen.", "refinancing"),
    ("Abspaltung", "Die Abspaltung des Geschäftsbereichs Ventile.", "carve-out")])
def test_deal_types_in_german_and_french(value, quote, label):
    assert F.deal_type_of(value, quote) == label


@pytest.mark.parametrize("value,quote", [("Verkauf", "Der Börsengang ist geplant."), ("fusion", "La cession de la filiale.")])
def test_a_german_or_french_type_the_quote_does_not_state_is_dropped(value, quote):
    assert F.deal_type_of(value, quote) is None


@pytest.mark.parametrize("name,quote,seg", [
    ("Baumaschinenhersteller", "Unsere Kunden sind Baumaschinenhersteller und Vermieter.", True),
    ("Die Behörden", "Die Behörden bestellen 12 Prozent.", True),
    ("loueurs de matériel", "Nos clients sont des loueurs de matériel.", True),
    ("Les constructeurs", "Les constructeurs de machines achètent.", True),
    ("Hartmann Maschinenbau GmbH", "Hartmann Maschinenbau GmbH 14%", False),
    ("Société Dupont SA", "Société Dupont SA 9%", False),
    ("Carrefour", "Carrefour représente 8% des ventes.", False)])
def test_customer_segment_words_in_german_and_french(name, quote, seg):
    assert F.is_segment(name, quote) is seg


def _lines(name, what, rev="EUR 310m", period="FY2025"):
    return [{"fid": "f1", "real": "f_a", "qid": "company_name", "label": "Company", "value": name, "period": None, "quote": name + " AG", "doc_id": "d"},
            {"fid": "f2", "real": "f_b", "qid": "what_it_does", "label": "What", "value": what, "period": None, "quote": what, "doc_id": "d"},
            {"fid": "f3", "real": "f_c", "qid": "revenue", "label": "Revenue", "value": rev, "period": period, "quote": f"Revenue {period} {rev}", "doc_id": "d"}]


@pytest.mark.parametrize("name,what,expect", [
    ("Ostra Pumps GmbH", "manufacturer of industrial robots", "Ostra Pumps GmbH: manufacturer of industrial robots, EUR 310m in 2025"),
    ("Acme GmbH", "Hersteller von Pumpen", "Acme GmbH: Hersteller von Pumpen, EUR 310m in 2025"),
    ("Acme GmbH", "makes industrial robots", "Acme GmbH makes industrial robots, EUR 310m in 2025"),
    ("Acme SA", "fabrique des pompes", "Acme SA fabrique des pompes, EUR 310m in 2025")])
def test_the_rule_line_keeps_nouns_and_uses_a_colon_for_a_noun_phrase(name, what, expect):
    assert SM.by_rule(_lines(name, what))["text"] == expect


@pytest.mark.parametrize("old,latest", [("Larch board pack.xlsx", "Alder board pack.xlsx"), ("Cedar IM v1.docx", "Birch IM v2.docx")])
def test_an_older_version_pair_with_a_set_aside_document_is_not_named(monkeypatch, old, latest):
    monkeypatch.setattr(K, "_families", lambda store: [(old, latest)])
    st = _Fam({old: "totals 9,100 and 4,400", latest: "totals 9,100"})
    assert K.older_version_only(st)[0]["facts"] == 1
    assert K.older_version_only(st, excluded=[latest]) == [] and K.older_version_only(st, excluded=[old]) == []
