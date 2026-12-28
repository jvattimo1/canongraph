#!/usr/bin/env python3
"""Download the call-transcription models (about 530 MB) for tests and benchmarks.

    CG_STT_MODELS_DIR=/some/dir python scripts/fetch_call_models.py

The app does the same from Settings -> "Enable call transcription" (canongraph/calls/sttmodels.py).
Without CG_STT_MODELS_DIR this would install into ~/Library/Application Support/CanonGraph, which
a test run must never touch, so the variable is REQUIRED here.
"""
import os
import sys

if not os.getenv("CG_STT_MODELS_DIR"):
    sys.exit("set CG_STT_MODELS_DIR to a scratch directory first (see the docstring)")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from canongraph.calls import sttmodels  # noqa: E402


def show(frac, what):
    sys.stderr.write(f"\r{frac * 100:5.1f}%  {what:<48}")
    sys.stderr.flush()


sttmodels.download(show)
sys.stderr.write("\n")
print("installed:", sttmodels.models_root(), f"{sttmodels.installed_size() / 1e6:.0f} MB on disk")
