# clock: relative: no test here is known to fail when the date moves; found in the PLA-2609 scan, not yet pinned
"""Review regressions exercise real Git, scanners, subprocesses and HTTP bytes."""

import functools
import hashlib
import http.server
import json
import os
import shutil
import subprocess
import sys
import threading
import tomllib
import zipfile
from datetime import UTC, datetime
from pathlib import Path

import pytest
import yaml
from test_hosted_assurance import ROOT, git, hosted_module, repository

pytestmark = pytest.mark.contract

HOSTED = ".github/workflows/hosted-assurance.yml"
# The released verifier that release admission runs, vendored as its wheel with the source and digest it was
# built from: a test runs that exact release and fetches or builds nothing (PLA-806).
RUNTIME_VERIFIER_FIXTURE = ROOT / "assurance/fixtures/runtime-verifier"


def released_runtime_verifier(directory):
    """The command that runs the vendored release of the verifier, and only that release."""
    manifest = tomllib.loads((RUNTIME_VERIFIER_FIXTURE / "manifest.toml").read_text())
    # 1278:US4.2: the fixture names the release; git holds the wheel's bytes, so no checksum copy sits beside it.
    assert "sha256" not in manifest
    wheel = RUNTIME_VERIFIER_FIXTURE / manifest["wheel"]
    release = directory / "released-verifier"
    with zipfile.ZipFile(wheel) as archive:
        archive.extractall(release)
    run = (
        "import sys; sys.path.insert(0, sys.argv.pop(1)); import tc_fitness.runtime_contract as verifier; "
        "assert verifier.__file__.startswith(sys.path[0]), verifier.__file__; sys.exit(verifier.main(sys.argv[1:]))"
    )
    return (sys.executable, "-I", "-c", run, str(release))


def test_arbitrary_hashed_files_cannot_satisfy_protected_admission(tmp_path):
    base = repository(tmp_path)
    inventory = tmp_path / "assurance/surfaces.yaml"
    data = yaml.safe_load(inventory.read_text())
    data["surfaces"] = [row for row in data["surfaces"] if row["hosted"]["boundary"] == "protected-live"]
    inventory.write_text(yaml.safe_dump(data))
    (tmp_path / "assurance/hosted-cases.yaml").write_text("cases: {}\n")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-qm", "test: protected only")
    head = git(tmp_path, "rev-parse", "HEAD")
    module = hosted_module()
    directory = tmp_path / "evidence"
    selection = module.plan(
        tmp_path,
        base,
        head,
        directory,
        complete=True,
        execution_environment={},
    )
    expected = selection["required_probes"][0]["expectation"]
    outputs = []
    for identity in expected["output_ids"]:
        path = directory / (identity + ".txt")
        path.write_text("arbitrary claimed success\n")
        outputs.append(
            {
                "id": identity,
                "path": path.name,
                "digest": module.digest(path.read_bytes()),
            }
        )
    now = datetime.now(UTC).isoformat()
    receipt = {
        "schema": "tc.sdlc/assurance/v1",
        **{key: expected[key] for key in ("subject", "case_id", "expected", "candidate", "consumer")},
        "actual": "pass",
        "execution": {
            **expected["execution"],
            "started_at": now,
            "finished_at": now,
            "exit_code": 0,
        },
        "evidence": {
            "outputs": outputs,
            "finding": None,
            "fitness_ledger_digest": None,
            "runtime_receipt_digest": outputs[1]["digest"],
        },
    }
    (directory / "receipt.json").write_text(json.dumps(receipt))
    # This was accepted despite all three files being arbitrary text.
    with pytest.raises(ValueError, match=r"protected|runtime"):
        module.admit(tmp_path, directory)


