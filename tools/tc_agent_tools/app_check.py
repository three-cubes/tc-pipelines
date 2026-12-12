"""`app-check`: prove an App ID and private key are the named App's, and that it is installed on the repository.

`approvals-app-setup` (execution/pipelines/privileged.mk, PLA-1611) runs this first, before it stores anything or
touches branch protection: a key from another App, or an App not yet installed on the repository, would otherwise let
setup require a `Claude Approvals` status that nothing can post, and block every merge until someone repaired it. It
signs an App JWT with the key, reads `GET /app` (the App the key belongs to) and `GET /repos/{repo}/installation`, and
writes nothing.

    app-check --app-id <id> --key-file <pem> --slug tc-agent-approvals --repo <owner>/<repo>
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

import jwt  # PyJWT

from tc_agent_tools.agent_token import jwt_claims

API = "https://api.github.com"
NEXT = "next: make -f execution/pipelines/privileged.mk approvals-app-setup APP_ID=<id> KEY_FILE=<pem>"

Opener = Callable[[urllib.request.Request], Any]


class Refused(Exception):
    """The credentials are not the named App's, or it is not installed where it must be."""


def _get(path: str, token: str, opener: Opener) -> dict[str, Any]:
    request = urllib.request.Request(  # noqa: S310 (always https://api.github.com)
        f"{API}{path}",
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    with opener(request) as response:
        body = json.loads(response.read() or b"{}")
    if not isinstance(body, dict):
        raise Refused(f"GitHub answered {path} with something other than an object")
    return body


def check(app_id: str, key: str, slug: str, repo: str, opener: Opener, now: int | None = None) -> str:
    """The PASS line, or Refused naming what is wrong."""
    if not app_id.isdigit():
        raise Refused(f"APP_ID {app_id!r} is not a numeric App ID")
    try:
        token = jwt.encode(
            jwt_claims(app_id, int(time.time()) if now is None else now), key, algorithm="RS256"
        )
    except (ValueError, TypeError, jwt.PyJWTError) as error:
        raise Refused(
            f"the key cannot sign an App JWT ({type(error).__name__}): it is not an RSA private key"
        ) from error
    try:
        app = _get("/app", token, opener)
    except urllib.error.HTTPError as error:
        raise Refused(f"GitHub refused the App JWT ({error.code}): the key is not App {app_id}'s") from error
    if str(app.get("id")) != app_id or app.get("slug") != slug:
        raise Refused(
            f"the key belongs to App {app.get('slug')!r} ({app.get('id')}), not {slug!r} ({app_id})"
        )
    try:
        _get(f"/repos/{repo}/installation", token, opener)
    except urllib.error.HTTPError as error:
        raise Refused(
            f"{slug} is not installed on {repo} ({error.code}); fix: Install App on {repo}"
        ) from error
    return f"PASS app-check: the key is {slug}'s (App {app_id}), and it is installed on {repo}"


def main(argv: list[str] | None = None, opener: Opener | None = None) -> int:
    parser = argparse.ArgumentParser(prog="app-check", description=__doc__.splitlines()[0])
    parser.add_argument("--app-id", required=True)
    parser.add_argument("--key-file", type=Path, required=True)
    parser.add_argument("--slug", required=True)
    parser.add_argument("--repo", required=True)
    args = parser.parse_args(argv)
    try:
        key = args.key_file.read_text(encoding="utf-8")
        print(
            check(
                args.app_id,
                key,
                args.slug,
                args.repo,
                opener or (lambda r: urllib.request.urlopen(r, timeout=30)),  # noqa: S310 (https only)
            )
        )
    except OSError as error:
        print(
            f"FAIL app-check: cannot read {args.key_file} ({error.strerror}); nothing changed; {NEXT}",
            file=sys.stderr,
        )
        return 1
    except (Refused, urllib.error.URLError) as error:
        print(f"FAIL app-check: {error}; nothing changed; {NEXT}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
