"""cg269: desktop/build.sh's three signing modes and the identity script's dry run.
A fake `security`, `codesign` and `openssl` come first on PATH: no real keychain is read, no real
identity is used, and the identity script is never run with --yes."""
import os
import stat
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
MODE = REPO / "desktop" / "sign_mode.sh"
MAKE = REPO / "scripts" / "dev" / "make_signing_identity.sh"
BUILD = REPO / "desktop" / "build.sh"

H1 = "1A2B3C4D5E6F708192A3B4C5D6E7F8091A2B3C4D"
H2 = "FFEEDDCCBBAA99887766554433221100FFEEDDCC"
LISTED = f'  1) {H1} "CanonGraph Local Signing"\n     1 valid identities found\n'
EMPTY = "     0 valid identities found\n"


def _fakes(tmp_path, listing):
    d = tmp_path / "bin"
    d.mkdir()
    log = tmp_path / "calls.log"
    for name in ("security", "codesign", "openssl"):
        f = d / name
        body = f'#!/bin/sh\necho "{name} $*" >> "{log}"\n'
        if name == "security":
            body += f"printf '%s' '{listing}'\n"
        f.write_text(body)
        f.chmod(f.stat().st_mode | stat.S_IEXEC)
    env = {"PATH": f"{d}:/usr/bin:/bin", "HOME": str(tmp_path)}
    return env, log


def _choose(tmp_path, listing, identity=None):
    env, log = _fakes(tmp_path, listing)
    if identity is not None:
        env["CG_SIGN_IDENTITY"] = identity
    out = subprocess.run(
        ["bash", "-c", f'. "{MODE}"; cg_choose_signing; echo "MODE=$SIGN_MODE"; echo "ID=$SIGN_ID"; echo "OPTS=${{SIGN_OPTS[*]}}"; echo "ENT=${{ENT_OPTS[*]-}}"'],
        env=env, capture_output=True, text=True, timeout=30,
    )
    assert out.returncode == 0, out.stderr
    kv = dict(l.split("=", 1) for l in out.stdout.splitlines() if "=" in l and l.split("=", 1)[0] in ("MODE", "ID", "OPTS", "ENT"))
    return kv, out.stdout, log


def test_unset_with_the_local_identity_present_signs_with_it_plainly(tmp_path):
    kv, _, log = _choose(tmp_path, LISTED)
    assert kv["MODE"] == "local" and kv["ID"] == H1
    assert "--timestamp" not in kv["OPTS"] and "runtime" not in kv["OPTS"] and kv["ENT"] == ""
    assert kv["ID"] == H1 or f"--sign {H1}" in kv["OPTS"]
    assert "security find-identity" in log.read_text()


def test_unset_without_it_is_ad_hoc_and_says_so_in_one_line(tmp_path):
    kv, out, _ = _choose(tmp_path, EMPTY)
    assert kv["MODE"] == "adhoc" and kv["OPTS"] == "--force --sign -"
    assert out.count("ad hoc signature: macOS will ask for the keychain again after this install") == 1


def test_a_developer_id_keeps_hardened_runtime_timestamp_and_entitlements(tmp_path):
    kv, _, log = _choose(tmp_path, LISTED, identity="Developer ID Application: Example (TEAM123456)")
    assert kv["MODE"] == "developer_id"
    assert "--timestamp" in kv["OPTS"] and "--options runtime" in kv["OPTS"] and "--entitlements" in kv["ENT"]
    assert not log.exists() or "find-identity" not in log.read_text(), "an explicit identity is never searched for"


def test_an_explicit_dash_is_ad_hoc_even_when_the_local_identity_exists(tmp_path):
    kv, _, _ = _choose(tmp_path, LISTED, identity="-")
    assert kv["MODE"] == "adhoc"


def test_an_explicit_local_name_is_local_mode(tmp_path):
    kv, _, _ = _choose(tmp_path, EMPTY, identity="My Self Signed")
    assert kv["MODE"] == "local" and "--timestamp" not in kv["OPTS"] and "runtime" not in kv["OPTS"]


def test_a_revoked_or_expired_local_identity_is_not_used(tmp_path):
    kv, _, _ = _choose(tmp_path, f'  1) {H1} "CanonGraph Local Signing" (CSSMERR_TP_CERT_EXPIRED)\n')
    assert kv["MODE"] == "adhoc"


