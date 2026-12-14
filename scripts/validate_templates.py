#!/usr/bin/env python3
"""Validate that all Jinja2 wrapper templates render without errors.

Checks:
- No Jinja2 syntax errors
- Rendered output ends with exactly one trailing newline (no double-newline at EOF)
"""

from __future__ import annotations

import sys
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    from _wrapper_env import make_env
    from jinja2 import TemplateSyntaxError
except ImportError:
    print("ERROR: jinja2 not installed. Run: pip install jinja2", file=sys.stderr)
    sys.exit(1)

REPO_ROOT = Path(__file__).parent.parent
WRAPPERS_DIR = REPO_ROOT / "wrappers"
PROVIDERS_FILE = REPO_ROOT / "providers.yml"


def main() -> int:
    registry = yaml.safe_load(PROVIDERS_FILE.read_text())
    providers = registry.get("providers", [])

    # Use the first fully-specified provider as render context
    base = next((p for p in providers if p.get("manifest_path")), providers[0])
    repo_name = base["repo"].split("/", 1)[1] if "/" in base["repo"] else base["repo"]
    context = {
        "domain": base["domain"],
        "display_name": base.get("display_name", ""),
        "manifest_path": base.get("manifest_path", ""),
        "provider_path": base.get("provider_path", ""),
        "provider_type": base.get("provider_type", ""),
        "locale": base.get("locale", "en"),
        "repo": base["repo"],
        "default_branch": base["default_branch"],
        "service_url": base.get("service_url", ""),
        "auth_method": base.get("auth_method", ""),
        "max_quality": base.get("max_quality", ""),
        "features": base.get("features", []),
        "codespell_ignore_words": base.get("codespell_ignore_words", ""),
        "python_version": base.get("python_version", "3.12"),
        "test_needs_ffmpeg": base.get("test_needs_ffmpeg"),
        "ma_source_overlay": base.get("ma_source_overlay", False),
        "community_catalog": base.get("community_catalog", False),
        "upstream_guard_baseline": base.get("upstream_guard_baseline", ""),
        "upstream_exclude_version": base.get("upstream_exclude_version", False),
        "github_description": base.get("github_description", ""),
        "github_topics": base.get("github_topics", []),
        "github_homepage": base.get(
            "github_homepage", f"https://trudenboy.github.io/{repo_name}/"
        ),
        "related_providers": base.get("related_providers", []),
        "all_providers": [
            p for p in providers if p.get("provider_type") != "server_fork"
        ],
    }

    env = make_env()

    templates = sorted(WRAPPERS_DIR.rglob("*.j2"))
    errors: list[str] = []

    for tpl_path in templates:
        rel = tpl_path.relative_to(WRAPPERS_DIR).as_posix()
        try:
            out = env.get_template(rel).render(**context)
        except TemplateSyntaxError as e:
            errors.append(f"{rel}: Jinja2 syntax error — {e}")
            continue
        except Exception as e:
            errors.append(f"{rel}: render error — {e}")
            continue

        if not out.endswith("\n"):
            errors.append(f"{rel}: missing trailing newline")
        elif out.endswith("\n\n"):
            errors.append(
                f"{rel}: trailing blank line (ends with \\n\\n) — use {{%- endraw %}} to strip it"
            )

    if errors:
        for err in errors:
            print(f"ERROR: {err}", file=sys.stderr)
        return 1

    print(f"validate-templates: {len(templates)} templates OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
