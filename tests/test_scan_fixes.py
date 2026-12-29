"""Weaknesses GitHub's code scan found (Dec 2026), kept fixed."""
import time

from canongraph.requestlist import _LINK_ONLY


def test_a_line_of_almost_links_cannot_hold_the_request_list_reader():
    t0 = time.perf_counter()
    assert not _LINK_ONLY.match("www." + "!www." * 5000 + " x")   # 24 repeats once took seconds, 40 hours
    assert time.perf_counter() - t0 < 1


def test_link_only_answers_still_read_as_links():
    for s in ("https://a.example/x", "see: www.a.example", "<https://a.example>; <www.b.example>",
              "Please refer to https://a.example, https://b.example", "www.a.example,www.b.example"):
        assert _LINK_ONLY.match(s), s
    for s in ("https://a.example holds the policy", "see the policy", "www."):
        assert not _LINK_ONLY.match(s), s
