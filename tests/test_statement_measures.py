"""The standard lines of a P&L and a balance sheet are measures, in either spelling."""
import pytest

from canongraph.observations.measures import normalise_measure


@pytest.mark.parametrize("label,measure", [
    ("Depreciation and amortization", "depreciation_amortisation"),
    ("Depreciation & amortisation", "depreciation_amortisation"),
    ("D&A", "depreciation_amortisation"),
    ("Trading profit", "operating_profit"),
    ("Total assets", "total_assets"), ("Total liabilities", "total_liabilities"),
    ("Total equity and liabilities", "total_equity_liabilities"),
    ("Equity", "shareholders_equity"), ("Total equity", "shareholders_equity"),
    ("Inventory", "inventory"), ("Inventories", "inventory"),
    ("Accounts receivable", "accounts_receivable"), ("Trade receivables", "accounts_receivable"),
    ("Accounts payable", "accounts_payable"), ("Trade payables", "accounts_payable"),
    ("Goodwill", "goodwill"),
    ("Personnel costs", "personnel_cost"), ("Staff costs", "personnel_cost"),
])
def test_a_statement_line_names_its_measure(label, measure):
    m = normalise_measure(label)
    assert m.resolved and m.measure == measure


def test_a_slice_stays_a_different_slot_from_the_whole():
    assert normalise_measure("Personnel costs direct").measure == "personnel_cost:direct"
    assert normalise_measure("Personnel costs").measure == "personnel_cost"