def test_pr_selection_binds_branch_head_and_tested_merge(tmp_path):
    base = repository(tmp_path)
    git(tmp_path, "checkout", "-qb", "feature")
    (tmp_path / "feature.txt").write_text("candidate\n")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-qm", "test: branch")
    candidate = git(tmp_path, "rev-parse", "HEAD")
    git(tmp_path, "checkout", "--detach", base)
    git(tmp_path, "merge", "--no-ff", "-m", "test: merge", candidate)
    tested = git(tmp_path, "rev-parse", "HEAD")
    module = hosted_module()
    selection = module.plan(
        tmp_path,
        base,
        tested,
        tmp_path / "plan",
        candidate_head=candidate,
        execution_environment={},
    )
    assert selection["head"] == tested
    assert selection["candidate_head"] == candidate
    row = yaml.safe_load((tmp_path / "assurance/surfaces.yaml").read_text())["surfaces"][0]
    expected = module.expectation_for(tmp_path, selection, row, {})
    assert expected["candidate"]["pipeline_commit"] == tested
    assert expected["candidate"]["pipeline_head_commit"] == candidate
    with pytest.raises(ValueError, match="merge"):
        module.select(tmp_path, base, tested, candidate_head=base)


def test_plan_binds_receipt_identity_to_the_explicit_actions_environment(tmp_path):
    head = repository(tmp_path)
    module = hosted_module()
    actions_environment = {
        "GITHUB_ACTIONS": "true",
        "GITHUB_SHA": "f" * 40,
        "GITHUB_RUN_ID": "42",
        "GITHUB_RUN_ATTEMPT": "2",
        "GITHUB_REPOSITORY": "three-cubes/tc-pipelines",
    }
    with pytest.raises(ValueError, match="Actions event"):
        module.plan(
            tmp_path,
            head,
            head,
            tmp_path / "mismatched",
            execution_environment=actions_environment,
        )
    actions_environment["GITHUB_SHA"] = head
    selection = module.plan(
        tmp_path,
        head,
        head,
        tmp_path / "matched",
        execution_environment=actions_environment,
    )
    assert selection["workflow_run_id"] == "42"
    assert selection["attempt"] == 2
    assert selection["repository"] == "three-cubes/tc-pipelines"


@pytest.mark.parametrize("defect", [None, "head_sha", "status", "conclusion", "id", "run_attempt"])
def test_pr_api_run_uses_candidate_branch_identity_then_needs_a_direct_dispatch(defect):
    module = hosted_module()
    selection = {
        "head": "a" * 40,
        "candidate_head": "b" * 40,
        "workflow_run_id": "42",
        "attempt": 2,
        "repository": "fixtures/pipelines",
    }
    run = {
        "head_sha": "b" * 40,
        "status": "completed",
        "conclusion": "success",
        "id": 42,
        "run_attempt": 2,
        "path": "ci.yml",
        "event": "pull_request",
        "repository": {"full_name": "fixtures/pipelines"},
        "referenced_workflows": [
            {"path": "fixtures/pipelines/" + HOSTED + "@refs/pull/7/merge", "sha": "a" * 40}
        ],
    }
    if defect:
        run[defect] = "a" * 40 if defect == "head_sha" else "wrong"
        with pytest.raises(ValueError, match="GitHub"):
            module.validate_run(run, selection)
    else:
        # The candidate identity holds, but a pull-request run only called the workflow.
        with pytest.raises(ValueError, match="hosted-assurance workflow"):
            module.validate_run(run, selection)


def hosted_run(**changes):
    run = {
        "head_sha": "a" * 40,
        "status": "completed",
        "conclusion": "success",
        "id": 42,
        "run_attempt": 2,
        "path": HOSTED,
        "event": "workflow_dispatch",
        "repository": {"full_name": "fixtures/pipelines"},
        "referenced_workflows": [],
    }
    return {**run, **changes}


HOSTED_SELECTION = {
    "head": "a" * 40,
    "candidate_head": "a" * 40,
    "workflow_run_id": "42",
    "attempt": 2,
    "repository": "fixtures/pipelines",
}


def test_admission_accepts_the_hosted_workflow_as_a_direct_dispatch():
    module = hosted_module()
    module.validate_run(hosted_run(), HOSTED_SELECTION)


