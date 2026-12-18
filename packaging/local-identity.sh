#!/usr/bin/env bash
# A stable local code-signing identity for Wingman.app, kept in its OWN keychain.
#
# Why: macOS ties Screen Recording / Accessibility grants to the app's code signature. An ad-hoc signature is a
# hash of the code, so every rebuild is a "new app" and the grants are lost. A self-signed certificate that stays
# the same across rebuilds gives a designated requirement of
#     identifier "<bundle id>" and certificate leaf = H"<cert hash>"
# which does not change when the code does, so the grants survive.
#
# Design, so that nothing in your login keychain or the keychain search list is touched:
#   - the certificate and key live in ~/Library/Application Support/Wingman/signing/wingman-signing.keychain-db
#   - its random password is in .../signing/keychain.pass (mode 0600): this is a throwaway, non-secret-bearing
#     keychain that only holds a self-signed key used to sign a local build
#   - codesign is pointed at that file with --keychain; it is never added to the search list
#     (the "security create-keychain" call does add it, so the script restores the list straight afterwards)
#   - no trust settings are changed (no "security add-trusted-cert"); the identity is selected by its SHA-1 hash
#
# Usage:
#   local-identity.sh ensure   create it if missing, unlock it, print the identity hash (used by bundle.sh)
#   local-identity.sh status   say what exists; changes nothing
#   local-identity.sh path     print the keychain file path
#   local-identity.sh remove   delete the keychain file and the password file (undo)
set -euo pipefail

DIR="${WINGMAN_SIGNING_DIR:-$HOME/Library/Application Support/Wingman/signing}"
KEYCHAIN="$DIR/wingman-signing.keychain-db"
PASSFILE="$DIR/keychain.pass"
CN="${WINGMAN_SIGNING_CN:-Wingman Local Signing}"
OPENSSL=/usr/bin/openssl   # LibreSSL: its .p12 files import cleanly; Homebrew OpenSSL 3 ones often do not

die() { echo "local-identity: $*" >&2; exit 1; }

identity_hash() {  # SHA-1 of the signing certificate in our keychain, or nothing
  [ -f "$KEYCHAIN" ] || return 0
  security find-certificate -c "$CN" -Z "$KEYCHAIN" 2>/dev/null | awk '/^SHA-1 hash:/ {print $3; exit}'
}

unlock() { security unlock-keychain -p "$(cat "$PASSFILE")" "$KEYCHAIN"; }

create() {
  [ -f "$KEYCHAIN" ] && die "$KEYCHAIN exists but holds no '$CN' certificate; run '$0 remove' first"
  mkdir -p "$DIR"; chmod 700 "$DIR"
  local work; work="$(mktemp -d)"
  trap "rm -rf '$work'" RETURN

  # Remember the user's keychain configuration to put it back exactly.
  local saved_list=() line
  while IFS= read -r line; do
    line="${line#"${line%%[![:space:]]*}"}"; line="${line%\"}"; line="${line#\"}"
    [ -n "$line" ] && saved_list+=("$line")
  done < <(security list-keychains -d user)
  local saved_default; saved_default="$(security default-keychain -d user | sed -e 's/^ *"//' -e 's/" *$//')"

  cat > "$work/openssl.cnf" <<CNF
[req]
distinguished_name = dn
x509_extensions = ext
prompt = no
[dn]
CN = $CN
[ext]
basicConstraints = critical,CA:false
keyUsage = critical,digitalSignature
extendedKeyUsage = critical,codeSigning
CNF
  "$OPENSSL" req -x509 -newkey rsa:2048 -nodes -days 3650 -config "$work/openssl.cnf" \
    -keyout "$work/key.pem" -out "$work/cert.pem" 2>/dev/null
  local p12pass; p12pass="$("$OPENSSL" rand -hex 16)"
  "$OPENSSL" pkcs12 -export -inkey "$work/key.pem" -in "$work/cert.pem" -name "$CN" \
    -out "$work/id.p12" -passout "pass:$p12pass"

  umask 077
  "$OPENSSL" rand -hex 24 > "$PASSFILE"
  local pw; pw="$(cat "$PASSFILE")"
  security create-keychain -p "$pw" "$KEYCHAIN"
  # create-keychain adds the new file to the user's search list; put the list and default back as they were.
  security list-keychains -d user -s "${saved_list[@]}"
  [ -n "$saved_default" ] && security default-keychain -d user -s "$saved_default"
  security set-keychain-settings "$KEYCHAIN"            # no auto-lock timeout, no lock on sleep
  security unlock-keychain -p "$pw" "$KEYCHAIN"
  security import "$work/id.p12" -k "$KEYCHAIN" -P "$p12pass" -T /usr/bin/codesign >/dev/null
  # let codesign use the key without a GUI prompt
  security set-key-partition-list -S apple-tool:,apple: -s -k "$pw" "$KEYCHAIN" >/dev/null
}

case "${1:-ensure}" in
  ensure)
    [ -n "$(identity_hash)" ] || create
    [ -f "$PASSFILE" ] || die "$PASSFILE is missing; run '$0 remove' and try again"
    unlock
    h="$(identity_hash)"
    [ -n "$h" ] || die "could not create the '$CN' identity"
    echo "$h"
    ;;
  path) echo "$KEYCHAIN" ;;
  status)
    echo "dir:      $DIR"
    echo "keychain: $([ -f "$KEYCHAIN" ] && echo present || echo absent)"
    echo "identity: $(identity_hash | grep . || echo none)"
    ;;
  remove)
    if [ -f "$KEYCHAIN" ]; then security delete-keychain "$KEYCHAIN" || rm -f "$KEYCHAIN"; fi
    rm -f "$PASSFILE"; rmdir "$DIR" 2>/dev/null || true
    echo "removed"
    ;;
  *) die "usage: $0 [ensure|status|path|remove]" ;;
esac
