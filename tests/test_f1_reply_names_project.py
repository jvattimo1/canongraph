"""A reply says which project answered (field test, 21 Dec).

A session opened on the project last used, not the one the conversation was about. Every hit
looked plausible, and nothing in the reply said where it came from.
"""
import pytest

pytest.importorskip("quickjs")

from tests import slim_fixture  # noqa: E402


@pytest.fixture()
def S(tmp_path, monkeypatch):
    S = slim_fixture.build(tmp_path, monkeypatch)
    yield S
    S._reset_backend()


def test_search_and_read_name_the_project(S, monkeypatch):
    from canongraph import slim
    monkeypatch.setattr(S, "_active_name", lambda: "Rowan")
    out = slim.search("Orvana schedule")
    assert out.splitlines()[0].startswith('search "Orvana schedule" in project Rowan — ')
    none = slim.search("zzqx vvkw qqjx", fresh=True)
    if none.startswith("no passages"):
        assert none.startswith("no passages in project Rowan matched")
    assert 'no document "nothing-like-this.pdf" in project Rowan.' in slim.read("nothing-like-this.pdf")


def test_no_name_no_words(S, monkeypatch):
    from canongraph import slim
    monkeypatch.setattr(S, "_active_name", lambda: None)
    assert slim.search("Orvana schedule").splitlines()[0].startswith('search "Orvana schedule" — ')
    assert slim.read("nothing-like-this.pdf").startswith('no document "nothing-like-this.pdf". ')