def test_admission_refuses_a_reusable_call_that_only_names_the_hosted_workflow():
    """referenced_workflows lists a called workflow whether or not its job ran, and the run's artifacts
    carry no producer identity, so a matching entry alone cannot prove the trusted workflow produced them."""
    module = hosted_module()
    called = hosted_run(
        path=".github/workflows/ci.yml",
        event="pull_request",
        referenced_workflows=[{"path": "fixtures/pipelines/" + HOSTED + "@refs/heads/main", "sha": "a" * 40}],
    )
    with pytest.raises(ValueError, match="hosted-assurance workflow"):
        module.validate_run(called, HOSTED_SELECTION)


@pytest.mark.parametrize(
    "changes",
    [
        {"path": ".github/workflows/mimic.yml"},
        {"path": ".github/workflows/mimic.yml", "event": "push"},
        {"path": HOSTED + "@forged.yml"},
        {"event": "push"},
        {"repository": {"full_name": "fixtures/elsewhere"}},
        {
            "path": ".github/workflows/ci.yml",
            "referenced_workflows": [
                {"path": "fixtures/pipelines/.github/workflows/mimic.yml@refs/heads/main", "sha": "a" * 40}
            ],
        },
        {
            "path": ".github/workflows/ci.yml",
            "referenced_workflows": [
                {"path": "fixtures/pipelines/" + HOSTED + "@refs/heads/main", "sha": "c" * 40}
            ],
        },
    ],
)
def test_admission_rejects_a_same_head_run_that_did_not_execute_the_hosted_workflow(changes):
    module = hosted_module()
    with pytest.raises(ValueError, match="hosted-assurance workflow"):
        module.validate_run(hosted_run(**changes), HOSTED_SELECTION)


@pytest.mark.parametrize(
    "defect",
    [
        None,
        "actor",
        "workflow",
        "producer",
        "status",
        "conclusion",
        "run",
        "attempt",
        "repository",
        "event",
    ],
)
def test_protected_provenance_protocol_requires_authorised_terminal_run(defect):
    hosted_module()
    from protected_evidence import validate_provenance

    # Protocol validation only: these records are never minted as hosted proof.
    selection = {"candidate_head": "a" * 40, "head": "b" * 40}
    # The producer is a consumer repository: its commit is neither pipeline identity.
    producer = "d" * 40
    policy = {
        "producer_commit": producer,
        "repository": "fixtures/runtime",
        "run_id": 42,
        "attempt_id": 2,
        "workflow_path": ".github/workflows/status.yml",
        "actor_id": 123,
        "environment": "protected-status",
    }
    run = {
        "head_sha": producer,
        "status": "completed",
        "conclusion": "success",
        "path": policy["workflow_path"],
        "event": "workflow_dispatch",
        "actor": {"id": 123},
        "run_attempt": 2,
        "id": 42,
        "repository": {"full_name": policy["repository"]},
        "html_url": "https://github.com/fixtures/runtime/actions/runs/42",
    }
    if defect == "actor":
        run["actor"]["id"] = 999
    elif defect == "repository":
        run["repository"]["full_name"] = "fixtures/unauthorised"
    elif defect in {
        "workflow",
        "producer",
        "status",
        "conclusion",
        "run",
        "attempt",
        "event",
    }:
        key = {
            "workflow": "path",
            "producer": "head_sha",
            "run": "id",
            "attempt": "run_attempt",
        }.get(defect, defect)
        run[key] = "wrong"
    if defect:
        with pytest.raises(ValueError, match="protected"):
            validate_provenance(run, selection, policy)
    else:
        validate_provenance(run, selection, policy)


def pinned_semgrep(scratch):
    """The Semgrep the gate provisions from scanner-versions.json, and only that release (PLA-812).

    Bootstrap installs it under the scanner cache, whose bin directory leads PATH; a test resolves it there and
    fetches nothing. A mise shim is not it: the shim resolves a version from the working directory's
    `.tool-versions`, which a copied export does not have.
    """
    catalogue = json.loads((ROOT / "actions/python-gate-body/scanner-versions.json").read_text())
    version = catalogue["semgrep"]["version"]
    found = shutil.which("semgrep")
    fix = "fix: run `make bootstrap` (it provisions the pinned Semgrep under .scanners/bin, which the gate puts on PATH)"
    assert found, f"no Semgrep on PATH; {fix}"
    resolved = Path(found).resolve()
    assert "shims" not in resolved.parts, f"{found} is a shim, not the provisioned Semgrep; {fix}"
    # Semgrep leaves a semgrep-mcp directory in its temporary directory: `scratch` is one the test owns.
    reported = subprocess.run(
        [found, "--version"],
        env={**os.environ, "TMPDIR": str(scratch)},
        capture_output=True,
        text=True,
        check=False,
        timeout=600,
    )
    assert reported.stdout.strip() == version, (
        f"{found} reports {reported.stdout.strip()!r}, not the pinned {version}; {fix}; "
        f"stderr: {reported.stderr.strip()}"
    )
    return found


