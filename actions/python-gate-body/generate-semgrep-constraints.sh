#!/usr/bin/env bash
# Regenerate semgrep-constraints.txt: the complete Semgrep tool environment, every distribution pinned, at the
# Semgrep release scanner-versions.json catalogues (PLA-812). Run it when that pin moves, review the diff and commit.
#   bash execution/pipelines/actions/python-gate-body/generate-semgrep-constraints.sh
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

version="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["semgrep"]["version"])' "$here/scanner-versions.json")"
printf 'semgrep==%s\n' "$version" >"$work/in.txt"
# Start from the committed pins, so a regeneration moves only what the new Semgrep needs (UPGRADE=1 moves the rest).
if [ -f "$here/semgrep-constraints.txt" ]; then
  grep -v '^#' "$here/semgrep-constraints.txt" >"$work/pins.txt"
fi

cat >"$work/out.txt" <<'HEADER'
# The complete Semgrep tool environment: every distribution `uv tool install`
# may place beside semgrep, pinned to an exact version (PLA-812). The provisioner
# installs with `--constraints` on this file, then fails if the installed
# environment holds a distribution outside it or at another version.
# Generated: do not edit. When scanner-versions.json moves Semgrep, run
#   bash execution/pipelines/actions/python-gate-body/generate-semgrep-constraints.sh
# review the diff and commit it.
HEADER
uv pip compile "$work/in.txt" --python-version 3.13 --universal \
  --no-header --no-annotate ${UPGRADE:+--upgrade} --output-file "$work/pins.txt" >/dev/null
cat "$work/pins.txt" >>"$work/out.txt"
cp "$work/out.txt" "$here/semgrep-constraints.txt"
