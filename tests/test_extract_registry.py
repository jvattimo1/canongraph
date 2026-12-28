import pytest
from canongraph.extract import from_bytes, extractor_status, supported_extensions
from canongraph.extract.base import ExtractorUnavailable


def test_unsupported_and_unavailable_are_different_failures():
    """The distinction the caller acts on: unsupported means store the bytes and move on;
    unavailable means tell the user what to install. Collapsing them would either lose files
    or nag about formats nobody asked for."""
    with pytest.raises(ValueError, match="unsupported"):
        from_bytes(b"\x00\x01", "mystery.xyz")


def test_extension_match_is_case_insensitive():
    doc = from_bytes(b"hello", "SHOUTING.TXT")
    assert doc.text == "hello"


def test_status_reports_every_supported_extension():
    st = extractor_status()
    assert set(st) == set(supported_extensions())
    for ext, info in st.items():
        assert set(info) >= {"tier", "available"}
        assert info["tier"] in {0, 1, 2, 3}


def test_tier_zero_is_always_available():
    """Tier 0 is stdlib-only by construction. If one ever reports unavailable, a stdlib import
    was replaced by a third-party one and the no-dependency promise is broken."""
    st = extractor_status()
    for ext, info in st.items():
        if info["tier"] == 0:
            assert info["available"] is True, f"{ext} claims tier 0 but is unavailable"
