#!/usr/bin/env bash
# Build the AgentCore Runtime zip (Python 3.13, linux arm64) at build/agent.zip.
# Deterministic: unchanged code + lockfile -> identical zip -> no redeploy.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
OUT="$ROOT/build/agent"
rm -rf "$OUT" "$ROOT/build/agent.zip"
mkdir -p "$OUT"

cd "$ROOT/agent"
uv export --locked --no-dev --no-hashes --no-emit-project --no-emit-package familyapi \
  -o "$ROOT/build/agent-requirements.txt" >/dev/null
uv pip install --quiet --python-version 3.13 --python-platform aarch64-manylinux2014 \
  --only-binary :all: --target "$OUT" -r "$ROOT/build/agent-requirements.txt"

cp -R src/household_agent "$OUT/"
cp -R "$ROOT/api/src/familyapi" "$OUT/"
cp agent_main.py "$OUT/"

find "$OUT" -name __pycache__ -prune -exec rm -rf {} +
# Console scripts embed the build machine's interpreter path (differs per machine/venv, useless on
# AgentCore), and RECORD files hash them: drop both for reproducible zips. The one exception is
# opentelemetry-instrument, the ADOT launcher the runtime's entry point names (terraform/agent.tf):
# keep it with a portable shebang.
find "$OUT/bin" -type f ! -name opentelemetry-instrument -delete
sed -i.bak '1s|^#!.*|#!/usr/bin/env python3|' "$OUT/bin/opentelemetry-instrument" && rm "$OUT/bin/opentelemetry-instrument.bak"
find "$OUT" -path '*.dist-info/RECORD' -delete
# AgentCore needs 644 files / 755 dirs; fixed mtimes keep the zip byte-identical across builds.
find "$OUT" -type d -exec chmod 755 {} +
find "$OUT" -type f -exec chmod 644 {} +
find "$OUT" -exec touch -h -t 202001010000 {} +
(cd "$OUT" && find . -type f | LC_ALL=C sort | zip -q -X -D "$ROOT/build/agent.zip" -@)

echo "build/agent.zip: $(du -h "$ROOT/build/agent.zip" | cut -f1) zipped, $(du -sh "$OUT" | cut -f1) unpacked"
echo "sha256: $(python3 -c 'import hashlib,sys; print(hashlib.sha256(open(sys.argv[1],"rb").read()).hexdigest())' "$ROOT/build/agent.zip")"
