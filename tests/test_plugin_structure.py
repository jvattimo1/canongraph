"""Plan B3 — structural validation of the CanonGraph Claude Code plugin.

True end-to-end (installing the plugin in a real Claude Code and launching the
`canongraph` MCP server) is gated on the PyPI publish; this suite validates the
authored artifacts structurally: the plugin manifest + marketplace listing are
well-formed and match the current Claude Code plugin schema, the MCP server is
registered against `canongraph serve`, both bundled skills exist with valid
frontmatter, and the plugin version tracks the package version.

Schema references (verified 2026-07-13):
  - https://code.claude.com/docs/en/plugins-reference.md
  - https://code.claude.com/docs/en/plugin-marketplaces.md
  - https://code.claude.com/docs/en/skills.md
"""
import json
import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
PLUGIN_DIR = REPO / ".claude-plugin"
MANIFEST = PLUGIN_DIR / "plugin.json"
MARKETPLACE = PLUGIN_DIR / "marketplace.json"
SKILLS = REPO / "skills"


def _pyproject_version() -> str:
    text = (REPO / "pyproject.toml").read_text(encoding="utf-8")
    m = re.search(r'(?m)^version\s*=\s*"([^"]+)"', text)
    assert m, "could not find a version in pyproject.toml"
    return m.group(1)


# ---------------------------------------------------------------- manifest ----

def test_manifest_exists_and_is_valid_json():
    assert MANIFEST.is_file(), f"missing plugin manifest at {MANIFEST}"
    json.loads(MANIFEST.read_text(encoding="utf-8"))  # raises on invalid JSON


def test_manifest_required_fields():
    m = json.loads(MANIFEST.read_text(encoding="utf-8"))
    # `name` is the one required field per the plugins-reference schema.
    assert m.get("name") == "canongraph"
    # authored metadata we commit to shipping:
    assert m.get("description")
    assert m.get("license") == "MIT"
    assert m.get("homepage")
    # `author` is an OBJECT with a required `name` (not a bare string).
    assert isinstance(m.get("author"), dict)
    assert m["author"].get("name") == "jvattimo1"


def test_manifest_version_matches_package():
    m = json.loads(MANIFEST.read_text(encoding="utf-8"))
    assert m.get("version") == _pyproject_version()


def test_manifest_registers_canongraph_mcp_server():
    m = json.loads(MANIFEST.read_text(encoding="utf-8"))
    servers = m.get("mcpServers")
    assert isinstance(servers, dict) and "canongraph" in servers, \
        "plugin.json must inline-register a `canongraph` MCP server"
    srv = servers["canongraph"]
    # stdio server: a `command` plus `args` that launch `canongraph serve`.
    assert srv.get("command") == "canongraph"
    args = srv.get("args") or []
    assert "serve" in args, "the MCP command must run `canongraph serve`"
    # Phase A: the server serves the ACTIVE profile (which the `use_profile` tool can move live),
    # rather than a hard-pinned `--profile default` that froze the target for the process life.
    assert "--profile" not in args, \
        "the plugin must serve the active profile, not hard-pin one (use_profile switches it live)"


# ------------------------------------------------------------- marketplace ----

def test_marketplace_exists_and_is_valid_json():
    assert MARKETPLACE.is_file(), f"missing marketplace at {MARKETPLACE}"
    json.loads(MARKETPLACE.read_text(encoding="utf-8"))


def test_marketplace_required_fields():
    mk = json.loads(MARKETPLACE.read_text(encoding="utf-8"))
    assert mk.get("name")                       # marketplace identifier
    assert isinstance(mk.get("owner"), dict)    # owner is an object with a name
    assert mk["owner"].get("name")
    assert isinstance(mk.get("plugins"), list) and mk["plugins"], \
        "marketplace must list at least one plugin"


def test_marketplace_lists_canongraph_plugin():
    mk = json.loads(MARKETPLACE.read_text(encoding="utf-8"))
    entry = next((p for p in mk["plugins"] if p.get("name") == "canongraph"), None)
    assert entry is not None, "marketplace must list a plugin named `canongraph`"
    # `source` points at the plugin location (a relative path from the marketplace root).
    assert entry.get("source"), "the plugin entry needs a `source`"
    assert entry.get("description")


# ------------------------------------------------------------------ skills ----

def _parse_frontmatter(path: Path) -> dict:
    """Minimal YAML-frontmatter parser (top-level `key: value` scalars only) so the
    structural test has no YAML dependency. Returns the frontmatter as a dict."""
    text = path.read_text(encoding="utf-8")
    assert text.startswith("---"), f"{path} must open with a `---` frontmatter fence"
    _, fm, _body = text.split("---", 2)
    out = {}
    for line in fm.splitlines():
        line = line.rstrip()
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        assert ":" in line, f"malformed frontmatter line in {path}: {line!r}"
        key, _, val = line.partition(":")
        out[key.strip()] = val.strip().strip('"').strip("'")
    return out


@pytest.mark.parametrize("skill", ["context-init", "capture", "recall", "manage-memory",
                                   "componentize", "reuse", "component-audit", "setup",
                                   "review"])
def test_skill_exists_with_valid_frontmatter(skill):
    skill_md = SKILLS / skill / "SKILL.md"
    assert skill_md.is_file(), f"missing skill at {skill_md}"
    fm = _parse_frontmatter(skill_md)
    # `description` is what Claude uses to decide when to invoke; `name` should match dir.
    assert fm.get("name") == skill
    assert fm.get("description"), f"{skill} needs a `description` in its frontmatter"
    # the body must be non-trivial (the skill's instructions are the deliverable).
    assert len(skill_md.read_text(encoding="utf-8")) > 800


def test_recall_skill_is_referenced_by_the_plugin():
    """The /recall skill must be advertised in both the plugin manifest and the marketplace
    listing (which describe the bundled skills in their `description`), so an installer sees it."""
    manifest_desc = json.loads(MANIFEST.read_text(encoding="utf-8")).get("description", "")
    assert "recall" in manifest_desc.lower(), \
        "plugin.json description must mention the `recall` skill"
    mk = json.loads(MARKETPLACE.read_text(encoding="utf-8"))
    entry = next((p for p in mk["plugins"] if p.get("name") == "canongraph"), None)
    assert entry is not None
    assert "recall" in (entry.get("description") or "").lower(), \
        "marketplace canongraph entry must mention the `recall` skill"


@pytest.mark.parametrize("skill", ["componentize", "reuse", "component-audit", "setup",
                                   "review"])
def test_component_skills_are_referenced_by_the_plugin(skill):
    """The component-library skills (and /setup) must be advertised in both the plugin
    manifest and the marketplace listing, same contract as /recall."""
    manifest_desc = json.loads(MANIFEST.read_text(encoding="utf-8")).get("description", "")
    assert skill in manifest_desc.lower(), \
        f"plugin.json description must mention the `{skill}` skill"
    mk = json.loads(MARKETPLACE.read_text(encoding="utf-8"))
    entry = next((p for p in mk["plugins"] if p.get("name") == "canongraph"), None)
    assert entry is not None
    assert skill in (entry.get("description") or "").lower(), \
        f"marketplace canongraph entry must mention the `{skill}` skill"
