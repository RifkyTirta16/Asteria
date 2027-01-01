"""Bounded, serial Ollama reviews. No account access, tools, remote providers or order API."""

from __future__ import annotations

from contextlib import contextmanager
from hashlib import sha256
import json
import math
from pathlib import Path
import re
import tempfile
import time

import httpx

MODELS = ("qwen2.5-coder:3b", "qwen3.5:4b", "nemotron-3-nano:4b")
URL = "http://127.0.0.1:11434"
TIMEOUT = 90
OPTIONS = {"temperature": 0, "seed": 11, "num_ctx": 768, "num_predict": 48, "num_thread": 4}
MAPPED = {"use_mmap": True, "num_batch": 128}
PROMPT = (
    "Review one hypothetical BTC trade using only the closed-bar data. Return JSON. "
    "Analyst: is direction supported by the 1h and 4h trend and strength? "
    "Use support, mixed or oppose. Skeptic: independently flag the strongest material risk: "
    "chop, weak, conflict, cost, uncertain or clear if none. "
    "ADX measures strength, efficiency is 0 to 1. Costs and hourly funding in basis points. "
    "Positive funding is paid by longs. No tools, forecasts or orders."
)
CHOICES = {
    "analyst": ["support", "mixed", "oppose"],
    "skeptic": ["clear", "chop", "weak", "conflict", "cost", "uncertain"],
}
FORMAT = {
    "type": "object",
    "properties": {k: {"type": "string", "enum": v} for k, v in CHOICES.items()},
    "required": list(CHOICES),
    "additionalProperties": False,
}
ERRORS = {"timeout", "invalid_response", "unavailable"}


def canonical(obj):
    return json.dumps(obj, allow_nan=False, sort_keys=True, separators=(",", ":"))


def fingerprint(obj):
    return sha256(canonical(obj).encode()).hexdigest()


def protocol():
    return fingerprint([PROMPT, FORMAT, OPTIONS, TIMEOUT, "m11-v1-support-and-clear"])


def save(path: Path, obj):
    content = json.dumps(obj, indent=2, allow_nan=False, ensure_ascii=False) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as tmp:
        tmp.write(content)
    Path(tmp.name).replace(path)


def _unique(pairs):
    out = dict(pairs)
    if len(out) != len(pairs):
        raise ValueError("Duplicate field")
    return out


def read_json(text):
    return json.loads(text, object_pairs_hook=_unique)


def action(answer):
    if not isinstance(answer, dict) or answer.keys() != CHOICES.keys():
        raise ValueError("Both reviews are required")
    if not all(answer[k] in choices for k, choices in CHOICES.items()):
        raise ValueError("Unexpected review value")
    return "APPROVE" if answer == {"analyst": "support", "skeptic": "clear"} else "HOLD"


def request_body(model, features):
    if model not in MODELS:
        raise ValueError("Unsupported local model")
    return {
        "model": model,
        "stream": False,
        "keep_alive": "1m",
        "think": False,
        "options": OPTIONS,
        "format": FORMAT,
        "messages": [
            {"role": "system", "content": PROMPT},
            {"role": "user", "content": canonical(features)},
        ],
    }


def parse_response(payload, model):
    if payload["model"] != model or payload["done"] is not True or payload["done_reason"] != "stop":
        raise ValueError("Incomplete or mismatched generation")
    message = payload["message"]
    if message["role"] != "assistant" or message.get("tool_calls") or payload.get("error"):
        raise ValueError("Unexpected generation")
    answer = read_json(message["content"])
    action(answer)
    return answer


def review(client, model, features, *, mmap=False):
    request = request_body(model, features)
    if mmap:
        request["options"] = {**OPTIONS, **MAPPED}
    before = time.monotonic()
    try:
        response = client.post("/api/chat", json=request).raise_for_status()
        result = parse_response(read_json(response.text), model)
    except httpx.TimeoutException:
        result = {"error": "timeout"}
    except httpx.HTTPError:
        result = {"error": "unavailable"}
    except ValueError, TypeError, KeyError, AttributeError:
        result = {"error": "invalid_response"}
    elapsed = time.monotonic() - before
    if round(elapsed, 3) >= TIMEOUT:
        result = {"error": "timeout"}
    return {"seconds": round(elapsed, 3), "answer": result}


