"""The shared linear-release action keeps the write-back contract agent-platform and tc-web both rely on (PLA-2606, specs/2606).

2606:US1.1 (scan the given sha), 2606:US1.2 (empty key), 2606:US1.3 (stage only), 2606:US2.1 (rerun guard).
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

pytestmark = pytest.mark.contract

REPO_ROOT = Path(__file__).resolve().parents[3]
ACTION = REPO_ROOT / ".github" / "actions" / "linear-release" / "action.yml"


def action() -> dict:
    return yaml.safe_load(ACTION.read_text(encoding="utf-8"))


def steps() -> list[dict]:
    return action()["runs"]["steps"]


def test_every_third_party_step_is_pinned_to_a_full_sha() -> None:
    uses = [s["uses"] for s in steps() if "uses" in s]
    assert uses, "the action calls linear-release-action"
    assert all(re.search(r"@[0-9a-f]{40}$", u) for u in uses)


# 2606:US1.2
def test_an_empty_key_skips_with_a_notice_and_every_other_step_waits_on_the_key() -> None:
    all_steps = steps()
    key = next(s for s in all_steps if s.get("id") == "key")
    assert "::notice::" in key["run"] and "$KEY_NAME" in key["run"] and "exit 1" not in key["run"]
    rest = [s for s in all_steps if s is not key]
    assert all("steps.key.outputs.present == 'true'" in s["if"] for s in rest)


# 2606:US1.1
def test_the_scan_covers_exactly_the_given_commit() -> None:
    all_steps = steps()
    checkout = next(s for s in all_steps if s.get("uses", "").startswith("actions/checkout@"))
    assert checkout["with"] == {"fetch-depth": 0, "persist-credentials": False}
    assert "ref" not in checkout["with"], "the default branch is checked out, then moved to the sha"
    move = next(s for s in all_steps if s.get("name") == "Move to the commit to scan")
    assert 'git checkout --detach "$SHA"' in move["run"] and move["env"] == {"SHA": "${{ inputs.sha }}"}
    assert all_steps.index(checkout) < all_steps.index(move)
    syncs = [s for s in all_steps if s.get("with", {}).get("command") == "sync"]
    assert [all_steps.index(s) > all_steps.index(move) for s in syncs] == [True, True]
    assert all(s["if"].endswith("inputs.sync == 'true'") for s in [checkout, move, *syncs])


# 2606:US2.1
def test_a_rerun_with_no_new_commits_still_creates_the_release_before_the_stage_write() -> None:
    all_steps = steps()
    initial, ensure = [s for s in all_steps if s.get("with", {}).get("command") == "sync"]
    assert ensure["with"]["base_ref"] == "HEAD" and "base_ref" not in initial["with"]
    update = next(s for s in all_steps if s.get("with", {}).get("command") == "update")
    assert all_steps.index(initial) < all_steps.index(ensure) < all_steps.index(update)
    assert update["if"].endswith("inputs.stage != ''") and update["with"]["stage"] == "${{ inputs.stage }}"
    assert update["with"]["description"] == "${{ inputs.description }}"


# 2606:US1.3
def test_stage_only_writes_the_stage_and_checks_nothing_out() -> None:
    all_steps = steps()
    update = next(s for s in all_steps if s.get("with", {}).get("command") == "update")
    assert "inputs.sync" not in update["if"], "the stage write does not depend on the scan"
    scan = [s for s in all_steps if "inputs.sync == 'true'" in s.get("if", "")]
    assert len(scan) == 4, "the checkout, the move and both syncs wait on sync"
    assert action()["inputs"]["sync"]["default"] == "true"


def test_the_action_takes_the_key_as_an_input_and_holds_no_credential_of_its_own() -> None:
    text = ACTION.read_text(encoding="utf-8")
    assert "id-token" not in text.replace("no `id-token`", "") and "az keyvault" not in text
    assert action()["inputs"]["access-key"]["default"] == ""
    assert {"pipeline", "key-name", "version"} <= {
        k for k, v in action()["inputs"].items() if v.get("required")
    }


def test_2659_us1_1_no_expression_sits_outside_runs() -> None:
    """2659:US1.1 GitHub evaluates `${{ }}` in `name` and every `description`, so only `runs:` may hold one."""
    doc = action()
    doc.pop("runs")
    offending = [line for line in yaml.safe_dump(doc).splitlines() if "${{" in line]
    assert not offending, f"fix: remove the expression from {offending}; next: re-run this test"
