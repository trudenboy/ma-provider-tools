"""render_for_provider must handle nested template paths and skip_wrappers
(issue #115: scripts/check_method_order.py.j2 renders into _expected/scripts/
and must not be rendered for providers that skip the wrapper).
"""

import subprocess
import sys
import tomllib
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = REPO_ROOT / "scripts" / "render_for_provider.py"
BASELINE = "f80e6abaad97ca75fd8bb8b5eadf8ae88ada9cea"


def _run(
    domain: str, out_dir: Path, *templates: str
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            "--domain",
            domain,
            "--out-dir",
            str(out_dir),
            *templates,
        ],
        capture_output=True,
        text=True,
        cwd=REPO_ROOT,
    )


def test_nested_template_renders_into_subdir(tmp_path: Path) -> None:
    res = _run("yandex_music", tmp_path, "scripts/check_method_order.py.j2")
    assert res.returncode == 0, res.stderr
    out = tmp_path / "scripts" / "check_method_order.py"
    assert out.is_file()
    assert "provider" in out.read_text()


def test_skip_wrappers_template_not_rendered(tmp_path: Path) -> None:
    res = _run("ma_server", tmp_path, "scripts/check_method_order.py.j2")
    assert res.returncode == 0, res.stderr
    assert not (tmp_path / "scripts" / "check_method_order.py").exists()


def test_msx_codeowners_protects_root_version_file(tmp_path: Path) -> None:
    result = _run("msx_bridge", tmp_path, "CODEOWNERS.j2")
    assert result.returncode == 0, result.stderr
    codeowners = (tmp_path / "CODEOWNERS").read_text()

    assert "/VERSION @trudenboy" in codeowners
    assert "/provider/VERSION" not in codeowners


def test_msx_agent_guide_uses_root_tests_directory(tmp_path: Path) -> None:
    result = _run("msx_bridge", tmp_path, "AGENTS.md.j2")
    assert result.returncode == 0, result.stderr
    guide = (tmp_path / "AGENTS.md").read_text()

    assert "uv run pytest tests/<file>.py" in guide
    assert "provider/tests/" not in guide


def test_msx_docs_use_configured_python_and_root_tests(tmp_path: Path) -> None:
    result = _run(
        "msx_bridge",
        tmp_path,
        "docs/development.md.j2",
        "docs/testing.md.j2",
    )
    assert result.returncode == 0, result.stderr
    development = (tmp_path / "docs" / "development.md").read_text()
    testing = (tmp_path / "docs" / "testing.md").read_text()

    assert "Python 3.14" in development
    assert "Python 3.14" in testing
    assert "uv run pytest tests/" in development
    assert "uv run pytest tests/" in testing
    assert "provider/tests/" not in development
    assert "provider/tests/" not in testing


def test_fastmcp_runtime_dependencies_match_its_manifest(tmp_path: Path) -> None:
    """A clean FastMCP environment installs every provider runtime dependency."""
    result = _run("fastmcp_server", tmp_path, "pyproject.toml.j2")
    assert result.returncode == 0, result.stderr
    project = tomllib.loads((tmp_path / "pyproject.toml").read_text())

    assert project["project"]["dependencies"] == [
        "fastmcp==4.2.9",
        "prefab-ui==0.20.2",
    ]


def _rendered_compose(domain: str, tmp_path: Path) -> dict:
    result = _run(domain, tmp_path, "docker-compose.dev.yml.j2")
    assert result.returncode == 0, result.stderr
    return yaml.safe_load((tmp_path / "docker-compose.dev.yml").read_text())


def test_fastmcp_compose_mounts_neighboring_ma_source(tmp_path: Path) -> None:
    """FastMCP integration tests execute the checked-out MA source and provider."""
    service = _rendered_compose("fastmcp_server", tmp_path)["services"]["ma"]

    assert service["environment"] == {"PYTHONPATH": "/ma-server"}
    assert "${MA_SERVER_ROOT:-../ma-server}:/ma-server:ro" in service["volumes"]
    assert (
        "./provider/:/ma-server/music_assistant/providers/fastmcp_server:ro"
        in service["volumes"]
    )
    assert "./tests/:/tmp/provider-tests:ro" in service["volumes"]
    assert "./provider/:/tmp/provider:ro" not in service["volumes"]


