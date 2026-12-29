"""Upgrade the local SQLite ledger before starting any writers."""

from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
import tempfile
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy.engine import make_url

from custom.storage.db import get_database_url

ROOT = Path(__file__).resolve().parents[2]


def _alembic(path: Path, *args: str) -> None:
    env = dict(os.environ, DATABASE_URL="sqlite+aiosqlite:///" + str(path.resolve()))
    for key in ("DATABASE_URL_UNPOOLED", "POSTGRES_URL_NON_POOLING"):
        env.pop(key, None)
    subprocess.run([sys.executable, "-m", "alembic", *args], cwd=ROOT, env=env, check=True)


def _layout(db: sqlite3.Connection) -> dict:
    """Match columns, key relationships, uniqueness and ordered index columns."""
    layout = {}
    for (table,) in db.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' AND name!='alembic_version'"
    ):
        columns = {
            (r[1], r[2].upper(), r[3], r[5])
            for r in db.execute("SELECT * FROM pragma_table_info(?)", (table,))
        }
        keys = {r[2:] for r in db.execute("SELECT * FROM pragma_foreign_key_list(?)", (table,))}
        indexes = {
            (r[2], r[4], tuple(db.execute("SELECT name FROM pragma_index_info(?) ORDER BY seqno", (r[1],))))
            for r in db.execute("SELECT * FROM pragma_index_list(?)", (table,))
        }
        layout[table] = (columns, keys, indexes)
    return layout


def upgrade_local(path: Path, backups: Path) -> Path | None:
    """Run offline with all SQLite writers stopped. Never stamp unrecognized schemas."""
    if not path.exists() or path.stat().st_size == 0:
        _alembic(path, "upgrade", "head")
        return None
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    scripts = ScriptDirectory.from_config(Config(str(ROOT / "alembic.ini")))
    with closing(sqlite3.connect(path)) as db:
        versioned = db.execute("SELECT 1 FROM sqlite_master WHERE name='alembic_version'").fetchone()
        versions = db.execute("SELECT version_num FROM alembic_version").fetchall() if versioned else []
        if len(versions) > 1:
            raise RuntimeError("Multiple SQLite migration heads. Review before starting Asteria.")
        current = versions[0][0] if versions else None
        if current == scripts.get_current_head():
            return None
        layout = _layout(db)
        repair = None
        if layout and (current is None or (current == "fb01" and "user_watchlists" in layout)):
            with tempfile.TemporaryDirectory() as tmp:
                ref = Path(tmp) / "reference.db"
                for rev in ("fb01", "fb02", "fb03", "fb04", "fb05", "fb06", "fb07", "fb08"):
                    _alembic(ref, "upgrade", rev)
                    with closing(sqlite3.connect(ref)) as reference:
                        if _layout(reference) == layout:
                            repair = rev
                            break
            if repair is None:
                raise RuntimeError("Unknown SQLite schema. Review migrations before starting Asteria.")
        backups.mkdir(mode=0o700, parents=True, exist_ok=True)
        backup = backups / f"{path.stem}-{datetime.now(timezone.utc):%Y%m%dT%H%M%S%fZ}.db"
        backup.touch(mode=0o600, exist_ok=False)
        with closing(sqlite3.connect(backup)) as target:
            db.backup(target)
            if target.execute("PRAGMA quick_check").fetchone() != ("ok",):
                raise RuntimeError("SQLite backup validation failed.")
    if repair:
        _alembic(path, "stamp", repair)
    _alembic(path, "upgrade", "head")
    return backup


def main() -> None:
    url = make_url(get_database_url())
    if url.get_backend_name() == "sqlite" and url.database and url.database != ":memory:":
        backup = upgrade_local(Path(url.database), ROOT / "data" / "backups")
        if backup:
            print(f"SQLite backup: {backup}", flush=True)


if __name__ == "__main__":
    main()
