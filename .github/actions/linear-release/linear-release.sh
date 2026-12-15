#!/usr/bin/env bash
# The decisions the linear-release action makes before it calls Linear's CLI (PLA-2606, PLA-2711).
#   check-key  Whether the pipeline has an access key yet; none is a notice, never an error.
#   prepare    Moves the checkout to the commit the scan covers and says which Linear steps run.
# Reads its inputs from the environment and writes `name=value` lines to $GITHUB_OUTPUT.
set -euo pipefail

emit() { echo "$1=$2" >> "${GITHUB_OUTPUT:?linear-release: GITHUB_OUTPUT is not set}"; }

check_key() {
  if [ -n "${ACCESS_KEY:-}" ]; then
    emit present true
  else
    echo "::notice::no access key for the ${PIPELINE:-?} pipeline yet. next: create the pipeline in Linear (Settings > Releases) and set the repository secret ${KEY_NAME:-?}"
    emit present false
  fi
}

prepare() {
  # Linear's CLI refuses to run outside a repository, so say so here with the step that fixes it.
  git rev-parse --git-dir > /dev/null 2>&1 || {
    echo "linear-release: there is no git repository here; fix: check the repository out before this step" >&2
    exit 1
  }
  if [ "${SYNC:-true}" = true ]; then
    [ -n "${SHA:-}" ] || { echo "linear-release: sync needs a sha; fix: pass the commit to scan as sha" >&2; exit 1; }
    # The sync scans history up to HEAD (the linear action has no head input), so HEAD must be the deployed commit.
    git checkout --quiet --detach "$SHA"
    emit scan true
  else
    emit scan false
  fi
  if [ -n "${STAGE:-}" ]; then emit stage true; else emit stage false; fi
}

case "${1:-}" in
  check-key) check_key ;;
  prepare) prepare ;;
  *) echo "usage: linear-release.sh check-key|prepare" >&2; exit 2 ;;
esac
