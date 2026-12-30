#!/usr/bin/env bash
# Copyright (c) 2026 Axara Pty Ltd.
# SPDX-License-Identifier: AGPL-3.0-or-later
# Build a GPG-signed offline install bundle for the Axara AIOps Community edition (Linux/macOS).
#
# Usage:  release/community/build_package.sh VERSION [--sign-key KEY] [--out DIR] [--replace] [--no-archive]
#                                                    [any build_offline_package.py option ...]
# Defaults:
#   --sign-key  $AXARA_COMMUNITY_SIGN_KEY (the Community release key, never the Enterprise one)
#   --out       $AXARA_DIST_DIR, else <parent of repo>/AxaraDist (kept outside the repository)
#   --archive   on (also writes a signed single-file .tar); --no-archive turns it off
#   --replace   delete an existing bundle of the same VERSION first (otherwise the build refuses)
# Examples:
#   release/community/build_package.sh 2.1.0 --sign-key community@axara.example
#   release/community/build_package.sh 2.1.0-rc1 --replace --agent-os linux --skip-model
set -euo pipefail

# Print the usage text from this file's header and exit.
usage() { sed -n '4,15p' "$0" | sed 's/^# \{0,1\}//'; exit 1; }
# Print an error and exit.
die()   { echo "ERROR: $*" >&2; exit 1; }

HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$HERE/../.." && pwd)"

[ $# -ge 1 ] || usage
VERSION="$1"; shift
case "$VERSION" in -*|"") usage ;; esac
case "$VERSION" in *[!A-Za-z0-9._-]*|*..*|.*) die "invalid VERSION '$VERSION' (letters, digits, . _ - only)" ;; esac

SIGNKEY="${AXARA_COMMUNITY_SIGN_KEY:-}"
OUT="${AXARA_DIST_DIR:-$(dirname "$REPO")/AxaraDist}"
REPLACE=0
ARCHIVE=(--archive)
EXTRA=()
while [ $# -gt 0 ]; do
  case "$1" in
    --sign-key) [ $# -ge 2 ] || die "--sign-key needs a value"; SIGNKEY="$2"; shift 2 ;;
    --out)      [ $# -ge 2 ] || die "--out needs a value";      OUT="$2";     shift 2 ;;
    --replace)  REPLACE=1; shift ;;
    --no-archive) ARCHIVE=(); shift ;;
    -h|--help)  usage ;;
    *)          EXTRA+=("$1"); shift ;;
  esac
done
[ -n "$SIGNKEY" ] || die "no signing key: pass --sign-key KEY or set AXARA_COMMUNITY_SIGN_KEY"

PY=""
for c in python3 python; do
  if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' 2>/dev/null; then
    PY="$c"; break
  fi
done
[ -n "$PY" ] || die "Python 3.9+ not found (python3 / python)"
echo "Using $("$PY" -c 'import sys; print(sys.executable, sys.version.split()[0])')  (agent wheels default to this Python version)"

mkdir -p "$OUT"
OUT="$(cd "$OUT" && pwd)"
case "$OUT/" in "$REPO"/*) echo "WARNING: output folder is inside the repository ($OUT) - add it to .gitignore" ;; esac

BUNDLE="$OUT/axara-aiops-community-$VERSION"
if [ -e "$BUNDLE" ]; then
  [ "$REPLACE" = 1 ] || die "$BUNDLE already exists - re-run with --replace, or use a new VERSION"
  echo "Removing existing $BUNDLE"
  rm -rf -- "$BUNDLE"
fi
if [ "$REPLACE" = 1 ]; then
  rm -f -- "$OUT/axara-aiops-community-$VERSION.tar" "$OUT/axara-aiops-community-$VERSION.tar.asc"
fi

cd "$REPO"
exec "$PY" "$HERE/build_offline_package.py" --version "$VERSION" --sign-key "$SIGNKEY" --out "$OUT" \
  ${ARCHIVE[@]+"${ARCHIVE[@]}"} ${EXTRA[@]+"${EXTRA[@]}"}
