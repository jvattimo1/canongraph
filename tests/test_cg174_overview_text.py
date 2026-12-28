"""cg174 — what an AI app gets at the start of a chat: the Overview text replaces the list of new
entity names in the digest. Invented names only."""
import os

from tests.test_digest_diff import _append, _digest, _person, home  # noqa: F401


def _put(home, text):  # noqa: F811
    d = home / "default" / "derived"
    d.mkdir(parents=True, exist_ok=True)
    from canongraph.overview import build as BD, view as V
    (d / "overview_text.txt").write_text(f"{V.TEXT_MARK}{BD.BASE_VERSION}\n{text}", encoding="utf-8")    # cg286: the mark


def test_the_overview_replaces_the_names_on_a_first_run_and_on_a_delta(home, capsys):  # noqa: F811
    _append([_person("Sarah Chen")])
    capsys.readouterr()
    _put(home, "Overview of the project 'x':\n- Revenue: 41.2 EUR m (FY2025) (Sorrel IM, p.6)")
    rc, out = _digest(capsys)
    assert rc == 0 and "Revenue: 41.2" in out and "recently touched" not in out and "Sarah Chen" not in out
    _append([_person("Tom Berg")])
    rc, out = _digest(capsys)
    assert "Revenue: 41.2" in out and "Tom Berg" not in out
    assert "since you last visited" in out or "1 entities" in out or out.strip()


def test_without_an_overview_the_names_stay(home, capsys):  # noqa: F811
    _append([_person("Sarah Chen")])
    capsys.readouterr()
    rc, out = _digest(capsys)
    assert "Sarah Chen" in out


def test_the_place_list_loads_in_a_frozen_app(tmp_path, monkeypatch):
    import shutil
    import sys
    from canongraph.overview import geo
    real = geo._PATH
    root = tmp_path / "bundle" / "canongraph" / "overview" / "data"
    root.mkdir(parents=True)
    shutil.copy(real, root / "places.tsv")
    monkeypatch.setattr(geo, "_PATH", str(tmp_path / "gone" / "places.tsv"))   # the module's own folder has none
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path / "bundle"), raising=False)
    monkeypatch.setattr(geo, "_STATE", {})
    got = geo.locate("Graz", "Austria")
    assert got and 46 < got["lat"] < 48
    # and with nothing found anywhere the sites still list, without a dot
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path / "nowhere"), raising=False)
    monkeypatch.setattr(geo, "_STATE", {})
    assert geo.locate("Graz", "Austria") is None
