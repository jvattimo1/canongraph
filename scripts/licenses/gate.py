"""Release-gate checks for licensing (called from scripts/gate/preflight.py and package.py).

  preflight_checks  the license audit finds NO blocking licence (strong copyleft, LGPL, model-specific
                    terms, unknown) among what ships or what the app downloads — FAIL otherwise;
                    the committed legal/THIRD_PARTY_NOTICES.* match the current inventory (WARN:
                    build.sh regenerates them for release builds, so a stale repo copy is not yet
                    a shipping defect).
  bundle_checks     CanonGraph.app/Contents/Resources/THIRD_PARTY_NOTICES.txt exists, credits the
                    Apache-2.0 contributors, and its inventory fingerprint equals a fresh audit of
                    the build that produced the bundle — FAIL otherwise (missing or stale notices
                    in a shipped app is an attribution breach).

Both take a `checks` object with .ok/.fail/.warn/.expect (scripts/gate/common.Checks).
"""
from __future__ import annotations

import glob
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import audit  # noqa: E402
import notices  # noqa: E402

CONTRIBUTORS = ("@samjatkinson1", "@mistakeknot")


def _pick_scratch() -> str:
    """The build scratch whose PyInstaller TOCs describe the bundle under test: $CG_BUILD_SCRATCH if
    set, else the most recently built of the owner's and the release gate's scratch dirs."""
    if os.environ.get("CG_BUILD_SCRATCH"):
        return os.environ["CG_BUILD_SCRATCH"]
    cands = glob.glob(os.path.expanduser("~/Library/Caches/CanonGraph/build*"))
    best, t = audit.SCRATCH, -1.0
    for c in cands:
        toc = os.path.join(c, "builddir", "cg-sidecar", "COLLECT-00.toc")
        if os.path.exists(toc) and os.path.getmtime(toc) > t:
            best, t = c, os.path.getmtime(toc)
    return best


def _inventory():
    audit.SCRATCH = _pick_scratch()
    comps, warnings, _ = audit.inventory()
    return comps, warnings, audit.fingerprint(comps)


def preflight_checks(checks) -> None:
    comps, warnings, fp = _inventory()
    blockers = [c for c in comps if c.blocking]
    detail = "; ".join(f"{c.key} {c.version} [{c.license}] ({c.category}, {c.distribution})" for c in blockers)
    checks.expect("licenses: no blocking licence in the bundle or its downloads", not blockers,
                  (detail + " — run scripts/licenses/audit.py for the options") if blockers else
                  f"{len(comps)} components audited ({audit.SCRATCH})",
                  blocking=len(blockers), components=len(comps))
    reviews = [c for c in comps if c.review and not c.blocking]
    if reviews:
        checks.warn("licenses: items for counsel's review",
                    "; ".join(f"{c.key} [{c.license}]" for c in reviews[:12]))
    for w in warnings:
        checks.warn("licenses: audit coverage", w)
    stale = [p for p in notices.paths(audit.LEGAL) if notices.file_fingerprint(p) != fp]
    checks.expect("licenses: legal/THIRD_PARTY_NOTICES.* current", not stale,
                  ("stale vs the current inventory: " + ", ".join(os.path.basename(p) for p in stale)
                   + " — regenerate with scripts/licenses/notices.py") if stale else f"fingerprint {fp[:16]}",
                  # A warning HERE: before the build, the inventory can only describe the PREVIOUS
                  # build in the scratch. The release gate's build stage makes it a failure — it
                  # regenerates the notices from the fresh build and fails if they differ from
                  # the committed ones (release_gate.py, "committed notices match the build").
                  warn_only=True)


def bundle_checks(checks, app: str) -> None:
    path = os.path.join(app, "Contents", "Resources", "THIRD_PARTY_NOTICES.txt")
    if not os.path.isfile(path):
        checks.fail("licenses: THIRD_PARTY_NOTICES.txt in the bundle",
                    f"missing: {os.path.relpath(path, app)} — build with CG_BUNDLE_NOTICES=1 "
                    "(default for Developer-ID / DMG builds)")
        return
    text = open(path, encoding="utf-8").read()
    missing = [c for c in CONTRIBUTORS if c not in text]
    checks.expect("licenses: bundle notices credit the Apache-2.0 contributors", not missing,
                  ", ".join(missing) or "all credited")
    _, _, fp = _inventory()
    got = notices.file_fingerprint(path)
    checks.expect("licenses: bundle notices match what ships", got == fp,
                  f"fingerprint {got[:16]}" if got == fp else
                  f"STALE: bundle {got[:16] or 'none'} != audit {fp[:16]} ({audit.SCRATCH}) — rebuild "
                  "with CG_BUNDLE_NOTICES=1")
