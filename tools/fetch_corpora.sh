#!/usr/bin/env bash
# Download the two independent evaluation corpora used by tests/test_toki_kg_properties.py and
# toki_kg/eval/external.py into a directory (default: ./corpora), pinned to exact upstream commits and checked
# against SHA-256, so a changed or truncated download can never silently change a test result.
#
#   tools/fetch_corpora.sh [dir]        then:  TOKI_CORPORA=<dir> python -m pytest tests/test_toki_kg*.py
#
# CLINC150 (clinc/oos-eval, data_full.json) -> clinc.json      NL2Bash (TellinaTool/nl2bash, all.nl) -> nl.txt
set -euo pipefail
DIR="${1:-corpora}"
mkdir -p "$DIR"

CLINC_URL="https://raw.githubusercontent.com/clinc/oos-eval/828f8093932c8fe6ca7936c3d2e52903b1c523de/data/data_full.json"
CLINC_SHA="36923c3705a59e08fe9c3883d8bc2dd966ef93e22cb78ac41171782a698d56e0"
NL_URL="https://raw.githubusercontent.com/TellinaTool/nl2bash/d6b9f5bdff45621d190134e31ab63b7bf7002190/data/bash/all.nl"
NL_SHA="1db0c529c350b463919624550b8f5882a97c42ad5051c7d49fbc496bc4e8b770"

sha() { if command -v sha256sum >/dev/null 2>&1; then sha256sum "$1" | cut -d' ' -f1; else shasum -a 256 "$1" | cut -d' ' -f1; fi; }

fetch() {  # url expected_sha target
  local url="$1" want="$2" out="$3"
  if [ -f "$out" ] && [ "$(sha "$out")" = "$want" ]; then
    echo "ok (cached): $out"; return 0
  fi
  for attempt in 1 2 3; do
    curl -fsSL --retry 3 -o "$out" "$url" || true
    if [ -f "$out" ] && [ "$(sha "$out")" = "$want" ]; then
      echo "ok: $out"; return 0
    fi
    echo "checksum mismatch for $out (attempt $attempt), retrying" >&2
    rm -f "$out"
  done
  echo "could not fetch a verified copy of $out from $url" >&2
  return 1
}

fetch "$CLINC_URL" "$CLINC_SHA" "$DIR/clinc.json"
fetch "$NL_URL" "$NL_SHA" "$DIR/nl.txt"
