"""Process session-authorized UTC slots from the production daemon or the isolated preview queue."""

import asyncio
import os
import time
from math import ceil

from custom.api.services.access import SESSION_ENCRYPTION
from custom.engine.m12_paper import replay, utc
from custom.research import m11_gemini as lab, m12_market as market
from custom.storage.repositories import BYOKRepository
from custom.storage.repos import m12 as store

DAEMON = "mission-control-v1"
TOPIC = "asteria-m12-paper-v1"
HOUR = 3600
DURATION = 24 * HOUR
MAX_DELAY = 180


def clock():
    return int(time.time())


def target():
    if os.getenv("VERCEL_ENV") == "production" or os.getenv("ASTERIA_M12_DAEMON") == "1":
        return DAEMON
    return os.getenv("VERCEL_DEPLOYMENT_ID")


def enabled():
    return (
        (
            os.getenv("ASTERIA_M12_DAEMON") == "1"
            or (
                os.getenv("VERCEL_ENV") in ("preview", "production")
                and bool(os.getenv("VERCEL_DEPLOYMENT_ID") and os.getenv("API_JWT_SECRET"))
            )
        )
        and bool(os.getenv("ASTERIA_MASTER_KEY") and os.getenv("DATABASE_URL"))
        and lab.protocol.protocol() == lab.PROTOCOL_HASH
        and lab.MODEL == lab.DEFAULT_GEMINI_MODEL
    )


