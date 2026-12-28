# Sourced by desktop/build.sh (and tested on its own). Chooses ONE of three signing modes:
#   developer_id  CG_SIGN_IDENTITY="Developer ID Application: …": hardened runtime, secure
#                 timestamp, entitlements (a release; notarizable).
#   local         a self-signed code-signing identity by name (default name below): signed WITH
#                 that identity, no timestamp, no hardened runtime. macOS then sees the SAME
#                 certificate on every build, so a Keychain "Always Allow" can survive a rebuild.
#   adhoc         "-": every build is a new program to macOS; it asks for the keychain again.
# CG_SIGN_IDENTITY unset: use the local identity if the login keychain lists it, else ad hoc.
# The local identity is signed with by its SHA-1 hash (two identities with the name: the build stops).
# A SHA-1 hash given in CG_SIGN_IDENTITY whose certificate is a Developer ID is developer_id.
# Sets SIGN_ID, SIGN_MODE, SIGN_OPTS, ENT_OPTS. `security` is looked up on PATH (tests fake it).
CG_LOCAL_IDENTITY_NAME="CanonGraph Local Signing"

# The lines of `security find-identity -p codesigning` (no -v: a self-signed leaf that is not
# trusted yet is still usable) whose quoted name is exactly $1, minus revoked or expired ones.
cg_identity_lines() {
  security find-identity -p codesigning 2>/dev/null | grep -F "\"$1\"" | grep -vE 'CSSMERR_TP_CERT_(REVOKED|EXPIRED)' || true
}

# SHA-1 hashes (40 hex) of the identities carrying the local name, one per line, each once: without
# -v the listing shows every identity and then the valid ones AGAIN, so a trusted identity appears twice.
cg_local_identity_hashes() {
  cg_identity_lines "$CG_LOCAL_IDENTITY_NAME" | grep -oE '(^|[[:space:]])[0-9A-Fa-f]{40}([[:space:]]|$)' | tr -d ' \t' \
    | tr 'a-f' 'A-F' | sort -u || true
}

# The certificate's name for a SHA-1 hash, from the same listing (empty when it is not listed).
cg_name_of_hash() {
  security find-identity -p codesigning 2>/dev/null | grep -F "$1" | sed -n 's/^[^"]*"\([^"]*\)".*$/\1/p' | head -n 1 || true
}

cg_choose_signing() {
  local want="${CG_SIGN_IDENTITY-}" hashes n name
  SIGN_MODE=""
  if [ -z "$want" ]; then
    hashes="$(cg_local_identity_hashes)"
    n=0; [ -n "$hashes" ] && n="$(printf '%s\n' "$hashes" | wc -l | tr -d ' ')"
    if [ "$n" -gt 1 ]; then
      echo "  ✗ more than one signing identity is named \"$CG_LOCAL_IDENTITY_NAME\"; remove the extra ones in Keychain Access, or set CG_SIGN_IDENTITY to the hash of the one to use" >&2
      return 1
    fi
    # Sign with the certificate's SHA-1 hash, never a loose name match (codesign matches names by substring).
    if [ "$n" = 1 ]; then want="$hashes"; SIGN_MODE=local; else want="-"; fi
  fi
  SIGN_ID="$want"
  if [ "${SIGN_MODE-}" != local ]; then
    case "$want" in
      "-") SIGN_MODE=adhoc ;;
      "Developer ID Application:"*) SIGN_MODE=developer_id ;;
      *)
        SIGN_MODE=local
        # A hash that names a Developer ID certificate is a Developer ID, like the same one given by name.
        if printf '%s' "$want" | grep -qE '^[0-9A-Fa-f]{40}$'; then
          # the keychain lists hashes in capitals: a hash typed in lower case is the same certificate
          want="$(printf '%s' "$want" | tr 'a-f' 'A-F')"; SIGN_ID="$want"
          name="$(cg_name_of_hash "$want")"
          case "$name" in "Developer ID Application:"*) SIGN_MODE=developer_id ;; esac
        fi ;;
    esac
  fi
  case "$SIGN_MODE" in
    developer_id) SIGN_OPTS=(--force --timestamp --options runtime --sign "$SIGN_ID"); ENT_OPTS=(--entitlements "${ENTITLEMENTS:-entitlements.plist}") ;;
    local)        SIGN_OPTS=(--force --sign "$SIGN_ID"); ENT_OPTS=() ;;
    adhoc)        SIGN_OPTS=(--force --sign -); ENT_OPTS=()
                  echo "  ad hoc signature: macOS will ask for the keychain again after this install" ;;
  esac
}
