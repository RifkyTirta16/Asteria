"""Online SQLite backup, integrity verification, and rotation CLI for Asteria."""

from __future__ import annotations

import argparse
from contextlib import closing
from datetime import datetime, timezone
import os
from pathlib import Path
import re
import sqlite3


def verify_sqlite_backup(path: Path) -> bool:
    """Validate an existing SQLite database file read-only with PRAGMA quick_check."""
    if not path.is_file() or path.stat().st_size == 0:
        return False
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            row = db.execute("PRAGMA quick_check").fetchone()
            return row == ("ok",)
    except sqlite3.Error:
        return False


def backup_sqlite(
    db_path: Path,
    out_dir: Path,
    *,
    keep: int = 14,
) -> tuple[Path, list[Path]]:
    """Create a validated 0o600 online backup safe with active WAL writers and rotate old copies."""
    if not db_path.is_file():
        raise FileNotFoundError(f"Database SQLite tidak ditemukan: {db_path}")

    out_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(out_dir, 0o700)

    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    backup_path = out_dir / f"{db_path.stem}-{timestamp}.db"
    fd = os.open(backup_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    os.close(fd)

    try:
        with closing(sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True)) as source:
            with closing(sqlite3.connect(backup_path)) as target:
                source.backup(target)
                check = target.execute("PRAGMA quick_check").fetchone()
                if check != ("ok",):
                    raise RuntimeError("Validasi integritas backup SQLite gagal (PRAGMA quick_check).")
    except Exception:
        if backup_path.exists():
            backup_path.unlink()
        raise

    safe_keep = max(1, int(keep))
    archive_name = re.compile(rf"{re.escape(db_path.stem)}-[0-9]{{8}}T[0-9]{{12}}Z\.db")
    candidates = sorted(
        (p for p in out_dir.iterdir() if archive_name.fullmatch(p.name)
         and p.name < backup_path.name and not p.is_symlink() and p.is_file()),
        key=lambda p: p.name,
        reverse=True,
    )
    removed: list[Path] = []
    for stale in candidates[safe_keep - 1:]:
        stale.unlink()
        removed.append(stale)
    return backup_path, removed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db-path", type=Path, default=Path("data/asteria_storage.db"))
    parser.add_argument("--out-dir", type=Path, default=Path("data/backups"))
    parser.add_argument("--keep", type=int, default=14)
    parser.add_argument("--verify-only", type=Path, default=None)
    args = parser.parse_args(argv)

    if args.verify_only is not None:
        ok = verify_sqlite_backup(args.verify_only)
        if ok:
            print(f"BACKUP_OK: {args.verify_only.name}")
            return 0
        print(f"BACKUP_INVALID: {args.verify_only.name}")
        return 1

    try:
        backup_path, removed = backup_sqlite(args.db_path, args.out_dir, keep=args.keep)
    except Exception as exc:
        print(f"BACKUP_FAILED: {type(exc).__name__}")
        return 1

    print(
        f"BACKUP_CREATED: {backup_path.name} "
        f"({backup_path.stat().st_size} B, rotated={len(removed)})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
