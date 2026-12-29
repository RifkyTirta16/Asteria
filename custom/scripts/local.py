"""Start Asteria's local services and stop them together with Ctrl+C."""

from __future__ import annotations

import argparse
import base64
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import secrets
import signal
import socket
import subprocess
import sys
import time
from urllib.error import URLError
from urllib.request import urlopen

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_INCIDENT_LOG = ROOT / "runtime" / "soak_incidents.jsonl"


@dataclass(frozen=True)
class SupervisorPolicy:
    """Bounded exponential backoff and crash-loop circuit breaker for local workers."""

    base_backoff_seconds: float = 2.0
    max_backoff_seconds: float = 60.0
    max_restarts: int = 10
    window_seconds: float = 600.0

    def next_backoff_seconds(self, failures: int) -> float:
        step = max(0, int(failures) - 1)
        return min(self.max_backoff_seconds, self.base_backoff_seconds * (2 ** step))

    def should_abort(self, restart_timestamps: list[float], now_mono: float) -> bool:
        cutoff = now_mono - self.window_seconds
        recent = [ts for ts in restart_timestamps if ts >= cutoff]
        return len(recent) >= self.max_restarts


def record_incident(
    log_path: Path,
    *,
    service: str,
    event: str,
    exit_code: int | None = None,
    backoff_seconds: float | None = None,
    at_utc: datetime | None = None,
) -> dict[str, object]:
    """Append a sanitized operational event to JSONL without any secrets or env values."""
    entry: dict[str, object] = {
        "timestamp_utc": (at_utc or datetime.now(timezone.utc)).isoformat(),
        "service": str(service),
        "event": str(event),
        "exit_code": exit_code,
        "backoff_seconds": backoff_seconds,
    }
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with open(log_path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, sort_keys=True) + "\n")
    return entry


def _wait_ready(api_url: str, proc: subprocess.Popen[bytes], attempts: int = 120) -> bool:
    for _ in range(attempts):
        if proc.poll() is not None:
            return False
        try:
            with urlopen(api_url + "/readyz", timeout=1) as response:
                if response.status == 200:
                    return True
        except URLError:
            time.sleep(0.5)
    return False


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--supervise",
        action="store_true",
        help="Restart crashed local services with exponential backoff and log incidents to JSONL.",
    )
    parser.add_argument(
        "--with-telegram",
        action="store_true",
        help="Also run custom.workers.telegram_monitor when bot ID & token exist in env.",
    )
    parser.add_argument(
        "--incident-log",
        type=Path,
        default=DEFAULT_INCIDENT_LOG,
        help="Path to JSONL incident log used with --supervise.",
    )
    return parser