def test_the_scanned_semgrep_is_the_one_the_hosted_scan_installs():  # 812:US2.1
    """The test qualifies the Semgrep the hosted security scan runs: one pin, read from both places."""
    catalogue = json.loads((ROOT / "actions/python-gate-body/scanner-versions.json").read_text())
    workflow = yaml.safe_load((ROOT / ".github/workflows/security-scan.yml").read_text())
    inputs = workflow[True]["workflow_call"]["inputs"]
    assert inputs["semgrep-version"]["default"] == catalogue["semgrep"]["version"], (
        "fix: move semgrep-version in security-scan.yml and semgrep in scanner-versions.json together, then run "
        "generate-semgrep-constraints.sh"
    )


@pytest.mark.parametrize("finding", [False, True])
def test_semgrep_scans_actual_fixture_source(tmp_path, finding):  # 812:US1.1
    scratch = tmp_path / ".semgrep-tmp"
    scratch.mkdir()
    path = tmp_path / "assurance/fixtures/python/project/src/control.py"
    path.parent.mkdir(parents=True)
    path.write_text("eval('1 + 1')\n" if finding else "answer = 1 + 1\n")
    result = subprocess.run(
        [
            pinned_semgrep(scratch),
            "scan",
            "--config",
            str(ROOT / "assurance/fixtures/hosted/semgrep.yaml"),
            "--json",
            "--error",
            "--metrics",
            "off",
            "--disable-version-check",
            "--jobs",
            "1",
            "--no-git-ignore",
            ".",
        ],
        cwd=tmp_path,
        # semgrep leaves a semgrep-mcp directory in its temporary directory; give it one inside tmp_path.
        env={**os.environ, "TMPDIR": str(scratch)},
        capture_output=True,
        text=True,
        check=False,
        timeout=600,
    )
    output = f"semgrep exited {result.returncode}; stdout: {result.stdout[-3000:]}; stderr: {result.stderr[-3000:]}"
    try:
        data = json.loads(result.stdout)
    except json.JSONDecodeError:
        pytest.fail(f"semgrep wrote no JSON report; {output}")
    assert "assurance/fixtures/python/project/src/control.py" in data["paths"]["scanned"], output
    assert result.returncode == int(finding), output
    assert bool(data["results"]) is finding, output


@pytest.mark.parametrize("defect", [None, "missing", "duplicate", "malformed"])
def test_native_artifact_requires_one_real_result_member(tmp_path, defect):
    module = hosted_module()
    archive = tmp_path / "native.zip"
    if defect == "malformed":
        archive.write_bytes(b"not a ZIP archive")
    else:
        with zipfile.ZipFile(archive, "w") as stream:
            if defect != "missing":
                stream.writestr("result.json", b'{"status":"pass"}')
            if defect == "duplicate":
                with pytest.warns(UserWarning, match="Duplicate"):
                    stream.writestr("result.json", b'{"status":"fail"}')
    if defect:
        with pytest.raises(ValueError, match="native artifact"):
            module.archive_member(archive, "result.json")
    else:
        assert module.archive_member(archive, "result.json") == b'{"status":"pass"}'


