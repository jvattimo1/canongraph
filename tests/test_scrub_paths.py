"""The app carries no path of the machine it was built on (desktop/scrub_paths.py)."""
import importlib.util
import pathlib
import types

REPO = pathlib.Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("scrub_paths", REPO / "desktop" / "scrub_paths.py")
SP = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(SP)
HOME = "/Users/somebody"


def test_a_model_keeps_its_length_and_loses_the_path(tmp_path):
    p, other = tmp_path / "m.onnx", tmp_path / "notes.txt"
    p.write_bytes(b"\x0a\x20" + HOME.encode() + b"/x/export.py\x00\xff" * 3)
    other.write_text(HOME + "/kept")
    before = p.read_bytes()
    assert SP.scrub_onnx(str(tmp_path), HOME) == [str(p)]
    after = p.read_bytes()
    assert len(after) == len(before) and HOME.encode() not in after
    assert other.read_text() == HOME + "/kept"
    assert SP.scrub_onnx(str(tmp_path), HOME) == []


def test_the_build_settings_are_compiled_without_the_path(tmp_path):
    src = tmp_path / "_sysconfigdata__x.py"
    src.write_text(f"build_time_vars = {{'BINDIR': '{HOME}/python/bin'}}\n")
    cache = {"json": "untouched"}
    pure = [("json", "json.py", "PYMODULE"), ("_sysconfigdata__x", str(src), "PYMODULE")]
    assert SP.scrub_modules(pure, cache, HOME) == ["_sysconfigdata__x"]
    m = types.ModuleType("m")
    exec(cache["_sysconfigdata__x"], m.__dict__)
    assert m.build_time_vars["BINDIR"].endswith("/python/bin") and HOME not in m.build_time_vars["BINDIR"]
    assert cache["json"] == "untouched"


def test_the_build_uses_it():
    assert "scrub_modules(a.pure" in (REPO / "desktop" / "cg-sidecar.spec").read_text()
    assert "scrub_paths.py" in (REPO / "desktop" / "build.sh").read_text()
