"""`canongraph doctor` reports which document formats this install can actually read.

A user whose PDFs silently do not ingest should find out why in ONE command rather than by
reading a traceback or guessing which pip package to install."""
from canongraph.extract import extractor_status


def test_doctor_lists_every_format_and_what_is_missing(capsys):
    from canongraph.cli import _print_format_support
    _print_format_support()
    out = capsys.readouterr().out
    assert ".pdf" in out and ".docx" in out and ".md" in out
    for ext, info in extractor_status().items():
        if not info["available"]:
            assert info["needs"] in out, f"{ext} unavailable but {info['needs']} not suggested"


def test_doctor_reports_missing_extractor_with_install_line(monkeypatch, capsys):
    # This install (dev venv) has all optional deps present, so the "missing" branch never runs
    # unless we force it — that gap has bitten this branch before. Simulate a fresh install
    # missing the docs extra: .pdf and .docx unavailable, everything else ready.
    import canongraph.cli as C

    def fake_status():
        return {
            ".txt": {"tier": 0, "available": True, "needs": ""},
            ".md": {"tier": 0, "available": True, "needs": ""},
            ".docx": {"tier": 1, "available": False, "needs": "python-docx"},
            ".pdf": {"tier": 2, "available": False, "needs": "pypdf"},
        }

    monkeypatch.setattr("canongraph.extract.extractor_status", fake_status)
    C._print_format_support()
    out = capsys.readouterr().out

    # ready formats are listed as ready, not as missing
    assert ".txt" in out and ".md" in out
    # unavailable formats are called out, each with its exact pip package name
    assert ".docx" in out and "python-docx" in out
    assert ".pdf" in out and "pypdf" in out
    # the fix is an exact, copy-pasteable pip line -- never left for the user to guess
    assert "pip install" in out
    assert "python-docx" in out.split("pip install", 1)[1]
    assert "pypdf" in out.split("pip install", 1)[1]
    # doctor reports; it does not scold -- no warning/error framing around an optional extra
    assert "error" not in out.lower() and "warning" not in out.lower()


def test_doctor_command_includes_format_support(capsys):
    # End-to-end: `canongraph doctor` itself surfaces format coverage, not just the helper.
    # (The autouse `_isolate_canongraph_home` conftest fixture keeps this off the real profile.)
    import canongraph.cli as C
    code = C.main(["doctor"])
    out = capsys.readouterr().out
    assert code == 0
    assert ".pdf" in out and ".md" in out
