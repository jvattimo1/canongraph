"""The dependency-audit stage's logic (scripts/gate/audit.py): canned tool output, no network."""
import datetime as dt
import json
import os
import re
from argparse import Namespace

from scripts.gate import audit as a
from scripts.gate.common import REPO, Checks

TODAY = dt.date(2026, 11, 13)


def _args(tmp_path, entries=None, **kw):
    p = tmp_path / "allow.json"
    p.write_text(json.dumps({"allow": entries or []}))
    return Namespace(ci=False, offline=False, allowlist=str(p), **kw)


PIP = {"dependencies": [
    {"name": "libfoo", "version": "1.0", "vulns": [
        {"id": "PYSEC-1", "fix_versions": ["1.1"], "aliases": ["GHSA-aaaa"], "description": "bad"},
        {"id": "PYSEC-1", "fix_versions": ["1.1"], "aliases": ["GHSA-aaaa"], "description": "bad"}]},
    {"name": "libbar", "version": "2.0", "vulns": []}]}
NPM = {"vulnerabilities": {
    "left-pad": {"severity": "moderate", "fixAvailable": True,
                 "via": [{"source": 1, "name": "left-pad", "severity": "moderate", "title": "t",
                          "url": "https://github.com/advisories/GHSA-mmmm-mmmm-mmmm"}]},
    "dependent": {"severity": "high", "via": ["left-pad"], "fixAvailable": False},
    "evil": {"severity": "critical", "fixAvailable": False,
             "via": [{"source": 2, "name": "evil", "severity": "critical", "title": "t", "url": "https://x/GHSA-cccc"}]}}}
CARGO = {"vulnerabilities": {"found": True, "count": 1, "list": [
    {"advisory": {"id": "RUSTSEC-2026-0001", "cvss": "CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H",
                  "aliases": ["CVE-1"], "title": "x"}, "package": {"name": "crate", "version": "0.1.0"},
     "versions": {"patched": [">=0.1.1"]}}]},
    "warnings": {"unmaintained": [{"kind": "unmaintained", "package": {"name": "old", "version": "1"},
                                   "advisory": {"id": "RUSTSEC-2026-0002", "title": "gone"}}]}}


def test_pip_audit_dedupes_and_is_unrated():
    fs = a.parse_pip_audit(PIP)
    assert [(f["package"], f["id"], f["severity"], f["blocking"]) for f in fs] == [("libfoo", "PYSEC-1", "unknown", True)]


def test_npm_ratings_and_dependents_are_not_double_counted():
    fs = {f["package"]: f for f in a.parse_npm_audit(NPM)}
    assert set(fs) == {"left-pad", "evil"}
    assert fs["left-pad"]["severity"] == "moderate" and not fs["left-pad"]["blocking"]
    assert fs["evil"]["blocking"] and fs["left-pad"]["id"] == "GHSA-mmmm-mmmm-mmmm"


def test_cargo_scores_the_cvss_vector_and_warnings_never_block():
    fs = {f["id"]: f for f in a.parse_cargo_audit(CARGO)}
    assert fs["RUSTSEC-2026-0001"]["severity"] == "critical" and fs["RUSTSEC-2026-0001"]["blocking"]
    assert not fs["RUSTSEC-2026-0002"]["blocking"]
    assert a.cvss3_score("CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H") == 9.8
    assert a.severity_from_score(a.cvss3_score("CVSS:3.1/AV:L/AC:H/PR:H/UI:R/S:U/C:L/I:N/A:N")) == "low"
    assert a.cvss3_score("not a vector") is None


def test_severity_threshold_high_fails_moderate_reports():
    assert a.norm_severity("MEDIUM") == "moderate" and a.norm_severity("weird") == "unknown"
    assert {"unknown", "high", "critical"} == a.BLOCKING
    blocking, reported, _ = a.judge(a.apply_allowlist(a.parse_npm_audit(NPM), []))
    assert [f["package"] for f in blocking] == ["evil"] and [f["package"] for f in reported] == ["left-pad"]


def test_allowlist_requires_reason_and_a_real_future_date(tmp_path):
    p = tmp_path / "a.json"
    cases = [{"id": "X", "expires": "2026-12-01"},                                  # no reason
             {"id": "X", "reason": "r"},                                           # no date
             {"id": "X", "reason": "r", "expires": "soon"},
             {"id": "X", "reason": "r", "expires": "2026-11-12"},                   # expired
             {"id": "X", "reason": "r", "expires": "2028-01-01"},                   # too far out
             {"reason": "r", "expires": "2026-12-01"}]                              # no id
    p.write_text(json.dumps({"allow": cases}))
    active, problems = a.load_allowlist(str(p), TODAY)
    assert active == [] and len(problems) == 6
    assert any("EXPIRED" in x for x in problems)
    p.write_text(json.dumps({"allow": [{"id": "X", "reason": "r", "expires": "2026-12-01"}]}))
    assert len(a.load_allowlist(str(p), TODAY)[0]) == 1
    assert a.load_allowlist(str(tmp_path / "missing.json"), TODAY) == ([], [])


