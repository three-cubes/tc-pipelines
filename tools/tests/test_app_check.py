"""`app-check` refuses a key that is not the named App's, or an App not installed on the repository (PLA-1611).

`approvals-app-setup` runs it before it stores the key or changes branch protection, so a wrong key or a missing
installation stops setup with nothing changed (1611:US5.5).
"""

from __future__ import annotations

import io
import json
import urllib.error
import urllib.request
from pathlib import Path

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from tc_agent_tools import app_check

pytestmark = pytest.mark.unit

SLUG = "tc-agent-approvals"
REPO = "example-org/agent-platform"


def _key() -> tuple[str, rsa.RSAPublicKey]:
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = private.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    ).decode()
    return pem, private.public_key()


KEY, PUBLIC = _key()


class GitHub:
    """Answers /app and /repos/<repo>/installation the way GitHub would for one App."""

    def __init__(self, app: dict | None = None, installed: bool = True, accepts: bool = True) -> None:
        self.app = app if app is not None else {"id": 7, "slug": SLUG}
        self.installed, self.accepts = installed, accepts
        self.seen: list[str] = []

    def __call__(self, request: urllib.request.Request) -> io.BytesIO:
        self.seen.append(request.full_url)
        token = request.get_header("Authorization").removeprefix("Bearer ")
        assert jwt.decode(token, PUBLIC, algorithms=["RS256"])["iss"] == "7"
        if not self.accepts:
            raise urllib.error.HTTPError(request.full_url, 401, "Unauthorized", {}, None)  # type: ignore[arg-type]
        if request.full_url.endswith("/app"):
            return io.BytesIO(json.dumps(self.app).encode())
        if request.full_url.endswith(f"/repos/{REPO}/installation") and self.installed:
            return io.BytesIO(b'{"id": 1}')
        raise urllib.error.HTTPError(request.full_url, 404, "Not Found", {}, None)  # type: ignore[arg-type]


def test_1611_us5_5_the_named_apps_installed_key_passes() -> None:
    """1611:US5.5"""
    github = GitHub()
    assert app_check.check("7", KEY, SLUG, REPO, github).startswith("PASS app-check")
    assert github.seen == ["https://api.github.com/app", f"https://api.github.com/repos/{REPO}/installation"]


@pytest.mark.parametrize(
    ("github", "said"),
    [
        (GitHub(app={"id": 7, "slug": "tc-agent-builder"}), "belongs to App 'tc-agent-builder'"),
        (GitHub(app={"id": 8, "slug": SLUG}), "(8), not"),
        (GitHub(installed=False), "is not installed on"),
        (GitHub(accepts=False), "refused the App JWT (401)"),
    ],
    ids=["another-app", "another-id", "not-installed", "key-not-the-apps"],
)
def test_1611_us5_5_a_wrong_key_or_a_missing_installation_is_refused(github: GitHub, said: str) -> None:
    """1611:US5.5"""
    with pytest.raises(app_check.Refused, match=said.replace("(", r"\(").replace(")", r"\)")):
        app_check.check("7", KEY, SLUG, REPO, github)


def test_a_file_that_is_not_an_rsa_key_or_an_id_that_is_not_numeric_is_refused() -> None:
    with pytest.raises(app_check.Refused, match="not an RSA private key"):
        app_check.check("7", "not a key", SLUG, REPO, GitHub())
    with pytest.raises(app_check.Refused, match="not a numeric App ID"):
        app_check.check("x", KEY, SLUG, REPO, GitHub())


def test_main_prints_pass_or_fail_and_changes_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    pem = tmp_path / "key.pem"
    pem.write_text(KEY, encoding="utf-8")
    argv = ["--app-id", "7", "--key-file", str(pem), "--slug", SLUG, "--repo", REPO]
    assert app_check.main(argv, GitHub()) == 0
    assert "PASS app-check" in capsys.readouterr().out
    assert app_check.main(argv, GitHub(installed=False)) == 1
    err = capsys.readouterr().err
    assert "FAIL app-check" in err and "nothing changed" in err and "next:" in err
    missing = ["--app-id", "7", "--key-file", str(tmp_path / "none.pem"), "--slug", SLUG, "--repo", REPO]
    assert app_check.main(missing) == 1
    assert "cannot read" in capsys.readouterr().err


def test_an_answer_that_is_not_an_object_is_refused_and_the_script_runs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import runpy

    def listing(request: urllib.request.Request) -> io.BytesIO:
        return io.BytesIO(b"[]")

    with pytest.raises(app_check.Refused, match="something other than an object"):
        app_check.check("7", KEY, SLUG, REPO, listing)
    monkeypatch.setattr(
        "sys.argv", ["app-check", "--app-id", "x", "--key-file", "/none", "--slug", SLUG, "--repo", REPO]
    )
    with pytest.raises(SystemExit) as raised:
        runpy.run_path(app_check.__file__, run_name="__main__")
    assert raised.value.code == 1
