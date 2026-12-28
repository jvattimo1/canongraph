"""The documents a new reader opens first: every relative link, image and anchor resolves, and
every file path named in backticks exists. Pure standard library; reads only the repository's files."""
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
DOCS = ["README.md", "docs/FIRST-RUN.md", "docs/TECHNICAL.md", "docs/cg2/ARCHITECTURE.md",
        "LIMITATIONS.md", "CHANGELOG.md", "ROADMAP.md", "HANDOFF.md", "AGENTS.md", "CONTRIBUTING.md"]

LINK = re.compile(r"!?\[[^\]]*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
HTML = re.compile(r"""(?:src|srcset|href)=["']([^"'\s]+)["']""")
TICKED = re.compile(r"`((?:canongraph|scripts|desktop|docs|tests|skills|hooks|legal)/[\w./-]+\.(?:py|md|rs|svelte|ts|sh|txt|json|toml|yaml|swift|spec|tsv))`")


def _text(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


def _slugs(md):
    out = set()
    fence = False
    for line in md.splitlines():
        if line.startswith("```"):
            fence = not fence
        m = None if fence else re.match(r"#{1,6}\s+(.*?)\s*#*$", line)
        if m:
            t = re.sub(r"[`*_]", "", m.group(1)).lower()
            t = re.sub(r"[^\w\- ]", "", t).strip().replace(" ", "-")
            out.add(t)
    return out


def _targets(rel):
    text = _text(rel)
    for t in LINK.findall(text) + HTML.findall(text):
        if re.match(r"^(https?:|mailto:|data:)", t) or t.startswith("<"):
            continue
        yield t


@pytest.mark.parametrize("rel", DOCS)
def test_links_images_and_anchors_resolve(rel):
    base = (ROOT / rel).parent
    bad = []
    for t in _targets(rel):
        path, _, frag = t.partition("#")
        dest = (base / path).resolve() if path else (ROOT / rel)
        if not dest.exists():
            bad.append(t)
        elif frag and dest.suffix == ".md" and frag not in _slugs(dest.read_text(encoding="utf-8")):
            bad.append(t)
    assert not bad, f"{rel}: broken {bad}"


@pytest.mark.parametrize("rel", DOCS)
def test_file_paths_named_in_backticks_exist(rel):
    missing = sorted({p for p in TICKED.findall(_text(rel)) if not (ROOT / p).exists()
                      and "<" not in p})
    assert not missing, f"{rel}: no such file {missing}"


def test_the_commands_shown_exist():
    assert (ROOT / "desktop/build.sh").exists()
    assert (ROOT / "scripts/refresh_locks.sh").exists()
    assert (ROOT / "scripts/export_gliner2_onnx.py").exists()
    makefile = (ROOT / "Makefile").read_text()
    for target in ("release-gate", "release-gate-quick"):
        assert re.search(rf"^{target}:", makefile, re.M), target
    scripts = (ROOT / "desktop/app/package.json").read_text()
    for name in ('"test"', '"build"', '"dev"', '"e2e:real"', '"screenshots"'):
        assert name in scripts, name
