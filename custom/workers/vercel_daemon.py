"""Keep Telegram independent of an optional, time-limited observer in the same instance."""

import asyncio
import os
import sys

from custom.logging import configure_logging, get_logger
from custom.workers import telegram_monitor

logger = get_logger(__name__)


def observer_environment():
    # Never pass the bot token, BYOK master key, JWT secret or API keys to the observer.
    keys = ("PATH", "LANG", "PYTHONUNBUFFERED", "PYTHONDONTWRITEBYTECODE",
            "DATABASE_URL", "POSTGRES_URL", "ASTERIA_M9_OBSERVE_REQUEST")
    return {key: os.environ[key] for key in keys if key in os.environ}


async def main():
    child = None
    env = observer_environment()
    if env.get("ASTERIA_M9_OBSERVE_REQUEST") and (env.get("DATABASE_URL") or env.get("POSTGRES_URL")):
        try:
            child = await asyncio.create_subprocess_exec(
                sys.executable, "-m", "custom.workers.observe_soak", env=env,
            )
        except OSError as exc:
            logger.error("Observation process unavailable (%s)", type(exc).__name__)
    scheduler = None
    if os.getenv("ASTERIA_M12_DAEMON") == "1":
        from custom.workers.m12_dispatch import serve

        scheduler = asyncio.create_task(serve(), name="m12-paper")
    try:
        await telegram_monitor.run(once=False)
    finally:
        if scheduler:
            scheduler.cancel()
            await asyncio.gather(scheduler, return_exceptions=True)
        if child is not None and child.returncode is None:
            try:
                child.terminate()
                await asyncio.wait_for(child.wait(), timeout=10)
            except ProcessLookupError:
                await child.wait()
            except TimeoutError:
                child.kill()
                await child.wait()


if __name__ == "__main__":
    configure_logging()
    asyncio.run(main())