@contextmanager
def session(model):
    """Only start on an idle local daemon. Never pull, replace or unload another model."""
    if model not in MODELS:
        raise ValueError("Unsupported local model")
    with httpx.Client(base_url=URL, trust_env=False, timeout=TIMEOUT, follow_redirects=False) as client:

        def get(path):
            return client.get(path).raise_for_status().json()

        tag = next((t for t in get("/api/tags")["models"] if t["name"] == model), None)
        if not tag or tag.get("remote_model") or tag.get("remote_host"):
            raise ValueError("Local model not installed")
        info = client.post("/api/show", json={"model": model}).raise_for_status().json()
        if (
            info.get("remote_model")
            or info.get("remote_host")
            or info.get("details", {}).get("format") != "gguf"
        ):
            raise ValueError("Only locally installed GGUF models are supported")
        version = get("/api/version")["version"]
        if get("/api/ps")["models"]:
            raise ValueError("Ollama busy. Wait for the active model to unload.")
        try:
            yield client, tag["digest"], version
        finally:
            loaded = get("/api/ps")["models"]
            if any(t["name"] == model and t["digest"] == tag["digest"] for t in loaded):
                client.post("/api/generate", json={"model": model, "keep_alive": 0}).raise_for_status()


def filename(model):
    if model not in MODELS:
        raise ValueError("Unsupported local model")
    return model.replace(":", "-") + ".json"


def validate(record, model, signals):
    if "runtime_options" in record and record["runtime_options"] != MAPPED:
        raise ValueError("Unrecognized runtime options")
    if "text_gguf" in record and (
        not isinstance(record["text_gguf"], str)
        or not re.fullmatch(r"[0-9a-f]{64}", record["text_gguf"])
    ):
        raise ValueError("Invalid text GGUF digest")
    load = record.get("load_seconds", 0)
    if type(load) not in (int, float) or not math.isfinite(load) or load < 0:
        raise ValueError("Invalid preload duration")
    if record["protocol"] != protocol() or record["model"] != model or model not in MODELS:
        raise ValueError("Wrong model or protocol")
    if not re.fullmatch(r"[0-9a-f]{64}", record["digest"]) or not re.fullmatch(r"[0-9.]+", record["ollama"]):
        raise ValueError("Missing model provenance")
    if record["signals"] != fingerprint(signals):
        raise ValueError("Different input cohort")
    votes = record["votes"]
    if not votes or len(votes) > len(signals):
        raise ValueError("Invalid number of decisions")
    for i, vote in enumerate(votes):
        if vote["id"] != signals[i]["id"] or vote.keys() != {"id", "answer", "seconds"}:
            raise ValueError("Wrong signal or ordering")
        seconds = vote["seconds"]
        if type(seconds) not in (float, int) or not math.isfinite(seconds) or seconds < 0:
            raise ValueError("Invalid response duration")
        answer = vote["answer"]
        if isinstance(answer, dict) and answer.keys() == {"error"} and answer["error"] in ERRORS:
            if i + 1 != len(votes):
                raise ValueError("Must stop after failure")
            return False
        action(answer)
        if seconds >= TIMEOUT:
            raise ValueError("Late approval")
    return len(votes) == len(signals)


def preload(client, model, *, mmap=False):
    """Load weights only. No examples, decisions or outcomes are sent."""
    before = time.monotonic()
    options = {**OPTIONS, **MAPPED} if mmap else OPTIONS
    response = (
        client.post(
            "/api/chat",
            json={"model": model, "messages": [], "stream": False, "keep_alive": "1m", "options": options},
            timeout=180,
        )
        .raise_for_status()
        .json()
    )
    if response.get("model") != model or response.get("done") is not True or response.get("error"):
        raise ValueError("Failed to load weights")
    return round(time.monotonic() - before, 3)


def collect(model, signals, out, *, warm=False, mmap=False):
    if not 1 <= len(signals) <= 48:
        raise ValueError("Expected 1 to 48 paper signals")
    path = out / filename(model)
    if path.exists():
        raise FileExistsError("Use a new output directory. Existing votes are immutable.")
    with session(model) as (client, digest, version):
        record = {
            "model": model,
            "digest": digest,
            "ollama": version,
            "protocol": protocol(),
            "signals": fingerprint(signals),
            "votes": [],
        }
        if mmap:
            record["runtime_options"] = MAPPED
        if warm:
            record["load_seconds"] = preload(client, model, mmap=mmap)
            print(model, "load_seconds", record["load_seconds"], flush=True)
        for i, item in enumerate(signals, 1):
            vote = review(client, model, item["features"], mmap=mmap)
            record["votes"].append({"id": item["id"], **vote})
            validate(record, model, signals)
            save(path, record)
            error = vote["answer"].get("error")
            print(model, f"{i}/{len(signals)}", vote["seconds"], error or "ok", flush=True)
            if error:
                return False
    return True