def test_ordinary_provider_compose_keeps_generic_overlay(tmp_path: Path) -> None:
    """The FastMCP source checkout does not become a global wrapper requirement."""
    service = _rendered_compose("yandex_music", tmp_path)["services"]["ma"]

    assert "environment" not in service
    assert "./provider/:/tmp/provider:ro" in service["volumes"]
    assert all("/ma-server" not in mount for mount in service["volumes"])


def test_fastmcp_init_validates_source_imports(tmp_path: Path) -> None:
    """FastMCP startup rejects fallback to the image's installed provider."""
    result = _run("fastmcp_server", tmp_path, "scripts/docker-init.sh.j2")
    assert result.returncode == 0, result.stderr
    script = (tmp_path / "scripts" / "docker-init.sh").read_text()

    assert 'export PYTHONPATH="/ma-server${PYTHONPATH:+:$PYTHONPATH}"' in script
    assert "/ma-server/music_assistant/providers/fastmcp_server/*" in script
    assert "ln -s /tmp/provider" not in script


def test_ordinary_provider_init_keeps_symlink_mode(tmp_path: Path) -> None:
    """Providers without source-overlay metadata still link into site-packages."""
    result = _run("yandex_music", tmp_path, "scripts/docker-init.sh.j2")
    assert result.returncode == 0, result.stderr
    script = (tmp_path / "scripts" / "docker-init.sh").read_text()

    assert "ln -s /tmp/provider" in script
    assert 'export PYTHONPATH="/ma-server' not in script


def _rendered_pipeline(domain: str, tmp_path: Path) -> dict:
    result = _run(domain, tmp_path, "pipeline.yml.j2")
    assert result.returncode == 0, result.stderr
    return yaml.safe_load((tmp_path / "pipeline.yml").read_text())


def test_fastmcp_pipeline_has_no_server_sync_jobs(tmp_path: Path) -> None:
    """A community-catalog provider no longer syncs into the server or fork."""
    jobs = _rendered_pipeline("fastmcp_server", tmp_path)["jobs"]
    assert "sync-integration" not in jobs
    assert "sync-upstream" not in jobs
    assert "gate" in jobs
    assert "release" in jobs


def test_ordinary_pipeline_has_no_upstream_guard_baseline(tmp_path: Path) -> None:
    jobs = _rendered_pipeline("dlna_receiver", tmp_path)["jobs"]
    assert "upstream_guard_baseline" not in jobs["sync-integration"]["with"]
    assert "upstream_guard_baseline" not in jobs["sync-upstream"]["with"]


def test_distributor_renders_fastmcp_without_server_sync() -> None:
    from scripts.distribute import render_wrappers

    registry = yaml.safe_load((REPO_ROOT / "providers.yml").read_text())
    provider = next(p for p in registry["providers"] if p["domain"] == "fastmcp_server")
    rendered = render_wrappers(provider, registry["providers"])
    jobs = yaml.safe_load(rendered[".github/workflows/pipeline.yml"])["jobs"]
    assert "sync-integration" not in jobs
    assert "sync-upstream" not in jobs
    assert ".github/workflows/sync-to-fork.yml" not in rendered
    assert ".github/workflows/backport.yml" not in rendered