def test_allowlist_matches_alias_and_package_and_can_rate_unknown():
    f = a.parse_pip_audit(PIP)
    act = [{"id": "GHSA-aaaa", "package": "libfoo", "reason": "not reachable", "expires": "2026-12-01", "severity": "low"}]
    g = a.apply_allowlist(f, act)[0]
    assert g["allowed_by"] == "not reachable" and g["severity"] == "low"
    assert a.judge([g])[0] == []
    other = [dict(act[0], package="other")]
    assert a.judge(a.apply_allowlist(f, other))[0]


def _run(tmp_path, runner, finder=lambda t: [t], entries=None, today=TODAY, **kw):
    ch = Checks()
    a.audit(ch, _args(tmp_path, entries, **kw), today=today, runner=runner, finder=finder)
    return {r["name"]: r for r in ch.items}


def _canned(argv, cwd):
    if argv[0] == "pip-audit":
        return PIP, ""
    if argv[0] == "cargo-audit":
        return {"vulnerabilities": {"list": []}, "warnings": {}}, ""
    return {"vulnerabilities": {}}, ""


def test_blocking_advisory_fails_the_stage_row(tmp_path):
    rows = _run(tmp_path, _canned)
    assert rows["pip-audit requirements-engine.lock"]["status"] == "fail"
    assert "PYSEC-1" in rows["pip-audit requirements-engine.lock"]["detail"]
    assert rows["cargo audit Cargo.lock"]["status"] == "pass" and rows["npm audit --omit=dev"]["status"] == "pass"


def test_accepted_advisory_passes_and_an_expired_acceptance_fails(tmp_path):
    ent = [{"id": "PYSEC-1", "reason": "test", "expires": "2026-12-01"}]
    rows = _run(tmp_path, _canned, entries=ent)
    assert rows["pip-audit requirements-engine.lock"]["status"] == "pass"
    rows = _run(tmp_path, _canned, entries=ent, today=dt.date(2026, 12, 2))
    assert rows["allow-list"]["status"] == "fail" and rows["pip-audit requirements-engine.lock"]["status"] == "fail"


def test_missing_tool_fails_plainly_not_silently(tmp_path):
    rows = _run(tmp_path, _canned, finder=lambda t: None if t == "cargo-audit" else [t])
    r = rows["cargo audit Cargo.lock"]
    assert r["status"] == "fail" and "NOT INSTALLED" in r["detail"] and "NOT audited" in r["detail"]


def test_unparseable_tool_output_fails(tmp_path):
    rows = _run(tmp_path, lambda argv, cwd: (None, "boom"))
    assert all(r["status"] == "fail" for n, r in rows.items() if n != "allow-list")


def test_ci_and_offline_skip_without_running_anything(tmp_path):
    for flag in ("ci", "offline"):
        def boom(*x):
            raise AssertionError("must not run")
        ch = Checks()
        a.audit(ch, Namespace(ci=flag == "ci", offline=flag == "offline",
                allowlist=str(tmp_path / "x.json")), runner=boom, finder=boom)
        assert [r["status"] for r in ch.items] == ["skip"]


def test_committed_allowlist_is_valid_today():
    active, problems = a.load_allowlist(a.DEFAULT_ALLOWLIST, dt.date.today())
    assert problems == []


def test_every_lock_is_hashed():
    for f in ("requirements-engine.lock", "requirements-lock.txt", "requirements-dmg.lock"):
        text = open(os.path.join(REPO, f)).read()
        blocks = re.split(r"^(?=[A-Za-z0-9_.-]+==)", text, flags=re.M)[1:]
        assert all("--hash=sha256:" in b for b in blocks), f
    eng = open(os.path.join(REPO, "requirements-engine.lock")).read()
    for f in ("requirements-engine.lock", "requirements-lock.txt"):
        txt = open(os.path.join(REPO, f)).read()
        # no platform marker: the Linux sherpa-onnx wheel needs the core wheel too, and
        # `pip install --require-hashes` fails on a dependency the lock does not list
        assert re.search(r"^sherpa-onnx-core==[\d.]+ \\$", txt, re.M), \
            f"{f}: sherpa-onnx-core must be locked on every platform (no `; sys_platform` marker)"
    build = open(os.path.join(REPO, "desktop", "build.sh")).read()
    assert "requirements-engine.lock" in build and "-- --locked" in build
