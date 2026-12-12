"""Install the canonical security scanners into an isolated, owned tool cache."""

from __future__ import annotations

import fcntl
import hashlib
import http.client
import json
import os
import platform
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any, NoReturn

HERE = Path(__file__).resolve().parent
# Checkov runs as a uv tool in its own environment on its own interpreter; never
# inherit the consumer's UV_PYTHON.
CHECKOV_PYTHON = "3.12"
# Checkov declares asteval==1.0.6, affected by GHSA-89v8-rhwq-hf77 and
# GHSA-9w56-46f6-3qhx; the tool environment resolves the fixed release instead.
ASTEVAL_OVERRIDE = "asteval>=1.0.9,<1.1"
ASTEVAL_FLOOR = (1, 0, 9)
ASTEVAL_CEILING = (1, 1)
SCANNER_CATALOGUE = HERE / "scanner-versions.json"
# The complete Checkov tool environment, every distribution pinned (generated; see its header).
CHECKOV_CONSTRAINTS = HERE / "checkov-constraints.txt"
# Semgrep, the hosted security scan's SAST engine, is a uv tool on its own interpreter too: its pins
# (click, protobuf, opentelemetry) conflict with the workspace's, so it cannot share that environment.
SEMGREP_PYTHON = "3.13"
# The complete Semgrep tool environment (generated; see its header).
SEMGREP_CONSTRAINTS = HERE / "semgrep-constraints.txt"
CALLER_INTERPRETER_ENV = frozenset({"UV_PYTHON", "PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV"})
# Distributions that must never be in an isolated tool environment: python-ecdsa is unpatched upstream
# (CVE-2024-23342, a timing side channel in signing that its maintainers will not fix).
# One scoped exception: a tool in DECLARED_FORBIDDEN_TOOLS may hold a listed distribution that its own installed
# metadata declares as an unconditional requirement. Checkov 3.3.0 and later require ecdsa; it runs offline over our own
# IaC and only verifies external-check signatures, so the signing attack path does not exist there. The reason, the
# scope and how to widen it: assurance/governance/standards/scanner-tool-environment-exceptions.md.
FORBIDDEN_DISTRIBUTIONS = frozenset({"ecdsa", "python-ecdsa"})
DECLARED_FORBIDDEN_TOOLS = frozenset({"checkov"})
SEMVER = re.compile(r"\d+\.\d+\.\d+\Z")
MARKER = ".tc-pipelines-scanner"
# The platforms a release binary is pinned for: OSV Scanner and Vale publish one SHA-256 for each.
# A release download is tried this many times; the pause before retry n is the backoff times 2**(n-1): 2, 4, 8 seconds.
DOWNLOAD_ATTEMPTS = 4
DOWNLOAD_BACKOFF_SECONDS = 2
PLATFORMS = frozenset({"darwin_amd64", "darwin_arm64", "linux_amd64", "linux_arm64"})
# Vale's release archive names its platform its own way (PLA-1193).
VALE_ASSETS = {
    "darwin_amd64": "macOS_64-bit",
    "darwin_arm64": "macOS_arm64",
    "linux_amd64": "Linux_64-bit",
    "linux_arm64": "Linux_arm64",
}


class ProvisionError(RuntimeError):
    """A scanner cannot be installed or verified safely."""


def _fail(message: str) -> NoReturn:
    raise ProvisionError(message)


