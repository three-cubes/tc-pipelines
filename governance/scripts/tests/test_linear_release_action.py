"""The linear-release script decides what the action writes to Linear (PLA-2606, PLA-2673, PLA-2711, specs/2711).

2711:US1.1 (no key skips with a notice), 2711:US1.2 (the scan covers exactly the given commit),
2711:US1.3 (a stage-only write needs no commit), 2711:US1.4 (no repository is a named failure).
Each test runs the script in a real git repository and reads what it writes to GITHUB_OUTPUT.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
import yaml

pytestmark = pytest.mark.contract

ROOT = Path(__file__).resolve().parents[3]
ACTION_DIR = ROOT / ".github" / "actions" / "linear-release"
SCRIPT = ACTION_DIR / "linear-release.sh"


def git(repo: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
        cwd=repo,
        capture_output=True,
        text=True,
        check=True,
    )
    return done.stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    git(tmp_path, "init", "-q", "-b", "main")
    for name in ("first", "second"):
        (tmp_path / name).write_text(name)
        git(tmp_path, "add", name)
        git(tmp_path, "commit", "-q", "-m", name)
    return tmp_path


def run(command: str, cwd: Path, **env: str) -> tuple[subprocess.CompletedProcess[str], dict[str, str]]:
    out = cwd / "github-output"
    out.touch()
    done = subprocess.run(
        ["bash", str(SCRIPT), command],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
        env={"PATH": "/usr/bin:/bin:/usr/local/bin", "GITHUB_OUTPUT": str(out), **env},
    )
    pairs = (line.split("=", 1) for line in out.read_text().splitlines())
    return done, dict(pairs)


def test_2711_us1_1_no_key_skips_with_a_notice_and_never_fails(repo: Path) -> None:
    done, out = run("check-key", repo, ACCESS_KEY="", PIPELINE="hermes", KEY_NAME="LINEAR_RELEASE_KEY_HERMES")
    assert done.returncode == 0 and out == {"present": "false"}
    assert (
        "::notice::" in done.stdout and "hermes" in done.stdout and "LINEAR_RELEASE_KEY_HERMES" in done.stdout
    )


def test_2711_us1_1_a_key_lets_the_steps_run(repo: Path) -> None:
    done, out = run("check-key", repo, ACCESS_KEY="k", PIPELINE="p", KEY_NAME="N")
    assert done.returncode == 0 and out == {"present": "true"}


def test_2711_us1_2_the_scan_covers_exactly_the_given_commit(repo: Path) -> None:
    first = git(repo, "rev-parse", "HEAD~1")
    done, out = run("prepare", repo, SYNC="true", SHA=first, STAGE="Released")
    assert done.returncode == 0, done.stderr
    assert git(repo, "rev-parse", "HEAD") == first, "a newer commit is not scanned"
    assert out == {"scan": "true", "stage": "true"}


def test_2711_us1_2_a_scan_without_a_commit_fails_naming_the_fix(repo: Path) -> None:
    done, out = run("prepare", repo, SYNC="true", SHA="", STAGE="")
    assert done.returncode == 1 and "fix: pass the commit to scan as sha" in done.stderr and out == {}


def test_2711_us1_3_a_stage_only_write_needs_no_commit_and_leaves_the_checkout(repo: Path) -> None:
    head = git(repo, "rev-parse", "HEAD")
    done, out = run("prepare", repo, SYNC="false", SHA="", STAGE="Released")
    assert done.returncode == 0 and git(repo, "rev-parse", "HEAD") == head
    assert out == {"scan": "false", "stage": "true"}


def test_2711_us1_3_no_stage_means_no_stage_write(repo: Path) -> None:
    _, out = run("prepare", repo, SYNC="false", SHA="", STAGE="")
    assert out == {"scan": "false", "stage": "false"}


def test_2711_us1_4_no_repository_is_a_named_failure(tmp_path: Path) -> None:
    done, out = run("prepare", tmp_path, SYNC="false", SHA="", STAGE="Released")
    assert done.returncode == 1 and "no git repository" in done.stderr and "fix:" in done.stderr
    assert out == {}


def test_2711_us1_4_an_unknown_command_is_a_usage_error(repo: Path) -> None:
    assert run("nope", repo)[0].returncode == 2


def test_2659_us1_1_no_expression_sits_outside_runs() -> None:
    """2659:US1.1 GitHub evaluates `${{ }}` in `name` and every `description`, so only `runs:` may hold one."""
    doc = yaml.safe_load((ACTION_DIR / "action.yml").read_text(encoding="utf-8"))
    doc.pop("runs")
    offending = [line for line in yaml.safe_dump(doc).splitlines() if "${{" in line]
    assert not offending, f"fix: remove the expression from {offending}; next: re-run this test"
