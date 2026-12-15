#!/usr/bin/env python3
"""Rotate or audit `FORK_SYNC_PAT` across all provider repositories.

Reads `providers.yml` and (by default) targets every provider repository,
`server_fork` (`trudenboy/ma-server`), and the hub (`trudenboy/ma-provider-tools`).

Default mode is dry-run: prints target repositories and planned `gh` commands
without requiring a token or modifying anything on GitHub.

Usage:
    python3 scripts/sync_fork_pat.py
    python3 scripts/sync_fork_pat.py --check
    FORK_SYNC_PAT=ghp_... python3 scripts/sync_fork_pat.py --apply
    python3 scripts/sync_fork_pat.py --apply --stdin < pat.txt
    python3 scripts/sync_fork_pat.py --apply --repo trudenboy/ma-provider-telegram
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).parent.parent
PROVIDERS_FILE = REPO_ROOT / "providers.yml"
HUB_REPO = "trudenboy/ma-provider-tools"
DEFAULT_SECRET_NAME = "FORK_SYNC_PAT"
REPO_SLUG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*/[A-Za-z0-9][A-Za-z0-9._-]*$")


def _gh_available() -> bool:
    return shutil.which("gh") is not None


def mask_secret(secret: str) -> str:
    """Return a non-reversible masked fingerprint of a token."""
    length = len(secret)
    if length < 12:
        return f"*** ({length} chars)"
    return f"{secret[:4]}…{secret[-4:]} ({length} chars)"


def validate_secret_value(raw: str) -> str:
    """Normalize and validate a token value; reject empty or whitespace-containing input."""
    secret = raw.rstrip("\r\n")
    if not secret:
        raise ValueError("Secret value is empty.")
    if any(ch.isspace() for ch in secret):
        raise ValueError("Secret value must not contain whitespace or newlines.")
    return secret


def resolve_targets(
    providers: list[dict[str, Any]],
    *,
    domains: list[str] | None = None,
    repos: list[str] | None = None,
    include_hub: bool = True,
    include_fork: bool = True,
) -> list[tuple[str, str]]:
    """Resolve ordered, deduplicated ``(label, owner/repo)`` targets."""
    by_domain = {p["domain"]: p for p in providers}
    targets: list[tuple[str, str]] = []
    seen: set[str] = set()

    def _add(label: str, repo: str) -> None:
        if repo not in seen:
            seen.add(repo)
            targets.append((label, repo))

    if domains or repos:
        for domain in domains or []:
            entry = by_domain.get(domain)
            if entry is None:
                raise ValueError(f"Domain {domain!r} not found in providers.yml")
            _add(domain, entry["repo"])
        for repo in repos or []:
            if not REPO_SLUG_RE.match(repo):
                raise ValueError(
                    f"Invalid repository slug {repo!r}; expected <owner>/<name>"
                )
            _add("explicit", repo)
        return targets

    for entry in providers:
        if not include_fork and entry.get("provider_type") == "server_fork":
            continue
        _add(entry["domain"], entry["repo"])

    if include_hub:
        _add("hub", HUB_REPO)

    return targets


def load_secret(
    *,
    use_stdin: bool,
    env_var: str,
) -> str:
    """Load and validate the new secret from stdin, env var, or interactive prompt."""
    if use_stdin:
        raw = sys.stdin.read()
        return validate_secret_value(raw)

    env_val = os.environ.get(env_var)
    if env_val is not None and env_val != "":
        return validate_secret_value(env_val)

    if sys.stdin.isatty():
        prompted = getpass.getpass(f"Enter value for {env_var}: ")
        return validate_secret_value(prompted)

    raise ValueError(
        f"No secret provided: pass --stdin, set {env_var}, or run interactively."
    )


def validate_token_with_github(secret: str) -> tuple[bool, str]:
    """Run ``gh api /user --include`` with ``GH_TOKEN=secret`` to verify the PAT."""
    env = {**os.environ, "GH_TOKEN": secret}
    result = subprocess.run(
        ["gh", "api", "/user", "--include"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        detail = (
            result.stderr.strip() or result.stdout.strip() or "authentication failed"
        )
        return False, detail

    raw_output = result.stdout
    headers_block, _, body_block = raw_output.partition("\n\n")
    if not body_block and "\r\n\r\n" in raw_output:
        headers_block, _, body_block = raw_output.partition("\r\n\r\n")

    login = "unknown"
    try:
        user_data = json.loads(body_block or raw_output)
        if isinstance(user_data, dict) and user_data.get("login"):
            login = str(user_data["login"])
    except json.JSONDecodeError:
        pass

    scopes = ""
    for line in headers_block.splitlines():
        if line.lower().startswith("x-oauth-scopes:"):
            scopes = line.split(":", 1)[1].strip()
            break

    summary = f"login=@{login}"
    if scopes:
        summary += f", scopes=[{scopes}]"
    return True, summary


def check_repo_secret(repo: str, secret_name: str) -> tuple[str, str]:
    """Check whether ``secret_name`` exists on ``repo`` for GitHub Actions."""
    result = subprocess.run(
        [
            "gh",
            "secret",
            "list",
            "--repo",
            repo,
            "--app",
            "actions",
            "--json",
            "name,updatedAt",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        detail = (
            result.stderr.strip() or result.stdout.strip() or "gh secret list failed"
        )
        return "ERROR", detail

    try:
        items = json.loads(result.stdout or "[]")
    except json.JSONDecodeError as exc:
        return "ERROR", f"invalid JSON from gh: {exc}"

    for item in items:
        if isinstance(item, dict) and item.get("name") == secret_name:
            updated_at = str(item.get("updatedAt") or "unknown")
            return "OK", f"updatedAt={updated_at}"
    return "MISSING", "not configured"


def set_repo_secret(repo: str, secret_name: str, secret: str) -> tuple[bool, str]:
    """Set ``secret_name`` on ``repo`` passing the secret strictly via stdin."""
    result = subprocess.run(
        ["gh", "secret", "set", secret_name, "--repo", repo, "--app", "actions"],
        input=secret,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        detail = (
            result.stderr.strip() or result.stdout.strip() or "gh secret set failed"
        )
        return False, detail
    return True, "updated"


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode_group = parser.add_mutually_exclusive_group()
    mode_group.add_argument(
        "--apply",
        action="store_true",
        help="Write secret to GitHub repositories (default: dry-run).",
    )
    mode_group.add_argument(
        "--check",
        action="store_true",
        help="Read-only audit: check whether the secret is present in each repo.",
    )
    parser.add_argument(
        "--domain",
        action="append",
        help="Limit to provider domain from providers.yml (repeatable).",
    )
    parser.add_argument(
        "--repo",
        action="append",
        help="Include explicit <owner>/<repo> target (repeatable).",
    )
    parser.add_argument(
        "--no-hub",
        action="store_true",
        help=f"Exclude {HUB_REPO} when targeting all providers.",
    )
    parser.add_argument(
        "--no-fork",
        action="store_true",
        help="Exclude server_fork entries (e.g. trudenboy/ma-server).",
    )
    parser.add_argument(
        "--secret-name",
        default=DEFAULT_SECRET_NAME,
        help=f"Actions secret name to set/check (default: {DEFAULT_SECRET_NAME}).",
    )
    parser.add_argument(
        "--env-var",
        default=DEFAULT_SECRET_NAME,
        help=f"Environment variable to read secret from (default: {DEFAULT_SECRET_NAME}).",
    )
    parser.add_argument(
        "--stdin",
        action="store_true",
        help="Read the secret value from standard input (for --apply).",
    )
    parser.add_argument(
        "--no-validate-token",
        action="store_true",
        help="Skip preflight `gh api /user` validation of the new token.",
    )
    args = parser.parse_args(argv)

    if not PROVIDERS_FILE.is_file():
        print(f"ERROR: {PROVIDERS_FILE} not found", file=sys.stderr)
        return 2

    data = yaml.safe_load(PROVIDERS_FILE.read_text(encoding="utf-8")) or {}
    providers = data.get("providers", [])
    try:
        targets = resolve_targets(
            providers,
            domains=args.domain,
            repos=args.repo,
            include_hub=not args.no_hub,
            include_fork=not args.no_fork,
        )
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    if not targets:
        print("No target repositories resolved.", file=sys.stderr)
        return 2

    if (args.apply or args.check) and not _gh_available():
        print("ERROR: gh CLI not found in PATH", file=sys.stderr)
        return 2

    if not args.apply and not args.check:
        print(
            f"sync_fork_pat (DRY-RUN) — secret={args.secret_name}, {len(targets)} target(s)\n"
        )
        for label, repo in targets:
            print(
                f"  [dry-run] ({label}) gh secret set {args.secret_name} "
                f"--repo {repo} --app actions"
            )
        print(f"\nSummary: {len(targets)} repo(s) planned, 0 error(s)")
        return 0

    if args.check:
        print(
            f"sync_fork_pat (CHECK) — secret={args.secret_name}, {len(targets)} target(s)\n"
        )
        ok_count = 0
        missing_count = 0
        error_count = 0
        for label, repo in targets:
            status, detail = check_repo_secret(repo, args.secret_name)
            print(f"  [{status}] {repo} ({label}): {detail}")
            if status == "OK":
                ok_count += 1
            elif status == "MISSING":
                missing_count += 1
            else:
                error_count += 1
        print(
            f"\nSummary: {ok_count} OK, {missing_count} missing, {error_count} error(s)"
        )
        return 1 if (missing_count or error_count) else 0

    try:
        secret = load_secret(use_stdin=args.stdin, env_var=args.env_var)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    print(
        f"sync_fork_pat (APPLY) — secret={args.secret_name}, "
        f"token={mask_secret(secret)}, {len(targets)} target(s)\n"
    )

    if not args.no_validate_token:
        valid, info = validate_token_with_github(secret)
        if not valid:
            print(f"ERROR: token preflight failed: {info}", file=sys.stderr)
            return 1
        print(f"Token preflight OK ({info})\n")

    updated = 0
    errors = 0
    for label, repo in targets:
        ok, detail = set_repo_secret(repo, args.secret_name, secret)
        status = "OK" if ok else "ERROR"
        print(f"  [{status}] {repo} ({label}): {detail}")
        if ok:
            updated += 1
        else:
            errors += 1

    print(f"\nSummary: {updated} updated, {errors} error(s)")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
