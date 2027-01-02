"""Private Vercel subscriber. Deliberately has no HTTP route."""

from vercel.queue import Message, subscribe


@subscribe(topic="asteria-m12-paper-v1", retry_after=30, max_attempts=3, max_concurrency=1)
async def tick(message: Message[dict[str, object]]) -> None:
    from custom.workers.m12_forward import handle
    from custom.storage.db import get_session_factory

    try:
        async with get_session_factory()() as session:
            await handle(session, message.payload.get("run"), message.payload.get("slot"))
    except Exception as exc:
        raise RuntimeError("M12 tick interrupted: " + type(exc).__name__) from None
