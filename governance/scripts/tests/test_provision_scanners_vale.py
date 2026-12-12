"""Vale is provisioned from its release archive, pinned by version and SHA-256 in scanner-versions.json (PLA-1211).

The provisioner's `_install_vale` runs for real. The release is a local directory served through
`TC_VALE_RELEASE_BASE_URL` (the seam OSV Scanner's install has too), holding an archive built here whose `vale` is a
stand-in that answers `--version`; the catalogue the module reads is a copy pinned to that archive's digest.
"""

from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import tarfile
from pathlib import Path
from types import ModuleType

import pytest

pytestmark = pytest.mark.contract

PIPELINES_ROOT = Path(__file__).resolve().parents[3]
ACTION_DIR = PIPELINES_ROOT / "actions" / "python-gate-body"
PROVISIONER = ACTION_DIR / "provision_scanners.py"
CATALOGUE = ACTION_DIR / "scanner-versions.json"


def _module() -> ModuleType:
    spec = importlib.util.spec_from_file_location("provision_scanners_vale_under_test", PROVISIONER)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _version() -> str:
    return json.loads(CATALOGUE.read_text(encoding="utf-8"))["vale"]["version"]


def _archive(path: Path, *, version: str, as_symlink: bool = False) -> bytes:
    """A Vale-shaped release archive: a README and one `vale` member that prints the version."""
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as bundle:
        readme = b"Vale\n"
        info = tarfile.TarInfo("README.md")
        info.size = len(readme)
        bundle.addfile(info, io.BytesIO(readme))
        if as_symlink:
            link = tarfile.TarInfo("vale")
            link.type = tarfile.SYMTYPE
            link.linkname = "/bin/sh"
            bundle.addfile(link)
        else:
            script = f"#!/bin/sh\necho 'vale version {version}'\n".encode()
            member = tarfile.TarInfo("vale")
            member.size = len(script)
            member.mode = 0o644
            bundle.addfile(member, io.BytesIO(script))
    path.write_bytes(buffer.getvalue())
    return buffer.getvalue()


def _release(tmp_path: Path, module: ModuleType, monkeypatch: pytest.MonkeyPatch, **kwargs: bool) -> str:
    """Serve an archive for this platform and pin a catalogue copy to its digest; returns the platform key."""
    version = _version()
    key = module._platform_key("Vale")
    release = tmp_path / "release"
    release.mkdir()
    data = _archive(release / f"vale_{version}_{module.VALE_ASSETS[key]}.tar.gz", version=version, **kwargs)
    catalogue = json.loads(CATALOGUE.read_text(encoding="utf-8"))
    catalogue["vale"]["sha256"][key] = hashlib.sha256(data).hexdigest()
    pinned = tmp_path / "scanner-versions.json"
    pinned.write_text(json.dumps(catalogue), encoding="utf-8")
    monkeypatch.setattr(module, "SCANNER_CATALOGUE", pinned)
    monkeypatch.setenv("TC_VALE_RELEASE_BASE_URL", release.as_uri())
    return key


def test_vale_is_installed_from_the_verified_archive_and_reused_offline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:  # 1211:US1.1 1193:US7.1
    module = _module()
    _release(tmp_path, module, monkeypatch)
    root, bin_dir = tmp_path / "scanners", tmp_path / "scanners" / "bin"
    bin_dir.mkdir(parents=True)

    module._install_vale(root, bin_dir)

    published = bin_dir / "vale"
    assert published.is_symlink()
    assert published.resolve() == (root / "vale" / _version() / "vale").resolve()
    assert os.access(published, os.X_OK)
    # The cached, verified archive needs no network: a second install from a missing release still succeeds.
    monkeypatch.setenv("TC_VALE_RELEASE_BASE_URL", (tmp_path / "missing").as_uri())
    module._install_vale(root, bin_dir)
    assert published.resolve() == (root / "vale" / _version() / "vale").resolve()


def test_an_archive_that_differs_from_the_pin_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:  # 1211:US1.2 1193:US7.2
    module = _module()
    key = _release(tmp_path, module, monkeypatch)
    catalogue = json.loads(module.SCANNER_CATALOGUE.read_text(encoding="utf-8"))
    catalogue["vale"]["sha256"][key] = "0" * 64
    module.SCANNER_CATALOGUE.write_text(json.dumps(catalogue), encoding="utf-8")
    root, bin_dir = tmp_path / "scanners", tmp_path / "scanners" / "bin"
    bin_dir.mkdir(parents=True)

    with pytest.raises(module.ProvisionError, match="does not match the SHA-256"):
        module._install_vale(root, bin_dir)
    assert not (bin_dir / "vale").exists()


def test_an_archive_whose_vale_is_not_a_regular_file_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:  # 1211:US1.3
    module = _module()
    _release(tmp_path, module, monkeypatch, as_symlink=True)
    root, bin_dir = tmp_path / "scanners", tmp_path / "scanners" / "bin"
    bin_dir.mkdir(parents=True)

    with pytest.raises(module.ProvisionError, match="no regular file named vale"):
        module._install_vale(root, bin_dir)
    assert not (bin_dir / "vale").exists()


