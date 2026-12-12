"""The reusable deploy's registry pull: the job's token pulls a target's private images before any host script.

The policy, pull, preflight, apply and always() cleanup steps of `azure-vm-deploy.yml` run as written against a
stand-in Azure CLI that executes each remote script, byte for byte, on a stand-in host, so the host side is tested as
the VM runs it. The pull is its own step ahead of the preflight (spec 2419, change (1) of spec 2373).
"""

from __future__ import annotations

import base64
import json
import os
import re
import stat
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest
import yaml

pytestmark = pytest.mark.integration

REPO_ROOT = Path(__file__).resolve().parents[3]
# agent-platform keeps the reusable at the repository root; the tc-pipelines export keeps it in its own tree.
PLATFORM_ROOT = REPO_ROOT if (REPO_ROOT / ".github" / "workflows").is_dir() else REPO_ROOT.parents[1]
WORKFLOW = PLATFORM_ROOT / ".github" / "workflows" / "azure-vm-deploy.yml"

TOKEN = "ghs_registryPullToken0123456789abcdef"  # pragma: allowlist secret (a stand-in job token)
ACTOR = "three-cubes-agent[bot]"
IMAGE = "ghcr.io/three-cubes/caddy@sha256:" + "a" * 64
SECOND_IMAGE = "ghcr.io/three-cubes/cloudflared:2026.10.1"


class GithubActionsLoader(yaml.SafeLoader):
    """Keep the YAML 1.1 parser from coercing the GitHub Actions `on` key."""


GithubActionsLoader.yaml_implicit_resolvers = {
    key: [(tag, pattern) for tag, pattern in resolvers if tag != "tag:yaml.org,2002:bool"]
    for key, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
}


def _job() -> dict:
    return yaml.load(WORKFLOW.read_text(encoding="utf-8"), Loader=GithubActionsLoader)["jobs"]["deploy"]


def _step(step_id: str) -> dict:
    return next(step for step in _job()["steps"] if step.get("id") == step_id)


def _named_step(name: str) -> dict:
    return next(step for step in _job()["steps"] if step.get("name") == name)


def _cleanup_step() -> dict:
    return next(
        step for step in _job()["steps"] if step.get("name") == "Ensure managed apply commands are deleted"
    )


YQ = textwrap.dedent(
    """\
    import re, sys, yaml
    targets = yaml.safe_load(sys.stdin.read())
    expression = sys.argv[1]
    if expression == "length":
        print(len(targets)); raise SystemExit
    match = re.fullmatch(r"\\.\\[(\\d+)\\]\\.([a-z-]+)(.*)", expression)
    if not match:
        sys.exit(f"unexpected yq expression: {expression}")
    value = targets[int(match[1])].get(match[2])
    rest = match[3].strip()
    if rest == "| type":
        print({type(None): "!!null", list: "!!seq"}.get(type(value), "!!str"))
    elif rest == "[]":
        for item in value or []:
            print(item)
    elif rest == "":
        print("null" if value is None else value)
    else:
        sys.exit(f"unexpected yq expression: {expression}")
    """
)