def test_raw_job_log_transport_accepts_ansi_and_retains_http_failure(tmp_path):
    module = hosted_module()
    raw = b"2026-09-19T00:00:00Z \x1b[32mPASS\x1b[0m\n"
    (tmp_path / "job.log").write_bytes(raw)
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=tmp_path)
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        url = f"http://127.0.0.1:{server.server_port}"
        target = tmp_path / "download"
        text = module.download_log(url + "/job.log", target)
        assert "PASS" in text and "\x1b" not in text
        assert target.with_suffix(".raw").read_bytes() == raw
        with pytest.raises(ValueError, match="download"):
            module.download_log(url + "/missing", tmp_path / "missing")
        assert "404" in (tmp_path / "missing.stderr").read_text()
    finally:
        server.shutdown()
        thread.join(timeout=600)
        server.server_close()


def test_raw_job_log_transport_recovers_from_transient_github_egress_failure(tmp_path):
    module = hosted_module()
    raw = b"terminal evidence\n"

    class TransientHandler(http.server.BaseHTTPRequestHandler):
        attempts = 0

        def do_GET(self):
            type(self).attempts += 1
            if type(self).attempts < 3:
                self.send_response(503)
                self.send_header("Retry-After", "0")
                self.end_headers()
                self.wfile.write(b"egress is over the account limit")
                return
            self.send_response(200)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, _format, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), TransientHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        target = tmp_path / "transient"
        text = module.download_log(
            f"http://127.0.0.1:{server.server_port}/job.log",
            target,
        )
        assert text == raw.decode()
        assert TransientHandler.attempts == 3
        assert target.with_suffix(".raw").read_bytes() == raw
        assert "attempts=3" in target.with_suffix(".stderr").read_text()
    finally:
        server.shutdown()
        thread.join(timeout=600)
        server.server_close()


@pytest.mark.parametrize(
    "defect",
    [
        None,
        "arbitrary",
        "contract_digest",
        "source_sha",
        "image_digest",
        "host_id",
        "runtime_user",
        "deployment_id",
        "configuration_identity",
        "run_id",
        "attempt_id",
        "skipped",
        "failed",
        "exit-only",
        "missing-check",
        "stale",
        "self-authorised",
    ],
)
def test_canonical_runtime_verifier_checks_real_protocol_receipt(tmp_path, defect):  # 806:US1.1
    hosted_module()  # establishes the repository-owned module import path
    from protected_evidence import verify_runtime

    contract = {
        "schema": "tc-fitness/runtime-contract/v1",
        "environment": "prod",
        "target": "fixture",
        "filesystem": {},
        "access": {},
        "deployment": {},
        "evidence": {},
    }
    registry = {
        "schema": contract["schema"],
        "environments": {
            "prod": {
                "targets": {
                    "fixture": {key: {} for key in ("filesystem", "access", "deployment", "evidence")}
                }
            }
        },
    }
    contract_file = tmp_path / "contract.json"
    contract_file.write_text(json.dumps(registry))
    policy = {
        "contract": str(contract_file),
        "environment": "prod",
        "target": "fixture",
        "image_digest": "sha256:" + "b" * 64,
        "host_id": "fixture-host",
        "runtime_user": "fixture-user",
        "deployment_id": "123",
        "configuration_identity": "sha256:" + "c" * 64,
        "run_id": 42,
        "attempt_id": 1,
        "required_checks": ["read-only-status"],
        "max_age_seconds": 300,
    }
    # Protocol fixtures exercise the actual canonical executable; they are not live receipts.
    canonical = json.dumps(contract, sort_keys=True, separators=(",", ":")).encode()
    evidence = {
        "schema": "tc-fitness/runtime-evidence/v1",
        "contract_digest": "sha256:" + hashlib.sha256(canonical).hexdigest(),
        "source_sha": "a" * 40,
        **{
            key: policy[key]
            for key in (
                "image_digest",
                "host_id",
                "runtime_user",
                "deployment_id",
                "configuration_identity",
                "run_id",
                "attempt_id",
            )
        },
        "captured_at": datetime.now(UTC).isoformat(),
        "artifacts": [],
        "checks": [
            {
                "id": "read-only-status",
                "status": "passed",
                "observation": {"kind": "process", "state": "healthy"},
            }
        ],
    }
    if defect in {"run_id", "attempt_id"}:
        evidence[defect] += 1
    elif defect in evidence and defect != "checks":
        evidence[defect] = "wrong-identity"
    elif defect in {"skipped", "failed"}:
        evidence["checks"][0]["status"] = defect
    elif defect == "exit-only":
        evidence["checks"][0]["observation"] = {"exit_code": 0}
    elif defect == "missing-check":
        evidence["checks"] = []
    elif defect == "stale":
        evidence["captured_at"] = "2020-01-01T00:00:00Z"
    elif defect == "self-authorised":
        evidence.update(
            source_sha="d" * 40,
            image_digest="sha256:" + "e" * 64,
            deployment_id="attacker-deployment",
        )
        evidence["expected_identity"] = {
            key: evidence[key] for key in ("source_sha", "image_digest", "deployment_id")
        }
        evidence["release_policy"] = {**policy, **evidence["expected_identity"]}
    path = tmp_path / "runtime.json"
    path.write_text("arbitrary claimed success" if defect == "arbitrary" else json.dumps(evidence))
    if defect:
        # The verifier ran and rejected the receipt: a verifier that cannot run fails differently.
        with pytest.raises(ValueError, match=r'canonical protected runtime[^\n]*"valid": false'):
            verify_runtime(tmp_path, path, policy, "a" * 40, verifier=released_runtime_verifier(tmp_path))
    else:
        verify_runtime(tmp_path, path, policy, "a" * 40, verifier=released_runtime_verifier(tmp_path))
        assert json.loads((tmp_path / "canonical-verification.json").read_text()) == {
            "valid": True,
            "findings": [],
        }