def test_the_catalogue_pins_vale_exactly_for_every_platform() -> None:
    module = _module()
    vale = module._versions()["vale"]
    assert module.SEMVER.fullmatch(vale["version"])
    assert set(vale["sha256"]) == module.PLATFORMS == set(module.VALE_ASSETS)


def test_a_catalogue_without_vale_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:  # 1211:US1.4
    module = _module()
    catalogue = json.loads(CATALOGUE.read_text(encoding="utf-8"))
    del catalogue["vale"]
    drifted = tmp_path / "scanner-versions.json"
    drifted.write_text(json.dumps(catalogue), encoding="utf-8")
    monkeypatch.setattr(module, "SCANNER_CATALOGUE", drifted)

    with pytest.raises(module.ProvisionError, match="exactly Checkov, OSV Scanner, Semgrep and Vale"):
        module._install_vale(tmp_path / "root", tmp_path / "bin")


def _bins(tmp_path: Path) -> tuple[Path, Path]:
    root, bin_dir = tmp_path / "scanners", tmp_path / "scanners" / "bin"
    bin_dir.mkdir(parents=True)
    return root, bin_dir


def test_an_archive_that_is_not_a_gzip_tarball_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    module = _module()
    key = _release(tmp_path, module, monkeypatch)
    archive = tmp_path / "release" / f"vale_{_version()}_{module.VALE_ASSETS[key]}.tar.gz"
    archive.write_bytes(b"not an archive")
    catalogue = json.loads(module.SCANNER_CATALOGUE.read_text(encoding="utf-8"))
    catalogue["vale"]["sha256"][key] = hashlib.sha256(b"not an archive").hexdigest()
    module.SCANNER_CATALOGUE.write_text(json.dumps(catalogue), encoding="utf-8")
    root, bin_dir = _bins(tmp_path)

    with pytest.raises(module.ProvisionError, match="cannot read the Vale archive"):
        module._install_vale(root, bin_dir)
    assert not (bin_dir / "vale").exists()


@pytest.mark.parametrize("name", ["archive", "vale"])
def test_a_symlink_in_the_owned_cache_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    module = _module()
    key = _release(tmp_path, module, monkeypatch)
    root, bin_dir = _bins(tmp_path)
    module._install_vale(root, bin_dir)
    target = root / "vale" / _version()
    planted = target / (
        f"vale_{_version()}_{module.VALE_ASSETS[key]}.tar.gz" if name == "archive" else "vale"
    )
    planted.unlink()
    planted.symlink_to(tmp_path / "elsewhere")

    with pytest.raises(module.ProvisionError, match="symlinked Vale"):
        module._install_vale(root, bin_dir)


