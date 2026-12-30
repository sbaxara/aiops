#!/usr/bin/env sh
# Copyright (c) 2026 Axara Pty Ltd.
# SPDX-License-Identifier: AGPL-3.0-or-later
# Axara AIOps Community offline installer (Linux/macOS). Verify the bundle FIRST — see README-OFFLINE.md.
set -e
DIR="$(cd "$(dirname "$0")" && pwd)"
PY="$(command -v python3 || command -v python || true)"
[ -n "$PY" ] || { echo "Python 3.9+ is required"; exit 1; }
exec "$PY" "$DIR/install_offline.py" "$@"