def test_ynison_distribution_preserves_guard_for_all_sync_entrypoints() -> None:
    """The reviewed Ynison tree reaches both automatic jobs and manual recovery."""
    from scripts.distribute import render_wrappers

    registry = yaml.safe_load((REPO_ROOT / "providers.yml").read_text())
    provider = next(p for p in registry["providers"] if p["domain"] == "yandex_ynison")
    rendered = render_wrappers(provider, registry["providers"])
    pipeline = yaml.safe_load(rendered[".github/workflows/pipeline.yml"])
    manual = yaml.safe_load(rendered[".github/workflows/sync-to-fork.yml"])
    backport = yaml.safe_load(rendered[".github/workflows/backport.yml"])

    for job in (
        pipeline["jobs"]["sync-integration"],
        pipeline["jobs"]["sync-upstream"],
        manual["jobs"]["sync"],
        backport["jobs"]["backport"],
    ):
        assert job["with"]["upstream_guard_baseline"] == (
            "4651281c23ba7632a4b927e717433cb00d705cce"
        )

    # PyYAML's YAML 1.1 parser represents the workflow's `on` key as True.
    inputs = manual[True]["workflow_dispatch"]["inputs"]
    assert inputs["ack_upstream_ahead"]["default"] is False
    assert manual["jobs"]["sync"]["with"]["ack_upstream_ahead"] == (
        "${{ inputs.ack_upstream_ahead }}"
    )
    assert all(
        "ack_upstream_ahead" not in pipeline["jobs"][name]["with"]
        for name in ("sync-integration", "sync-upstream")
    )
    # Wrapper recovery must preserve the core import dependency added in v4.3.4.
    project = tomllib.loads(rendered["pyproject.toml"])
    assert project["project"]["dependencies"] == ["ya-passport-auth==2.2.1"]
    assert "hass-client==1.4.1" in project["project"]["optional-dependencies"]["test"]


def test_all_yandex_providers_pin_ya_passport_auth_without_ma_extra(tmp_path: Path) -> None:
    for domain in (
        "yandex_music",
        "yandex_station",
        "yandex_smarthome",
        "yandex_alice",
        "yandex_ynison",
    ):
        domain_dir = tmp_path / domain
        domain_dir.mkdir(parents=True, exist_ok=True)
        result = _run(domain, domain_dir, "pyproject.toml.j2")
        assert result.returncode == 0, result.stderr
        project = tomllib.loads((domain_dir / "pyproject.toml").read_text())
        deps = project["project"]["dependencies"]
        assert "ya-passport-auth==2.2.1" in deps
        assert all(not dep.startswith("ya-passport-auth[") for dep in deps)


def _rendered_manual_sync(domain: str, tmp_path: Path) -> dict:
    result = _run(domain, tmp_path, "sync-to-fork.yml.j2")
    assert result.returncode == 0, result.stderr
    return yaml.safe_load((tmp_path / "sync-to-fork.yml").read_text())


def test_fastmcp_manual_sync_wrapper_is_skipped(tmp_path: Path) -> None:
    result = _run("fastmcp_server", tmp_path, "sync-to-fork.yml.j2")
    assert result.returncode == 0, result.stderr
    assert not (tmp_path / "sync-to-fork.yml").exists()
    assert "Skipped sync-to-fork.yml.j2" in result.stdout


def test_ordinary_manual_sync_has_no_upstream_guard_baseline(tmp_path: Path) -> None:
    job = _rendered_manual_sync("dlna_receiver", tmp_path)["jobs"]["sync"]
    assert "upstream_guard_baseline" not in job["with"]


def _rendered_backport(domain: str, tmp_path: Path) -> dict:
    result = _run(domain, tmp_path, "backport.yml.j2")
    assert result.returncode == 0, result.stderr
    return yaml.safe_load((tmp_path / "backport.yml").read_text())


def test_fastmcp_backport_wrapper_is_skipped(tmp_path: Path) -> None:
    result = _run("fastmcp_server", tmp_path, "backport.yml.j2")
    assert result.returncode == 0, result.stderr
    assert not (tmp_path / "backport.yml").exists()
    assert "Skipped backport.yml.j2" in result.stdout


def test_ordinary_backport_has_no_upstream_guard_baseline(tmp_path: Path) -> None:
    job = _rendered_backport("dlna_receiver", tmp_path)["jobs"]["backport"]
    assert "upstream_guard_baseline" not in job["with"]


