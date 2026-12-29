"""Production deployment preflight validator & cryptographically random secret generator.

Usage:
  .venv/bin/python -m custom.scripts.preflight_deploy --generate-secrets
  .venv/bin/python -m custom.scripts.preflight_deploy --check
"""

from __future__ import annotations

import argparse
import base64
import os
import secrets
from typing import Mapping

from custom.engine.copilot import LIVE_EXECUTION_HARD_DISABLED, PAPER_COPILOT_ONLY
from custom.engine.paper_trader import PAPER_TRADING_ONLY
from custom.storage.db import _normalize_database_url


def generate_production_secrets() -> dict[str, str]:
    """Generate fresh cryptographically secure production secrets (never persisted to disk)."""
    return {
        "ASTERIA_MASTER_KEY": base64.b64encode(secrets.token_bytes(32)).decode("ascii"),
        "API_JWT_SECRET": secrets.token_hex(32),
        "PG_PASSWORD": secrets.token_urlsafe(24),
    }


def validate_production_env(env: Mapping[str, str]) -> list[str]:
    """Validate mandatory production environment variables and safety invariants.

    Returns a list of error strings (empty list means production-ready).
    """
    errors: list[str] = []

    if PAPER_TRADING_ONLY is not True:
        errors.append("Code invariant violation: PAPER_TRADING_ONLY must be True.")
    if PAPER_COPILOT_ONLY is not True:
        errors.append("Code invariant violation: PAPER_COPILOT_ONLY must be True.")
    if LIVE_EXECUTION_HARD_DISABLED is not True:
        errors.append("Code invariant violation: LIVE_EXECUTION_HARD_DISABLED must be True.")

    env_paper = env.get("PAPER_TRADING_ONLY", "True").strip().lower()
    if env_paper not in ("true", "1", "yes"):
        errors.append("ENV PAPER_TRADING_ONLY must be True in public production.")

    env_live_disabled = env.get("LIVE_EXECUTION_HARD_DISABLED", "True").strip().lower()
    if env_live_disabled not in ("true", "1", "yes"):
        errors.append("ENV LIVE_EXECUTION_HARD_DISABLED must be True in public production.")

    master_key = env.get("ASTERIA_MASTER_KEY", "").strip()
    if not master_key:
        errors.append("Missing ASTERIA_MASTER_KEY (must be base64-encoded 32 random bytes).")
    else:
        try:
            raw_key = base64.b64decode(master_key, validate=True)
            if len(raw_key) != 32:
                errors.append(f"ASTERIA_MASTER_KEY must decode to 32 bytes (got {len(raw_key)} bytes).")
        except (ValueError, TypeError) as exc:
            errors.append(f"ASTERIA_MASTER_KEY is not valid base64: {exc}")

    jwt_secret = env.get("API_JWT_SECRET", "").strip()
    if len(jwt_secret) < 32:
        errors.append("API_JWT_SECRET must be at least 32 characters.")
    elif "dev" in jwt_secret.lower() or "change-me" in jwt_secret.lower():
        errors.append("API_JWT_SECRET appears to be a placeholder; generate a random secret.")

    db_url = env.get("DATABASE_URL", "").strip()
    if not db_url:
        errors.append("Missing DATABASE_URL (expected PostgreSQL URL in production).")
    else:
        normalized = _normalize_database_url(db_url)
        if not normalized.startswith("postgresql+asyncpg://"):
            errors.append(
                f"Production DATABASE_URL should target PostgreSQL (normalized={normalized[:24]}...)."
            )

    cors = env.get("CORS_ORIGINS", "").strip()
    if not cors:
        errors.append("Missing CORS_ORIGINS (set to your exact frontend HTTPS origin, e.g. https://asteria.vercel.app).")
    elif "*" in cors:
        errors.append("CORS_ORIGINS must not contain wildcard '*' when credentialed cookies are used.")

    cookie_secure = env.get("COOKIE_SECURE", "true").strip().lower()
    if cookie_secure not in ("true", "1", "yes"):
        errors.append("COOKIE_SECURE must be 'true' in HTTPS public production.")

    bot_id = env.get("ASTERIA_TELEGRAM_BOT_ID", "").strip()
    bot_token = env.get("ASTERIA_TELEGRAM_BOT_TOKEN", "").strip()
    if bot_id and not bot_id.isdigit():
        errors.append("ASTERIA_TELEGRAM_BOT_ID must contain digits only.")
    if bot_token:
        prefix, sep, suffix = bot_token.partition(":")
        if not sep or not prefix.isdigit() or not suffix.strip():
            errors.append(
                "ASTERIA_TELEGRAM_BOT_TOKEN has invalid format (expected <numeric_bot_id>:<secret>)."
            )
        elif not bot_id:
            errors.append("ASTERIA_TELEGRAM_BOT_ID is required when ASTERIA_TELEGRAM_BOT_TOKEN is set.")
        elif prefix != bot_id:
            errors.append(
                "ASTERIA_TELEGRAM_BOT_TOKEN numeric prefix does not match ASTERIA_TELEGRAM_BOT_ID."
            )

    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Asteria production deploy preflight & secret generator")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument(
        "--generate-secrets",
        action="store_true",
        help="Generate fresh ASTERIA_MASTER_KEY, API_JWT_SECRET, and PG_PASSWORD.",
    )
    group.add_argument(
        "--check",
        action="store_true",
        help="Validate current environment variables for HTTPS public production readiness.",
    )
    args = parser.parse_args(argv)

    if args.generate_secrets:
        vals = generate_production_secrets()
        print("# Copy into Render / Railway / VPS production environment (NEVER commit to git):")
        for k, v in vals.items():
            print(f"{k}={v}")
        return 0

    errors = validate_production_env(os.environ)
    if errors:
        print("PRODUCTION PREFLIGHT FAILED:")
        for err in errors:
            print(f"  - {err}")
        return 1
    print("PRODUCTION PREFLIGHT PASSED (PAPER_TRADING_ONLY=True, LIVE_EXECUTION_HARD_DISABLED=True).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
