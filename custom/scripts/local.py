"""Start Asteria's four local services and stop them together with Ctrl+C."""

import base64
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


def main() -> None:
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
                raise SystemExit(f"Port {port} tidak tersedia. Hentikan layanan lama terlebih dahulu.") from exc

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
    os.environ.update(COOKIE_SECURE="false", CORS_ORIGINS=f"http://localhost:{web_port},http://127.0.0.1:{web_port}")
    children = []

    def start(args: list[str], **kwargs) -> None:
        children.append(subprocess.Popen(args, **kwargs))

    def interrupt(*_args) -> None:
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, interrupt)
    try:
        start([sys.executable, "-m", "uvicorn", "custom.api.main:app", "--host", "127.0.0.1", "--port", str(api_port)])
        for _ in range(120):
            if children[0].poll() is not None:
                raise SystemExit("API gagal dimulai.")
            try:
                with urlopen(api + "/readyz", timeout=1) as response:
                    if response.status == 200:
                        break
            except URLError:
                time.sleep(0.5)
        else:
            raise SystemExit("API belum siap.")
        start([sys.executable, "-m", "custom.workers.market_ingestor"])
        start([sys.executable, "-m", "custom.workers.automation_runner"])
        # Keep backend secrets out of the frontend's environment.
        web_env = {k: os.environ[k] for k in ("PATH", "HOME", "TMPDIR", "LANG", "TERM") if k in os.environ}
        web_env.update(BACKEND_INTERNAL_URL=api, NEXT_PUBLIC_API_URL="", NEXT_PUBLIC_WS_URL=f"ws://127.0.0.1:{api_port}")
        start(["node", "node_modules/next/dist/bin/next", "dev", "--webpack", "-H", "127.0.0.1", "-p", str(web_port)],
              cwd=ROOT / "web", env=web_env)
        print(f"Asteria lokal di http://127.0.0.1:{web_port}/terminal", flush=True)
        while all(child.poll() is None for child in children):
            time.sleep(1)
        raise SystemExit("Salah satu layanan berhenti. Lihat log di atas.")
    except KeyboardInterrupt:
        print("Menghentikan Asteria lokal…")
    finally:
        for child in reversed(children):
            if child.poll() is None:
                child.terminate()
        for child in children:
            try:
                child.wait(timeout=10)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()


if __name__ == "__main__":
    main()
