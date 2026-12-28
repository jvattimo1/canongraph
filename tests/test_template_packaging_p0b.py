"""P0b Item 6: bundled topology templates must be resolvable from an INSTALLED package.

`canongraph init --template <name>` used to look for a `topologies/` dir beside the package or
in the cwd — which does not exist for a pip/uv-installed user. This test builds a real wheel,
installs it into a throwaway venv (WITHOUT the repo checkout on sys.path or in cwd), and runs
`canongraph init --template buyout-pe` / `--template personal` from a scratch cwd, proving the
templates ship as package data and resolve via importlib.resources.

Slow (spawns a build + a venv), so it's marked `slow`.
"""
import os
import pathlib
import shutil
import subprocess
import sys

import pytest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_packaged_topologies_match_repo_root_sources():
    """The packaged copies under canongraph/topologies/ must not drift from the repo-root
    topologies/ sources (the dev-checkout source of truth)."""
    src = pathlib.Path(REPO_ROOT, "topologies")
    pkg = pathlib.Path(REPO_ROOT, "canongraph", "topologies")
    for f in sorted(src.glob("*.yaml")):
        packaged = pkg / f.name
        assert packaged.exists(), f"missing packaged copy for {f.name}"
        assert packaged.read_text() == f.read_text(), (
            f"canongraph/topologies/{f.name} out of sync with topologies/{f.name}")


def test_the_templates_route_describes_templates_without_a_dev_checkout(monkeypatch):
    """The in-app topology picker must still get types + descriptions when only package data exists.

    ⚠️ REGRESSION, FOUND IN THE SHIPPED .app AND INVISIBLE FROM A CHECKOUT. `/api/v1/templates`
    returned `types=[] described=False` for ALL FOUR templates — including tech-diligence, every one
    of whose types carries a description. The route resolved via `cli._template_path`, which only
    searches `_template_dirs()`: `<parent of canongraph/>/topologies`, derived from `__file__`.
    Frozen by PyInstaller, `canongraph/` lives inside `_internal/`, so that points at
    `_internal/topologies` — which does not exist, because templates ship as package data at
    `_internal/canongraph/topologies/`. The route fell back to "unknown template" and the picker
    showed nothing.

    Descriptions are not cosmetic here: they ARE the extraction prompt, worth a measured 0.0026 vs
    0.219 confidence swing, so `described` reporting False is a claim about extraction quality.

    THIS TEST FAILS IF THE ROUTE GOES BACK TO `_template_path`. Emptying `_template_dirs` is exactly
    what freezing does to that lookup, so it reproduces the shipped failure in-process — and without
    it the test is worthless, because in a dev checkout BOTH resolvers work and the bug is invisible.
    """
    from starlette.testclient import TestClient

    import canongraph.server as S
    from canongraph import cli as _cli

    # No dev checkout: package data is the ONLY source, as in the frozen app.
    monkeypatch.setattr(_cli, "_template_dirs", lambda: ["/nonexistent-dev-checkout"])
    assert _cli._template_path("tech-diligence") is None, "guard: dev lookup must be dead here"

    body = TestClient(S.build_rest_app(), raise_server_exceptions=False).get("/v1/templates").json()
    by_name = {t["name"]: t for t in body["templates"]}

    assert by_name, "no templates listed at all"
    for name, t in by_name.items():
        assert t["types"], f"{name}: resolved to zero types — package-data lookup did not happen"

    td = by_name.get("tech-diligence")
    assert td is not None, f"tech-diligence missing; got {sorted(by_name)}"
    assert td["described"] is True, (
        "tech-diligence describes every type in its YAML, so the route must report described=True")
    assert td["summary"].strip(), "a described template must expose a summary for the picker"


def _clean_stale_build_artifacts():
    stale = [os.path.join(REPO_ROOT, "build")]
    for name in os.listdir(REPO_ROOT):
        if name.endswith(".egg-info"):
            stale.append(os.path.join(REPO_ROOT, name))
    for path in stale:
        if os.path.isdir(path):
            shutil.rmtree(path, ignore_errors=True)


@pytest.mark.slow
def test_installed_init_template_resolves_bundled_topologies(tmp_path, monkeypatch):
    # with the checkout on PYTHONPATH pip finds its egg-info, calls canongraph installed and skips the
    # wheel: no `canongraph` command, and nothing proven about a real install
    monkeypatch.delenv("PYTHONPATH", raising=False)
    _clean_stale_build_artifacts()
    dist_dir = tmp_path / "dist"
    build = subprocess.run(
        [sys.executable, "-m", "build", "--wheel", "--outdir", str(dist_dir)],
        cwd=REPO_ROOT, capture_output=True, text=True,
    )
    assert build.returncode == 0, build.stdout + build.stderr
    wheels = [f for f in os.listdir(dist_dir) if f.endswith(".whl")]
    assert len(wheels) == 1, wheels
    wheel_path = dist_dir / wheels[0]

    # A throwaway venv, installing ONLY the wheel (--no-deps) plus the two light deps that
    # `init --template` actually touches (topology loading: pydantic + pyyaml). This keeps the
    # test fast/offline-friendly while still exercising a genuine installed-package layout.
    venv_dir = tmp_path / "venv"
    subprocess.run([sys.executable, "-m", "venv", str(venv_dir)], check=True,
                   capture_output=True, text=True)
    vpy = venv_dir / ("Scripts" if os.name == "nt" else "bin") / "python"
    vbin = venv_dir / ("Scripts" if os.name == "nt" else "bin") / "canongraph"
    subprocess.run([str(vpy), "-m", "pip", "install", "--no-deps", str(wheel_path)],
                   check=True, capture_output=True, text=True)
    subprocess.run([str(vpy), "-m", "pip", "install", "pydantic>=2.6", "pyyaml>=6.0"],
                   check=True, capture_output=True, text=True)

    # A scratch cwd with NO `topologies/` dir — resolution must come from package data only.
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    home = tmp_path / "cg-home"

    for template in ("buyout-pe", "personal"):
        env = dict(os.environ, CANONGRAPH_HOME=str(home))
        env.pop("CG_TOPOLOGY", None)
        env.pop("CG_DATA_DIR", None)
        env.pop("CG_BACKEND", None)
        run = subprocess.run(
            [str(vbin), "init", "--name", template, "--template", template],
            cwd=str(scratch), capture_output=True, text=True, env=env)
        assert run.returncode == 0, (
            f"init --template {template} failed:\n{run.stdout}\n{run.stderr}")
        assert "initialized profile" in run.stdout, run.stdout
        # The template's topology was installed into the profile dir.
        assert (home / template / "topology.yaml").exists(), run.stdout
