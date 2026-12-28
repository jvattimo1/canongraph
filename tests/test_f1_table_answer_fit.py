"""A plain question was answered with a figure from a table that shared one word with it (field
test, 21 Dec): "how many sites will be converted each year" got a row count by a column called
"Expiry Year". The table answer is given only when the table explains most of what was asked."""
from canongraph.tabular import nlq


def _t(name, title, cols):
    return {"sql_name": name, "title": title,
            "columns": [{"name": n, "label": lab, "type": ty} for n, lab, ty in cols]}


RENEWALS = _t("t_renew", "Renewal churn by year", [("contract", "Contract", "TEXT"),
                                                   ("expiry_year", "Expiry Year", "TEXT"),
                                                   ("fee", "Fee", "REAL")])
DIGITAL = _t("t_dig", "Digital revenue", [("line", "Line", "TEXT"), ("total_digital", "Total digital", "REAL")])
ARR = _t("t_arr", "ARR by segment", [("segment", "Segment", "TEXT"), ("region", "Region", "TEXT"),
                                     ("arr", "ARR", "REAL")])
SCOPE = _t("t_scope", "Largest depots not included in the dataset",
           [("depot", "Depot", "TEXT"), ("m", "m", "TEXT"), ("area", "Area", "REAL")])
VALUES = {("t_scope", "m"): ["In-scope", "Out"], ("t_arr", "region"): ["North", "South"],
          ("t_arr", "segment"): ["Enterprise", "Mid"]}


def _vals(table, col, full=False):
    return VALUES.get((table, col), [])


def test_one_shared_word_is_not_an_answer():
    tabs = [RENEWALS, DIGITAL, SCOPE]
    assert nlq.plan("How many depots will be converted to the new kiosk each year in the roll-out plan?",
                    tabs, _vals) is None
    assert nlq.plan("How much does a digital kiosk save per depot in staff and IT costs?", tabs, _vals) is None
    assert nlq.plan("How many storage depots are in scope for the gateway and which are excluded?",
                    tabs, _vals) is None


def test_a_question_the_table_explains_is_still_answered():
    p = nlq.plan("total ARR by segment", [ARR, DIGITAL], _vals)
    assert p and p["table"] == "t_arr" and p["group"]["name"] == "segment"
    p = nlq.plan("What is the total ARR for Enterprise in the North region?", [ARR, DIGITAL], _vals)
    assert p and sorted(v for _c, v in p["filters"]) == ["Enterprise", "North"]
    p = nlq.plan("how many contracts by expiry year", [RENEWALS], _vals)
    assert p and p["kind"] == "count"
    assert nlq.plan("How much total digital revenue?", [DIGITAL], _vals)["table"] == "t_dig"
    assert nlq.plan("total ARR in 2031", [ARR], _vals)                        # a year it cannot place is not held against it