# Stand-in `az vm run-command`: a pull command and the cleanup's sweep really run on the stand-in host; an apply only
# proves its exit.
AZ = textwrap.dedent(
    """\
    import json, os, re, subprocess, sys
    from pathlib import Path
    state = Path(os.environ["AZ_STATE"])
    argv = sys.argv[1:]
    with open(state / "argv.log", "a") as log:
        log.write(" ".join(argv) + "\\n")
    op = argv[2]
    options, protected, i = {}, [], 3
    while i < len(argv):
        if argv[i] == "--protected-parameters":
            i += 1
            while i < len(argv) and not argv[i].startswith("--"):
                protected.append(Path(argv[i].lstrip("@")).read_text())
                i += 1
            continue
        options[argv[i]] = argv[i + 1] if i + 1 < len(argv) else ""
        i += 2
    def event(text):
        with open(state / "events.log", "a") as log:
            log.write(text + "\\n")
    def on_host(script, parameters=()):
        env = {
            "PATH": os.environ["HOST_PATH"],
            "TC_REGISTRY_AUTH_ROOT": os.environ["HOST_AUTH_ROOT"],
            "TC_DEPLOY_LOCK": os.environ["HOST_LOCK"],
            "TC_PULL_RECORDS": os.environ["HOST_PULL_RECORDS"],
            **{k: v for k, v in os.environ.items() if k.startswith("FAKE_")},
        }
        for parameter in parameters:
            key, _, value = parameter.partition("=")
            env[key] = value
        return subprocess.run(["bash", "-c", script], env=env, capture_output=True, text=True)
    if op == "create":
        name = options["--run-command-name"]
        (state / f"{name}.sh").write_text(options["--script"])
        (state / f"{name}.params.json").write_text(json.dumps(protected))
        event(f"create {name}")
        print("Succeeded")
    elif op == "show":
        name = options["--run-command-name"]
        event(f"show {name}")
        script = (state / f"{name}.sh").read_text()
        if name.startswith("pull-"):
            done = on_host(script, json.loads((state / f"{name}.params.json").read_text()))
            view = {"executionState": "Succeeded" if done.returncode == 0 else "Failed",
                    "exitCode": done.returncode, "output": done.stdout, "error": done.stderr}
        else:
            marker = re.search(r"TC_APPLY_REMOTE_EXIT_\\w+", script)[0]
            view = {"executionState": "Succeeded", "exitCode": 0, "output": f"{marker}=0", "error": ""}
        print(json.dumps({"instanceView": view}))
    elif op == "delete":
        event(f"delete {options['--run-command-name']}")
        print("deleted")
    elif op == "invoke":
        script = options["--scripts"]
        marker = re.search(r"TC_APPLY_REMOTE_EXIT_\\w+", script)
        if marker:
            event("invoke apply")
            print(marker[0] + "=0")
        elif "TC_PREFLIGHT_REMOTE_SUCCESS" in script:
            event("invoke preflight")
            done = on_host(script)
            print(done.stdout + done.stderr)
        else:
            (state / "sweep.sh").write_text(script)
            event("invoke sweep")
            done = on_host(script)
            print(done.stdout + done.stderr)
            sys.exit(done.returncode)
    else:
        sys.exit(f"unexpected az operation: {op}")
    """
)

# Stand-in docker. A failing login or pull echoes what it holds to stderr: the host filter must keep it there.
DOCKER = textwrap.dedent(
    """\
    #!/usr/bin/env bash
    echo "$*" >> "$FAKE_DOCKER_STATE/argv.log"
    config=""
    if [ "$1" = --config ]; then config=$2; shift 2; fi
    case "$1" in
      login)
        password=$(cat)
        if [ -n "${FAKE_DOCKER_LOGIN_FAILS:-}" ]; then echo "denied for $password" >&2; exit 1; fi
        printf '{"auths":{"ghcr.io":{"auth":"%s"}}}' "$(printf '%s:%s' "$4" "$password" | base64)" > "$config/config.json"
        echo "$config" >> "$FAKE_DOCKER_STATE/configs.log"
        echo "Login Succeeded" ;;
      pull)
        # SIGKILL cannot be trapped: the pull's own cleanup never runs.
        if [ -n "${FAKE_DOCKER_PULL_KILLED:-}" ]; then kill -KILL "$PPID"; exit 1; fi
        if [ -n "${FAKE_DOCKER_PULL_FAILS:-}" ]; then echo "unauthorized: $(cat "$config/config.json")" >&2; exit 1; fi
        printf '%s\\n' "$3" >> "$FAKE_DOCKER_STATE/pulled.log"
        echo "pulled $3" ;;
      image)
        # `image inspect -f {{.Id}} <ref>`: an id derived from the reference and FAKE_DOCKER_IMAGE_SALT, so a test can
        # move a tag to another image between two pulls.
        [ -n "${FAKE_DOCKER_INSPECT_FAILS:-}" ] && exit 1
        printf 'sha256:%s\\n' "$(printf '%s%s' "${FAKE_DOCKER_IMAGE_SALT:-}" "$5" | sha256sum | cut -c1-64)" ;;
      logout)
        echo "$config" >> "$FAKE_DOCKER_STATE/logouts.log"
        printf '{"auths":{}}' > "$config/config.json" ;;
      *) echo "unexpected docker command: $*" >&2; exit 2 ;;
    esac
    """
)


