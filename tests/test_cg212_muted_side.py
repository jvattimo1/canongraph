"""cg212 — 'Mute my side': the shell writes the muted spans to session.json; the transcript step
leaves out microphone lines that lie wholly inside them (silence is not the person speaking).
Invented data only, no audio."""
from canongraph.calls import recording as REC
from canongraph.calls.model import Segment


def _seg(a, b, text="hello"):
    return Segment(speaker="Me", start_s=a, end_s=b, text=text)


def test_segments_inside_a_muted_span_are_dropped_and_others_kept():
    m = {"mic_muted": [{"from_s": 10.0, "to_s": 20.0}, {"from_s": 30.0, "to_s": None}]}
    segs = [_seg(11, 15), _seg(8, 12), _seg(19, 25), _seg(31, 60), _seg(0, 5)]
    kept = REC.drop_muted(segs, m)
    assert [(s.start_s, s.end_s) for s in kept] == [(8, 12), (19, 25), (0, 5)]


def test_no_muted_spans_changes_nothing_and_bad_rows_are_ignored():
    segs = [_seg(1, 2)]
    assert REC.drop_muted(segs, {}) == segs
    assert REC.drop_muted(segs, {"mic_muted": [{"from_s": "x"}, {}, None]}) == segs


def test_the_two_new_settings_default_and_validate(tmp_path, monkeypatch):
    assert REC.DEFAULTS["floating_bar"] is True
    assert REC.DEFAULTS["mute_shortcut"] is False
    assert REC._valid("floating_bar", False) and REC._valid("mute_shortcut", True)
    assert not REC._valid("floating_bar", "yes")
