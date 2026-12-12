"""The export CI loads the linear-release action before a repository pins it (PLA-2669, specs/2669).

2669:US1.1 (the surface and its case), 2669:US1.2 (the call writes nothing), 2669:US1.3 (the verifier checks the step),
2669:US2.1 (no expression in metadata GitHub validates early), 2669:US2.2 (output values may hold one).
"""

import importlib.util
from pathlib import Path

import pytest
import yaml

pytestmark = pytest.mark.contract
ROOT = Path(__file__).resolve().parents[3]
CASE = "action-github-actions-linear-release"
SURFACE = "action.github.actions.linear-release"


def load(path: str) -> dict:
    return yaml.safe_load((ROOT / path).read_text(encoding="utf-8"))


def test_2669_us1_1_the_surface_is_safe_hosted_and_names_a_declared_case() -> None:
    surface = next(s for s in load("assurance/surfaces.yaml")["surfaces"] if s["id"] == SURFACE)
    assert surface["hosted"]["boundary"] == "safe-hosted"
    assert surface["hosted"]["case"] == CASE
    assert CASE in load("assurance/hosted-cases.yaml")["cases"]


def test_2669_us1_2_the_case_calls_the_action_with_no_key() -> None:
    steps = load(".github/workflows/hosted-actions.yml")["jobs"]["adapter"]["steps"]
    call = next(s for s in steps if s.get("uses") == "./.github/actions/linear-release")
    assert call["if"] == f"inputs.case == '{CASE}'"
    assert call["with"]["access-key"] == ""
    assert call["with"].get("sync") == "false"
    assert not call["with"].get("stage")


def test_2669_us1_3_the_verifier_passes_only_when_the_action_step_succeeded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    spec = importlib.util.spec_from_file_location("verify_adapter", ROOT / "assurance/verify_adapter.py")
    verifier = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(verifier)
    monkeypatch.setenv("ACTION_OUTCOME", "success")
    assert verifier.verify(CASE) == {"action": "loaded", "outcome": "success"}
    monkeypatch.setenv("ACTION_OUTCOME", "failure")
    with pytest.raises(ValueError, match="did not load"):
        verifier.verify(CASE)
    monkeypatch.delenv("ACTION_OUTCOME")
    with pytest.raises(ValueError, match="did not load"):
        verifier.verify(CASE)


def action_files() -> list[Path]:
    return sorted([*ROOT.glob(".github/actions/*/action.yml"), *ROOT.glob("actions/*/action.yml")])


def early_expressions(doc: dict) -> list[str]:
    """The metadata fields GitHub validates before it runs a step: an expression there stops the action loading."""
    fields = {key: doc.get(key) for key in ("name", "description", "author", "branding")}
    for section in ("inputs", "outputs"):
        for name, body in (doc.get(section) or {}).items():
            fields[f"{section}.{name}.description"] = (body or {}).get("description")
    return [field for field, value in fields.items() if "${{" in yaml.safe_dump(value)]


def test_2669_us2_1_no_action_holds_an_expression_where_github_validates_it_early() -> None:
    assert action_files(), "the export carries actions"
    offenders = {
        str(p.relative_to(ROOT)): early_expressions(yaml.safe_load(p.read_text("utf-8")))
        for p in action_files()
    }
    assert not {p: f for p, f in offenders.items() if f}, (
        f"fix: take the expression out of these fields: {offenders}"
    )


def test_2669_us2_2_a_composite_output_value_may_hold_an_expression() -> None:
    doc = {
        "name": "x",
        "description": "plain",
        "outputs": {"message": {"description": "plain", "value": "${{ steps.run.outputs.message }}"}},
    }
    assert early_expressions(doc) == []
    doc["outputs"]["message"]["description"] = "${{ secrets.X }}"
    assert early_expressions(doc) == ["outputs.message.description"]
