"""Unit tests for the license classifier:  python -m pytest scripts/licenses/test_audit.py -q"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import audit  # noqa: E402


def test_permissive_and_or():
    assert audit.classify("MIT") == "permissive"
    assert audit.classify("MIT OR Apache-2.0") == "permissive"
    assert audit.classify("MIT/Apache-2.0") == "permissive"          # old cargo syntax
    assert audit.classify("(MIT OR Apache-2.0) AND Unicode-3.0") == "permissive"


def test_or_picks_the_best_option_and_picks_the_worst():
    assert audit.classify("GPL-3.0-only OR MIT") == "permissive"
    assert audit.classify("MIT AND GPL-3.0-only") == "strong-copyleft"
    assert audit.classify("MPL-2.0 AND MIT") == "weak-copyleft"


def test_copyleft_and_exceptions():
    assert audit.classify("AGPL-3.0-only") == "strong-copyleft"
    assert audit.classify("GPL-2.0+") == "strong-copyleft"
    assert audit.classify("LGPL-2.1-or-later") == "weak-copyleft-review"
    assert audit.classify("GPL-2.0-or-later WITH Bootloader-exception") == "permissive-with-exception"
    assert audit.classify("Apache-2.0 WITH LLVM-exception") == "permissive"


def test_model_terms_and_unknown_block():
    for lic in ("LicenseRef-Qwen-Community-1.0", "LicenseRef-Llama-3.1-Community", "CC-BY-NC-4.0",
                "LicenseRef-OpenRAIL-M"):
        assert audit.classify(lic) == "model-terms", lic
        assert audit.classify(lic) in audit.BLOCKING
    assert audit.classify("") == "unknown"
    assert audit.classify("Some Custom Licence") == "unknown"


def test_normalize_freeform():
    assert audit.normalize("MIT License") == "MIT"
    assert audit.normalize("Apache 2.0") == "Apache-2.0"
    assert audit.normalize("MIT License\n\nCopyright (c) 2024 X\n\nPermission is hereby granted, "
                           "free of charge, to any person") == "MIT"
