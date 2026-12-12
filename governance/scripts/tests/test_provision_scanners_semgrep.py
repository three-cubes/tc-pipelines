"""Semgrep is provisioned as a uv tool, pinned from scanner-versions.json (PLA-812).

The provisioner is driven through its real entry point. Only the `uv` executable is a stand-in, put first on PATH:
it records its argv and lays down the tool directory a real `uv tool install` would, so the test needs no network.
"""

from __future__ import annotations

import importlib.util
import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.contract

PIPELINES_ROOT = Path(__file__).resolve().parents[3]
ACTION_DIR = PIPELINES_ROOT / "actions" / "python-gate-body"
PROVISIONER = ACTION_DIR / "provision_scanners.py"
CATALOGUE = ACTION_DIR / "scanner-versions.json"
CONSTRAINTS = ACTION_DIR / "semgrep-constraints.txt"

FAKE_UV = r"""#!/usr/bin/env python3
import os
import pathlib
import sys

pathlib.Path(os.environ["FAKE_UV_LOG"]).write_text("\n".join(sys.argv[1:]) + "\n", encoding="utf-8")
tool, version = sys.argv[-1].split("==", 1)
tool_dir = pathlib.Path(os.environ["UV_TOOL_DIR"]) / tool / "bin"
tool_bin = pathlib.Path(os.environ["UV_TOOL_BIN_DIR"])
tool_dir.mkdir(parents=True)
tool_bin.mkdir(parents=True)
python = tool_dir / "python"
python.write_text(f"#!/bin/sh\necho '{os.environ['FAKE_DISTRIBUTIONS']}'\n", encoding="utf-8")
python.chmod(0o755)
executable = tool_bin / tool
executable.write_text(
    "#!/bin/sh\n"
    'if [ "$1" = --network-state ]; then echo "${SEMGREP_ENABLE_VERSION_CHECK-}/${SEMGREP_SEND_METRICS-}"; exit 0; fi\n'
    f"echo {version}\n",
    encoding="utf-8",
)
executable.chmod(0o755)
"""


def _pinned() -> str:
    return json.loads(CATALOGUE.read_text(encoding="utf-8"))["semgrep"]["version"]


def _pins() -> dict[str, str]:
    pins = {}
    for line in CONSTRAINTS.read_text(encoding="utf-8").splitlines():
        entry = line.split("#", 1)[0].split(";", 1)[0].strip()
        if entry:
            name, version = entry.split("==")
            pins[name] = version
    return pins


def _provision(tmp_path: Path, distributions: dict[str, str] | None = None):
    fake_bin = tmp_path / "fake-bin"
    fake_bin.mkdir()
    uv = fake_bin / "uv"
    uv.write_text(FAKE_UV, encoding="utf-8")
    uv.chmod(uv.stat().st_mode | stat.S_IXUSR)
    scanner_bin = tmp_path / "scanners" / "bin"
    env = {
        **os.environ,
        "PATH": f"{fake_bin}{os.pathsep}{os.environ['PATH']}",
        "INSTALL_SEMGREP_SCANNER": "true",
        "TC_SCANNER_BIN_DIR": str(scanner_bin),
        "FAKE_UV_LOG": str(tmp_path / "uv.log"),
        "FAKE_DISTRIBUTIONS": json.dumps({**_pins(), **(distributions or {})}),
    }
    result = subprocess.run(
        [sys.executable, str(PROVISIONER)], env=env, capture_output=True, text=True, check=False, cwd=tmp_path
    )
    return result, scanner_bin


