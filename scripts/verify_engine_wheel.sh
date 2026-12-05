#!/usr/bin/env bash
# Verify + install the PUBLISHED fair-bioheaders-tools engine as a BINARY-ONLY
# wheel with one valid sha256 for the exact wheel. Propagates manifest/download
# failures; rejects missing/duplicate/mismatched digests before install.
# No sdist, no source build, no silent fallback. Args: WHEEL_VERSION OUTDIR [PYTHON]
set -euo pipefail

VER="${1:?engine version required}"
OUTDIR="${2:?outdir required}"
PYTHON="${3:-python}"
ENGINE="fair-bioheaders-tools"
WHEEL_NAME="fair_bioheaders_tools"
BASE_URL="https://github.com/FAIR-bioHeaders/FAIR-bioHeaders-Tools/releases/download/core-v${VER}"

mkdir -p "$OUTDIR"
# published manifest; download failure MUST fail (curl -f + set -e + pipefail)
if ! curl -fLsS "$BASE_URL/SHA256SUMS" -o "$OUTDIR/SHA256SUMS"; then
  echo "FATAL: cannot download published SHA256SUMS for core-v${VER}" >&2
  exit 1
fi
[ -s "$OUTDIR/SHA256SUMS" ] || { echo "FATAL: SHA256SUMS empty" >&2; exit 1; }

# BINARY-ONLY download of the exact engine wheel (no sdist, no source)
if ! "$PYTHON" -m pip download "$ENGINE==$VER" --no-deps --only-binary :all: -d "$OUTDIR"; then
  echo "FATAL: binary-only engine download failed for $ENGINE==$VER" >&2
  exit 1
fi

NAME=""
shopt -s nullglob
wheels=( "$OUTDIR"/"${ENGINE//-/_}"-"$VER"-*.whl )
if [ "${#wheels[@]}" -ne 1 ]; then
  echo "FATAL: expected exactly one engine wheel, got ${#wheels[@]}: ${wheels[*]:-none}" >&2
  exit 1
fi
WHL="${wheels[0]}"
NAME="$(basename "$WHL")"

# exactly one wheel-basename entry in the manifest, valid lowercase sha256
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
bash "$SCRIPT_DIR/check_wheel_sha256.sh" "$WHL" "$OUTDIR/SHA256SUMS"
# BINARY-ONLY install; no sdist/source; no silent fallback
"$PYTHON" -m pip install --only-binary :all: --no-deps "$WHL"
echo "ENGINE_INSTALLED=$WHL"