# Stand-in flock: the deploy lock is free unless another deploy holds it past the wait.
FLOCK = '#!/usr/bin/env bash\n[ -n "${FAKE_LOCK_HELD:-}" ] && exit 1\nexit 0\n'


class Harness:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.bin = root / "bin"
        self.azure = root / "azure"
        self.host = root / "host"
        self.auth_root = self.host / "run" / "runtime-deploy" / "registry-auth"
        self.docker = self.host / "docker"
        self.records = self.host / "var" / "lib" / "tc-pipelines" / "pulled"
        for directory in (self.bin, self.azure, self.docker):
            directory.mkdir(parents=True)
        python = f"#!{sys.executable}\n"
        stubs = {
            "yq": python + YQ,
            "az": python + AZ,
            "docker": DOCKER,
            "flock": FLOCK,
        }
        for name, body in stubs.items():
            path = self.bin / name
            path.write_text(body, encoding="utf-8")
            path.chmod(path.stat().st_mode | stat.S_IXUSR)
        self.run_count = 0
        self.cleanup: subprocess.CompletedProcess[str] | None = None

    def _env(self, **extra: str) -> dict[str, str]:
        env = {k: v for k, v in os.environ.items() if not k.startswith(("FAKE_", "GITHUB_"))}
        env.update({k: str(v) for k, v in _job()["env"].items()})
        env.update(
            {
                "AZ_STATE": str(self.azure),
                "HOST_PATH": f"{self.bin}:/usr/bin:/bin",
                "HOST_AUTH_ROOT": str(self.auth_root),
                "HOST_LOCK": str(self.host / "deploy.lock"),
                "HOST_PULL_RECORDS": str(self.records),
                "FAKE_DOCKER_STATE": str(self.docker),
                "RG": "rg-test",
                "PATH": f"{self.bin}:{os.environ['PATH']}",
                **extra,
            }
        )
        return env

    def _bash(self, step: dict, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
        script = self.root / "step.sh"
        script.write_text(step["run"], encoding="utf-8")
        return subprocess.run(["bash", str(script)], env=env, text=True, capture_output=True, check=False)

    def _outputs(self, path: Path) -> dict[str, str]:
        found = {}
        for line in path.read_text(encoding="utf-8").splitlines():
            key, _, value = line.partition("=")
            found[key] = value
        return found

    def run(
        self,
        targets: list[dict],
        *,
        ghcr_actions_token: str = "",
        cleanup: bool = True,
        preflight: str = "",
        **fake: str,
    ) -> subprocess.CompletedProcess[str]:
        """The policy step, the pull, the preflight when `preflight` is given, then the apply, then the always()
        cleanup. A step that fails ends the run, as the job does; the result joins every step's output."""
        self.run_count += 1
        pull_output = self.root / f"github-output-{self.run_count}"
        targets_yaml = yaml.safe_dump(targets)
        common = {
            "GITHUB_OUTPUT": str(pull_output),
            "GITHUB_RUN_ATTEMPT": "1",
            "GITHUB_RUN_ID": str(4240 + self.run_count),
            # a caller workspace that holds none of this repository's files: the exported reusable reads nothing from it
            "GITHUB_WORKSPACE": str(self.root / "caller-workspace"),
            "RUNNER_TEMP": str(self.root),
            "TARGETS_YAML": targets_yaml,
        }
        results: list[subprocess.CompletedProcess[str]] = []

        def step(result: subprocess.CompletedProcess[str]) -> bool:
            results.append(result)
            return result.returncode == 0

        def joined() -> subprocess.CompletedProcess[str]:
            failed = next((r for r in results if r.returncode != 0), None)
            return subprocess.CompletedProcess(
                [],
                failed.returncode if failed else 0,
                "".join(r.stdout for r in results),
                "".join(r.stderr for r in results),
            )

        faked = {f"FAKE_DOCKER_{k.upper()}": v for k, v in fake.items()}
        (self.root / "caller-workspace").mkdir(exist_ok=True)
        if not step(
            self._bash(
                _named_step("Install run-command helpers"),
                self._env(**{**common, "GITHUB_OUTPUT": str(self.root / "install-output")}),
            )
        ):
            return joined()
        if not step(
            self._bash(
                _step("policy"),
                self._env(SNAPSHOT_POLICY="allowed", SKIP_SNAPSHOT="false", TARGETS_YAML=targets_yaml),
            )
        ):
            return joined()
        pulled = self._bash(
            _step("pull"),
            self._env(
                **faked,
                **common,
                MANAGED_APPLY="true" if ghcr_actions_token else "false",
                REGISTRY_PULL_TOKEN=TOKEN,
                REGISTRY_PULL_USERNAME=ACTOR,
            ),
        )
        outputs = self._outputs(pull_output) if pull_output.exists() else {}
        manifest = outputs.get("managed-command-manifest", "")

        def swept() -> subprocess.CompletedProcess[str]:
            if cleanup and manifest:
                self.cleanup = self._bash(_cleanup_step(), self._env(MANAGED_COMMAND_MANIFEST=manifest))
            return joined()

        if not step(pulled):
            return swept()
        if preflight and not step(
            self._bash(
                _named_step("Remote preflight"),
                self._env(
                    **faked,
                    **{**common, "GITHUB_OUTPUT": str(self.root / f"preflight-output-{self.run_count}")},
                    PREFLIGHT_SCRIPT=preflight,
                    DEPLOY_ROOT_EXPORT="",
                ),
            )
        ):
            return swept()
        step(
            self._bash(
                _step("apply"),
                self._env(
                    **faked,
                    **{**common, "GITHUB_OUTPUT": str(self.root / f"apply-output-{self.run_count}")},
                    GHCR_ACTIONS_TOKEN=ghcr_actions_token,
                    HERMES_RUNTIME_SECRETS_B64="",
                    INVOCATION_SUFFIX=outputs.get("invocation-suffix", ""),
                    MANAGED_COMMAND_MANIFEST=manifest,
                    PROTECTED_DIAGNOSTIC_PREFIX="",
                    PROTECTED_DIAGNOSTIC_RECEIPT_PREFIX="",
                    DEPLOY_ROOT_EXPORT="",
                    SURFACE_OUTPUT="true",
                ),
            )
        )
        return swept()

    def events(self) -> list[str]:
        path = self.azure / "events.log"
        return path.read_text(encoding="utf-8").splitlines() if path.exists() else []

    def docker_log(self, name: str) -> str:
        path = self.docker / name
        return path.read_text(encoding="utf-8") if path.exists() else ""

    def credentials_on_host(self) -> list[Path]:
        """Every host file that holds the token, or a config.json the token logged into."""
        forms = {TOKEN, base64.b64encode(f"{ACTOR}:{TOKEN}".encode()).decode()}
        return [
            path
            for path in self.host.rglob("*")
            if path.is_file()
            and (
                path.name == "config.json" or any(form in path.read_text(errors="replace") for form in forms)
            )
        ]


@pytest.fixture
def harness(tmp_path: Path) -> Harness:
    return Harness(tmp_path)


def target(**extra: object) -> dict:
    return {"vm-name": "vm-test", "apply-script": "true", **extra}


def test_a_declared_image_is_pulled_in_its_own_command_before_the_apply(harness: Harness) -> None:
    """896:US1.1 the pull runs, and is deleted, before the target's apply; the cleanup sweeps the host after."""
    result = harness.run([target(**{"pull-images": [IMAGE, SECOND_IMAGE]})])

    assert result.returncode == 0, result.stdout + result.stderr
    events = harness.events()
    assert [e.split()[0] for e in events] == ["create", "show", "delete", "invoke", "delete", "invoke"], (
        events
    )
    assert events[0].startswith("create pull-4241-1-") and events[3] == "invoke apply"
    assert events[-1] == "invoke sweep" and harness.cleanup is not None and harness.cleanup.returncode == 0
    assert harness.docker_log("pulled.log").splitlines() == [IMAGE, SECOND_IMAGE]
    assert "vm-test: TC_REGISTRY_PULL=pulled" in result.stdout


def test_a_failed_pull_fails_the_step_before_the_targets_apply(harness: Harness) -> None:
    """896:US1.2 no apply after a failed pull: the step, and so the job, fails."""
    result = harness.run([target(**{"pull-images": [IMAGE]})], pull_fails="1")

    assert result.returncode != 0
    assert "invoke apply" not in harness.events()
    assert "TC_REGISTRY_PULL=pull-failed-1" in result.stdout
    assert "registry pull failed on vm-test" in result.stdout


def test_a_target_without_pull_images_applies_as_before(harness: Harness) -> None:
    """896:US1.3 no pull command, no manifest, no sweep: the apply runs as on main."""
    result = harness.run([target()])

    assert result.returncode == 0, result.stdout + result.stderr
    assert harness.events() == ["invoke apply"]
    assert not harness.docker_log("argv.log")


@pytest.mark.parametrize(
    "declaration",
    [
        {"pull-images": ["docker.io/library/caddy:2"]},
        {"pull-images": ["ghcr.io/"]},
        {"pull-images": ["ghcr.io/three-cubes/caddy:2 --help"]},
        {"pull-images": "ghcr.io/three-cubes/caddy:2"},
        {"pull-images": []},
    ],
)
def test_a_declaration_that_is_not_a_ghcr_list_is_refused_before_the_azure_login(
    harness: Harness, declaration: dict
) -> None:
    """896:US1.4 the policy step, which runs before the Azure login, refuses it; Azure is never called."""
    result = harness.run([target(), {**target(), "vm-name": "vm-second", **declaration}])

    assert result.returncode != 0
    assert "::error::target 1: pull-images" in result.stdout
    assert not (harness.azure / "argv.log").exists(), "no Azure call was made"


def test_an_image_reference_reaches_docker_as_one_quoted_word(harness: Harness) -> None:
    """896:US1.4 the reference is not validated beyond ghcr.io: it is quoted, and only docker judges it."""
    marker = harness.root / "injected"
    image = f"ghcr.io/three-cubes/x'$(touch${{IFS}}{marker})';\"`id`\""
    result = harness.run([target(**{"pull-images": [image]})])

    assert result.returncode == 0, result.stdout + result.stderr
    assert harness.docker_log("pulled.log").splitlines() == [image]
    assert not marker.exists()


def test_the_pull_has_one_limit_and_the_run_command_is_given_it(harness: Harness) -> None:
    """896:US1.4 no inner timeout exists to outlive the outer one: the run command's timeout is the only limit."""
    result = harness.run([target(**{"pull-images": [IMAGE, SECOND_IMAGE]})])

    assert result.returncode == 0, result.stdout + result.stderr
    limit = _job()["env"]["REGISTRY_PULL_TIMEOUT_SECONDS"]
    argv = (harness.azure / "argv.log").read_text(encoding="utf-8")
    assert argv.count(" create ") == 1 and f"--timeout-in-seconds {limit} " in argv
    [pull_script] = harness.azure.glob("pull-*.sh")
    assert not re.search(r"\btimeout\b", pull_script.read_text(encoding="utf-8"))


def test_the_token_reaches_azure_only_as_the_pull_commands_protected_parameter(harness: Harness) -> None:
    """896:US2.1 never in an argument, a log, an output or a script; never in the apply's parameters."""
    result = harness.run(
        [target(**{"pull-images": [IMAGE]})], ghcr_actions_token="apply-token-not-the-pull-token"
    )

    assert result.returncode == 0, result.stdout + result.stderr
    pull_params = [json.loads(p.read_text()) for p in harness.azure.glob("pull-*.params.json")]
    apply_params = [json.loads(p.read_text()) for p in harness.azure.glob("apply-*.params.json")]
    assert pull_params == [[f"TC_REGISTRY_PULL_TOKEN={TOKEN}"]]
    assert apply_params and all(TOKEN not in value for params in apply_params for value in params)
    assert harness.cleanup is not None
    surfaces = {
        "stdout": result.stdout + harness.cleanup.stdout,
        "stderr": result.stderr + harness.cleanup.stderr,
        "job outputs": "".join(p.read_text(encoding="utf-8") for p in harness.root.glob("*-output-*")),
        "az argv": (harness.azure / "argv.log").read_text(encoding="utf-8"),
        "docker argv": harness.docker_log("argv.log"),
        **{p.name: p.read_text(encoding="utf-8") for p in harness.azure.glob("*.sh")},
    }
    assert [name for name, text in surfaces.items() if TOKEN in text] == []
    assert "--password-stdin" in harness.docker_log("argv.log")


def test_a_successful_pull_logs_out_and_leaves_no_credential_on_the_host(harness: Harness) -> None:
    """896:US2.2 logout runs, the per-run config is gone, the root is empty and 0700."""
    result = harness.run([target(**{"pull-images": [IMAGE]})], cleanup=False)

    assert result.returncode == 0, result.stdout + result.stderr
    config = harness.docker_log("configs.log").strip()
    assert config.startswith(f"{harness.auth_root}/pull-4241-1-")
    assert harness.docker_log("logouts.log").strip() == config
    assert list(harness.auth_root.iterdir()) == []
    assert stat.S_IMODE(harness.auth_root.stat().st_mode) == 0o700
    assert harness.credentials_on_host() == []


@pytest.mark.parametrize("failure", ["login_fails", "pull_fails"])
def test_a_failed_login_or_pull_removes_its_config_on_the_fast_path(harness: Harness, failure: str) -> None:
    """896:US2.3 the trap removes the config even before any sweep runs."""
    result = harness.run([target(**{"pull-images": [IMAGE]})], cleanup=False, **{failure: "1"})

    assert result.returncode != 0
    assert harness.credentials_on_host() == []
    assert TOKEN not in result.stdout + result.stderr


@pytest.mark.parametrize("sweeper", ["always-cleanup", "next-pull"])
def test_a_pull_killed_outright_leaves_nothing_once_the_root_is_swept(harness: Harness, sweeper: str) -> None:
    """896:US2.3 2419:US3.2 SIGKILL skips every trap; the always() cleanup's sweep, or (the runner died too) the next
    pull's, still empties the credential root."""
    killed = harness.run([target(**{"pull-images": [IMAGE]})], cleanup=False, pull_killed="1")
    assert killed.returncode != 0 and "invoke apply" not in harness.events()
    left = [p.name for p in harness.credentials_on_host()]
    assert left == ["config.json"], "the kill skipped the trap, as a real SIGKILL does"

    if sweeper == "always-cleanup":
        manifest = next(harness.root.glob("managed-apply-*.jsonl"))
        swept = harness._bash(_cleanup_step(), harness._env(MANAGED_COMMAND_MANIFEST=str(manifest)))
    else:
        swept = harness.run([target(**{"pull-images": [IMAGE]})], cleanup=False)

    assert swept.returncode == 0, swept.stdout + swept.stderr
    assert list(harness.auth_root.iterdir()) == []
    assert harness.credentials_on_host() == []


def test_a_sweep_that_cannot_take_the_deploy_lock_fails_and_leaves_the_live_login(harness: Harness) -> None:
    """896:US2.3 the lock holder is a live pull, which swept the killed pull's leftover when it started: the always()
    sweep that cannot take the lock fails rather than delete that pull's login."""
    killed = harness.run([target(**{"pull-images": [IMAGE]})], cleanup=False, pull_killed="1")
    assert killed.returncode != 0
    # The live pull of another deploy now holds the lock: it swept the root and logged in under its own run.
    for leftover in harness.auth_root.iterdir():
        for path in leftover.iterdir():
            path.unlink()
        leftover.rmdir()
    live = harness.auth_root / "pull-live-run"
    live.mkdir(mode=0o700)
    (live / "config.json").write_text('{"auths":{"ghcr.io":{"auth":"bGl2ZQ=="}}}', encoding="utf-8")

    manifest = next(harness.root.glob("managed-apply-*.jsonl"))
    swept = harness._bash(
        _cleanup_step(), harness._env(MANAGED_COMMAND_MANIFEST=str(manifest), FAKE_LOCK_HELD="1")
    )

    assert swept.returncode != 0
    assert "failed to sweep registry credentials on vm-test" in swept.stdout
    assert (live / "config.json").is_file(), "the live login is intact"
    assert manifest.exists(), "a failed cleanup keeps its manifest"


def _image_id(reference: str, salt: str = "") -> str:
    """The id the stand-in docker gives `reference`."""
    import hashlib

    return hashlib.sha256((salt + reference).encode()).hexdigest()


def test_1910_us1_1_each_pulled_image_is_recorded_by_its_id(harness: Harness) -> None:
    """1910:US1.1 one record per pulled image, named by its id and holding exactly that id."""
    result = harness.run([target(**{"pull-images": [IMAGE, SECOND_IMAGE]})])
    assert result.returncode == 0, result.stdout + result.stderr
    assert "vm-test: TC_REGISTRY_PULL=pulled" in result.stdout
    ids = sorted(_image_id(ref) for ref in (IMAGE, SECOND_IMAGE))
    assert sorted(p.name for p in harness.records.iterdir()) == ids
    for name in ids:
        assert (harness.records / name).read_text(encoding="utf-8") == f"sha256:{name}\n"


@pytest.mark.parametrize("why", ["unwritable", "inspect"])
def test_1910_us1_2_a_pull_that_cannot_record_fails_before_the_apply(harness: Harness, why: str) -> None:
    """1910:US1.2 an unrecorded image would look unused, so the pull fails and the apply never runs."""
    fake = {}
    if why == "unwritable":
        harness.records.parent.mkdir(parents=True)
        harness.records.write_text("a file where the directory should be\n", encoding="utf-8")
    else:
        fake["inspect_fails"] = "1"
    result = harness.run([target(**{"pull-images": [IMAGE]})], **fake)
    assert result.returncode != 0
    assert "TC_REGISTRY_PULL=record-failed" in result.stdout
    assert "invoke apply" not in harness.events()


def test_1910_us1_6_a_tag_pulled_twice_to_two_images_leaves_two_records(harness: Harness) -> None:
    """1910:US1.6 a moved tag cannot replace the record of the image it pointed to first."""
    assert harness.run([target(**{"pull-images": [SECOND_IMAGE]})]).returncode == 0
    assert harness.run([target(**{"pull-images": [SECOND_IMAGE]})], image_salt="moved").returncode == 0
    assert sorted(p.name for p in harness.records.iterdir()) == sorted(
        [_image_id(SECOND_IMAGE), _image_id(SECOND_IMAGE, "moved")]
    )


# A preflight that reads the bundle image from the host, as spec 2373's stub does: it fails closed unless the pull
# has already placed the image. The stand-in docker records every pulled reference in pulled.log.
RECEIPT = "PREFLIGHT_RECEIPT_DIGEST=sha256:" + "b" * 64
PREFLIGHT_WITHOUT_IMAGES = f"echo {RECEIPT}"
PREFLIGHT_NEEDING_THE_IMAGE = (
    f'grep -qxF {IMAGE!r} "$FAKE_DOCKER_STATE/pulled.log" 2>/dev/null '
    f"|| {{ echo 'FAIL bundle image is not on the host'; exit 1; }}\n{PREFLIGHT_WITHOUT_IMAGES}"
)


def test_2419_us1_1_a_cold_host_has_its_images_before_preflight(harness: Harness) -> None:
    """2419:US1.1 the pull is created, read and deleted before the preflight's invoke, and the preflight passes."""
    result = harness.run([target(**{"pull-images": [IMAGE]})], preflight=PREFLIGHT_NEEDING_THE_IMAGE)

    assert result.returncode == 0, result.stdout + result.stderr
    events = harness.events()
    assert [e.split()[0] for e in events[:3]] == ["create", "show", "delete"]
    assert events[0].startswith("create pull-")
    assert events[3:5] == ["invoke preflight", "invoke apply"]
    assert harness.docker_log("pulled.log").splitlines() == [IMAGE]


def test_2419_us1_1_the_same_preflight_fails_closed_on_a_cold_host_that_was_not_pulled(
    harness: Harness,
) -> None:
    """2419:US1.1 the control: without the pull the stand-in preflight refuses, so the ordering test proves the order."""
    result = harness.run([target()], preflight=PREFLIGHT_NEEDING_THE_IMAGE)

    assert result.returncode != 0
    assert "invoke apply" not in harness.events()
    assert "did not prove success on vm-test" in result.stdout + result.stderr


def test_2419_us1_2_a_failed_pull_stops_the_job_before_preflight_snapshot_and_apply(harness: Harness) -> None:
    """2419:US1.2 no preflight, no apply, and the error names the pull."""
    result = harness.run(
        [target(**{"pull-images": [IMAGE]})], preflight=PREFLIGHT_NEEDING_THE_IMAGE, pull_fails="1"
    )

    assert result.returncode != 0
    assert "registry pull failed on vm-test" in result.stdout
    assert [e for e in harness.events() if e.startswith("invoke") and e != "invoke sweep"] == []


def test_2419_us1_3_a_job_with_nothing_to_pull_runs_preflight_and_apply_as_before(harness: Harness) -> None:
    """2419:US1.3 no run command, no manifest and no sweep; the step still reports empty outputs."""
    result = harness.run([target()], preflight=PREFLIGHT_WITHOUT_IMAGES)

    assert result.returncode == 0, result.stdout + result.stderr
    assert harness.events() == ["invoke preflight", "invoke apply"]
    assert harness.cleanup is None
    assert not list(harness.root.glob("managed-apply-*.jsonl"))
    assert "managed-command-manifest=\n" in (harness.root / "github-output-1").read_text(encoding="utf-8")


def test_2419_us1_4_the_pull_step_sits_between_the_parse_and_the_preflight() -> None:
    """2419:US1.4 validate, login, parse, pull, preflight, snapshot, apply, cleanup."""
    names = [step.get("name") for step in _job()["steps"] if step.get("name")]
    order = [
        "Validate deployment policy and protected input",
        "WIF Azure login",
        "Parse targets",
        "Install run-command helpers",
        "Pull images before preflight",
        "Remote preflight",
        "Snapshot all VMs",
        "Apply on each target + smoke",
        "Ensure managed apply commands are deleted",
    ]

    assert [name for name in names if name in order] == order
    assert "registry_pull" not in _step("apply")["run"]


def test_2419_us2_1_the_pull_and_the_apply_define_none_of_the_shared_helpers() -> None:
    """2419:US2.1 the helper step defines them once; the two steps source the file it writes."""
    helpers = ("managed_apply_create", "redact_stream", "run_with_retry", "cleanup_managed_command")
    source = 'source "${RUNNER_TEMP}/azure-run-command.lib"'
    installer = _named_step("Install run-command helpers")

    for name in ("Pull images before preflight", "Apply on each target + smoke"):
        run = _named_step(name)["run"]
        assert source in run
        assert [h for h in helpers if f"{h}() {{" in run] == [], name
    assert [h for h in helpers if f"{h}() {{" in installer["run"]] == list(helpers)
    assert installer.get("env") is None, "the helper step holds no protected value"


def test_2419_us2_2_the_pull_holds_the_job_token_and_the_apply_does_not() -> None:
    """2419:US2.2 the pull step's env has the job token and no apply secret; the apply's has no pull token."""
    pull, apply = (
        _named_step("Pull images before preflight")["env"],
        _named_step("Apply on each target + smoke")["env"],
    )

    assert "REGISTRY_PULL_TOKEN" in pull
    assert not {"GHCR_ACTIONS_TOKEN", "HERMES_RUNTIME_SECRETS_B64"} & set(pull)
    assert not {"REGISTRY_PULL_TOKEN", "REGISTRY_PULL_USERNAME"} & set(apply)


def test_2419_us3_1_the_pull_and_the_apply_share_one_suffix_and_one_manifest(harness: Harness) -> None:
    """2419:US3.1 both commands are named from the pull step's suffix, and the cleanup deletes both."""
    result = harness.run([target(**{"pull-images": [IMAGE]})], ghcr_actions_token="apply-token")

    assert result.returncode == 0, result.stdout + result.stderr
    assert harness.cleanup is not None and harness.cleanup.returncode == 0
    suffix = next(
        line.split("=", 1)[1]
        for line in (harness.root / "github-output-1").read_text(encoding="utf-8").splitlines()
        if line.startswith("invocation-suffix=")
    )
    created = [e.split()[1] for e in harness.events() if e.startswith("create")]
    assert len(created) == 2 and all(f"-{suffix}-" in name for name in created), created
    deleted = {e.split()[1] for e in harness.events() if e.startswith("delete")}
    assert set(created) <= deleted
    assert not list(harness.root.glob("managed-apply-*.jsonl")), "the clean cleanup removed the manifest"


def test_2419_us2_3_the_steps_run_from_a_caller_workspace_that_holds_none_of_this_repository(
    harness: Harness,
) -> None:
    """2419:US2.3 the helpers come from the install step, so the exported reusable needs no caller file."""
    result = harness.run([target(**{"pull-images": [IMAGE]})], preflight=PREFLIGHT_NEEDING_THE_IMAGE)

    assert result.returncode == 0, result.stdout + result.stderr
    assert list((harness.root / "caller-workspace").iterdir()) == []
    assert (harness.root / "azure-run-command.lib").is_file()
