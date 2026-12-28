"""L1 fix round 1, scope addition: what the table mapping lets into the spine.

(a) chart-of-accounts / P&L / balance-sheet LINES ("Bank Charges", "Deferred Income", "Employers
    N.I.") are line items of the subject — their figures are the subject's — never organizations;
(b) a cap table's individuals in a column a mapping typed `fund` are persons (links, not funds), and
    a column headed as products is products, whatever type a mapping gave it;
(c) a person carrying a figure (a payroll / commission row) is not a node by that alone.
Synthetic workbooks; every name is invented.

DELIBERATE-BREAK (each applied, seen to fail, reverted):
  * `is_line_item` returning False -> test_a_trial_balance_files_line_items_not_organizations fails.
  * the fund branch removed from `value_type` -> test_cap_table_people_in_a_fund_column_are_people.
  * the person exclusion removed from the figures door -> test_a_payroll_figure_admits_no_person.
"""
import pytest

from canongraph import spine
from canongraph.tabular import expand as X
from canongraph.tabular import profile as P
from tests.test_table_expand import _tables, _expand, topo  # noqa: F401 - fixture


LINES = ["Revenue", "Cost of sales – Harbor Licences", "Bank Charges", "Salaries", "Employers N.I.",
         "Prepayments", "Deferred Income", "Accrued Income", "Debtors Control Account",
         "Bank Interest Paid/Received", "Donations", "Subscriptions", "Lakemere bank accounts",
         "NA / Other", "4010 - Trade debtors"]


@pytest.mark.parametrize("head", ["Account", "Nominal account", "Description"])
def test_a_trial_balance_files_line_items_not_organizations(topo, head):  # noqa: F811
    rows = [[head, "FY2023", "FY2024"]] + [[x, 1000 + i * 37, 1200 + i * 41]
                                           for i, x in enumerate(LINES)]
    (t,) = _tables({"Trial Balance": rows})
    out, _spec, _ = _expand(t, topo)
    assert not [e for e in out["entities"].values() if e["type"] in ("organization", "fund")]
    obs = {(o["subject"], o["measure"], o["period"]) for o in out["observations"]}
    assert ("@SUBJECT", "bank_charges", "FY24") in obs
    assert ("@SUBJECT", "deferred_income", "FY23") in obs
    assert all(o["subject"] == "@SUBJECT" for o in out["observations"])


def test_a_stray_accounts_line_among_customers_is_not_a_customer(topo):  # noqa: F811
    rows = [["Customer", "Sector", "ARR ($)"]]
    names = ["Alder Freight Holdings", "Birchfield Resale Ltd", "Cedar Channel Group",
             "Dunmore Logistics", "Bank Charges", "NA / Other", "Elmwood Ports Ltd",
             "Fairhaven Marine"]
    for i, n in enumerate(names):
        rows.append((n, ["Energy", "Retail"][i % 2], 15000 * (i + 1) + 3))
    (t,) = _tables({"Customers": rows})
    spec = {"kind": "record_list", "record_column": "Customer",
            "entity_columns": {"Customer": {"type": "organization", "role": "customer"}},
            "measures": [{"column": "ARR ($)", "measure": "arr", "scale": 1}],
            "admission": {"all": True}}
    out = X.expand_table(t, spec, P.profile_table(t), X._Ctx())
    got = {e["name"] for e in out["entities"].values() if e["admitted"]}
    assert "Bank Charges" not in got and "NA / Other" not in got
    assert {"Alder Freight Holdings", "Dunmore Logistics"} <= got


@pytest.mark.parametrize("name", ["Harbor Bank Holdings", "Ridge Capital Partners",
                                  "Northwind Growth Fund I, L.P.", "Accrued Income Ltd",
                                  "Lakemere Insurance Group", "Marcus Hale", "Port Beacon"])
def test_names_of_things_are_not_line_items(name):
    assert not X.is_line_item(name)


@pytest.mark.parametrize("name", LINES[1:] + ["Rent and rates", "Directors remuneration",
                                              "Legal and professional fees", "Other creditors"])
