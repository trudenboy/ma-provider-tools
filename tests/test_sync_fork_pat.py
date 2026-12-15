"""Unit tests for scripts/sync_fork_pat.py."""

from __future__ import annotations

import io
import json
import subprocess
from pathlib import Path

import pytest

from scripts import sync_fork_pat

SAMPLE_PROVIDERS = [
    {
        "domain": "yandex_music",
        "repo": "trudenboy/ma-provider-yandex-music",
        "provider_type": "music_provider",
    },
    {
        "domain": "web_kiosk",
        "repo": "trudenboy/ma-provider-web-kiosk",
        "provider_type": "player_provider",
    },
    {
        "domain": "ma_server",
        "repo": "trudenboy/ma-server",
        "provider_type": "server_fork",
    },
]


def _write_sample_registry(tmp_path: Path) -> Path:
    path = tmp_path / "providers.yml"
    path.write_text(
        "providers:\n"
        "  - domain: yandex_music\n"
        "    repo: trudenboy/ma-provider-yandex-music\n"
        "    provider_type: music_provider\n"
        "  - domain: web_kiosk\n"
        "    repo: trudenboy/ma-provider-web-kiosk\n"
        "    provider_type: player_provider\n"
        "  - domain: ma_server\n"
        "    repo: trudenboy/ma-server\n"
        "    provider_type: server_fork\n",
        encoding="utf-8",
    )
    return path


def test_resolve_targets_defaults_and_flags() -> None:
    targets = sync_fork_pat.resolve_targets(SAMPLE_PROVIDERS)
    assert targets == [
        ("yandex_music", "trudenboy/ma-provider-yandex-music"),
        ("web_kiosk", "trudenboy/ma-provider-web-kiosk"),
        ("ma_server", "trudenboy/ma-server"),
        ("hub", "trudenboy/ma-provider-tools"),
    ]

    no_hub_no_fork = sync_fork_pat.resolve_targets(
        SAMPLE_PROVIDERS, include_hub=False, include_fork=False
    )
    assert no_hub_no_fork == [
        ("yandex_music", "trudenboy/ma-provider-yandex-music"),
        ("web_kiosk", "trudenboy/ma-provider-web-kiosk"),
    ]

    explicit = sync_fork_pat.resolve_targets(
        SAMPLE_PROVIDERS,
        domains=["web_kiosk"],
        repos=["trudenboy/ma-provider-telegram", "trudenboy/ma-provider-web-kiosk"],
    )
    assert explicit == [
        ("web_kiosk", "trudenboy/ma-provider-web-kiosk"),
        ("explicit", "trudenboy/ma-provider-telegram"),
    ]


def test_resolve_targets_rejects_unknown_domain_and_bad_slug() -> None:
    with pytest.raises(ValueError, match="not found"):
        sync_fork_pat.resolve_targets(SAMPLE_PROVIDERS, domains=["missing"])

    with pytest.raises(ValueError, match="Invalid repository slug"):
        sync_fork_pat.resolve_targets(SAMPLE_PROVIDERS, repos=["invalid-slug"])


def test_mask_and_validate_secret() -> None:
    secret = "ghp_1234567890abcdef1234567890abcdef1234"
    masked = sync_fork_pat.mask_secret(secret)
    assert masked == "ghp_…1234 (40 chars)"
    assert secret not in masked

    assert sync_fork_pat.mask_secret("short") == "*** (5 chars)"
    assert sync_fork_pat.validate_secret_value(f"{secret}\n") == secret

    with pytest.raises(ValueError, match="empty"):
        sync_fork_pat.validate_secret_value("\n")
    with pytest.raises(ValueError, match="whitespace"):
        sync_fork_pat.validate_secret_value("ghp_abc def")