def test_yandex_disk_upstream_sync_drops_version(tmp_path: Path) -> None:
    """Only the upstream/<domain> sync of an opted-out provider skips VERSION."""
    jobs = _rendered_pipeline("filesystem_yandex_disk", tmp_path)["jobs"]
    assert jobs["sync-upstream"]["with"]["upstream_exclude_version"] is True
    assert "upstream_exclude_version" not in jobs["sync-integration"]["with"]
    manual = _rendered_manual_sync("filesystem_yandex_disk", tmp_path)
    assert manual["jobs"]["sync"]["with"]["upstream_exclude_version"] is True


def test_ordinary_pipeline_keeps_version_upstream(tmp_path: Path) -> None:
    jobs = _rendered_pipeline("yandex_music", tmp_path)["jobs"]
    assert "upstream_exclude_version" not in jobs["sync-upstream"]["with"]


def test_music_providers_render_shared_async_dependency(tmp_path: Path) -> None:
    """Generated projects install the shared library and async transport extras."""
    from scripts.distribute import render_wrappers

    registry = yaml.safe_load((REPO_ROOT / "providers.yml").read_text())
    for domain in ("kion_music", "yandex_music"):
        result = _run(domain, tmp_path / domain, "pyproject.toml.j2")
        assert result.returncode == 0, result.stderr
        project = tomllib.loads((tmp_path / domain / "pyproject.toml").read_text())
        assert "yandex-music[async]==3.2.3" in project["project"]["dependencies"]

        provider = next(p for p in registry["providers"] if p["domain"] == domain)
        rendered = render_wrappers(provider, registry["providers"])
        distributed = tomllib.loads(rendered["pyproject.toml"])
        assert (
            distributed["project"]["dependencies"] == project["project"]["dependencies"]
        )


def test_community_catalog_providers_render_catalog_workflow() -> None:
    """Only providers with community_catalog: true receive catalog.yml."""
    from scripts.distribute import render_wrappers

    registry = yaml.safe_load((REPO_ROOT / "providers.yml").read_text())
    fastmcp = next(p for p in registry["providers"] if p["domain"] == "fastmcp_server")
    rendered_mcp = render_wrappers(fastmcp, registry["providers"])
    assert ".github/workflows/catalog.yml" in rendered_mcp
    catalog = yaml.safe_load(rendered_mcp[".github/workflows/catalog.yml"])
    assert catalog["jobs"]["catalog"]["with"] == {
        "folder": "provider",
        "channel": "nightly",
    }

    msx = next(p for p in registry["providers"] if p["domain"] == "msx_bridge")
    rendered_msx = render_wrappers(msx, registry["providers"])
    assert ".github/workflows/catalog.yml" in rendered_msx
    msx_catalog = yaml.safe_load(rendered_msx[".github/workflows/catalog.yml"])
    assert msx_catalog["jobs"]["catalog"]["with"] == {
        "folder": "provider",
        "channel": "nightly",
    }
    msx_project = tomllib.loads(rendered_msx["pyproject.toml"])
    assert "segno==1.6.6" in msx_project["project"]["dependencies"]

    yandex = next(p for p in registry["providers"] if p["domain"] == "yandex_music")
    rendered_ym = render_wrappers(yandex, registry["providers"])
    assert ".github/workflows/catalog.yml" not in rendered_ym


def test_msx_bridge_community_catalog_has_no_server_sync() -> None:
    """MSX Bridge moved to the community catalog: no server sync or backport."""
    from scripts.distribute import render_wrappers

    registry = yaml.safe_load((REPO_ROOT / "providers.yml").read_text())
    provider = next(p for p in registry["providers"] if p["domain"] == "msx_bridge")
    assert provider.get("community_catalog") is True
    assert "upstream_guard_baseline" not in provider
    assert {
        ".github/workflows/sync-to-fork.yml",
        ".github/workflows/backport.yml",
    } <= set(provider.get("legacy_files", []))

    rendered = render_wrappers(provider, registry["providers"])
    jobs = yaml.safe_load(rendered[".github/workflows/pipeline.yml"])["jobs"]
    assert "sync-integration" not in jobs
    assert "sync-upstream" not in jobs
    assert "gate" in jobs
    assert "release" in jobs
    assert ".github/workflows/sync-to-fork.yml" not in rendered
    assert ".github/workflows/backport.yml" not in rendered