def test_accounts_lines_are_line_items(name):
    assert X.is_line_item(name)


def test_a_segment_called_like_an_accounts_line_stays_a_segment(topo):  # noqa: F811
    rows = [["Segment", "Revenue ($)"], ["Insurance", 100], ["Leasing", 200], ["Advisory", 50],
            ["Total", 350]]
    (t,) = _tables({"Segments": rows})
    out, _spec, _ = _expand(t, topo)
    assert not [o for o in out["observations"] if o["subject"] == "@SUBJECT"
                and o["measure"] in ("insurance", "leasing")]


def test_cap_table_people_in_a_fund_column_are_people(topo):  # noqa: F811
    assert X.value_type("fund", None, "Marcus Hale") == "person"
    assert X.value_type("fund", None, "Northwind Growth Fund I, L.P.") == "fund"
    rows = [["Holder", "Shares"], ["Northwind Growth Fund I, L.P.", 5000],
            ["Birchfield Capital Partners LP", 4000], ["Marcus Hale", 300], ["Dana Reyes", 200]]
    (t,) = _tables({"Cap table": rows})
    prof = P.profile_table(t)
    spec = {"kind": "record_list", "record_column": "Holder",
            "entity_columns": {"Holder": {"type": "fund", "role": "investor"}},
            "measures": [{"column": "Shares", "measure": "shares", "scale": 1}],
            "admission": {"all": True}}
    out = X.expand_table(t, spec, prof, X._Ctx())
    funds = {e["name"] for e in out["entities"].values() if e["type"] == "fund"}
    assert "Marcus Hale" not in funds and "Dana Reyes" not in funds
    assert not [e for e in out["entities"].values() if e["type"] == "person" and e["admitted"]]


def test_a_product_column_typed_as_organizations_is_products(topo):  # noqa: F811
    rows = [["Product", "Customer", "ARR ($)"], ["Port Beacon", "Alder Freight Holdings", 100],
            ["Harbor Lens", "Birchfield Resale Ltd", 200], ["Quay Pilot", "Cedar Channel Group", 300]]
    (t,) = _tables({"Products": rows})
    prof = P.profile_table(t)
    spec = {"kind": "record_list", "record_column": None,
            "entity_columns": {"Product": {"type": "organization", "role": "customer"},
                               "Customer": {"type": "organization", "role": "customer"}},
            "measures": [{"column": "ARR ($)", "measure": "arr", "scale": 1}],
            "admission": {"all": True}}
    got = X.refine_spec(spec, t, prof)["entity_columns"]
    assert got["Product"]["type"] == "product" and "role" not in got["Product"]
    assert got["Customer"]["type"] == "organization"


def _b(**kw):
    b = {"type": "person", "spine": True, "acronym": None, "expanded": False, "docs": set(),
         "figures": True, "records": 0, "junk": None, "full_name": True, "role": False}
    b.update(kw)
    return b


def test_a_payroll_figure_admits_no_person():
    spec = spine.Spec(["organization", "person", "fund", "product"])
    assert spine._base_door("p", _b(), spec, set(), None) is None
    # a role, recurrence or a person's word still admits
    assert spine._base_door("p", _b(docs={"a", "b"}), spec, set(), None) == "recurs"
    assert spine._base_door("p", _b(), spec, {"p"}, None) == "person"
    org = _b(type="organization")
    assert spine._base_door("o", org, spec, set(), None) == "figures"


def test_an_accounts_line_typed_as_an_organization_is_no_node():
    spec = spine.Spec(["organization", "person", "fund", "product"])
    assert spine._line_item("organization", "Bank Charges")
    assert spine._name_junk("organization", "Deferred Income")
    b = _b(type="organization", line_item=True, junk="a line of the accounts")
    assert spine._base_door("o", b, spec, set(), None) is None
    assert spine._base_door("o", {**b, "records": 3}, spec, set(), None) is None
    assert not spine._line_item("business_unit", "Insurance")
