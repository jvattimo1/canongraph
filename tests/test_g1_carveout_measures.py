"""G1: carve-out measures resolve many phrasings to one canonical id (synthetic phrases only)."""
import pytest

from canongraph.observations import measures as M


@pytest.mark.parametrize("phrase,mid", [
    ("IT run rate cost", "it_run_rate_cost"),
    ("annual IT run-rate cost", "it_run_rate_cost"),
    ("TSA monthly fee", "tsa_monthly_fee"),
    ("monthly TSA charge", "tsa_monthly_fee"),
    ("TSA duration", "tsa_duration_months"),
    ("TSA term (months)", "tsa_duration_months"),
    ("licence cost", "licence_cost"),
    ("software license cost", "licence_cost"),
    ("one-time separation cost", "one_time_separation_cost"),
    ("one time separation costs", "one_time_separation_cost"),
    ("stranded cost", "stranded_cost"),
    ("stranded costs", "stranded_cost"),
    ("loaded cost", "loaded_cost"),
    ("fully loaded cost", "loaded_cost"),
    ("standalone headcount", "standalone_headcount"),
    ("stand-alone headcount", "standalone_headcount"),
    ("standalone cost", "standalone_cost"),
    ("dis-synergies", "dis_synergies"),
])
def test_carveout_measure_synonyms(phrase, mid):
    got = M.normalise_measure(phrase)
    assert got.measure == mid and got.resolved


def test_carveout_hints():
    assert M.hints("tsa_duration_months")["unit"] == "months"
    assert M.hints("tsa_monthly_fee")["currency"] is True
    assert M.hints("standalone_headcount")["unit"] == "count"


def test_generic_headcount_is_not_standalone_headcount():
    assert M.normalise_measure("headcount").measure == "headcount"