def _versions() -> dict[str, Any]:
    try:
        data = json.loads(SCANNER_CATALOGUE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ProvisionError(f"cannot read scanner version catalogue: {error}") from error
    if not isinstance(data, dict) or set(data) != {"checkov", "osv-scanner", "semgrep", "vale"}:
        _fail("scanner version catalogue must declare exactly Checkov, OSV Scanner, Semgrep and Vale")
    for name, identity in data.items():
        if not isinstance(identity, dict):
            _fail(f"catalogued {name} identity must be an object")
        version = identity.get("version")
        if not isinstance(version, str) or SEMVER.fullmatch(version) is None:
            _fail(f"catalogued {name} version must be exact x.y.z")
    for name, label in (("osv-scanner", "OSV Scanner"), ("vale", "Vale")):
        hashes = data[name].get("sha256")
        if (
            not isinstance(hashes, dict)
            or set(hashes) != PLATFORMS
            or any(re.fullmatch(r"[0-9a-f]{64}", str(value)) is None for value in hashes.values())
        ):
            _fail(f"catalogued {label} hashes must cover macOS and Linux amd64/arm64")
    return data


def _scanner_root() -> tuple[Path, Path]:
    configured = os.environ.get("TC_SCANNER_BIN_DIR")
    if configured:
        bin_dir = Path(configured).expanduser()
        if not bin_dir.is_absolute():
            _fail("TC_SCANNER_BIN_DIR must be absolute")
    else:
        cache_home = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache"))
        bin_dir = cache_home.expanduser() / "tc-pipelines" / "scanners" / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    resolved_bin = bin_dir.resolve(strict=True)
    root = resolved_bin.parent
    if resolved_bin.name != "bin":
        _fail("TC_SCANNER_BIN_DIR must name a directory called bin")
    return root, resolved_bin


def _marker_text(tool: str, version: str) -> str:
    return f"tc-pipelines-scanner-v1\ntool={tool}\nversion={version}\n"


def _is_owned(path: Path, tool: str, version: str) -> bool:
    if path.is_symlink() or not path.is_dir():
        return False
    marker = path / MARKER
    return (
        marker.is_file()
        and not marker.is_symlink()
        and marker.read_text(encoding="utf-8") == _marker_text(tool, version)
    )


def _prune_owned_versions(tool_root: Path, tool: str, active_version: str) -> None:
    """Remove only direct, versioned cache entries bearing our exact marker."""
    if not tool_root.exists():
        return
    if tool_root.is_symlink() or not tool_root.is_dir():
        _fail(f"scanner cache path is not an owned directory: {tool_root}")
    for child in tool_root.iterdir():
        if child.name == active_version or SEMVER.fullmatch(child.name) is None:
            continue
        if _is_owned(child, tool, child.name) and child.resolve().parent == tool_root.resolve():
            shutil.rmtree(child)


def _owned_target(root: Path, tool: str, version: str) -> Path:
    tool_root = root / tool
    tool_root.mkdir(parents=True, exist_ok=True)
    if tool_root.is_symlink():
        _fail(f"scanner cache path cannot be a symlink: {tool_root}")
    _prune_owned_versions(tool_root, tool, version)
    target = tool_root / version
    if target.exists() and not _is_owned(target, tool, version):
        _fail(f"refusing to replace a scanner directory without our ownership marker: {target}")
    if not target.exists():
        target.mkdir()
        (target / MARKER).write_text(_marker_text(tool, version), encoding="utf-8")
    return target


def _publish_executable(source: Path, bin_dir: Path, name: str, owned_root: Path) -> Path:
    destination = bin_dir / name
    if destination.exists() or destination.is_symlink():
        if not destination.is_symlink():
            _fail(f"refusing to replace a non-symlink scanner executable: {destination}")
        current = destination.resolve(strict=False)
        if not current.is_relative_to(owned_root.resolve()):
            _fail(f"refusing to replace scanner executable outside the owned cache: {destination}")
        destination.unlink()
    destination.symlink_to(source)
    return destination


def _register_path(bin_dir: Path) -> None:
    path_file = os.environ.get("TC_SCANNER_PATH_FILE")
    if not path_file:
        return
    target = Path(path_file).expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("a", encoding="utf-8") as stream:
        stream.write(f"{bin_dir}\n")


def _sleep(seconds: float) -> None:
    """The pause between download attempts, a seam so tests do not wait."""
    time.sleep(seconds)


def _transient(error: BaseException) -> bool:
    """Whether retrying could help: a timeout, a dropped connection, a truncated body, or HTTP 429 or 5xx; never another 4xx."""
    if isinstance(error, urllib.error.HTTPError):
        return error.code == 429 or error.code >= 500
    return isinstance(error, (urllib.error.URLError, TimeoutError, OSError, http.client.IncompleteRead))


def _download(url: str, destination: Path) -> None:
    """Fetch `url` to `destination`, retrying a transient failure up to DOWNLOAD_ATTEMPTS times with bounded backoff.

    Callers check the digest of the completed file afterwards, once, so a retry never relaxes verification.
    """
    request = urllib.request.Request(url, headers={"User-Agent": "tc-pipelines-scanner-provisioner"})
    for attempt in range(1, DOWNLOAD_ATTEMPTS + 1):
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                body = response.read()
        except (urllib.error.URLError, TimeoutError, OSError, http.client.IncompleteRead) as error:
            if not _transient(error):
                raise ProvisionError(f"download failed for {url}: {error}") from error
            if attempt == DOWNLOAD_ATTEMPTS:
                raise ProvisionError(
                    f"download failed for {url} after {attempt} attempts: {error}"
                ) from error
            delay = DOWNLOAD_BACKOFF_SECONDS * 2 ** (attempt - 1)
            print(
                f"download of {url} failed ({error}); retrying in {delay}s (attempt {attempt} of {DOWNLOAD_ATTEMPTS})"
            )
            _sleep(delay)
        else:
            destination.write_bytes(body)
            return


def _cache_lock(root: Path):
    """Serialize installers that share the versioned user or hosted cache."""
    handle = (root / ".provision.lock").open("a", encoding="utf-8")
    fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
    return handle


def _platform_key(label: str) -> str:
    """This host as `<system>_<architecture>`, one of PLATFORMS, the key a release binary's digest is pinned under."""
    system = platform.system().lower()
    architecture = platform.machine().lower()
    if architecture in {"x86_64", "amd64"}:
        architecture = "amd64"
    elif architecture in {"arm64", "aarch64"}:
        architecture = "arm64"
    else:
        _fail(f"unsupported {label} architecture: {architecture}")
    if system not in {"linux", "darwin"}:
        _fail(f"unsupported {label} operating system: {system}")
    return f"{system}_{architecture}"


def _osv_asset() -> tuple[str, str]:
    key = _platform_key("OSV Scanner")
    return f"osv-scanner_{key}", key


def _sha256(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def _verify_version(executable: Path, tool: str, version: str) -> str:
    result = subprocess.run([str(executable), "--version"], check=False, capture_output=True, text=True)
    reported = (result.stdout + result.stderr).strip()
    if result.returncode or re.search(rf"(?<![0-9]){re.escape(version)}(?![0-9])", reported) is None:
        _fail(f"expected {tool} {version}, got: {reported or result.returncode}")
    return reported


def _install_osv(root: Path, bin_dir: Path) -> None:
    identity = _versions()["osv-scanner"]
    version = identity["version"]
    requested = os.environ.get("OSV_SCANNER_VERSION")
    if requested and requested != version:
        _fail(f"requested OSV Scanner {requested} differs from catalogued version {version}")
    if SEMVER.fullmatch(version) is None:
        _fail("OSV_SCANNER_VERSION must be an exact x.y.z pin")
    target = _owned_target(root, "osv-scanner", version)
    asset, platform_key = _osv_asset()
    expected = identity["sha256"].get(platform_key)
    if not expected:
        _fail(f"scanner catalogue has no published SHA-256 for {platform_key}")
    release = os.environ.get(
        "TC_OSV_RELEASE_BASE_URL",
        f"https://github.com/google/osv-scanner/releases/download/v{version}",
    ).rstrip("/")
    binary = target / "osv-scanner"
    if binary.is_symlink():
        _fail(f"refusing to replace symlinked OSV Scanner cache executable: {binary}")
    cached_valid = binary.is_file() and not binary.is_symlink() and _sha256(binary) == expected
    if not cached_valid:
        with tempfile.TemporaryDirectory(prefix="tc-pipelines-osv-") as temporary:
            downloaded = Path(temporary) / asset
            _download(f"{release}/{asset}", downloaded)
            if _sha256(downloaded) != expected:
                _fail("downloaded OSV Scanner does not match the published SHA256SUMS digest")
            staged = target / f".osv-scanner-{os.getpid()}"
            staged.write_bytes(downloaded.read_bytes())
            staged.chmod(0o755)
            staged.replace(binary)
    else:
        # A complete downloaded cache may lose mode bits during restore/copy.
        binary.chmod(0o755)
    _verify_version(binary, "osv-scanner", version)
    _publish_executable(binary, bin_dir, "osv-scanner", root)
    print(f"Installed verified OSV Scanner {version} for {platform_key} in {binary}")


def _extract_vale(archive: Path, destination: Path) -> None:
    """Write the archive's one regular file named `vale` to `destination`; no other member is read or written."""
    try:
        with tarfile.open(archive, "r:gz") as bundle:
            member = next((entry for entry in bundle.getmembers() if entry.name == "vale"), None)
            stream = bundle.extractfile(member) if member is not None and member.isfile() else None
            if stream is None:
                _fail("the Vale archive holds no regular file named vale")
            destination.write_bytes(stream.read())
    except (tarfile.TarError, OSError) as error:
        raise ProvisionError(f"cannot read the Vale archive: {error}") from error


def _install_vale(root: Path, bin_dir: Path) -> None:
    """Install Vale, the prose linter of the plain-words check (PLA-1193), from its verified release archive.

    The archive is checked against the SHA-256 scanner-versions.json pins for this platform and kept in the owned
    cache, so a valid cache needs no network; the executable is always extracted from that verified archive.
    """
    identity = _versions()["vale"]
    version = identity["version"]
    key = _platform_key("Vale")
    expected = identity["sha256"][key]  # _versions() holds Vale's digests to exactly PLATFORMS
    target = _owned_target(root, "vale", version)
    asset = f"vale_{version}_{VALE_ASSETS[key]}.tar.gz"
    archive = target / asset
    if archive.is_symlink():
        _fail(f"refusing to use a symlinked Vale archive: {archive}")
    if not (archive.is_file() and _sha256(archive) == expected):
        release = os.environ.get(
            "TC_VALE_RELEASE_BASE_URL",
            f"https://github.com/errata-ai/vale/releases/download/v{version}",
        ).rstrip("/")
        with tempfile.TemporaryDirectory(prefix="tc-pipelines-vale-") as temporary:
            downloaded = Path(temporary) / asset
            _download(f"{release}/{asset}", downloaded)
            if _sha256(downloaded) != expected:
                _fail("downloaded Vale archive does not match the SHA-256 scanner-versions.json pins")
            staged = target / f".{asset}-{os.getpid()}"
            staged.write_bytes(downloaded.read_bytes())
            staged.replace(archive)
    binary = target / "vale"
    if binary.is_symlink():
        _fail(f"refusing to replace symlinked Vale cache executable: {binary}")
    staged_binary = target / f".vale-{os.getpid()}"
    _extract_vale(archive, staged_binary)
    staged_binary.chmod(0o755)
    staged_binary.replace(binary)
    _verify_version(binary, "vale", version)
    _publish_executable(binary, bin_dir, "vale", root)
    print(f"Installed verified Vale {version} for {key} in {binary}")


def _canonical(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _declared_requirements(requires: Iterable[str]) -> frozenset[str]:
    """Canonical names a tool's own metadata requires unconditionally (an `extra ==` marker excludes a line)."""
    names = set()
    for requirement in requires:
        spec, _, marker = requirement.partition(";")
        found = re.match(r"\s*([A-Za-z0-9][A-Za-z0-9._-]*)", spec)
        if found and re.search(r"\bextra\b", marker) is None:
            names.add(_canonical(found.group(1)))
    return frozenset(names)


def _forbidden_present(tool: str, installed: Iterable[str], requires: Iterable[str]) -> list[str]:
    """The listed distributions in `installed` that `tool` may not hold: all, but a declared one for a scoped tool."""
    allowed = (
        FORBIDDEN_DISTRIBUTIONS & _declared_requirements(requires)
        if tool in DECLARED_FORBIDDEN_TOOLS
        else frozenset()
    )
    return sorted((FORBIDDEN_DISTRIBUTIONS & set(installed)) - allowed)


def _tool_constraints(path: Path, label: str) -> dict[str, str]:
    """A tool's committed pins, by canonical distribution name; markers are not evaluated."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as error:
        raise ProvisionError(f"cannot read the {label} constraints: {error}") from error
    pins: dict[str, str] = {}
    for line in text.splitlines():
        entry = line.split("#", 1)[0].split(";", 1)[0].strip()
        if not entry:
            continue
        match = re.fullmatch(r"([A-Za-z0-9][A-Za-z0-9._-]*)==([0-9][0-9A-Za-z.!+]*)", entry)
        if match is None:
            _fail(f"{label} constraints must pin each distribution with ==, got: {entry}")
        pins[_canonical(match.group(1))] = match.group(2)
    return pins


def _tool_requirements(python: Path, tool: str, env: dict[str, str]) -> list[str]:
    """`Requires-Dist` of `tool`, as its own installed metadata records it."""
    read = subprocess.run(
        [
            str(python),
            "-c",
            f"import importlib.metadata as m, json; print(json.dumps(m.requires({tool!r}) or []))",
        ],
        check=False,
        capture_output=True,
        text=True,
        env=env,
    )
    if read.returncode:
        _fail(f"isolated {tool} environment cannot report its own requirements: {read.stderr.strip()}")
    try:
        requires = json.loads(read.stdout)
    except ValueError as error:
        _fail(f"isolated {tool} environment reported unreadable requirements: {error}")
    if not isinstance(requires, list) or not all(isinstance(item, str) for item in requires):
        _fail(f"isolated {tool} environment reported unreadable requirements")
    return requires


def _install_uv_tool(
    root: Path,
    bin_dir: Path,
    tool: str,
    label: str,
    python_version: str,
    constraints: Path,
    extra_args: tuple[str, ...] = (),
    inspect: Callable[[dict[str, str]], None] | None = None,
) -> tuple[Path, Path, dict[str, str]]:
    """Install `tool` as a uv tool on its own interpreter, every distribution held to `constraints`.

    Returns the owned version directory, the tool's own executable and the installed distributions; the
    caller publishes the executable once it has checked what its tool alone requires.
    """
    version = _versions()[tool]["version"]
    requested = os.environ.get(f"{tool.upper()}_VERSION")
    if requested and requested != version:
        _fail(f"requested {label} {requested} differs from catalogued version {version}")
    pins = _tool_constraints(constraints, label)
    if pins.get(tool) != version:
        _fail(f"{label} constraints pin {tool} {pins.get(tool)}, not the catalogued {version}")
    # A scoped tool's pins are judged on the installed environment, where its metadata exists.
    forbidden = [] if tool in DECLARED_FORBIDDEN_TOOLS else sorted(FORBIDDEN_DISTRIBUTIONS & set(pins))
    if forbidden:
        _fail(f"{label} constraints contain a forbidden distribution: {', '.join(forbidden)}")
    target = _owned_target(root, tool, version)
    tool_dir = target / "tools"
    tool_bin = target / "bin"
    if tool_dir.is_symlink() or tool_bin.is_symlink():
        _fail(f"refusing to use a symlinked {label} tool directory under {target}")
    # One clean scanner environment for the install and the inspection: the caller's interpreter state
    # (a gate hands its own to child processes) would otherwise make either see another site-packages.
    uv_env = {name: value for name, value in os.environ.items() if name not in CALLER_INTERPRETER_ENV}
    uv_env["UV_TOOL_DIR"] = str(tool_dir)
    uv_env["UV_TOOL_BIN_DIR"] = str(tool_bin)
    result = subprocess.run(
        [
            "uv",
            "tool",
            "install",
            "--force",
            "--python",
            python_version,
            *extra_args,
            "--constraints",
            str(constraints),
            f"{tool}=={version}",
        ],
        check=False,
        capture_output=True,
        text=True,
        env=uv_env,
    )
    if result.returncode:
        _fail(f"isolated {label} environment installation failed: {result.stderr.strip()}")
    python = tool_dir / tool / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    verify = subprocess.run(
        [
            str(python),
            "-c",
            "import importlib.metadata as m, json; "
            "print(json.dumps({d.metadata['Name']: d.version for d in m.distributions()}))",
        ],
        check=False,
        capture_output=True,
        text=True,
        env=uv_env,
    )
    if verify.returncode:
        _fail(f"isolated {label} environment cannot be inspected: {verify.stderr.strip()}")
    try:
        installed = {_canonical(name): found for name, found in json.loads(verify.stdout).items()}
    except (ValueError, AttributeError) as error:
        _fail(f"isolated {label} environment reported an unreadable distribution list: {error}")
    if installed.get(tool) != version:
        _fail(f"isolated {label} environment holds {tool} {installed.get(tool)}, not {version}")
    if inspect is not None:
        inspect(installed)
    requires: list[str] = []
    if tool in DECLARED_FORBIDDEN_TOOLS and FORBIDDEN_DISTRIBUTIONS & set(installed):
        requires = _tool_requirements(python, tool, uv_env)
    present = _forbidden_present(tool, installed, requires)
    if present:
        _fail(f"isolated {label} environment contains a forbidden distribution: {', '.join(present)}")
    drift = sorted(f"{name} {found}" for name, found in installed.items() if pins.get(name) != found)
    if drift:
        _fail(f"isolated {label} environment differs from {constraints.name}: " + ", ".join(drift))
    return target, tool_bin / (f"{tool}.exe" if os.name == "nt" else tool), installed


def _publish_wrapper(
    root: Path, bin_dir: Path, tool: str, target: Path, tool_executable: Path, env: str = ""
) -> None:
    """Publish the tool through a wrapper: it runs on its own interpreter, so a caller's PYTHONPATH (the gate hands
    its own to child processes) must not reach it. `env` is shell that sets what the tool alone needs."""
    version = _versions()[tool]["version"]
    executable = target / tool
    executable.write_text(
        "#!/bin/sh\n"
        "unset PYTHONPATH PYTHONHOME VIRTUAL_ENV\n"
        f"{env}"
        f'exec {shlex.quote(str(tool_executable))} "$@"\n',
        encoding="utf-8",
    )
    executable.chmod(0o755)
    _verify_version(executable, tool, version)
    _publish_executable(executable, bin_dir, tool, root)


def _check_asteval(installed: dict[str, str]) -> None:
    """Checkov's environment keeps the patched asteval line its override selects."""
    installed_asteval = installed.get("asteval", "")
    try:
        asteval_parts = tuple(int(part) for part in installed_asteval.split("."))
    except ValueError:
        _fail(f"isolated Checkov environment has an invalid asteval version: {installed_asteval}")
    if not ASTEVAL_FLOOR <= asteval_parts < ASTEVAL_CEILING:
        _fail(
            f"isolated Checkov environment must keep asteval in {ASTEVAL_OVERRIDE}, got {installed_asteval}"
        )


def _install_checkov(root: Path, bin_dir: Path) -> None:
    """Install Checkov as a uv tool, at the version scanner-versions.json pins."""
    target = _owned_target(root, "checkov", _versions()["checkov"]["version"])
    overrides = target / "overrides.txt"
    overrides.write_text(ASTEVAL_OVERRIDE + "\n", encoding="utf-8")
    target, tool_executable, installed = _install_uv_tool(
        root,
        bin_dir,
        "checkov",
        "Checkov",
        CHECKOV_PYTHON,
        CHECKOV_CONSTRAINTS,
        ("--overrides", str(overrides)),
        _check_asteval,
    )
    _publish_wrapper(root, bin_dir, "checkov", target, tool_executable)
    print(
        f"Installed isolated Checkov {_versions()['checkov']['version']} with asteval {installed['asteval']}"
    )


def _install_semgrep(root: Path, bin_dir: Path) -> None:
    """Install Semgrep as a uv tool, at the version scanner-versions.json pins (PLA-812).

    The published executable never asks the network: no version check and no metrics, so a scan run offline (a
    test in a container with no network) behaves as one run online.
    """
    target, tool_executable, _ = _install_uv_tool(
        root, bin_dir, "semgrep", "Semgrep", SEMGREP_PYTHON, SEMGREP_CONSTRAINTS
    )
    _publish_wrapper(
        root,
        bin_dir,
        "semgrep",
        target,
        tool_executable,
        "SEMGREP_ENABLE_VERSION_CHECK=0 SEMGREP_SEND_METRICS=off\nexport SEMGREP_ENABLE_VERSION_CHECK SEMGREP_SEND_METRICS\n",
    )
    print(f"Installed isolated Semgrep {_versions()['semgrep']['version']}")


def main() -> int:
    install_osv = os.environ.get("INSTALL_OSV_SCANNER", "false") == "true"
    install_checkov = os.environ.get("INSTALL_CHECKOV_SCANNER", "false") == "true"
    install_semgrep = os.environ.get("INSTALL_SEMGREP_SCANNER", "false") == "true"
    install_vale = os.environ.get("INSTALL_VALE_SCANNER", "false") == "true"
    if not install_osv and not install_checkov and not install_semgrep and not install_vale:
        print("No security scanners requested")
        return 0
    try:
        root, bin_dir = _scanner_root()
        lock = _cache_lock(root)
        try:
            if install_osv:
                _install_osv(root, bin_dir)
            if install_checkov:
                _install_checkov(root, bin_dir)
            if install_semgrep:
                _install_semgrep(root, bin_dir)
            if install_vale:
                _install_vale(root, bin_dir)
            _register_path(bin_dir)
        finally:
            fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
            lock.close()
        print(f"Scanner executables are available in {bin_dir}")
    except (OSError, ProvisionError) as error:
        print(f"scanner provisioning failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
