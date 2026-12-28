#!/usr/bin/env bash
# Creates the LOCAL self-signed code-signing identity "CanonGraph Local Signing" that
# desktop/build.sh uses when CG_SIGN_IDENTITY is unset. With one fixed certificate, macOS sees
# every local build as the same program, so a Keychain "Always Allow" survives a rebuild.
#
# THIS CHANGES YOUR LOGIN KEYCHAIN (it imports a key and sets a trust setting), so it only
# PRINTS what it would do unless you pass --yes. Run it yourself, not from an agent.
set -euo pipefail
NAME="CanonGraph Local Signing"
KEYCHAIN="$HOME/Library/Keychains/login.keychain-db"
# Never a duplicate (every build would then fail as ambiguous), never a delete or a replace.
refuse_if_present() {
  # The whole listing first, then a match with no pipe: `| grep -q` under pipefail fails (SIGPIPE)
  # when security writes after the match, and that must never read as "not there" (cg275).
  local listing
  listing="$(security find-identity -p codesigning 2>/dev/null || true)"
  if [[ "$listing" == *"\"$NAME\""* ]]; then
    echo "A signing identity named \"$NAME\" already exists in your keychain, so nothing was changed; desktop/build.sh will use it."
    exit 1
  fi
}
# Sourced (by the tests) for the function above only: nothing below runs.
[ "${BASH_SOURCE[0]}" = "$0" ] || return 0
YES=0
for a in "$@"; do [ "$a" = "--yes" ] && YES=1; done

plan() {
  cat <<TXT
This would, in order:
  1. make a temporary folder and, in it, a new 2048-bit RSA key and a 10-year self-signed
     certificate named "$NAME" (code signing only), with openssl;
  2. bundle them into a temporary .p12 file protected by a random passphrase;
  3. import that .p12 into your login keychain ($KEYCHAIN), letting /usr/bin/codesign use the key
     without asking (security import ... -T /usr/bin/codesign);
  4. mark the certificate trusted for code signing for your user
     (security add-trusted-cert -p codeSign); macOS will ask for your password;
  5. delete the temporary folder.
It does not touch any other keychain item and does not sign anything.
TXT
}

if [ "$YES" != "1" ]; then
  plan
  echo
  echo "Nothing was done. Run again with --yes to do it."
  exit 0
fi

do_it() {
  refuse_if_present
  # macOS's own openssl (LibreSSL) first: `security import` cannot read the key bundle a Homebrew
  # OpenSSL 3 writes by default ("MAC verification failed during PKCS12 import", seen 9 Dec 2026).
  # Where only OpenSSL 3 exists, ask it for the older bundle format.
  OPENSSL=/usr/bin/openssl; LEGACY=()
  if [ ! -x "$OPENSSL" ]; then
    OPENSSL="$(command -v openssl || true)"
    [ -n "$OPENSSL" ] || { echo "openssl not found"; exit 1; }
    case "$("$OPENSSL" version 2>/dev/null)" in "OpenSSL 3"*) LEGACY=(-legacy) ;; esac
  fi
  tmp="$(mktemp -d)"; trap 'rm -rf "$tmp"' EXIT
  pass="$("$OPENSSL" rand -hex 16)"
  cat > "$tmp/o.cnf" <<CNF
[req]
distinguished_name=dn
x509_extensions=ext
prompt=no
[dn]
CN=$NAME
[ext]
basicConstraints=critical,CA:false
keyUsage=critical,digitalSignature
extendedKeyUsage=critical,codeSigning
CNF
  "$OPENSSL" req -x509 -newkey rsa:2048 -nodes -days 3650 -config "$tmp/o.cnf" -keyout "$tmp/k.pem" -out "$tmp/c.pem" 2>/dev/null
  "$OPENSSL" pkcs12 -export ${LEGACY[@]+"${LEGACY[@]}"} -inkey "$tmp/k.pem" -in "$tmp/c.pem" -name "$NAME" -passout "pass:$pass" -out "$tmp/i.p12"
  security import "$tmp/i.p12" -k "$KEYCHAIN" -P "$pass" -T /usr/bin/codesign
  security add-trusted-cert -p codeSign -k "$KEYCHAIN" "$tmp/c.pem"
  echo "Done: \"$NAME\" is in your login keychain. desktop/build.sh will use it next time."
}
plan
do_it
