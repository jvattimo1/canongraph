"""The auto-update loop is documented with its controls, and the roadmap marks cross-domain
routing as the next phase (not shipped). Whitespace normalized so Markdown wrapping can't break a
phrase match."""
from pathlib import Path

# the README front page is short; its technical half lives in docs/TECHNICAL.md
README = " ".join((Path("README.md").read_text() + "\n" + Path("docs/TECHNICAL.md").read_text()).split())
ROADMAP = " ".join(Path("ROADMAP.md").read_text().split())


def test_readme_describes_the_auto_update_loop_and_optouts():
    low = README.lower()
    assert "keeps itself up to date" in low or "keeps your memory up to date" in low
    assert "CANONGRAPH_NO_AUTOCAPTURE" in README      # opt-out documented
    assert "engine never calls an llm" in low or "no llm" in low or "your own model" in low


def test_roadmap_marks_cross_domain_routing_as_next_phase():
    low = ROADMAP.lower()
    assert "cross-" in low and ("route" in low or "routing" in low)
    assert "phase 2" in low or "next phase" in low or "not yet shipped" in low
