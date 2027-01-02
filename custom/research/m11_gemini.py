"""Server-side Gemini reviews for the fixed M11 cohort. The key never enters the replay data."""

from __future__ import annotations

from pathlib import Path
from time import monotonic
import httpx

from custom.research import m11_local as protocol
from custom.research.m11_lab import cohort
from custom.research.m11_report import evaluate
from custom.engine.ai_desk import DEFAULT_GEMINI_MODEL

MODEL = "gemini-3.5-flash-lite"
SIGNAL_HASH = "44006b92c61d55e9b4239cf5c66a51bffa51b9bf4d404cbf7fc5e797affe7906"
PROTOCOL_HASH = "ffdeacf67de6c66d21659f88efa1256a0c4545f38334bb2c277454d669a289ed"
LIMIT = 24
BUNDLES = ("9582f48121ef", "cb6a44205ebe", "958154c01b39", "db5d1102dc11")
URL = f"https://generativelanguage.googleapis.com/v1beta/models/{MODEL}:generateContent"


def fixed_signals(directory: Path):
    signals = protocol.read_json((directory / "signals.json").read_text(encoding="utf-8"))
    if len(signals) != LIMIT or protocol.fingerprint(signals) != SIGNAL_HASH:
        raise ValueError("Unexpected input cohort")
    if protocol.protocol() != PROTOCOL_HASH or DEFAULT_GEMINI_MODEL != MODEL:
        raise ValueError("Model or protocol drift")
    return signals


def parse(data):
    (candidate,) = data["candidates"]
    if candidate["finishReason"] != "STOP" or not data["modelVersion"].startswith(MODEL):
        raise ValueError("Unexpected model or generation")
    parts = [p for p in candidate["content"]["parts"] if not p.get("thought")]
    if not parts or any("text" not in p or "functionCall" in p for p in parts):
        raise ValueError("Invalid candidate")
    answer = protocol.read_json("".join(p["text"] for p in parts))
    protocol.action(answer)
    usage = data["usageMetadata"]
    total = usage["totalTokenCount"]
    inputs = usage["promptTokenCount"]
    if type(total) is not int or type(inputs) is not int or not 0 < inputs < total:
        raise ValueError("Invalid usage")
    return {"answer": answer, "input_tokens": inputs, "output_tokens": total - inputs}


async def vote(secret: str, features: dict, *, transport=None) -> dict:
    payload = {
        "systemInstruction": {"parts": [{"text": protocol.PROMPT}]},
        "contents": [{"role": "user", "parts": [{"text": protocol.canonical(features)}]}],
        "generationConfig": {
            "maxOutputTokens": 192,
            "thinkingConfig": {"thinkingLevel": "MINIMAL"},
            "responseMimeType": "application/json",
            "responseJsonSchema": protocol.FORMAT,
        },
    }
    start = monotonic()
    try:
        async with httpx.AsyncClient(
            timeout=30, trust_env=False, follow_redirects=False, transport=transport
        ) as client:
            response = await client.post(URL, headers={"x-goog-api-key": secret}, json=payload)
        if response.status_code != 200:
            return {"error": f"google_{response.status_code}"}
        result = parse(protocol.read_json(response.text))
        result["seconds"] = round(monotonic() - start, 3)
        return result
    except httpx.TimeoutException:
        return {"error": "timeout"}
    except httpx.HTTPError:
        return {"error": "unavailable"}
    except KeyError, ValueError, TypeError, AttributeError:
        return {"error": "invalid_response"}


def score(row):
    count = row["trades"]
    return {
        "trades": count,
        "wins": row["wins"],
        "losses": row["losses"],
        "win_rate": round(100 * row["wins"] / count, 2) if count else None,
        "net_usd": row["net_usd"],
        "stress_net_usd": row["stress_net_usd"],
        "drawdown_pct": row["worst_window_dd_pct"],
        "avoided": row["learning"]["avoided_losses"],
        "missed": row["learning"]["missed_winners"],
    }


def replay(directory, answers):
    windows, signals = cohort([directory / f"m10ds-{name}.json" for name in BUNDLES])
    if signals != fixed_signals(directory) or len(answers) > LIMIT:
        raise ValueError("Invalid input")
    complete = []
    count = 0
    for window in windows:
        if count + len(window.signals) > len(answers):
            break
        count += len(window.signals)
        complete.append(window)
    if not complete:
        return None
    decisions = {signals[i]["id"]: {"answer": answers[i]} for i in range(count)}
    return {
        "periods": len(complete),
        "scored": count,
        "full": count == LIMIT,
        "control": score(evaluate(complete)),
        "gemini": score(evaluate(complete, decisions)),
    }
