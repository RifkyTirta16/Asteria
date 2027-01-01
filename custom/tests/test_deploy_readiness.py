"""Deployment readiness tests:
- Alembic upgrade head -> inspect all 18 tables -> downgrade fb01 -> upgrade head
- Production env preflight validator & secret generator
- Database URL normalization for Render/Railway `postgres://` and `postgresql://`
"""

from __future__ import annotations

import base64
import os
import sqlite3
import subprocess
import sys

from custom.scripts.preflight_deploy import generate_production_secrets, validate_production_env
from custom.storage.db import _normalize_database_url, _prepare_async_engine_args


def test_alembic_upgrade_downgrade_roundtrip_creates_all_tables(tmp_path):
    db_path = tmp_path / "alembic_roundtrip.db"
    env = os.environ.copy()
    env["DATABASE_URL"] = f"sqlite+aiosqlite:///{db_path}"

    # Upgrade to head (fb01 -> fb02)
    res_up = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_up.returncode == 0, f"upgrade head failed:\n{res_up.stdout}\n{res_up.stderr}"

    conn = sqlite3.connect(db_path)
    tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    conn.close()

    expected_tables = {
        "telegram_pollers",
        "telegram_links",
        "backtest_jobs",
        "users",
        "refresh_sessions",
        "user_llm_credentials",
        "paper_accounts",
        "paper_positions",
        "closed_trades",
        "copilot_tickets",
        "debate_runs",
        "audit_logs",
        "market_snapshots",
        "orderbook_l2_snapshots",
        "whale_position_snapshots",
        "whale_delta_events",
        "exchange_flow_snapshots",
        "user_watchlists",
        "user_alert_rules",
        "user_alert_events",
        "trade_journals",
    }
    missing = expected_tables - tables
    assert not missing, f"Missing tables after alembic upgrade head: {missing}"

    # Downgrade to fb01 and verify Gelombang 3/4 tables drop cleanly
    res_down = subprocess.run(
        [sys.executable, "-m", "alembic", "downgrade", "fb01"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_down.returncode == 0, f"downgrade fb01 failed:\n{res_down.stdout}\n{res_down.stderr}"

    conn = sqlite3.connect(db_path)
    tables_after_down = {
        row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    }
    conn.close()
    assert {"telegram_links", "telegram_pollers", "backtest_jobs"}.isdisjoint(tables_after_down)
    assert "user_watchlists" not in tables_after_down
    assert "trade_journals" not in tables_after_down
    assert "users" in tables_after_down

    # Re-upgrade to head
    res_up2 = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_up2.returncode == 0, f"re-upgrade head failed:\n{res_up2.stdout}\n{res_up2.stderr}"


def test_preflight_validator_and_url_normalization():
    assert _normalize_database_url("postgres://u:p@h:5432/db") == "postgresql+asyncpg://u:p@h:5432/db"
    assert _normalize_database_url("postgresql://u:p@h:5432/db") == "postgresql+asyncpg://u:p@h:5432/db"

    gen = generate_production_secrets()
    assert len(base64.b64decode(gen["ASTERIA_MASTER_KEY"])) == 32
    assert len(gen["API_JWT_SECRET"]) == 64

    good_env = {
        "ASTERIA_MASTER_KEY": gen["ASTERIA_MASTER_KEY"],
        "API_JWT_SECRET": gen["API_JWT_SECRET"],
        "DATABASE_URL": "postgres://asteria:pass@db.internal:5432/asteria",
        "CORS_ORIGINS": "https://asteria.vercel.app",
        "COOKIE_SECURE": "true",
        "PAPER_TRADING_ONLY": "True",
        "LIVE_EXECUTION_HARD_DISABLED": "True",
    }
    assert validate_production_env(good_env) == []

    tg_good = dict(good_env, ASTERIA_TELEGRAM_BOT_ID="123456789", ASTERIA_TELEGRAM_BOT_TOKEN="123456789:secret")
    assert validate_production_env(tg_good) == []

    tg_bad_id = dict(good_env, ASTERIA_TELEGRAM_BOT_ID="not-digits")
    assert any("digits only" in err for err in validate_production_env(tg_bad_id))

    secret_val = "SuperSecretTokenValue"
    tg_mismatch = dict(
        good_env,
        ASTERIA_TELEGRAM_BOT_ID="111111",
        ASTERIA_TELEGRAM_BOT_TOKEN=f"222222:{secret_val}",
    )
    mismatch_errs = validate_production_env(tg_mismatch)
    assert any("does not match" in err for err in mismatch_errs)
    assert all(secret_val not in err for err in mismatch_errs)

    bad_env = {
        "ASTERIA_MASTER_KEY": "not-base64",
        "API_JWT_SECRET": "dev-short",
        "DATABASE_URL": "sqlite+aiosqlite:///./local.db",
        "CORS_ORIGINS": "*",
        "COOKIE_SECURE": "false",
        "PAPER_TRADING_ONLY": "false",
        "LIVE_EXECUTION_HARD_DISABLED": "false",
    }
    errs = validate_production_env(bad_env)
    assert len(errs) >= 6


def test_neon_postgres_asyncpg_url_preparation():
    neon_url = (
        "postgresql://neondb_owner:pass123@ep-cool-pooler.us-east-1.aws.neon.tech/neondb"
        "?sslmode=require&channel_binding=require"
    )
    clean_url, kwargs = _prepare_async_engine_args(neon_url)
    assert clean_url.startswith("postgresql+asyncpg://")
    assert "sslmode" not in clean_url
    assert "channel_binding" not in clean_url
    assert "ssl" in kwargs["connect_args"]
    assert kwargs["connect_args"]["statement_cache_size"] == 0


def test_serverless_pg_additive_ddl_covers_fb04_and_fb06_columns():
    from custom.api.services.serverless import SERVERLESS_PG_ADDITIVE_DDL

    joined = "\n".join(SERVERLESS_PG_ADDITIVE_DDL)
    for required in (
        "ai_requires_opinion",
        "ai_budget_version",
        "ai_retention_days",
        "advisor_provider",
        "regime",
        "factors_json",
        "ai_usage_id",
        "ix_automation_decisions_lookup",
        "risk_day_utc",
        "day_start_equity",
        "last_funding_at",
        "funding_usd",
        "automation_decision_id",
        "entry_fee_usd",
    ):
        assert required in joined, f"Missing additive DDL coverage for {required}"
    for stmt in SERVERLESS_PG_ADDITIVE_DDL:
        assert "IF NOT EXISTS" in stmt


def _extract_compose_services(compose_text: str) -> dict[str, str]:
    """Parse top-level Compose service blocks using stdlib only (no PyYAML required in CI)."""
    services: dict[str, str] = {}
    in_services = False
    current_name: str | None = None
    buf: list[str] = []

    def _flush() -> None:
        if current_name is not None:
            services[current_name] = "\n".join(buf)

    for line in compose_text.splitlines():
        if not in_services:
            if line.strip() == "services:":
                in_services = True
            continue
        if line and not line[0].isspace():
            _flush()
            break
        if line.startswith("  ") and not line.startswith("    ") and line.strip().endswith(":"):
            _flush()
            current_name = line.strip()[:-1]
            buf = []
        elif current_name is not None:
            buf.append(line)
    else:
        _flush()
    return services


def test_docker_compose_prod_24h_hardening():
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    prod_text = (root / "docker-compose.prod.yml").read_text(encoding="utf-8")
    dev_text = (root / "docker-compose.yml").read_text(encoding="utf-8")

    assert "x-logging: &default-logging" in prod_text
    assert "driver: json-file" in prod_text
    assert 'max-size: "10m"' in prod_text
    assert 'max-file: "5"' in prod_text

    prod_services = _extract_compose_services(prod_text)
    dev_services = _extract_compose_services(dev_text)

    for name in ("postgres", "redis", "backend", "ingestor", "automation", "telegram", "frontend"):
        block = prod_services[name]
        assert "restart: unless-stopped" in block, f"{name} missing restart policy"
        assert "logging: *default-logging" in block, f"{name} missing json-file logging"

    for name in ("backend", "ingestor", "automation", "telegram"):
        assert "stop_grace_period: 30s" in prod_services[name]
        assert "stop_grace_period: 30s" in dev_services[name]

    for services in (prod_services, dev_services):
        assert "SNAPSHOT_PRUNE_EVERY_CYCLES=" in services["ingestor"]


def test_vps_deploy_kit_files_are_valid():
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    caddy = (root / "deploy" / "Caddyfile").read_text(encoding="utf-8")
    assert "{$ASTERIA_DOMAIN}" in caddy
    assert "-Server" in caddy
    assert "Strict-Transport-Security" in caddy
    assert "/api/v1/ws/*" in caddy
    assert "/healthz" in caddy
    assert "/readyz" in caddy
    assert "reverse_proxy 127.0.0.1:8000" in caddy
    assert "reverse_proxy 127.0.0.1:3000" in caddy

    unit = (root / "deploy" / "asteria-compose.service").read_text(encoding="utf-8")
    assert "docker-compose.prod.yml" in unit
    assert "docker.service" in unit
    assert "RemainAfterExit=yes" in unit

    backup_script = root / "deploy" / "backup_postgres.sh"
    script_text = backup_script.read_text(encoding="utf-8")
    assert "umask 077" in script_text
    assert "pg_restore --list" in script_text
    assert "PGPASSWORD=" not in script_text

    res = subprocess.run(["bash", "-n", str(backup_script)], capture_output=True, text=True, check=False)
    assert res.returncode == 0, res.stderr


def test_postgres_rotation_preserves_manual_archives_and_handles_spaces(tmp_path):
    from pathlib import Path

    script = Path(__file__).resolve().parents[2] / "deploy" / "backup_postgres.sh"
    docker = tmp_path / "docker"
    docker.write_text(
        '#!/usr/bin/env bash\n'
        'if [[ "$*" == *pg_dump* ]]; then echo example; exit 0; fi\n'
        '[[ "$*" == *"pg_restore --list"* ]] && grep -qx example && [[ "$FAIL" != yes ]]\n'
    )
    docker.chmod(0o700)
    out = tmp_path / "backup folder"
    out.mkdir()
    old = out / "asteria-pg-20000101T000000Z.dump"
    manual = out / "asteria-pg-my-archive.dump"
    for file in (manual, old):
        file.write_text("existing")

    def run(keep, fail="no"):
        env = {"BACKUP_DIR": str(out), "KEEP_COUNT": keep, "FAIL": fail,
               "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}"}
        return subprocess.run(["bash", str(script)], env=env, capture_output=True, check=False)

    for keep in ("0", "-1", "1+1", "invalid"):
        assert run(keep).returncode == 2
    assert run("1", "yes").returncode != 0
    assert set(out.iterdir()) == {old, manual}
    assert run("1").returncode == 0
    assert not old.exists()
    assert manual.read_text() == "existing"
    assert len(list(out.iterdir())) == 2
