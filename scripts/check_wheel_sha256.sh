#!/usr/bin/env bash
# Verify one wheel against a SHA256SUMS manifest. Propagates failures.
# usage: check_wheel_sha256.sh WHL SHA256SUMS
set -euo pipefail
WHL="${1:?wheel required}"
SUMS="${2:?SHA256SUMS required}"
[ -f "$WHL" ] || { echo "FATAL: wheel missing: $WHL" >&2; exit 1; }
[ -s "$SUMS" ] || { echo "FATAL: manifest missing/empty: $SUMS" >&2; exit 1; }
NAME="$(basename "$WHL")"
MATCHES=$(grep -F " $NAME" "$SUMS" | wc -l | tr -d ' ')
[ "$MATCHES" = "1" ] || { echo "FATAL: $MATCHES manifest entries for $NAME (need exactly 1)" >&2; exit 1; }
EXPECT=$(grep -F " $NAME" "$SUMS" | awk '{print $1}')
printf '%s' "$EXPECT" | grep -Eq '^[0-9a-f]{64}$' || { echo "FATAL: invalid sha256 in manifest for $NAME: '$EXPECT'" >&2; exit 1; }
OBSERVED=$(sha256sum "$WHL" | awk '{print $1}')
[ "$EXPECT" = "$OBSERVED" ] || { echo "FATAL: sha256 mismatch for $NAME expected=$EXPECT observed=$OBSERVED" >&2; exit 1; }
echo "verified $NAME sha256=$OBSERVED"
