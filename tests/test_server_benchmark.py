import pytest
from canongraph.server import _summarize, ingest, benchmark

def test_summarize_stats():
    s = _summarize([10.0, 20.0, 60.0])
    assert s == {"n": 3, "mean": 30.0, "median": 20.0, "min": 10.0, "max": 60.0}

def test_summarize_empty():
    assert _summarize([]) == {"n": 0, "mean": None, "median": None, "min": None, "max": None}