def test_msx_bridge_manual_sync_and_backport_wrappers_are_skipped(
    tmp_path: Path,
) -> None:
    """The moved provider no longer receives server sync workflows."""
    for template in ("sync-to-fork.yml.j2", "backport.yml.j2"):
        result = _run("msx_bridge", tmp_path / template, template)
        assert result.returncode == 0, result.stderr
        assert not (tmp_path / template / template[:-3]).exists()
        assert f"Skipped {template}" in result.stdout


def test_yandex_smarthome_community_catalog_has_no_server_sync() -> None:
    """Yandex Smart Home moved to the community catalog: no server sync or backport."""
    from scripts.distribute import render_wrappers

    registry = yaml.safe_load((REPO_ROOT / "providers.yml").read_text())
    provider = next(
        p for p in registry["providers"] if p["domain"] == "yandex_smarthome"
    )
    assert provider.get("community_catalog") is True
    assert "upstream_guard_baseline" not in provider
    assert {
        ".github/workflows/sync-to-fork.yml",
        ".github/workflows/backport.yml",
    } <= set(provider.get("legacy_files", []))

    rendered = render_wrappers(provider, registry["providers"])
    jobs = yaml.safe_load(rendered[".github/workflows/pipeline.yml"])["jobs"]
    assert "sync-integration" not in jobs
    assert "sync-upstream" not in jobs
    assert "gate" in jobs
    assert "release" in jobs
    assert ".github/workflows/catalog.yml" in rendered
    assert ".github/workflows/sync-to-fork.yml" not in rendered
    assert ".github/workflows/backport.yml" not in rendered
    # The provider keeps its own detailed configuration page.
    assert "docs-site/src/content/docs/configuration.md" not in rendered


def test_yandex_smarthome_community_catalog_docs_drop_upstream_sync_text() -> None:
    """Generated guides for a community-catalog provider describe the catalog, not inlining."""
    from scripts._wrapper_env import make_env
    from scripts.distribute import render_wrappers

    registry = yaml.safe_load((REPO_ROOT / "providers.yml").read_text())
    provider = next(
        p for p in registry["providers"] if p["domain"] == "yandex_smarthome"
    )
    rendered = render_wrappers(provider, registry["providers"])

    agents = rendered["AGENTS.md"]
    assert "community-catalog" in agents
    assert "Reverse-sync (incoming)" not in agents
    assert "intended to be inlined" not in agents
    assert "## Upstream PR Body Format" not in agents
    assert "no upstream PR workflow" in agents
    assert "two layered AI policies" not in agents
    assert "Replies to human reviewers are written by humans" not in agents

    contributing = rendered["docs-site/src/content/docs/contributing.md"]
    assert "community catalog" in contributing
    assert "reverse-sync bot" not in contributing
    assert "is also inlined" not in contributing

    index = rendered["docs-site/src/content/docs/index.md"]
    assert "## Установка" in index
    assert "community catalog" in index

    development = rendered["docs-site/src/content/docs/development.md"]
    assert "Community catalog проверяет новый релиз" in development
    assert "trudenboy/ma-server" not in development

    copilot = rendered[".github/copilot-instructions.md"]
    assert "community catalog" in copilot
    assert "later inlined upstream" not in copilot

    skill = rendered[".claude/skills/ma-upstream-standards/SKILL.md"]
    assert "the upstream sync" not in skill
    assert "not binding inside this community-catalog repo" in skill

    env = make_env()
    ai_policy = env.get_template("AI_POLICY.md.j2").render(
        domain="yandex_smarthome",
        display_name="Yandex Smart Home",
        community_catalog=True,
    )
    assert "not inlined into `music-assistant/server`" in ai_policy
    assert "is eventually inlined into" not in ai_policy
    assert "Both documents are binding" not in ai_policy
    assert "Replies to human reviewers" not in ai_policy

    inline_provider = next(
        p for p in registry["providers"] if p["domain"] == "yandex_music"
    )
    inline_rendered = render_wrappers(inline_provider, registry["providers"])
    assert "two layered AI policies" in inline_rendered["AGENTS.md"]
    inline_ai_policy = env.get_template("AI_POLICY.md.j2").render(
        domain="yandex_music",
        display_name="Yandex Music",
        community_catalog=False,
    )
    assert "Both documents are binding" in inline_ai_policy
    assert "upstream wins" in inline_ai_policy


