#!/usr/bin/env bash
# Build packaging/build/Wingman.app from this project and sign it.
#
#   SIGN=adhoc bundle.sh    ad-hoc signature (a hash of the code: macOS permission grants do not survive rebuilds)
#   SIGN=local bundle.sh    the stable local identity from local-identity.sh (grants survive rebuilds)
#
# Layout (the runtime sits in Contents/lib because src/wingman/pixels.py CaptureHelper copies sys.executable to a
# private path and finds libpython and the stdlib through "<executable dir>/../lib"):
#   Contents/MacOS/Wingman                   launcher.c: embeds Python, so this signed file is the running process
#   Contents/lib/libpython3.12.dylib         copied from the uv-managed python-build-standalone interpreter
#   Contents/lib/python3.12/                 stdlib, then site-packages (locked dependencies + the wingman package)
#   Contents/Info.plist
#
# Environment: SIGN (adhoc|local), EXTRAS (e.g. "voice" or "voice local-omni"), PYTHON_VERSION (3.12),
# BUNDLE_ID (local.wingman.app), DEFAULT_CMD (live), OUT (packaging/build).
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/.." && pwd)"
SIGN="${SIGN:-adhoc}"
EXTRAS="${EXTRAS:-}"
PYTHON_VERSION="${PYTHON_VERSION:-3.12}"
BUNDLE_ID="${BUNDLE_ID:-local.wingman.app}"
DEFAULT_CMD="${DEFAULT_CMD:-live}"
OUT="${OUT:-$HERE/build}"
APP="$OUT/Wingman.app"
C="$APP/Contents"

die() { echo "bundle: $*" >&2; exit 1; }
step() { echo "==> $*"; }

[ "$(uname -s)" = Darwin ] || die "macOS only"
for t in uv clang codesign install_name_tool file; do command -v "$t" >/dev/null || die "$t not found"; done

# --- the interpreter to bundle -------------------------------------------------------------------------------
PY="$(uv python find --no-project "$PYTHON_VERSION")"
PY="$(python3 -c 'import os,sys; print(os.path.realpath(sys.argv[1]))' "$PY")"
PREFIX="$(dirname "$(dirname "$PY")")"
PYV="$("$PY" -c 'import sys; print("%d.%d" % sys.version_info[:2])')"
[ -f "$PREFIX/lib/libpython$PYV.dylib" ] || die "$PY is not a relocatable build (no lib/libpython$PYV.dylib); use a uv-managed Python"
ARCH="$(lipo -archs "$PREFIX/lib/libpython$PYV.dylib")"
case "$ARCH" in *" "*) die "universal libpython ($ARCH) not handled" ;; esac
step "python $PYV from $PREFIX ($ARCH)"

# --- signing identity (resolved first, so a failure here wastes no build time) ---------------------------------
case "$SIGN" in
  adhoc) SIGN_ARGS=(--force --sign -) ;;
  local)
    HASH="$("$HERE/local-identity.sh" ensure)"
    KC="$("$HERE/local-identity.sh" path)"
    SIGN_ARGS=(--force --sign "$HASH" --keychain "$KC")
    step "signing identity $HASH"
    ;;
  *) die "SIGN must be adhoc or local" ;;
esac

# --- skeleton --------------------------------------------------------------------------------------------------
rm -rf "$APP"
mkdir -p "$C/MacOS" "$C/lib/python$PYV"

step "runtime"
cp "$PREFIX/lib/libpython$PYV.dylib" "$C/lib/"
chmod u+w "$C/lib/libpython$PYV.dylib"
install_name_tool -id "@rpath/libpython$PYV.dylib" "$C/lib/libpython$PYV.dylib"
rsync -a \
  --exclude '__pycache__' --exclude 'test/' --exclude 'tests/' --exclude 'idlelib/' --exclude 'tkinter/' \
  --exclude 'turtledemo/' --exclude 'ensurepip/' --exclude 'config-*' --exclude '_tkinter*' \
  --exclude 'site-packages/' \
  "$PREFIX/lib/python$PYV/" "$C/lib/python$PYV/"
SP="$C/lib/python$PYV/site-packages"
mkdir -p "$SP"

step "dependencies (uv.lock${EXTRAS:+, extras: $EXTRAS})"
REQ="$(mktemp)"; trap 'rm -f "$REQ"' EXIT
extra_args=(); for e in $EXTRAS; do extra_args+=(--extra "$e"); done
(cd "$ROOT" && uv export --frozen --no-dev --no-hashes --no-emit-project --format requirements-txt \
   ${extra_args[@]+"${extra_args[@]}"} -o "$REQ" >/dev/null)
uv pip install --quiet --python "$PY" --target "$SP" --no-deps --link-mode copy --compile-bytecode -r "$REQ"

step "wingman package"
rsync -a --exclude '__pycache__' --exclude '*.pyc' "$ROOT/src/wingman" "$SP/"
"$PY" -m compileall -q -j 0 "$SP/wingman"

# --- launcher --------------------------------------------------------------------------------------------------
step "launcher"
clang -O2 -arch "$ARCH" -mmacosx-version-min=14.0 -DDEFAULT_CMD="\"$DEFAULT_CMD\"" \
  -o "$C/MacOS/Wingman" "$HERE/launcher.c" \
  -L"$C/lib" -lpython"$PYV" -Wl,-rpath,@executable_path/../lib

VERSION="$(awk -F'"' '/^version *=/ {print $2; exit}' "$ROOT/pyproject.toml")"
sed -e "s|@BUNDLE_ID@|$BUNDLE_ID|" -e "s|@VERSION@|${VERSION:-0.0.0}|" "$HERE/Info.plist.in" > "$C/Info.plist"
plutil -lint "$C/Info.plist" >/dev/null

# --- sign, inside out: every Mach-O in the runtime, then the bundle (which signs the launcher) --------------------
step "sign ($SIGN)"
xattr -cr "$APP" 2>/dev/null || true
n=0
while IFS= read -r f; do
  if file -b "$f" | grep -q 'Mach-O'; then
    codesign "${SIGN_ARGS[@]}" "$f" 2>/dev/null; n=$((n + 1))
  fi
done < <(find "$C/lib" -type f \( -name '*.so' -o -name '*.dylib' -o -perm -u+x \))
echo "    $n libraries signed"
codesign "${SIGN_ARGS[@]}" "$APP"

step "verify"
codesign -dv "$APP" 2>&1 | grep -E 'Identifier|Signature|Authority|TeamIdentifier|CodeDirectory' || true
codesign --verify --strict --verbose=2 "$APP"
echo "requirement: $(codesign -d -r- "$APP" 2>&1 | sed -n 's/^# designated => //p')"
echo "built $APP ($(du -sh "$APP" | cut -f1))"
