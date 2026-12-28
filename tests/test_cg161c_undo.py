"""cg161c — Undo takes back only the newest "I'm caught up", once: undoing it does not make the
press before it undoable. Invented data only."""
import pytest

from tests.test_cg161_briefing import S  # noqa: F401
from canongraph.briefing import marker as M


def test_two_undos_in_a_row_are_refused(S):  # noqa: F811
    first = M.caught_up(S, "2026-11-20T09:00:00Z", {})
    second = M.caught_up(S, "2026-11-21T09:00:00Z", {})
    assert M.undo(S, second["undo_token"])["marker"] == "2026-11-20T09:00:00Z"
    with pytest.raises(ValueError):
        M.undo(S, first["undo_token"])
    assert M.fold(S._store())["marker"] == "2026-11-20T09:00:00Z"
