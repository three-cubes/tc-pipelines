"""Scans of every Markdown file under execution/ (the replaced-unit docs, 998:US3.2, and the baseline shippers), moved out of runtime-deploy by PLA-2250.

They sit in the cheap tc-agent-tools project, whose `test_inputs` name `execution/**/*.md`. In runtime-deploy they made
every doc edit rerun that project's host simulator.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[4]
# 2641:US1.1 The documents scanned are agent-platform's own: the tc-pipelines export carries this test without its execution/ tree.
pytestmark = [
    pytest.mark.unit,
    pytest.mark.skipif(
        not (REPO / "execution").is_dir(), reason="scans agent-platform's own execution/ documents"
    ),
]
RETENTION = re.compile(r"systemctl (?:un)?mask\b|retired-units|apt-get purge")


def test_998_us3_2_no_doc_masks_keeps_restores_or_purges_a_replaced_unit() -> None:
    """998:US3.2"""
    found = [
        f"{path.relative_to(REPO)}:{n}: {line.strip()}"
        for path in sorted((REPO / "execution").rglob("*.md"))
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        if RETENTION.search(line)
    ]
    assert not found, (
        "a doc still masks, keeps, restores or purges a replaced host unit:\n"
        + "\n".join(found)
        + '\nfix: follow execution/operations/runbooks/deploy-runtime.md "Remove a replaced host unit"'
    )


# Each break-glass helper ships the baseline with exactly this command, which reads the one list (PLA-1209).
DOCUMENTED_ARCHIVES = (
    "execution/operations/runbooks/deploy-runtime.md",
    "execution/runtimes/cloudflared/README.md",
)
SHIP_COMMAND = "tr '\\n' '\\0' < execution/release/deploy/host-baseline.files | xargs -0 git archive --format=tar.gz HEAD --"


def test_every_doc_that_ships_the_baseline_reads_the_one_list() -> None:
    """988:US3.2 1209:US2.6 - every document that ships the baseline is found by searching, so a new helper with its own
    path list cannot escape."""
    shippers = sorted(
        str(path.relative_to(REPO))
        for path in (REPO / "execution").rglob("*.md")
        if "host-baseline.sh" in (text := path.read_text(encoding="utf-8")) and "git archive" in text
    )
    assert shippers == sorted(DOCUMENTED_ARCHIVES), f"fix: a helper is documented in {shippers}; list it here"
    for document in DOCUMENTED_ARCHIVES:
        text = (REPO / document).read_text(encoding="utf-8")
        archives = re.findall(r"[^\n]*git archive[^\n]*", text)
        assert archives and all(SHIP_COMMAND in line for line in archives), (
            f"fix: {document} must ship the baseline with `{SHIP_COMMAND}`, not its own path list"
        )
