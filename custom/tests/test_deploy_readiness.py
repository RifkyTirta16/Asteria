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
    assert {"telegram_links", "telegram_pollers"}.isdisjoint(tables_after_down)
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