def test_dry_run_requires_no_secret_or_subprocess(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(
        sync_fork_pat, "PROVIDERS_FILE", _write_sample_registry(tmp_path)
    )
    monkeypatch.delenv("FORK_SYNC_PAT", raising=False)

    def _boom(*_args, **_kwargs):  # pragma: no cover
        raise AssertionError("subprocess.run must not be called in dry-run mode")

    monkeypatch.setattr(subprocess, "run", _boom)

    rc = sync_fork_pat.main([])
    assert rc == 0
    out = capsys.readouterr().out
    assert "DRY-RUN" in out
    assert "trudenboy/ma-provider-yandex-music" in out
    assert "trudenboy/ma-server" in out
    assert "trudenboy/ma-provider-tools" in out


def test_apply_aborts_when_preflight_fails(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    secret = "ghp_badtoken1234567890abcdef1234567890ab"
    monkeypatch.setattr(
        sync_fork_pat, "PROVIDERS_FILE", _write_sample_registry(tmp_path)
    )
    monkeypatch.setattr(sync_fork_pat, "_gh_available", lambda: True)
    monkeypatch.setenv("FORK_SYNC_PAT", secret)

    calls: list[list[str]] = []

    def _fake_run(
        cmd: list[str], **_kwargs: object
    ) -> subprocess.CompletedProcess[str]:
        calls.append(cmd)
        return subprocess.CompletedProcess(
            cmd, 1, stdout="", stderr="HTTP 401 Bad credentials"
        )

    monkeypatch.setattr(subprocess, "run", _fake_run)

    rc = sync_fork_pat.main(["--apply"])
    assert rc == 1
    assert calls == [["gh", "api", "/user", "--include"]]
    captured = capsys.readouterr()
    assert secret not in captured.out
    assert secret not in captured.err
    assert "preflight failed" in captured.err


def test_apply_passes_secret_via_stdin_and_isolates_repo_errors(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    secret = "ghp_goodtoken1234567890abcdef123456789a"
    monkeypatch.setattr(
        sync_fork_pat, "PROVIDERS_FILE", _write_sample_registry(tmp_path)
    )
    monkeypatch.setattr(sync_fork_pat, "_gh_available", lambda: True)
    monkeypatch.delenv("FORK_SYNC_PAT", raising=False)
    monkeypatch.setattr(sync_fork_pat.sys, "stdin", io.StringIO(f"{secret}\n"))

    set_calls: list[tuple[list[str], str | None]] = []

    def _fake_run(
        cmd: list[str],
        *,
        input: str | None = None,
        env: dict[str, str] | None = None,
        **_kwargs: object,
    ) -> subprocess.CompletedProcess[str]:
        if cmd[:3] == ["gh", "api", "/user"]:
            assert env is not None and env["GH_TOKEN"] == secret
            return subprocess.CompletedProcess(
                cmd,
                0,
                stdout='HTTP/2.0 200 OK\nx-oauth-scopes: repo, workflow\n\n{"login":"trudenboy"}',
                stderr="",
            )
        set_calls.append((cmd, input))
        assert secret not in cmd
        if any("ma-provider-web-kiosk" in part for part in cmd):
            return subprocess.CompletedProcess(
                cmd, 1, stdout="", stderr="HTTP 403 Forbidden"
            )
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", _fake_run)

    rc = sync_fork_pat.main(["--apply", "--stdin"])
    assert rc == 1
    assert len(set_calls) == 4
    assert all(inp == secret for _, inp in set_calls)
    captured = capsys.readouterr()
    assert secret not in captured.out
    assert secret not in captured.err
    assert "login=@trudenboy" in captured.out
    assert "3 updated, 1 error(s)" in captured.out


def test_check_mode_reports_ok_and_missing(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(
        sync_fork_pat, "PROVIDERS_FILE", _write_sample_registry(tmp_path)
    )
    monkeypatch.setattr(sync_fork_pat, "_gh_available", lambda: True)

    def _fake_run(
        cmd: list[str], **_kwargs: object
    ) -> subprocess.CompletedProcess[str]:
        repo = cmd[cmd.index("--repo") + 1]
        if repo == "trudenboy/ma-server":
            payload = [{"name": "OTHER", "updatedAt": "2026-12-01T00:00:00Z"}]
        else:
            payload = [{"name": "FORK_SYNC_PAT", "updatedAt": "2026-12-15T10:00:00Z"}]
        return subprocess.CompletedProcess(
            cmd, 0, stdout=json.dumps(payload), stderr=""
        )

    monkeypatch.setattr(subprocess, "run", _fake_run)

    rc = sync_fork_pat.main(["--check"])
    assert rc == 1
    out = capsys.readouterr().out
    assert "[OK] trudenboy/ma-provider-yandex-music" in out
    assert "[MISSING] trudenboy/ma-server" in out
    assert "3 OK, 1 missing, 0 error(s)" in out
