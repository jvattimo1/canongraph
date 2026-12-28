"""Directions a person is given name a page of Settings that exists."""
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parents[1]


def test_every_settings_direction_names_a_real_page():
    src = (ROOT / "desktop/app/src/screens/Settings.svelte").read_text(encoding="utf-8")
    pages = set(re.findall(r'\{ id: "\w+", label: "(\w+)", icon', src))
    assert {"AI", "Advanced"} <= pages
    pages.add("Privacy")                                   # a heading a person sees, on Advanced
    files = [ROOT / "README.md", ROOT / "docs/FIRST-RUN.md", ROOT / "docs/TECHNICAL.md", ROOT / "canongraph/cli.py"]
    files += [*(ROOT / "skills").rglob("*.md"), *(ROOT / "hooks").glob("*.sh")]
    wrong = [f"{f.relative_to(ROOT)}: Settings, {m.group(1)}" for f in files if f.exists()
             for m in re.finditer(r"Settings(?: →|, then|,)\s+\**([A-Z]\w+)", f.read_text(encoding="utf-8"))
             if m.group(1) not in pages and m.group(1) not in ("Install",)]
    assert not wrong, wrong
