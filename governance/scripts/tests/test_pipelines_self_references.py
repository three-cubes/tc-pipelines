"""An exported action refers to its siblings without a pin that every export rewrites (PLA-2711, PLA-2716, specs/2711, specs/2716).

2711:US2.1 (a sibling call is `$/<path>`), 2711:US2.2 (the one action agent-platform runs from its own tree keeps its pin),
2711:US2.3 (usage examples show the `<sha>` placeholder), 2711:US3.1 (one import classification in both layouts),
2716:US1.1 (a workflow never uses `$/`), 2716:US1.2 (the two pins have their reasons), 2716:US2.1 (assurance is third-party).
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

import pytest

pytestmark = pytest.mark.contract

REPO_ROOT = Path(__file__).resolve().parents[3]
SELF_PIN = re.compile(r"three-cubes/tc-pipelines/\S+@[0-9a-f]{40}")
#: Runs from agent-platform's own tree in ten workflows, where `$/` resolves to the repository root.
RUNS_FROM_THE_MONOREPO = ".github/actions/github-app-token/action.yml"
#: A workflow file: actionlint 1.7.12 rejects `$/` there ("ref is missing"), and upstream has no support for it.
LINTED_BY_ACTIONLINT = "auto-merge-on-green.yml"


def compat_workflows() -> list[Path]:
    """The compat reusables: `compat/workflows/` in agent-platform, `.github/workflows/` in the tc-pipelines export."""
    source = REPO_ROOT / "compat" / "workflows"
    if source.is_dir():
        return sorted(source.glob("*.yml"))
    return sorted((REPO_ROOT / ".github" / "workflows").glob(LINTED_BY_ACTIONLINT))


def exported_sources() -> list[Path]:
    found = [
        *REPO_ROOT.glob(".github/actions/*/action.yml"),
        *REPO_ROOT.glob("actions/*/action.yml"),
        *compat_workflows(),
    ]
    assert found, "the export carries actions"
    return sorted(found)


def relative(path: Path) -> str:
    return str(path.relative_to(REPO_ROOT))


def allowed_pins() -> set[str]:
    """The two files that keep a pin, by path in this layout."""
    return {
        RUNS_FROM_THE_MONOREPO,
        *(relative(p) for p in compat_workflows() if p.name == LINTED_BY_ACTIONLINT),
    }


def pinned_files() -> dict[str, list[str]]:
    return {relative(p): SELF_PIN.findall(p.read_text(encoding="utf-8")) for p in exported_sources()}


def test_2711_us2_1_and_us2_3_no_exported_file_holds_a_self_pin_but_the_two_with_a_reason() -> None:
    """2711:US2.1 and 2711:US2.3 hold over the whole text, so a usage example cannot carry a pin either."""
    offenders = {name: pins for name, pins in pinned_files().items() if pins and name not in allowed_pins()}
    assert not offenders, (
        f"fix: refer to a sibling as `$/<path>` (or `<sha>` in a usage example), never by commit: {offenders}; "
        "next: re-run this test"
    )


def test_2711_us2_2_the_action_that_runs_in_the_monorepo_keeps_one_pin_and_no_self_repository_form() -> None:
    text = (REPO_ROOT / RUNS_FROM_THE_MONOREPO).read_text(encoding="utf-8")
    assert len(SELF_PIN.findall(text)) == 1, "its sign-in call is the one pin"
    assert "uses: $/" not in text, (
        "`$/` there would resolve to agent-platform's root, which holds no such action"
    )


def test_2716_us1_1_and_us1_2_a_workflow_never_uses_the_self_repository_form_and_the_two_pins_stay() -> None:
    """2716:US1.1 actionlint rejects `$/` in a workflow file; 2716:US1.2 the pins left are exactly the two named above."""
    workflows = compat_workflows()
    assert workflows, "the export carries the compat workflow"
    offenders = [relative(p) for p in workflows if "uses: $/" in p.read_text(encoding="utf-8")]
    assert not offenders, (
        f"fix: pin the call as three-cubes/tc-pipelines/<path>@<sha> in {offenders}; next: re-run this test"
    )
    assert {name for name, pins in pinned_files().items() if pins} == allowed_pins()


def test_2711_us3_1_and_2716_us2_1_assurance_sorts_as_third_party_in_both_layouts_so_no_test_skips_sorting() -> (
    None
):
    config = tomllib.loads((REPO_ROOT / "ruff.toml").read_text(encoding="utf-8"))
    assert "assurance" in config["lint"]["isort"]["known-third-party"]
    marker = "isort" + ": skip_file"
    skipping = [
        relative(p)
        for p in [*REPO_ROOT.glob("assurance/tests/*.py"), *REPO_ROOT.glob("governance/scripts/tests/*.py")]
        if marker in p.read_text(encoding="utf-8")
    ]
    assert not skipping, f"fix: drop the marker from {skipping}; next: re-run this test"
