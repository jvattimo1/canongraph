#!/usr/bin/env python3
"""Cut a desktop release: DMG + updater archive + signature + latest.json, ready to attach.

    python scripts/make_release.py                       # build (build.sh --no-install --dmg) + package
    python scripts/make_release.py --skip-build          # package the bundle already built
    CG_SIGN_IDENTITY="Developer ID Application: …" CG_NOTARY_PROFILE=canongraph \\
    CG_RELEASES_REPO=owner/repo python scripts/make_release.py

Writes dist-release/<version>/ (gitignored):

    CanonGraph-<version>-arm64.dmg              the download for the website
    CanonGraph_<version>_aarch64.app.tar.gz     the updater's archive of the signed .app
    CanonGraph_<version>_aarch64.app.tar.gz.sig its minisign signature (the updater key)
    latest.json                                 the feed the app checks
    SHA256SUMS.txt

Upload all of them to a GitHub Release tagged `v<version>` in the PUBLIC repository
(`CG_RELEASES_REPO`, default `jvattimo1/canongraph` — the same value the app was
built with, see desktop/src-tauri/src/updater.rs). It must be marked "latest": the app fetches
https://github.com/<repo>/releases/latest/download/latest.json. This script never creates the
release and never uploads anything — see docs/RELEASING.md.

The updater signing key is read from TAURI_SIGNING_PRIVATE_KEY_PATH (default
~/.config/canongraph/updater/canongraph-updater.key) and its password from
TAURI_SIGNING_PRIVATE_KEY_PASSWORD (default: the `password` file next to the key). The signature is
VERIFIED against the public key in tauri.conf.json before latest.json is written: a release signed
with the wrong key would be refused by every installed app.
"""
from __future__ import annotations

import argparse
import base64
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TAURI = os.path.join(REPO, "desktop", "src-tauri")
BUNDLE = os.path.join(TAURI, "target", "release", "bundle", "macos", "CanonGraph.app")
DEFAULT_RELEASES_REPO = "jvattimo1/canongraph"
KEY_DIR = os.path.expanduser("~/.config/canongraph/updater")


def version() -> str:
    return json.load(open(os.path.join(TAURI, "tauri.conf.json")))["version"]


def pubkey() -> str:
    return json.load(open(os.path.join(TAURI, "tauri.conf.json")))["plugins"]["updater"]["pubkey"]


def notes_for(ver: str) -> str:
    """The CHANGELOG section for `ver`, first paragraph-ish (the in-app pill shows it)."""
    try:
        text = open(os.path.join(REPO, "CHANGELOG.md"), encoding="utf-8").read()
    except OSError:
        return f"CanonGraph {ver}"
    m = re.search(rf"(?ms)^## \[{re.escape(ver)}\][^\n]*\n(.*?)(?=^## \[|\Z)", text)
    if not m:
        return f"CanonGraph {ver}"
    heads = re.findall(r"(?m)^### (.+)$", m.group(1))
    return "; ".join(heads[:3]) if heads else f"CanonGraph {ver}"


# ── minisign verification (Ed25519 via `cryptography`) ─────────────────────────────────────────
def _b64lines(tauri_b64: str):
    return base64.b64decode(tauri_b64).decode().splitlines()


def verify_minisign(data: bytes, sig_b64: str, pub_b64: str) -> str:
    """Verify a Tauri-style (base64-wrapped) minisign signature; return its trusted comment."""
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    pk_raw = base64.b64decode(_b64lines(pub_b64)[1])
    assert pk_raw[:2] == b"Ed", "not a minisign Ed25519 public key"
    key_id, pk = pk_raw[2:10], Ed25519PublicKey.from_public_bytes(pk_raw[10:42])
    lines = _b64lines(sig_b64)
    sig_raw = base64.b64decode(lines[1])
    alg, sig_key_id, sig = sig_raw[:2], sig_raw[2:10], sig_raw[10:74]
    if sig_key_id != key_id:
        raise ValueError("signed with a DIFFERENT key than tauri.conf.json's updater pubkey")
    trusted = lines[2].split("trusted comment: ", 1)[1]
    msg = hashlib.blake2b(data, digest_size=64).digest() if alg == b"ED" else data
    pk.verify(sig, msg)                                            # raises InvalidSignature
    pk.verify(base64.b64decode(lines[3]), sig + trusted.encode())  # the trusted comment too
    return trusted


def sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--skip-build", action="store_true", help="package the existing bundle + DMG")
    ap.add_argument("--repo", default=os.environ.get("CG_RELEASES_REPO") or DEFAULT_RELEASES_REPO,
                    help="the public releases-only GitHub repo (owner/name)")
    ap.add_argument("--notes", help="release notes for latest.json (default: from CHANGELOG.md)")
    ap.add_argument("--out", help="output dir (default dist-release/<version>)")
    a = ap.parse_args(argv)
    ver = version()
    out = os.path.abspath(a.out or os.path.join(REPO, "dist-release", ver))
    arch = "aarch64" if os.uname().machine == "arm64" else os.uname().machine
    dmg_arch = os.uname().machine

    if not a.skip_build:
        env = {**os.environ, "CG_RELEASES_REPO": a.repo}
        print(f"▸ desktop/build.sh --no-install --dmg  (releases repo {a.repo})", flush=True)
        subprocess.run([os.path.join(REPO, "desktop", "build.sh"), "--no-install", "--dmg"],
                       cwd=REPO, env=env, check=True)
    dmg = os.path.join(TAURI, "target", "release", "bundle", "dmg", f"CanonGraph-{ver}-{dmg_arch}.dmg")
    for p in (BUNDLE, dmg):
        if not os.path.exists(p):
            print(f"✗ missing {p} — build first (drop --skip-build)", file=sys.stderr)
            return 1
    plist_ver = subprocess.run(["/usr/bin/plutil", "-extract", "CFBundleShortVersionString", "raw",
                                os.path.join(BUNDLE, "Contents", "Info.plist")],
                               capture_output=True, text=True).stdout.strip()
    if plist_ver != ver:
        print(f"✗ the built bundle is {plist_ver}, tauri.conf.json says {ver}", file=sys.stderr)
        return 1
    subprocess.run(["codesign", "--verify", "--deep", "--strict", BUNDLE], check=True)

    if os.path.isdir(out):
        shutil.rmtree(out)
    os.makedirs(out)
    shutil.copy2(dmg, out)

    # The updater archive: the signed (and, when notarized, stapled) .app, exactly as built.
    tarball = os.path.join(out, f"CanonGraph_{ver}_{arch}.app.tar.gz")
    subprocess.run(["/usr/bin/tar", "-czf", tarball, "-C", os.path.dirname(BUNDLE), "CanonGraph.app"],
                   check=True, env={**os.environ, "COPYFILE_DISABLE": "1"})

    key = os.environ.get("TAURI_SIGNING_PRIVATE_KEY_PATH") or os.path.join(KEY_DIR, "canongraph-updater.key")
    pw = os.environ.get("TAURI_SIGNING_PRIVATE_KEY_PASSWORD")
    if pw is None and os.path.exists(os.path.join(KEY_DIR, "password")):
        pw = open(os.path.join(KEY_DIR, "password")).read().strip()
    if not os.path.exists(key):
        print(f"✗ no updater signing key at {key} (see docs/RELEASING.md, 'Updater key custody')",
              file=sys.stderr)
        return 1
    cargo = shutil.which("cargo") or os.path.expanduser("~/.cargo/bin/cargo")
    env = {k: v for k, v in os.environ.items() if not k.startswith("TAURI_SIGNING_")}
    subprocess.run([cargo, "tauri", "signer", "sign", "-f", key, "-p", pw or "", tarball],
                   check=True, env=env, stdout=subprocess.DEVNULL)
    sig = open(tarball + ".sig").read().strip()
    trusted = verify_minisign(open(tarball, "rb").read(), sig, pubkey())
    print(f"✓ signature verifies against tauri.conf.json's updater key ({trusted})")

    asset = os.path.basename(tarball)
    latest = {
        "version": ver,
        "notes": a.notes or notes_for(ver),
        "pub_date": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "platforms": {
            f"darwin-{arch}": {
                "signature": sig,
                "url": f"https://github.com/{a.repo}/releases/download/v{ver}/{asset}",
            }
        },
    }
    with open(os.path.join(out, "latest.json"), "w") as f:
        json.dump(latest, f, indent=2)
        f.write("\n")
    files = sorted(f for f in os.listdir(out) if f != "SHA256SUMS.txt")
    with open(os.path.join(out, "SHA256SUMS.txt"), "w") as f:
        for fn in files:
            f.write(f"{sha256(os.path.join(out, fn))}  {fn}\n")
    print(f"\n✓ release {ver} → {out}")
    for fn in sorted(os.listdir(out)):
        print(f"    {os.path.getsize(os.path.join(out, fn)) / 1e6:9.1f} MB  {fn}")
    print(f"\nNext (by hand): create the GitHub Release v{ver} in {a.repo}, attach every file above,"
          f"\nmark it latest. The app checks https://github.com/{a.repo}/releases/latest/download/latest.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
