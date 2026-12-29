"""Small fixed-origin Telegram Bot API client. Never log token-bearing URLs or bodies."""

import asyncio
from http.client import HTTPException, HTTPSConnection
import json
import re


class TelegramUnavailable(RuntimeError):
    """Safe to handle without exposing the provider URL, chat or response."""


class TelegramTransport:
    def __init__(self, token: str):
        if not re.fullmatch(r"[1-9][0-9]{0,19}:[A-Za-z0-9_-]{20,128}", token):
            raise ValueError("Configure ASTERIA_TELEGRAM_BOT_TOKEN in the worker environment.")
        self._token = token

    async def call(self, method: str, **payload):
        return await asyncio.to_thread(self._post, method, payload)

    def _post(self, method: str, payload: dict):
        if method not in {"getMe", "getUpdates", "sendMessage"}:
            raise ValueError("Unsupported Telegram operation")
        # Generic HTTP client access logs can include the bot token in the path.
        conn = HTTPSConnection("api.telegram.org", timeout=30)
        try:
            conn.request(
                "POST",
                f"/bot{self._token}/{method}",
                json.dumps(payload),
                headers={"Content-Type": "application/json"},
            )
            response = conn.getresponse()
            if response.status == 200:
                body = json.loads(response.read(2_000_000))
                if isinstance(body, dict) and body.get("ok") is True and "result" in body:
                    return body["result"]
        except OSError, ValueError, HTTPException:
            raise TelegramUnavailable("Telegram request failed") from None
        finally:
            conn.close()
        raise TelegramUnavailable("Telegram rejected request")