def test_build_sh_uses_the_chooser_and_never_signs_with_anything_else():
    src = BUILD.read_text()
    assert '. "$REPO/desktop/sign_mode.sh"' in src and "cg_choose_signing" in src
    assert "CG_SIGN_IDENTITY:--" not in src, "no second, older way of choosing the identity"
    for line in src.splitlines():
        if "codesign" in line and "--sign" in line and not line.lstrip().startswith("#"):
            assert '"${SIGN_OPTS[@]}"' in line or '--sign "$SIGN_ID"' in line, line


def test_the_identity_script_does_nothing_without_yes(tmp_path):
    env, log = _fakes(tmp_path, EMPTY)
    for args in ([], ["--dry-run"], ["yes"]):
        out = subprocess.run(["bash", str(MAKE), *args], env=env, capture_output=True, text=True, timeout=30, cwd=str(tmp_path))
        assert out.returncode == 0, out.stderr
        assert "Nothing was done" in out.stdout and "login keychain" in out.stdout and "--yes" in out.stdout
    assert not log.exists(), "no security, openssl or codesign call without --yes"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["bin"], "no file or folder created"


def test_every_action_in_the_identity_script_sits_behind_the_yes_gate():
    src = MAKE.read_text()
    gate = src.index('if [ "$YES" != "1" ]')
    assert "exit 0" in src[gate:gate + 200]
    for needle in ("security import", "add-trusted-cert", "\" req -x509", "mktemp"):
        assert src.rindex(needle) > gate, needle


# ── cg274: sign by hash, refuse a duplicate, a Developer ID given by hash ────────────────────

TWO = f'  1) {H1} "CanonGraph Local Signing"\n  2) {H2} "CanonGraph Local Signing"\n     2 valid identities found\n'
DEVID = f'  1) {H2} "Developer ID Application: Example Co (TEAM123456)"\n  2) {H1} "CanonGraph Local Signing"\n'


def test_the_build_signs_by_the_certificate_hash_not_a_loose_name(tmp_path):
    # a longer name that merely CONTAINS the local name is not the local identity
    kv, _, _ = _choose(tmp_path, f'  1) {H2} "CanonGraph Local Signing Old"\n  2) {H1} "CanonGraph Local Signing"\n')
    assert kv["MODE"] == "local" and kv["ID"] == H1 and "Local Signing" not in kv["OPTS"]


def test_two_identities_with_the_name_stop_the_build_with_one_sentence(tmp_path):
    env, _ = _fakes(tmp_path, TWO)
    out = subprocess.run(["bash", "-c", f'. "{MODE}"; cg_choose_signing; echo "after=$?"'], env=env, capture_output=True, text=True, timeout=30)
    assert "after=1" in out.stdout
    assert out.stderr.count("\n") == 1 and "more than one" in out.stderr and "CanonGraph Local Signing" in out.stderr


def test_build_sh_stops_when_the_chooser_refuses():
    assert "cg_choose_signing || exit 1" in BUILD.read_text()


def test_a_developer_id_given_by_hash_is_developer_id(tmp_path):
    kv, _, _ = _choose(tmp_path, DEVID, identity=H2)
    assert kv["MODE"] == "developer_id" and kv["ID"] == H2
    assert "--timestamp" in kv["OPTS"] and "--options runtime" in kv["OPTS"] and "--entitlements" in kv["ENT"]


def test_a_developer_id_hash_typed_in_lower_case_is_the_same_certificate(tmp_path):
    """cg275's review, risk left: the keychain lists hashes in capitals, so a Developer ID hash
    given in lower case found no name and was signed as a local identity, without the hardened
    runtime, silently."""
    kv, _, _ = _choose(tmp_path, DEVID, identity=H2.lower())
    assert kv["MODE"] == "developer_id" and kv["ID"] == H2
    assert "--timestamp" in kv["OPTS"] and "--options runtime" in kv["OPTS"] and "--entitlements" in kv["ENT"]


def test_a_non_developer_id_hash_or_an_unlisted_hash_stays_local(tmp_path):
    kv, _, _ = _choose(tmp_path, DEVID, identity=H1)
    assert kv["MODE"] == "local" and "--timestamp" not in kv["OPTS"]
    (tmp_path / "b").mkdir()
    kv, _, _ = _choose(tmp_path / "b", EMPTY, identity=H2)
    assert kv["MODE"] == "local"


