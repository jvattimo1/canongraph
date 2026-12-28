"""A5 Task 4: PyPI-readiness gate.

Builds the actual sdist + wheel with `python -m build`, runs `python -m twine check` against
them (validates metadata + that the README renders as a valid long_description on PyPI), and
inspects the wheel's contents/metadata directly (entry point, packaged modules, no stray
top-level packages). This is the "is canongraph ready to publish" gate — slower than the rest
of the suite (spawns a real build subprocess), so it's marked `slow`.
"""
import os
import shutil
import subprocess
import sys
import tarfile
import zipfile

import pytest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _clean_stale_build_artifacts():
    """Remove a stale top-level build/ dir and any *.egg-info dirs before building, so a prior
    local `pip install -e .` or `python setup.py build` doesn't contaminate the fresh build
    (e.g. stale generated files leaking into the sdist)."""
    stale = [os.path.join(REPO_ROOT, "build")]
    for name in os.listdir(REPO_ROOT):
        if name.endswith(".egg-info"):
            stale.append(os.path.join(REPO_ROOT, name))
    for path in stale:
        if os.path.isdir(path):
            shutil.rmtree(path, ignore_errors=True)


@pytest.mark.slow
def test_build_wheel_and_sdist_pass_twine_check_and_contain_the_package(tmp_path):
    _clean_stale_build_artifacts()
    dist_dir = tmp_path / "dist"

    build = subprocess.run(
        [sys.executable, "-m", "build", "--outdir", str(dist_dir)],
        cwd=REPO_ROOT, capture_output=True, text=True,
    )
    assert build.returncode == 0, build.stdout + build.stderr

    files = sorted(os.listdir(dist_dir))
    wheels = [f for f in files if f.endswith(".whl")]
    sdists = [f for f in files if f.endswith(".tar.gz")]
    assert len(wheels) == 1, files
    assert len(sdists) == 1, files
    wheel_path = dist_dir / wheels[0]
    sdist_path = dist_dir / sdists[0]

    # twine check: valid metadata, and the README renders as a valid long_description.
    check = subprocess.run(
        [sys.executable, "-m", "twine", "check", str(wheel_path), str(sdist_path)],
        cwd=REPO_ROOT, capture_output=True, text=True,
    )
    assert check.returncode == 0, check.stdout + check.stderr
    assert "PASSED" in check.stdout

    with zipfile.ZipFile(wheel_path) as zf:
        names = zf.namelist()

        # The engine modules the packaging plan requires present in the wheel.
        assert "canongraph/cli.py" in names
        assert "canongraph/profile.py" in names
        assert any(n.startswith("canongraph/backends/") and n.endswith(".py") for n in names), names
        assert "canongraph/default_topology.yaml" in names

        # Console-script entry point.
        ep_name = next(n for n in names if n.endswith(".dist-info/entry_points.txt"))
        entry_points = zf.read(ep_name).decode()
        assert "canongraph = canongraph.cli:main" in entry_points

        # Core metadata.
        md_name = next(n for n in names if n.endswith(".dist-info/METADATA"))
        metadata = zf.read(md_name).decode()
        assert "Name: canongraph" in metadata
        assert "Version:" in metadata
        assert "License-Expression: MIT" in metadata

        # No stray top-level packages: only canongraph/ and its own *.dist-info/ at wheel root —
        # no engine/, no test packages leaking in.
        top_level = {n.split("/", 1)[0] for n in names if "/" in n}
        non_dist_info = {t for t in top_level if not t.endswith(".dist-info")}
        assert non_dist_info == {"canongraph"}, non_dist_info
        assert "engine" not in top_level
        assert not any(t.startswith("test") for t in top_level)

    # Light sanity check on the sdist: the source tree is present (twine check already validated
    # the sdist's metadata/README rendering above).
    with tarfile.open(sdist_path) as tf:
        sdist_names = tf.getnames()
        assert any(n.endswith("canongraph/cli.py") for n in sdist_names)
        assert any(n.endswith("pyproject.toml") for n in sdist_names)
