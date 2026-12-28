"""The universal base ontology is the zero-configuration default (CG 2.1 Track B1)."""
import os

import pytest

from canongraph import spotter_schema as ss
from canongraph.topology import load_topology, validate_topology

# cg80: the ONE fixed core every memory uses (contract and risk joined it; topic, task, place,
# document and dataset are QUIET — kept and shown, never tagged from prose: tests/test_cg80_core.py)
CORE = {"person", "organization", "place", "project", "event", "document", "decision", "task", "metric",
        "topic", "dataset", "contract", "risk"}


def test_universal_is_a_small_core_of_the_kinds_any_project_has():
    """A SMALL core: breadth is earned per memory through packs (GLiNER2 precision drops as
    near-synonym types pile up), so product / technology live in packs, not here."""
    t = load_topology("topologies/universal.yaml")
    assert validate_topology(t) == []
    assert {e.key for e in t.entities} == CORE
    rels = {r.key for r in t.relationships}
    assert {"works_at", "member_of", "part_of", "decided", "about", "located_in",
            "mentions"} <= rels


def test_no_core_description_claims_a_word_a_pack_type_owns():
    """Once a pack is active its types compete with the core for the same spans; a core
    description that still lists the pack's word ("contract" in `document`) would keep pulling
    those spans away from it."""
    from canongraph import packs
    t = load_topology("topologies/universal.yaml")
    import re
    for name in packs.available():
        for pe in packs.load(name)["entities"]:
            for ce in t.entities:
                # Only the POSITIVE part counts: "Not a product or a place" is a negative example
                # that helps the model tell them apart, not a claim on the word.
                positive = re.split(r"\b(?:Not|Never)\b", ce.description)[0]
                words = set(re.findall(r"[a-z]+", positive.casefold()))
                assert pe["key"] not in words or pe["key"] == ce.key, (name, pe["key"], ce.key)


def test_every_type_is_described_spottable_and_its_properties_explained():
    """The descriptions ARE the GLiNER2 prompts: an undescribed type or property is extraction
    quality left on the table, and a composite key cannot be spotted at all."""
    t = load_topology("topologies/universal.yaml")
    assert ss.undescribed(t) == []
    assert ss.unspottable(t) == []
    for e in t.entities:
        assert e.resolution_keys == ["name"], e.key
        missing = [p for p in e.properties if p != "name" and p not in e.property_descriptions]
        assert not missing, (e.key, missing)
    person = t.entity("person")
    assert person.personal_name_keys == ["name"] and "role" in person.single_valued
    assert set(t.entity("task").single_valued) >= {"owner", "status", "due"}


def test_universal_is_the_default_for_a_new_memory_created_without_a_shape(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE",
              "CG_DEFAULT_TEMPLATE"):
        monkeypatch.delenv(v, raising=False)
    import canongraph.server as S
    from canongraph import cli as C
    S._reset_backend()
    assert S.create_profile("fresh")["topology"] == "universal"          # MCP / REST
    assert C.main(["init", "--name", "cli-fresh"]) == 0                   # CLI
    assert load_topology(os.path.join(tmp_path, "cli-fresh", "topology.yaml")).vertical == "universal"
    # the other templates stay selectable
    assert S.create_profile("dd", template="tech-diligence")["topology"] == "tech-diligence"
    S._reset_backend()


def test_the_auto_created_default_memory_follows_CG_DEFAULT_TEMPLATE(tmp_path, monkeypatch):
    """The Claude Code plugin's implicit `default` memory keeps the personal/component starter;
    the desktop sidecar sets CG_DEFAULT_TEMPLATE=universal so the app's first memory is
    zero-config."""
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("CG_DEFAULT_TEMPLATE", "universal")
    import canongraph.server as S
    S._reset_backend()
    assert S._topo().vertical == "universal"
    S._reset_backend()


def test_the_sidecar_makes_universal_the_app_default(monkeypatch):
    import importlib.util
    monkeypatch.delenv("CG_DEFAULT_TEMPLATE", raising=False)
    spec = importlib.util.spec_from_file_location("cg_sidecar", "desktop/sidecar.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod._zero_config_default()
    assert os.environ["CG_DEFAULT_TEMPLATE"] == "universal"