def test_release_verification_runs_the_pinned_released_verifier():  # 806:US3.1
    """Release admission runs the pinned released verifier, and the tests run that same release offline."""
    hosted_module()  # establishes the repository-owned module import path
    import inspect

    import protected_evidence

    assert protected_evidence.RUNTIME_VERIFIER_COMMAND == (
        "uvx",
        "--from",
        protected_evidence.RUNTIME_VERIFIER,
        "tc-fitness-runtime-contract",
    )
    default = inspect.signature(protected_evidence.verify_runtime).parameters["verifier"].default
    assert default == protected_evidence.RUNTIME_VERIFIER_COMMAND
    # Moving the pin without vendoring the new release fails here, not in a network fetch.
    manifest = tomllib.loads((RUNTIME_VERIFIER_FIXTURE / "manifest.toml").read_text())
    assert manifest["source"] == protected_evidence.RUNTIME_VERIFIER


@pytest.mark.parametrize(
    ("written", "verdict"),
    [
        (None, "verdict null"),
        ("{", 'verdict "unreadable: '),
        ('{"valid": true, "valid": true}', 'verdict "unreadable: duplicate JSON key: valid"'),
    ],
)
def test_a_verifier_failure_reports_the_verifier_output(tmp_path, written, verdict):  # 806:US2.1
    """A verifier that fails says why: its exit code, verdict, stdout and stderr reach the error (PLA-806)."""
    hosted_module()  # establishes the repository-owned module import path
    from protected_evidence import verify_runtime

    policy = {
        "contract": str(tmp_path / "contract.json"),
        "environment": "prod",
        "target": "fixture",
        "image_digest": "sha256:" + "b" * 64,
        "host_id": "fixture-host",
        "runtime_user": "fixture-user",
        "deployment_id": "123",
        "configuration_identity": "sha256:" + "c" * 64,
        "run_id": 42,
        "attempt_id": 1,
        "required_checks": ["read-only-status"],
        "max_age_seconds": 300,
    }
    write = (
        "" if written is None else f"open(sys.argv[sys.argv.index('--output') + 1], 'w').write({written!r}); "
    )
    failing = (
        sys.executable,
        "-c",
        "import sys; "
        + write
        + "print('verifier said this'); sys.stderr.write('cannot build verifier'); sys.exit(3)",
    )
    with pytest.raises(ValueError) as raised:
        verify_runtime(tmp_path, tmp_path / "runtime.json", policy, "a" * 40, verifier=failing)
    message = str(raised.value)
    assert "canonical protected runtime verification failed (exit 3; " + verdict in message
    assert "stdout: verifier said this" in message
    assert "stderr: cannot build verifier" in message