@pytest.mark.parametrize("domain", ["yandex_alice", "web_kiosk"])
def test_alice_and_web_kiosk_community_catalog_have_no_server_sync(domain: str) -> None:
    """Yandex Alice and Web Kiosk move to community catalog with no server sync or backport."""
    from scripts.distribute import render_wrappers

    registry = yaml.safe_load((REPO_ROOT / "providers.yml").read_text())
    provider = next(p for p in registry["providers"] if p["domain"] == domain)
    assert provider.get("community_catalog") is True
    assert "upstream_guard_baseline" not in provider
    assert {
        ".github/workflows/sync-to-fork.yml",
        ".github/workflows/backport.yml",
    } <= set(provider.get("legacy_files", []))

    rendered = render_wrappers(provider, registry["providers"])
    jobs = yaml.safe_load(rendered[".github/workflows/pipeline.yml"])["jobs"]
    assert "sync-integration" not in jobs
    assert "sync-upstream" not in jobs
    assert "gate" in jobs
    assert "release" in jobs

    catalog = yaml.safe_load(rendered[".github/workflows/catalog.yml"])
    assert catalog["jobs"]["catalog"]["with"] == {
        "folder": "provider",
        "channel": "nightly",
    }
    assert ".github/workflows/sync-to-fork.yml" not in rendered
    assert ".github/workflows/backport.yml" not in rendered

    if domain == "web_kiosk":
        project = tomllib.loads(rendered["pyproject.toml"])
        assert "segno==1.6.6" in project["project"]["dependencies"]


def test_telegram_community_catalog_rendering() -> None:
    """Telegram plugin provider renders community catalog workflows without server sync."""
    from scripts.distribute import render_wrappers

    registry = yaml.safe_load((REPO_ROOT / "providers.yml").read_text())
    provider = next(p for p in registry["providers"] if p["domain"] == "telegram")
    assert provider.get("community_catalog") is True
    assert provider.get("python_version") == "3.14"

    rendered = render_wrappers(provider, registry["providers"])
    catalog = yaml.safe_load(rendered[".github/workflows/catalog.yml"])
    assert catalog["jobs"]["catalog"]["with"] == {
        "folder": "provider",
        "channel": "nightly",
    }
    assert ".github/workflows/sync-to-fork.yml" not in rendered
    assert ".github/workflows/backport.yml" not in rendered

    test_wf = yaml.safe_load(rendered[".github/workflows/test.yml"])
    assert test_wf["jobs"]["test"]["with"]["needs_ffmpeg"] == "false"

    project = tomllib.loads(rendered["pyproject.toml"])
    assert project["project"]["requires-python"] == ">=3.14"
    assert project["project"]["dependencies"] == []


def test_inline_provider_keeps_upstream_sync_docs() -> None:
    """Providers still inlined upstream keep the reverse-sync guidance."""
    from scripts.distribute import render_wrappers

    registry = yaml.safe_load((REPO_ROOT / "providers.yml").read_text())
    provider = next(p for p in registry["providers"] if p["domain"] == "yandex_music")
    rendered = render_wrappers(provider, registry["providers"])

    agents = rendered["AGENTS.md"]
    assert "Reverse-sync (incoming)" in agents
    assert "intended to be inlined" in agents
    assert "## Upstream PR Body Format" in agents
    contributing = rendered["docs-site/src/content/docs/contributing.md"]
    assert "reverse-sync bot" in contributing
    assert "is also inlined" in contributing