def hours(data):
    return range((data["started"] // HOUR + 1) * HOUR, data["end"], HOUR)


def kind_of(data, slot):
    if slot == data["end"]:
        return "end"
    if slot in hours(data):
        return "hour"
    if slot % 300 == 0 and data["started"] < slot < data["end"]:
        return "monitor"
    return None


async def schedule(run_id, slots):
    from vercel.queue import send

    semaphore = asyncio.Semaphore(4)

    async def enqueue(slot):
        async with semaphore:
            delay = max(0, ceil(slot + 20 - time.time()))
            await send(
                TOPIC,
                {"run": run_id, "slot": slot},
                delay=delay,
                retention=delay + 600,
                idempotency_key=f"{run_id}-{slot}",
            )

    await asyncio.gather(*(enqueue(s) for s in slots))


def display(data):
    now = clock()
    done = {r["slot"] for r in data["summary"]["journal"]}
    future = [s for s in hours(data) if s not in done and s + MAX_DELAY >= now]
    missed = [s for s in hours(data) if s not in done and s + MAX_DELAY < min(now, data.get("stopped", now))]
    state = data["state"]
    if state == "running" and now >= data["end"]:
        state = "settling" if now < data["end"] + 600 else "incomplete"
    return {
        **{
            k: data.get(k) for k in ("started", "end", "last", "calls", "tokens", "summary", "error", "probe")
        },
        "state": state,
        "next": future[0] if future and state == "running" else None,
        "missed": missed,
        "pending": data.get("pending") is not None,
    }


def holding(data):
    return any(data["summary"][path]["open"] for path in ("control", "gemini"))


async def persist(session, run, values):
    run.detail_json = {**run.detail_json, **values}
    await session.commit()


async def permission(session, run):
    repo = BYOKRepository(session, SESSION_ENCRYPTION)
    credential = await repo.get_credential(run.user_id, "gemini")
    if (
        not credential
        or credential.id != run.detail_json["credential"]
        or not await store.active_owner(session, run, utc(clock()))
    ):
        await persist(
            session, run, {"state": "stopped", "stopped": clock(), "error": "session_or_key_revoked"}
        )
        return None
    return repo


async def get_run(session, run_id):
    run = await store.locked_run(session, run_id)
    if (
        not run
        or run.detail_json["deployment"] != target()
        or run.detail_json["state"] != "running"
    ):
        return None
    return run


async def save_event(session, run, events, event):
    result = replay(events + [event])
    if event["kind"] == "hour":
        event["entered"] = result["journal"][-1]["control"] in ("LONG", "SHORT")
    await store.append(session, run, event)
    change = {
        "last": event["at"],
        "slot": event["slot"],
        "pending": None,
        "summary": result,
        "tokens": run.detail_json["tokens"] + event.get("tokens", 0),
    }
    if event.get("error"):
        change["error"] = event["error"]
    if event["kind"] == "end":
        change["state"] = "finished"
    await persist(session, run, change)


async def review(session, run, repo, event):
    # The reservation is durable before any network I/O. An interrupted inference is never retried.
    slot = event["slot"]
    data = run.detail_json
    if data["calls"] >= lab.LIMIT or clock() >= min(slot + MAX_DELAY, data["end"] - 90):
        event.update(review="SKIPPED", error="time_or_call_limit")
        return run
    run_id = run.target
    try:
        key = await repo.decrypt_secret(run.user_id, "gemini")
    except Exception:
        key = None
    if not key:
        await persist(
            session, run, {"state": "stopped", "stopped": clock(), "error": "credential_unavailable"}
        )
        return None
    await persist(session, run, {"pending": slot, "calls": data["calls"] + 1})
    try:
        try:
            result = await asyncio.wait_for(lab.vote(key, event["features"]), timeout=32)
        except TimeoutError, RuntimeError:
            result = {"error": "provider_failed"}
    finally:
        del key
    if "answer" in result:
        event["review"] = "ALLOW" if lab.protocol.action(result["answer"]) == "APPROVE" else "VETO"
        event["tokens"] = result["input_tokens"] + result["output_tokens"]
    else:
        event.update(review="ERROR", error=result["error"])
    try:
        event["fill"] = await asyncio.to_thread(market.latest_mark)
    except Exception:
        event.update(review="SKIPPED", error="quote_unavailable")
    run = await get_run(session, run_id)
    if not run or run.detail_json.get("pending") != slot or not await permission(session, run):
        return None
    if clock() >= min(data["end"], slot + MAX_DELAY) or clock() - event["at"] > 90:
        event.update(review="SKIPPED", error="expired_quote")
    else:
        event["at"] = clock()
    return run


async def handle(session, run_id, slot):
    if not enabled() or type(slot) is not int or not isinstance(run_id, str) or len(run_id) != 32:
        return
    run = await get_run(session, run_id)
    if not run:
        return
    data = run.detail_json
    if slot == data["started"] and not data.get("probe") and clock() < min(data["end"], slot + 600):
        try:
            quote = await asyncio.to_thread(market.latest_mark)
        except Exception:
            await persist(session, run, {"error": "probe_failed"})
            raise RuntimeError("Market probe unavailable") from None
        await persist(session, run, {"probe": {"at": clock(), "price": quote}, "error": None})
        return
    kind = kind_of(data, slot)
    if not kind or slot <= data["slot"] or clock() < slot or clock() > data["end"] + 600:
        return
    if kind != "end" and (clock() >= data["end"] or clock() - slot >= MAX_DELAY):
        return
    if kind == "monitor" and not holding(data):
        return
    if data.get("pending"):
        if data["pending"] >= slot:
            return
        # A previous provider call failed after reservation. Never re-submit it.
        data = {**data, "error": "unresolved_call", "pending": None}
        run.detail_json = data
    repo = await permission(session, run)
    if not repo:
        return
    if kind == "end" and not holding(data):
        await persist(session, run, {"state": "finished", "last": slot, "slot": slot})
        return
    events = await store.events(session, run)
    previous = events[-1] if holding(data) else None
    try:
        event = await asyncio.wait_for(
            asyncio.to_thread(market.observation, slot, kind, previous), timeout=28
        )
    except Exception:
        await persist(session, run, {"error": "market_unavailable"})
        raise RuntimeError("Public market unavailable") from None
    if kind != "end" and (clock() >= data["end"] or clock() - slot >= MAX_DELAY):
        return
    if kind == "hour":
        entry = replay(events + [event])["journal"][-1]
        if entry["eligible"]:
            run = await review(session, run, repo, event)
            if not run:
                return
        else:
            event["review"] = "INELIGIBLE"
    if data["deployment"] != DAEMON and kind == "hour" and (
        holding(data) or event["review"] in ("ALLOW", "VETO", "ERROR")
    ):
        # Starters are independent. Missing one monitor cannot cancel any future hour.
        try:
            monitors = range(slot + 300, min(slot + HOUR, data["end"] - 59), 300)
            await asyncio.wait_for(schedule(run_id, monitors), timeout=15)
        except Exception:
            # The next hourly tick can still cover the missing interval with minute candles.
            event["error"] = "monitor_schedule_partial"
    if kind == "hour" and clock() >= min(data["end"], slot + MAX_DELAY):
        event.update(review="SKIPPED", error="late_processing")
    await save_event(session, run, events, event)