def test_vale_hashes_must_cover_every_platform(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    module = _module()
    catalogue = json.loads(CATALOGUE.read_text(encoding="utf-8"))
    del catalogue["vale"]["sha256"]["darwin_arm64"]
    drifted = tmp_path / "scanner-versions.json"
    drifted.write_text(json.dumps(catalogue), encoding="utf-8")
    monkeypatch.setattr(module, "SCANNER_CATALOGUE", drifted)

    with pytest.raises(module.ProvisionError, match="catalogued Vale hashes must cover macOS and Linux"):
        module._versions()


@pytest.mark.parametrize(
    ("system", "machine", "message"),
    [
        ("Linux", "sparc64", "unsupported Vale architecture: sparc64"),
        ("Windows", "AMD64", "unsupported Vale operating system: windows"),
    ],
)
def test_an_unsupported_platform_is_refused(
    monkeypatch: pytest.MonkeyPatch, system: str, machine: str, message: str
) -> None:
    module = _module()
    monkeypatch.setattr(module.platform, "system", lambda: system)
    monkeypatch.setattr(module.platform, "machine", lambda: machine)

    with pytest.raises(module.ProvisionError, match=message):
        module._platform_key("Vale")


def test_osv_scanner_names_its_asset_from_the_same_platform_key(monkeypatch: pytest.MonkeyPatch) -> None:
    module = _module()
    monkeypatch.setattr(module.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(module.platform, "machine", lambda: "arm64")
    assert module._osv_asset() == ("osv-scanner_darwin_arm64", "darwin_arm64")


def test_the_provisioner_installs_vale_when_asked(tmp_path: Path) -> None:  # 1211:US1.2
    """Through the real entry point and the real pins: a release that is not Vale's is refused, nothing published."""
    release = tmp_path / "release"
    release.mkdir()
    for asset in _module().VALE_ASSETS.values():
        _archive(release / f"vale_{_version()}_{asset}.tar.gz", version=_version())
    bin_dir = tmp_path / "scanners" / "bin"
    env = {
        **os.environ,
        "INSTALL_VALE_SCANNER": "true",
        "TC_SCANNER_BIN_DIR": str(bin_dir),
        "TC_VALE_RELEASE_BASE_URL": release.as_uri(),
    }

    result = subprocess.run(
        [sys.executable, str(PROVISIONER)], env=env, capture_output=True, text=True, check=False
    )

    assert result.returncode == 1
    assert "downloaded Vale archive does not match the SHA-256 scanner-versions.json pins" in result.stderr
    assert not (bin_dir / "vale").exists()


def _flaky_urlopen(
    module: ModuleType, monkeypatch: pytest.MonkeyPatch, failures: list[BaseException]
) -> list[str]:
    """Patch `urllib.request.urlopen` to raise each of `failures` in turn, then serve the real release; returns the log."""
    real = module.urllib.request.urlopen
    calls: list[str] = []

    def urlopen(request, *args, **kwargs):
        calls.append(request.full_url)
        if len(calls) <= len(failures):
            raise failures[len(calls) - 1]
        return real(request, *args, **kwargs)

    monkeypatch.setattr(module.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(module, "_sleep", lambda seconds: None)
    return calls


def _dirs(tmp_path: Path) -> tuple[Path, Path]:
    root, bin_dir = tmp_path / "scanners", tmp_path / "scanners" / "bin"
    bin_dir.mkdir(parents=True)
    return root, bin_dir


def test_a_first_attempt_timeout_is_retried_and_vale_installs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:  # 1700:US1.1
    module = _module()
    _release(tmp_path, module, monkeypatch)
    calls = _flaky_urlopen(module, monkeypatch, [TimeoutError("The read operation timed out")])
    root, bin_dir = _dirs(tmp_path)

    module._install_vale(root, bin_dir)

    assert len(calls) == 2
    assert (bin_dir / "vale").resolve() == (root / "vale" / _version() / "vale").resolve()


def test_exhausted_retries_fail_loudly_after_the_bounded_attempts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:  # 1700:US1.2
    module = _module()
    _release(tmp_path, module, monkeypatch)
    calls = _flaky_urlopen(module, monkeypatch, [TimeoutError("The read operation timed out")] * 10)
    pauses: list[float] = []
    monkeypatch.setattr(module, "_sleep", pauses.append)
    root, bin_dir = _dirs(tmp_path)

    with pytest.raises(module.ProvisionError, match=r"download failed for .*vale_.* after 4 attempts"):
        module._install_vale(root, bin_dir)

    assert len(calls) == module.DOWNLOAD_ATTEMPTS == 4
    assert pauses == [2, 4, 8]
    assert not (bin_dir / "vale").exists()


def test_a_permanent_http_error_is_not_retried(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:  # 1700:US1.3
    module = _module()
    _release(tmp_path, module, monkeypatch)
    missing = module.urllib.error.HTTPError("https://example.invalid/vale", 404, "Not Found", None, None)
    calls = _flaky_urlopen(module, monkeypatch, [missing] * 10)
    root, bin_dir = _dirs(tmp_path)

    with pytest.raises(module.ProvisionError, match="download failed"):
        module._install_vale(root, bin_dir)

    assert len(calls) == 1
    assert not (bin_dir / "vale").exists()


def test_a_server_error_is_retried(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # 1700:US1.1
    module = _module()
    _release(tmp_path, module, monkeypatch)
    busy = module.urllib.error.HTTPError("https://example.invalid/vale", 503, "Unavailable", None, None)
    calls = _flaky_urlopen(module, monkeypatch, [busy, ConnectionResetError("reset")])
    root, bin_dir = _dirs(tmp_path)

    module._install_vale(root, bin_dir)

    assert len(calls) == 3
    assert (bin_dir / "vale").is_symlink()


def test_a_truncated_body_is_retried(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # 1700:US1.5
    module = _module()
    _release(tmp_path, module, monkeypatch)
    calls = _flaky_urlopen(module, monkeypatch, [module.http.client.IncompleteRead(b"partial", 100)])
    root, bin_dir = _dirs(tmp_path)

    module._install_vale(root, bin_dir)

    assert len(calls) == 2
    assert (bin_dir / "vale").is_symlink()


def test_a_retry_never_relaxes_the_digest_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:  # 1700:US1.4
    module = _module()
    key = _release(tmp_path, module, monkeypatch)
    catalogue = json.loads(module.SCANNER_CATALOGUE.read_text(encoding="utf-8"))
    catalogue["vale"]["sha256"][key] = "0" * 64
    module.SCANNER_CATALOGUE.write_text(json.dumps(catalogue), encoding="utf-8")
    calls = _flaky_urlopen(module, monkeypatch, [TimeoutError("timed out")])
    root, bin_dir = _dirs(tmp_path)

    with pytest.raises(module.ProvisionError, match="does not match the SHA-256"):
        module._install_vale(root, bin_dir)

    assert len(calls) == 2  # one retry, then the mismatch is final and not retried
    assert not (bin_dir / "vale").exists()


def test_the_backoff_pause_sleeps_for_the_requested_time(
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # 1700:US1.2
    module = _module()
    slept: list[float] = []
    monkeypatch.setattr(module.time, "sleep", slept.append)

    module._sleep(8)

    assert slept == [8]