def test_semgrep_installs_as_a_constrained_uv_tool_at_the_catalogued_version(
    tmp_path: Path,
) -> None:  # 812:US1.2
    result, scanner_bin = _provision(tmp_path)

    assert result.returncode == 0, result.stderr
    argv = (tmp_path / "uv.log").read_text(encoding="utf-8").split()
    assert argv[:3] == ["tool", "install", "--force"]
    assert argv[argv.index("--constraints") + 1] == str(CONSTRAINTS)
    assert argv[-1] == f"semgrep=={_pinned()}"
    published = scanner_bin / "semgrep"
    assert published.is_symlink()
    version = subprocess.run(
        [str(published), "--version"], capture_output=True, text=True, check=True, timeout=600
    )
    assert version.stdout.strip() == _pinned()


def test_the_published_semgrep_never_asks_the_network(tmp_path: Path) -> None:  # 812:US1.2
    """No version check and no metrics: a scan offline behaves as one online."""
    result, scanner_bin = _provision(tmp_path)
    assert result.returncode == 0, result.stderr

    state = subprocess.run(
        [str(scanner_bin / "semgrep"), "--network-state"],
        env={**os.environ, "SEMGREP_ENABLE_VERSION_CHECK": "1", "SEMGREP_SEND_METRICS": "on"},
        capture_output=True,
        text=True,
        check=True,
        timeout=600,
    )
    assert state.stdout.strip() == "0/off"


@pytest.mark.parametrize(
    ("distributions", "expected"),
    [
        ({"semgrep": "1.0.0"}, "holds semgrep 1.0.0, not"),
        ({"rich": "0.0.1"}, "differs from semgrep-constraints.txt: rich 0.0.1"),
        ({"not-pinned": "1.0"}, "differs from semgrep-constraints.txt: not-pinned 1.0"),
    ],
)
def test_a_semgrep_environment_off_its_pins_fails_the_install(
    tmp_path: Path, distributions: dict[str, str], expected: str
) -> None:  # 812:US1.2
    result, scanner_bin = _provision(tmp_path, distributions)

    assert result.returncode == 1
    assert expected in result.stderr
    assert not (scanner_bin / "semgrep").exists()


def test_the_committed_constraints_pin_the_catalogued_semgrep_and_every_line_exactly() -> None:  # 812:US1.2
    pins = _pins()
    assert pins["semgrep"] == _pinned()
    assert all(version and "*" not in version for version in pins.values())


def test_a_failed_semgrep_install_says_why_and_publishes_nothing(tmp_path: Path) -> None:  # 812:US1.2
    fake_bin = tmp_path / "fake-bin"
    fake_bin.mkdir()
    uv = fake_bin / "uv"
    uv.write_text("#!/bin/sh\necho 'no matching distribution' >&2\nexit 2\n", encoding="utf-8")
    uv.chmod(uv.stat().st_mode | stat.S_IXUSR)
    scanner_bin = tmp_path / "scanners" / "bin"
    env = {
        **os.environ,
        "PATH": f"{fake_bin}{os.pathsep}{os.environ['PATH']}",
        "INSTALL_SEMGREP_SCANNER": "true",
        "TC_SCANNER_BIN_DIR": str(scanner_bin),
    }
    result = subprocess.run(
        [sys.executable, str(PROVISIONER)], env=env, capture_output=True, text=True, check=False, cwd=tmp_path
    )

    assert result.returncode == 1
    assert "isolated Semgrep environment installation failed: no matching distribution" in result.stderr
    assert not (scanner_bin / "semgrep").exists()


def test_a_catalogue_without_semgrep_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:  # 812:US1.2
    spec = importlib.util.spec_from_file_location("provision_scanners_semgrep_under_test", PROVISIONER)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    catalogue = json.loads(CATALOGUE.read_text(encoding="utf-8"))
    del catalogue["semgrep"]
    drifted = tmp_path / "scanner-versions.json"
    drifted.write_text(json.dumps(catalogue), encoding="utf-8")
    monkeypatch.setattr(module, "SCANNER_CATALOGUE", drifted)

    with pytest.raises(module.ProvisionError, match="exactly Checkov, OSV Scanner, Semgrep and Vale"):
        module._install_semgrep(tmp_path / "root", tmp_path / "bin")
