"""Guards the monorepo layout from BUILD_SPEC section 4 so later phases land in the right place."""

from __future__ import annotations

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[3]

REQUIRED = [
    "README.md",
    "CLAUDE.md",
    ".env.example",
    "docker-compose.yml",
    "Makefile",
    "BUILD_SPEC.md",
    "docs/ARCHITECTURE.md",
    "docs/DECISIONS.md",
    "docs/PROGRESS.md",
    "docs/HUMAN_TODO.md",
    "docs/RUNBOOK.md",
    "docs/DEPLOYMENT.md",
    "docs/LIMITATIONS.md",
    "docs/TIER3_DESIGN.md",
    "backend/app/main_api.py",
    "backend/app/main_worker.py",
    "backend/app/settings.py",
    "backend/app/core",
    "backend/app/agent",
    "backend/app/channels/voice/retell",
    "backend/app/integrations/fakes",
    "backend/app/workers",
    "backend/migrations",
    "backend/packs/garage_doors/v1.yaml",
    "frontend/apps/web",
    "frontend/packages/widget",
    "frontend/packages/api-client",
    "infra/terraform/modules",
    "infra/terraform/envs/staging",
    "infra/terraform/envs/production",
    "infra/docker/api.Dockerfile",
    "infra/docker/worker.Dockerfile",
    "infra/docker/web.Dockerfile",
    ".github/workflows/ci.yml",
    ".github/workflows/deploy-staging.yml",
    ".github/workflows/deploy-prod.yml",
    ".github/workflows/nightly-evals.yml",
]


def test_required_paths_exist():
    missing = [p for p in REQUIRED if not (ROOT / p).exists()]
    assert not missing, missing


def test_no_twilio_in_product_code():
    """Decision D2: Retell only. The prototype folder is reference material and excluded."""
    offenders = [
        str(p.relative_to(ROOT))
        for base in ("backend/app", "frontend/apps", "frontend/packages", "infra")
        for p in (ROOT / base).rglob("*")
        if p.is_file()
        and "node_modules" not in p.parts
        and ".next" not in p.parts
        and "twilio" in p.read_text(errors="ignore").lower()
    ]
    assert not offenders, offenders


def test_garage_pack_is_valid_yaml():
    data = yaml.safe_load((ROOT / "backend/packs/garage_doors/v1.yaml").read_text())
    assert isinstance(data, dict) and data