def main(argv: list[str] | None = None) -> None:
    args = _build_parser().parse_args(argv)
    os.chdir(ROOT)
    load_dotenv(ROOT / ".env")
    web_port = int(os.getenv("ASTERIA_WEB_PORT", "3000"))
    api_port = int(os.getenv("ASTERIA_API_PORT", "8000"))
    for port in (web_port, api_port):
        with socket.socket() as check:
            check.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                check.bind(("127.0.0.1", port))
            except OSError as exc:
                raise SystemExit(
                    f"Port {port} tidak tersedia. Hentikan layanan lama terlebih dahulu."
                ) from exc

    if not (ROOT / "web/node_modules/next/dist/bin/next").is_file():
        raise SystemExit("Jalankan npm ci di web/ terlebih dahulu.")
    env_file = ROOT / "data" / "local.env"
    if not env_file.exists():
        env_file.parent.mkdir(exist_ok=True)
        key = base64.b64encode(secrets.token_bytes(32)).decode()
        with open(env_file, "x", opener=lambda path, flags: os.open(path, flags, 0o600)) as f:
            f.write(f"ASTERIA_MASTER_KEY={key}\nAPI_JWT_SECRET={secrets.token_hex(32)}\n")
    load_dotenv(env_file)
    os.environ.setdefault("REDIS_URL", "")
    from custom.scripts.local_schema import main as migrate_sqlite

    migrate_sqlite()
    api = f"http://127.0.0.1:{api_port}"
    os.environ.update(
        COOKIE_SECURE="false",
        CORS_ORIGINS=f"http://localhost:{web_port},http://127.0.0.1:{web_port}",
    )

    # Keep backend secrets out of the frontend's environment.
    web_env = {k: os.environ[k] for k in ("PATH", "HOME", "TMPDIR", "LANG", "TERM") if k in os.environ}
    web_env.update(
        BACKEND_INTERNAL_URL=api,
        NEXT_PUBLIC_API_URL="",
        NEXT_PUBLIC_WS_URL=f"ws://127.0.0.1:{api_port}",
    )

    service_specs: list[tuple[str, list[str], dict[str, object]]] = [
        (
            "api",
            [sys.executable, "-m", "uvicorn", "custom.api.main:app", "--host", "127.0.0.1", "--port", str(api_port)],
            {},
        ),
        ("ingestor", [sys.executable, "-m", "custom.workers.market_ingestor"], {}),
        ("automation", [sys.executable, "-m", "custom.workers.automation_runner"], {}),
        (
            "web",
            [
                "node",
                "node_modules/next/dist/bin/next",
                "dev",
                "--webpack",
                "-H",
                "127.0.0.1",
                "-p",
                str(web_port),
            ],
            {"cwd": ROOT / "web", "env": web_env},
        ),
    ]

    if args.with_telegram:
        bot_id = os.getenv("ASTERIA_TELEGRAM_BOT_ID", "").strip()
        bot_token = os.getenv("ASTERIA_TELEGRAM_BOT_TOKEN", "").strip()
        if bot_id and bot_token and bot_token.partition(":")[0] == bot_id:
            service_specs.append(("telegram", [sys.executable, "-m", "custom.workers.telegram_monitor"], {}))
        else:
            print(
                "Catatan: --with-telegram dilewati karena ASTERIA_TELEGRAM_BOT_ID/"
                "ASTERIA_TELEGRAM_BOT_TOKEN belum lengkap atau tidak cocok.",
                flush=True,
            )

    procs: dict[str, subprocess.Popen[bytes]] = {}
    policy = SupervisorPolicy()
    failures: dict[str, int] = {name: 0 for name, _, _ in service_specs}
    restart_history: dict[str, list[float]] = {name: [] for name, _, _ in service_specs}
    restart_at: dict[str, float] = {}
    spec_map = {name: (cmd, kwargs) for name, cmd, kwargs in service_specs}

    def start_service(name: str) -> subprocess.Popen[bytes]:
        cmd, kwargs = spec_map[name]
        proc = subprocess.Popen(cmd, **kwargs)
        procs[name] = proc
        return proc

    def interrupt(*_args) -> None:
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, interrupt)
    try:
        api_proc = start_service("api")
        if not _wait_ready(api, api_proc):
            raise SystemExit("API gagal dimulai atau belum siap.")
        for name, _, _ in service_specs:
            if name != "api":
                start_service(name)
        if args.supervise:
            for name, _, _ in service_specs:
                record_incident(args.incident_log, service=name, event="started")
        print(
            f"Asteria lokal di http://127.0.0.1:{web_port}/terminal"
            + (" (mode supervisor aktif)" if args.supervise else ""),
            flush=True,
        )
        while True:
            time.sleep(1)
            now_mono = time.monotonic()
            for name, _, _ in service_specs:
                proc = procs.get(name)
                if proc is not None:
                    code = proc.poll()
                    if code is None:
                        continue
                    if not args.supervise:
                        raise SystemExit("Salah satu layanan berhenti. Lihat log di atas.")
                    failures[name] += 1
                    history = [ts for ts in restart_history[name] if ts >= now_mono - policy.window_seconds]
                    restart_history[name] = history
                    if policy.should_abort(history, now_mono):
                        record_incident(
                            args.incident_log,
                            service=name,
                            event="crash_loop_abort",
                            exit_code=code,
                        )
                        raise SystemExit(
                            f"Layanan {name} mengalami crash-loop "
                            f"(>={policy.max_restarts} restart dalam {int(policy.window_seconds)}d)."
                        )
                    backoff = policy.next_backoff_seconds(failures[name])
                    restart_at[name] = now_mono + backoff
                    procs.pop(name, None)
                    record_incident(
                        args.incident_log,
                        service=name,
                        event="crashed",
                        exit_code=code,
                        backoff_seconds=backoff,
                    )
                    print(
                        f"[supervisor] {name} berhenti (code={code}); restart dalam {backoff:.0f} dtk",
                        flush=True,
                    )
                elif name in restart_at and now_mono >= restart_at[name]:
                    restart_at.pop(name, None)
                    restarted = start_service(name)
                    restart_history[name].append(now_mono)
                    if name == "api":
                        _wait_ready(api, restarted, attempts=60)
                    record_incident(args.incident_log, service=name, event="restarted")
                    print(f"[supervisor] {name} dijalankan ulang.", flush=True)
    except KeyboardInterrupt:
        print("Menghentikan Asteria lokal…")
        if args.supervise:
            record_incident(args.incident_log, service="supervisor", event="shutdown")
    finally:
        for name, _, _ in reversed(service_specs):
            child = procs.get(name)
            if child is not None and child.poll() is None:
                child.terminate()
        for name, _, _ in service_specs:
            child = procs.get(name)
            if child is None:
                continue
            try:
                child.wait(timeout=10)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()


if __name__ == "__main__":
    main()