def test_the_identity_script_refuses_a_duplicate_with_one_sentence(tmp_path):
    # The script is SOURCED for its guard only (never run with --yes); security is a fake.
    env, log = _fakes(tmp_path, LISTED)
    out = subprocess.run(["bash", "-c", f'. "{MAKE}"; refuse_if_present; echo "went-on"'], env=env, capture_output=True, text=True, timeout=30, cwd=str(tmp_path))
    assert out.returncode == 1 and "went-on" not in out.stdout
    assert out.stdout.count("\n") == 1 and "already exists" in out.stdout
    assert log.read_text().count("\n") == 1 and "find-identity" in log.read_text(), "only a read of the listing"
    (tmp_path / "e").mkdir()
    env, log = _fakes(tmp_path / "e", EMPTY)
    out = subprocess.run(["bash", "-c", f'. "{MAKE}"; refuse_if_present; echo "went-on"'], env=env, capture_output=True, text=True, timeout=30, cwd=str(tmp_path))
    assert out.returncode == 0 and "went-on" in out.stdout


def test_the_guard_runs_first_in_the_work_and_before_any_change():
    src = MAKE.read_text()
    work = src[src.index("do_it() {"):]
    assert work.index("refuse_if_present") < work.index("openssl") < work.index("security import")


# ── 5. signing: a valid local identity is listed twice by `security find-identity` ─────────

# The shape of `security find-identity -p codesigning` WITHOUT -v: every identity, then the valid
# ones again. A trusted local identity therefore appears in both sections. (Invented hashes.)
REAL_SHAPE = (
    "Policy: Code Signing\n"
    "  Matching identities\n"
    f'  1) {H1} "CanonGraph Local Signing"\n'
    "     1 identities found\n\n"
    "  Valid identities only\n"
    f'  1) {H1} "CanonGraph Local Signing"\n'
    "     1 valid identities found\n"
)


def _fake_security(tmp_path, script_body):
    d = tmp_path / "bin"
    d.mkdir(exist_ok=True)
    log = tmp_path / "calls.log"
    for name in ("codesign", "openssl"):
        f = d / name
        f.write_text(f'#!/bin/sh\necho "{name} $*" >> "{log}"\n')
        f.chmod(0o755)
    f = d / "security"
    f.write_text(f'#!/bin/sh\necho "security $*" >> "{log}"\n' + script_body)
    f.chmod(0o755)
    return {"PATH": f"{d}:/usr/bin:/bin", "HOME": str(tmp_path)}, log


def _printf(text):
    return "printf '%s' '" + text.replace("'", "'\\''") + "'\n"


def test_one_trusted_local_identity_listed_in_both_sections_is_one_identity(tmp_path):
    env, _ = _fake_security(tmp_path, _printf(REAL_SHAPE))
    out = subprocess.run(["bash", "-c", f'. "{MODE}"; cg_choose_signing; echo "rc=$? MODE=$SIGN_MODE ID=$SIGN_ID"'],
                         env=env, capture_output=True, text=True, timeout=30)
    assert f"rc=0 MODE=local ID={H1}" in out.stdout, (out.stdout, out.stderr)
    assert "more than one" not in out.stderr


def test_two_different_identities_in_both_sections_still_stop_the_build(tmp_path):
    two = REAL_SHAPE.replace(f'  1) {H1} "CanonGraph Local Signing"\n     1 valid',
                             f'  1) {H1} "CanonGraph Local Signing"\n  2) {H2} "CanonGraph Local Signing"\n     2 valid')
    env, _ = _fake_security(tmp_path, _printf(two))
    out = subprocess.run(["bash", "-c", f'. "{MODE}"; cg_choose_signing; echo "rc=$?"'],
                         env=env, capture_output=True, text=True, timeout=30)
    assert "rc=1" in out.stdout and "more than one" in out.stderr


# ── 6. the identity script's guard holds when `security` is still writing ──────────────────

def test_the_duplicate_guard_holds_when_security_writes_after_the_match(tmp_path):
    # The real listing comes in two sections with trust evaluation between them; `grep -q` stops
    # reading at the first match, the next write gets SIGPIPE, and under `set -o pipefail` the
    # pipeline then FAILS, which must not read as "no such identity".
    body = (f"echo '  1) {H1} \"CanonGraph Local Signing\"'\n"
            "sleep 0.5\n"
            "echo '     1 identities found'\necho\necho '  Valid identities only'\n"
            f"echo '  1) {H1} \"CanonGraph Local Signing\"'\n")
    env, log = _fake_security(tmp_path, body)
    out = subprocess.run(["bash", "-c", f'. "{MAKE}"; refuse_if_present; echo "went-on"'],
                         env=env, capture_output=True, text=True, timeout=30, cwd=str(tmp_path))
    assert out.returncode == 1 and "went-on" not in out.stdout, (out.stdout, out.stderr)
    assert "already exists" in out.stdout
    assert [l.split()[:2] for l in log.read_text().splitlines()] == [["security", "find-identity"]]