def test_yandex_music_distribution_preserves_reviewed_sync_baseline() -> None:
    """All Music sync entrypoints use the reviewed tree and retain the guard."""
    from scripts.distribute import render_wrappers

    registry = yaml.safe_load((REPO_ROOT / "providers.yml").read_text())
    provider = next(p for p in registry["providers"] if p["domain"] == "yandex_music")
    rendered = render_wrappers(provider, registry["providers"])
    pipeline = yaml.safe_load(rendered[".github/workflows/pipeline.yml"])
    manual = yaml.safe_load(rendered[".github/workflows/sync-to-fork.yml"])
    backport = yaml.safe_load(rendered[".github/workflows/backport.yml"])
    for job in (
        pipeline["jobs"]["sync-integration"],
        pipeline["jobs"]["sync-upstream"],
        manual["jobs"]["sync"],
        backport["jobs"]["backport"],
    ):
        assert job["with"]["upstream_guard_baseline"] == (
            "406771ec9138f32954e347f8d4b2fec9ecf51005"
        )
    assert (
        manual[True]["workflow_dispatch"]["inputs"]["ack_upstream_ahead"]["default"]
        is False
    )
    assert all(
        "ack_upstream_ahead" not in pipeline["jobs"][name]["with"]
        for name in ("sync-integration", "sync-upstream")
    )


def test_kion_music_community_catalog_has_no_server_sync() -> None:
    """KION Music Stage-2 migration: community catalog enabled, no server sync or backport."""
    from scripts.distribute import render_wrappers

    registry = yaml.safe_load((REPO_ROOT / "providers.yml").read_text())
    provider = next(p for p in registry["providers"] if p["domain"] == "kion_music")
    assert provider.get("community_catalog") is True
    assert "upstream_guard_baseline" not in provider
    assert {
        ".github/workflows/sync-to-fork.yml",
        ".github/workflows/backport.yml",
    } <= set(provider.get("legacy_files", []))

    rendered = render_wrappers(provider, registry["providers"])
    jobs = yaml.safe_load(rendered[".github/workflows/pipeline.yml"])["jobs"]
    assert "sync-integration" not in jobs
    assert "sync-upstream" not in jobs
    assert "gate" in jobs
    assert "release" in jobs

    catalog = yaml.safe_load(rendered[".github/workflows/catalog.yml"])
    assert catalog["jobs"]["catalog"]["with"] == {
        "folder": "provider",
        "channel": "nightly",
    }
    assert ".github/workflows/sync-to-fork.yml" not in rendered
    assert ".github/workflows/backport.yml" not in rendered


def test_zvuk_music_community_catalog_has_no_server_sync() -> None:
    """Zvuk Music Stage-2 migration: community catalog enabled, no server sync or backport."""
    from scripts.distribute import render_wrappers

    registry = yaml.safe_load((REPO_ROOT / "providers.yml").read_text())
    provider = next(p for p in registry["providers"] if p["domain"] == "zvuk_music")
    assert provider.get("community_catalog") is True
    assert "upstream_guard_baseline" not in provider
    assert {
        ".github/workflows/sync-to-fork.yml",
        ".github/workflows/backport.yml",
    } <= set(provider.get("legacy_files", []))
    assert {
        "sync-to-fork.yml.j2",
        "backport.yml.j2",
    } <= set(provider.get("skip_wrappers", []))

    rendered = render_wrappers(provider, registry["providers"])
    jobs = yaml.safe_load(rendered[".github/workflows/pipeline.yml"])["jobs"]
    assert "sync-integration" not in jobs
    assert "sync-upstream" not in jobs
    assert "gate" in jobs
    assert "release" in jobs

    catalog = yaml.safe_load(rendered[".github/workflows/catalog.yml"])
    assert catalog["jobs"]["catalog"]["with"] == {
        "folder": "provider",
        "channel": "nightly",
    }
    assert ".github/workflows/sync-to-fork.yml" not in rendered
    assert ".github/workflows/backport.yml" not in rendered
    # The provider keeps its custom docs pages across the migration.
    assert "docs-site/src/content/docs/index.md" not in rendered
    assert "docs-site/src/content/docs/development.md" not in rendered
    assert "docs-site/src/content/docs/configuration.md" not in rendered
    assert "docs-site/src/content/docs/known-issues.md" not in rendered
