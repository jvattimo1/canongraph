"""No third-party telemetry: onnxruntime's 1DS client must never start (canongraph/__init__.py).

onnxruntime 1.29 on macOS opens an offline telemetry store and an uploader thread on first use;
that thread crashed the release gate at interpreter exit (SIGABRT) and sends data off the machine.

DELIBERATE-BREAK (applied, failed, restored): removing the `ORT_DISABLE_TELEMETRY` line from
canongraph/__init__.py fails both tests (the variable is unset, and the child process opens
onnxruntime.db).
"""
import os
import subprocess
import sys

import pytest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_importing_the_package_switches_onnxruntime_telemetry_off(monkeypatch):
    monkeypatch.delenv("ORT_DISABLE_TELEMETRY", raising=False)
    out = subprocess.run([sys.executable, "-c", "import os, canongraph; "
                          "print(os.environ.get('ORT_DISABLE_TELEMETRY'))"],
                         cwd=REPO, capture_output=True, text=True,
                         env={k: v for k, v in os.environ.items()
                              if k != "ORT_DISABLE_TELEMETRY"})
    assert out.stdout.strip() == "1", out.stderr


def test_an_onnx_session_opens_no_telemetry_store():
    pytest.importorskip("onnxruntime")
    if sys.platform != "darwin":
        pytest.skip("the 1DS client ships in the macOS wheels")
    child = r'''
import os, subprocess, sys
import canongraph
import numpy as np, onnxruntime as ort
from onnx import helper, TensorProto
g = helper.make_graph([helper.make_node("Identity", ["x"], ["y"])], "g",
                      [helper.make_tensor_value_info("x", TensorProto.FLOAT, [1])],
                      [helper.make_tensor_value_info("y", TensorProto.FLOAT, [1])])
m = helper.make_model(g, opset_imports=[helper.make_opsetid("", 17)], ir_version=8)
s = ort.InferenceSession(m.SerializeToString(), providers=["CPUExecutionProvider"])
s.run(None, {"x": np.ones(1, dtype=np.float32)})
out = subprocess.run(["lsof", "-p", str(os.getpid())], capture_output=True, text=True).stdout
print("OPEN" if "onnxruntime.db" in out else "CLEAN")
'''
    pytest.importorskip("onnx")
    out = subprocess.run([sys.executable, "-c", child], cwd=REPO, capture_output=True, text=True,
                         env={k: v for k, v in os.environ.items()
                              if k != "ORT_DISABLE_TELEMETRY"}, timeout=120)
    assert out.stdout.strip().endswith("CLEAN"), (out.stdout, out.stderr[-2000:])
