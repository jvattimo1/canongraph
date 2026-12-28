"""CG_SPOTTER_BACKEND: which runtime runs the extraction model.

No weights and no torch here — every load is a fake. What these pin is the SELECTION: `auto` must
never be the reason torch stops working on a machine that never exported ONNX, `torch` must behave
exactly as before the switch existed, and an explicit `onnx` with missing files must fail LOUDLY
through `status()` rather than silently extracting nothing.
"""
import sys
import types

import pytest

from canongraph import gliner_onnx, spotter as SP


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.delenv("CG_SPOTTER_BACKEND", raising=False)
    SP._reset_for_tests()
    yield
    SP._reset_for_tests()


def _onnx_files(monkeypatch, present: bool):
    monkeypatch.setattr(gliner_onnx, "available", lambda: True)
    monkeypatch.setattr(gliner_onnx, "files_present", lambda path=None: present)


def _fake_gliner2(monkeypatch):
    """A stand-in `gliner2` package whose from_pretrained records that it was called."""
    calls = []

    class GLiNER2:
        @staticmethod
        def from_pretrained(name):
            calls.append(name)
            return "torch-model"

    mod = types.ModuleType("gliner2")
    mod.GLiNER2 = GLiNER2
    monkeypatch.setitem(sys.modules, "gliner2", mod)
    return calls


def test_auto_without_exported_files_is_torch_exactly_as_before(monkeypatch):
    _onnx_files(monkeypatch, present=False)
    calls = _fake_gliner2(monkeypatch)
    assert SP.backend() == "torch"
    assert SP.model() == "torch-model"
    assert calls == [SP.MODEL_NAME]
    assert SP.status()["backend"] == "torch"


def test_auto_with_exported_files_uses_onnx(monkeypatch):
    _onnx_files(monkeypatch, present=True)
    monkeypatch.setattr(gliner_onnx, "load", lambda path=None: "onnx-model")
    calls = _fake_gliner2(monkeypatch)
    assert SP.backend() == "onnx"
    assert SP.model() == "onnx-model"
    assert calls == []                              # torch was never touched
    st = SP.status()
    assert st["backend"] == "onnx" and st["requested_backend"] == "auto" and st["loaded"]


def test_explicit_torch_ignores_present_onnx_files(monkeypatch):
    monkeypatch.setenv("CG_SPOTTER_BACKEND", "torch")
    _onnx_files(monkeypatch, present=True)
    monkeypatch.setattr(gliner_onnx, "load", lambda path=None: pytest.fail("onnx loaded"))
    _fake_gliner2(monkeypatch)
    assert SP.model() == "torch-model"


def test_explicit_onnx_with_missing_files_fails_loudly_not_silently(monkeypatch):
    monkeypatch.setenv("CG_SPOTTER_BACKEND", "onnx")
    monkeypatch.setattr(gliner_onnx, "available", lambda: True)

    def boom(path=None):
        raise FileNotFoundError("ONNX spotter files not usable in /nowhere")

    monkeypatch.setattr(gliner_onnx, "load", boom)
    _fake_gliner2(monkeypatch)
    assert SP.model() is None                       # degrades, never raises
    st = SP.status()
    assert st["backend"] == "onnx"
    assert "FileNotFoundError" in st["last_error"] and "/nowhere" in st["last_error"]


def test_explicit_onnx_without_onnxruntime_names_the_right_dependency(monkeypatch):
    monkeypatch.setenv("CG_SPOTTER_BACKEND", "onnx")
    monkeypatch.setattr(gliner_onnx, "available", lambda: False)
    assert SP.model() is None
    assert "onnxruntime" in SP.status()["last_error"]


def test_an_unrecognised_value_is_auto_not_an_outage(monkeypatch):
    monkeypatch.setenv("CG_SPOTTER_BACKEND", "tensorflow")
    _onnx_files(monkeypatch, present=False)
    assert SP.requested_backend() == "auto"
    assert SP.backend() == "torch"


def test_auto_survives_a_broken_onnx_probe(monkeypatch):
    def broken(path=None):
        raise RuntimeError("stat exploded")

    monkeypatch.setattr(gliner_onnx, "available", lambda: True)
    monkeypatch.setattr(gliner_onnx, "files_present", broken)
    assert SP.backend() == "torch"
