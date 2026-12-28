"""benchmarks/run.py on its tiny project: the results keep their shape, counts come out exact, and
the README table is written from results.json, between its markers only."""
import json
import os
import subprocess
import sys
import time

import pytest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RUN = os.path.join(REPO, "benchmarks", "run.py")

for _mod in ("onnxruntime", "docx", "openpyxl", "pptx", "pypdfium2", "quickjs"):
    pytest.importorskip(_mod)


def _models_cached() -> bool:
    from canongraph import onnx_embed, onnx_rerank
    if not onnx_embed.is_cached("bge-small-en-v1.5"):
        return False
    try:
        onnx_rerank._resolve_weights()
    except Exception:
        return False
    return True


@pytest.mark.slow
@pytest.mark.skipif(not _models_cached(), reason="the search models are not in the local cache")
def test_tiny_run_shape_exact_counts_and_readme_table(tmp_path):
    out = tmp_path / "results.json"
    started = time.time()
    p = subprocess.run([sys.executable, RUN, "--tiny", "--out", str(out), "--repeats", "2"],
                       cwd=REPO, capture_output=True, text=True, timeout=180)
    assert p.returncode == 0, p.stdout + p.stderr
    took = time.time() - started

    r = json.loads(out.read_text(encoding="utf-8"))["runs"]["0"]
    assert {"machine", "version", "date", "files", "questions", "import", "scores", "speed", "reply_size",
            "repeat", "rows"} <= set(r)
    assert r["import"]["failed"] == [] and r["import"]["facts_kept"] == r["import"]["facts"] > 0
    for part in ("dev", "held"):
        s = r["scores"][part]
        assert {"at_1", "at_5", "keyword_at_1", "keyword_at_5", "exact", "citations", "absent", "kinds"} <= set(s)
    assert {x["set"] for x in r["rows"]} == {"dev", "held"}

    # counts are computed here from the generator's rows, not read back from the question file
    sys.path.insert(0, REPO)
    from benchmarks import corpus
    fleet = corpus.fleet_rows()
    want = {sum(x[6] == "Off road" for x in fleet),
            sum(x[1] == "Refrigerated trailer" and x[4] == "Leased" for x in fleet),
            sum(x[1] == "Tractor unit" and x[2] == "Hull" for x in fleet),
            sum(x[5] for x in fleet if x[6] == "For disposal"),
            sum(x[5] for x in fleet if x[2] == "Grimsby"),
            sum(x[2] for x in corpus.SUPPLIERS)}
    counts = [x for x in r["rows"] if x["kind"] == "count"]
    assert {x["got"] for x in counts} == want
    assert all(x["ok"] for x in counts)

    readme = tmp_path / "README.md"
    readme.write_text("before\n<!-- KPI:BEGIN -->\nold\n<!-- KPI:END -->\nafter\n", encoding="utf-8")
    subprocess.run([sys.executable, RUN, "--readme", str(readme), "--out", str(out)], check=True,
                   capture_output=True, timeout=60)
    text = readme.read_text(encoding="utf-8")
    assert text.startswith("before\n<!-- KPI:BEGIN -->\n| ") and text.endswith("<!-- KPI:END -->\nafter\n")
    assert "old\n" not in text and r["machine"]["chip"] in text and r["version"] in text
    assert took < 60, f"the tiny run took {took:.0f}s"
