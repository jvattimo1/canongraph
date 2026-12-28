"""The two packaging findings from the 2026-08-13 spike, pinned as regressions.

Neither is hypothetical. Without freeze_support the frozen binary re-executes the whole program
in every multiprocessing child — measured 1,064 relaunches, presenting as a hang rather than a
crash. Without the bundled model, first run on a machine with no HuggingFace cache dies."""
import pathlib
import re


SIDECAR = pathlib.Path(__file__).resolve().parents[1] / "desktop" / "sidecar.py"
SPEC = pathlib.Path(__file__).resolve().parents[1] / "desktop" / "cg-sidecar.spec"


def test_freeze_support_is_the_first_call_in_the_main_guard():
    src = SIDECAR.read_text()
    guard = src.split('if __name__ == "__main__":', 1)[1]
    lines = [ln.strip() for ln in guard.splitlines()
             if ln.strip() and not ln.strip().startswith("#")]
    assert lines, "the main guard has no executable statements"

    first = lines[0]
    # An `import multiprocessing` immediately before the call is fine; anything else in that
    # slot is not — this must be the FIRST executable statement, not merely an early one.
    if first == "import multiprocessing":
        first = lines[1] if len(lines) > 1 else ""

    assert first == "multiprocessing.freeze_support()" or first == "freeze_support()", (
        "multiprocessing.freeze_support() must be the first executable statement in the main "
        "guard (an immediately preceding `import multiprocessing` is acceptable, nothing else "
        "is) — without it first, a frozen build fork-bombs, and it looks like a hang, not a "
        "crash")


def test_the_embedder_model_is_bundled():
    """Structural, not substring: "potion-base-8M" also appears in the destination path and in
    the spec's own error message, so a bare `in spec` check would still pass even if the SOURCE
    path were typo'd to a directory that doesn't exist — shipping a bundle with no model in it,
    exactly the failure this test exists to catch."""
    spec = SPEC.read_text()

    # The datas entry's source must be built from the real HF cache location for this model via
    # os.path.expanduser — not a bare/typo'd string.
    source_defined = re.search(
        r'_model\s*=\s*os\.path\.expanduser\(\s*'
        r'["\']~/\.cache/huggingface/hub/models--minishlab--potion-base-8M["\']\s*\)',
        spec,
    )
    assert source_defined, (
        "the spec must build the embedder's source path from the real HF cache location "
        "(~/.cache/huggingface/hub/models--minishlab--potion-base-8M) via os.path.expanduser — "
        "a typo'd or hardcoded-elsewhere source path ships a bundle with no model in it")

    # The datas entry must actually use that _model variable as its source, destined for the
    # bundle-relative hf cache path sidecar.py points HF_HOME at.
    #
    # ⚠️ THE MECHANISM CHANGED AND THIS ASSERTION MOVED WITH IT. It used to pin the literal
    # `datas += [(_model, "hf/hub/...")]`. A whole-directory entry copies `blobs/` too — and since
    # PyInstaller and Tauri both dereference the `snapshots/` symlinks that point INTO blobs, every
    # weight shipped twice: measured at 806 MB + 806 MB for gliner2 alone, 863 MB of duplication
    # across both models.
    #
    # It now goes through `hf_bundle.model_datas`, which enumerates the files rather than copying a
    # tree. Same intent — real cache source, correct bundle destination — different mechanism.
    datas_entry = re.search(
        r'datas\s*\+=\s*_hfb\.model_datas\(\s*_model\s*,\s*'
        r'["\']hf/hub/models--minishlab--potion-base-8M["\']\s*\)',
        spec,
    )
    assert datas_entry, (
        "the datas entry must bundle the _model source path to "
        "hf/hub/models--minishlab--potion-base-8M inside the frozen build")

    # ⚠️ AND IT MUST NOT GO BACK TO A WHOLE-DIRECTORY ENTRY. That is the regression this fix exists
    # to prevent, and it would be invisible except as an app that is 863 MB larger.
    assert not re.search(r'datas\s*\+=\s*\[\(\s*_model\s*,', spec), (
        "the spec is bundling the embedder's whole cache directory again — that ships every weight "
        "twice, once as blobs/<sha> and once as the dereferenced snapshots/ copy")

    # HF_HOME must be set via a real os.environ.setdefault call in sidecar.py, not merely
    # mentioned in a comment or docstring.
    hf_home_set = re.search(
        r'os\.environ\.setdefault\(\s*["\']HF_HOME["\']', SIDECAR.read_text())
    assert hf_home_set, (
        "runtime must point HF_HOME at the bundle via an actual os.environ.setdefault(\"HF_HOME"
        "\", ...) call")


def test_the_document_extractors_are_bundled():
    """A DESKTOP user cannot act on a missing extractor — there is no environment to pip into.

    Found by dropping a real PDF on the built app: it reported ".pdf needs `pip install pypdf`" to
    someone with no way to do that. pyproject's `docs` extra already documents these as packaging
    "cleanly under PyInstaller for the desktop app"; the intent simply was never wired into the
    spec, so every Office/PDF format failed in the shipped bundle.

    Asserted against the REGISTRY rather than a hardcoded list, so adding a fifth format without
    bundling it fails here instead of silently shipping another dead file type.

    DELIBERATE-BREAK (applied, failed, restored): removing "pypdf" from the spec's collect_all
    loop fails with "the sidecar spec does not bundle pypdf".
    """
    from canongraph.extract.registry import extractor_status

    spec = SPEC.read_text()
    # registry `needs` is the PyPI name; the spec collects the IMPORT name.
    import_name = {"python-docx": "docx", "openpyxl": "openpyxl",
                   "python-pptx": "pptx", "pypdf": "pypdf"}
    required = {import_name[s["needs"]] for s in extractor_status().values() if s["needs"]}
    assert required, "the extractor registry reports no optional formats — did it change shape?"
    for mod in sorted(required):
        assert f'"{mod}"' in spec, (
            f"the sidecar spec does not bundle {mod}, so that format fails in the shipped app "
            f"with advice a desktop user cannot follow")


def test_a_frozen_build_does_not_tell_the_user_to_pip_install(monkeypatch):
    """The message has to match how CanonGraph is running. In a pip install "pip install pypdf" is
    exactly right; inside the sealed app bundle it is advice that cannot work.

    DELIBERATE-BREAK (applied, failed, restored): reverting _unavailable_message to the single
    unconditional string fails this with "pip install" found in the frozen message.
    """
    import sys
    from canongraph.extract.registry import _unavailable_message

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    frozen = _unavailable_message(".pdf", "pypdf")
    assert "pip install" not in frozen, f"frozen build still tells the user to pip install: {frozen}"
    assert "new app build" in frozen
    # It must still say the file was untouched — the honesty contract ingest_file already keeps.
    assert "no copy was kept" in frozen

    monkeypatch.delattr(sys, "frozen", raising=False)
    normal = _unavailable_message(".pdf", "pypdf")
    assert "pip install pypdf" in normal, "the pip path lost its actionable advice"
