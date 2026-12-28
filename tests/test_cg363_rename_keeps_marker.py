"""cg363 - renaming the active project keeps WHO set the on-disk pointer (invented names)."""
from __future__ import annotations

import os

import pytest

from canongraph import profile as P


def _make(name: str) -> None:
    root = P.profile_dir(name)
    os.makedirs(root)
    with open(os.path.join(root, "topology.yaml"), "w") as f:
        f.write("entities: {}\n")


def test_a_pointer_an_ai_app_set_stays_the_ai_apps_after_a_rename():
    _make("larch")
    P.set_active_profile("larch", by_ai_app=True)
    assert not P.active_set_by_person()
    P.rename_profile("larch", "alder")
    assert P.read_active_profile() == "alder"
    assert not P.active_set_by_person()


def test_the_persons_pointer_stays_the_persons_after_a_rename():
    _make("sorrel")
    P.set_active_profile("sorrel")
    P.rename_profile("sorrel", "birch")
    assert P.read_active_profile() == "birch"
    assert P.active_set_by_person()


def test_a_failed_rename_restores_the_pointer_with_its_marker(monkeypatch):
    _make("linden")
    P.set_active_profile("linden", by_ai_app=True)

    def boom(a, b):
        raise OSError("no")
    monkeypatch.setattr(P.os, "rename", boom)
    with pytest.raises(P.ProfileError):
        P.rename_profile("linden", "rowan")
    assert P.read_active_profile() == "linden"
    assert not P.active_set_by_person()


def test_renaming_a_project_that_is_not_active_leaves_the_pointer_alone():
    _make("juniper")
    _make("hawthorn")
    P.set_active_profile("juniper", by_ai_app=True)
    P.rename_profile("hawthorn", "tamarisk")
    assert P.read_active_profile() == "juniper"
    assert not P.active_set_by_person()


def test_a_failed_rename_restores_the_persons_pointer_unmarked(monkeypatch):
    _make("rowan")
    P.set_active_profile("rowan")

    def boom(a, b):
        raise OSError("no")
    monkeypatch.setattr(P.os, "rename", boom)
    with pytest.raises(P.ProfileError):
        P.rename_profile("rowan", "fern")
    assert P.read_active_profile() == "rowan"
    assert P.active_set_by_person()
