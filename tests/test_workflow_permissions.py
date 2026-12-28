"""The CI and release-gate workflows ask GitHub for a read-only token."""
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent / ".github" / "workflows"


def test_ci_and_release_gate_use_a_read_only_token():
    for name in ("ci.yml", "release-gate.yml"):
        doc = yaml.safe_load((ROOT / name).read_text())
        assert doc["permissions"] == {"contents": "read"}, name
