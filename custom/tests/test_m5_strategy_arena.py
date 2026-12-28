"""M5 Strategy Arena verification suite (`docs/STRATEGY_ARENA.md`).

Verifies:
1. Frozen experiment manifest, identical candle sequence across profiles, deterministic
   `order_key` mapping, bit-for-bit `replay_from_manifest` equivalence, and dataset tamper rejection.
2. Zero-lookahead guarantee: mutating future candles after cutoff `T` never alters any
   decision or equity point at or before `T`.
3. Missing/gapped candle detection (`incomplete=True` + exact gap range) and strict
   `validate_run_comparability` blocking single rankings across mismatched assumptions.
4. Persisted HTTP API (`POST/GET/DELETE /api/v1/arena/runs`, `/verify-replay`, `/compare`),
   two-account anti-IDOR isolation, and zero mutation to user portfolio or automation worker.
5. Alembic `fb04 -> fb05 -> fb04 -> fb05` migration roundtrip.
"""

from __future__ import annotations

import copy
import math
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import pytest
from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig
from httpx import ASGITransport, AsyncClient

from custom.api.main import app
from custom.api.routers import arena as arena_router
from custom.api.security import rate_limiter
from custom.data.schemas import Candle, FundingHistoryPoint
from custom.engine.arena import (
    NO_AUTO_PROMOTION,
    PAPER_ARENA_ONLY,
    replay_from_manifest,
    run_strategy_arena,
    validate_run_comparability,
    verify_arena_replay_equivalence,
)
from custom.storage.db import Base, dispose_engine, get_session_factory

REPO_ROOT = Path(__file__).resolve().parents[2]
_HOUR_MS = 3_600_000
_FOUR_HOUR_MS = 4 * _HOUR_MS


def _build_fixture_dataset(
    *,
    bars_1h: int = 160,
    start_utc: datetime = datetime(2026, 11, 1, 0, 0, tzinfo=timezone.utc),
    drop_1h_indices: tuple[int, ...] = (),
) -> dict[str, dict[str, object]]:
    """Build a deterministic multi-regime 1h + 4h + funding fixture dataset for tests only."""
    start_ms = int(start_utc.timestamp() * 1000)
    candles_1h: list[Candle] = []
    funding: list[FundingHistoryPoint] = []

    price = 88_000.0
    drop_set = set(drop_1h_indices)
    for i in range(bars_1h):
        ts = start_ms + i * _HOUR_MS
        # Create alternating trending rallies, pullbacks, and ranging chop
        if i < 55:
            step = 55.0 + 30.0 * math.sin(i / 4.0)
        elif i < 95:
            step = 180.0 + 45.0 * math.sin(i / 3.0)
        elif i < 120:
            step = -110.0 + 60.0 * math.cos(i / 2.5)
        else:
            step = 160.0 + 40.0 * math.sin(i / 3.5)

        open_px = price
        close_px = max(10_000.0, open_px + step)
        high_px = max(open_px, close_px) + 190.0
        low_px = min(open_px, close_px) - 170.0
        price = close_px

        if i not in drop_set:
            candles_1h.append(
                Candle(
                    timestamp_ms=ts,
                    open=round(open_px, 2),
                    high=round(high_px, 2),
                    low=round(low_px, 2),
                    close=round(close_px, 2),
                    volume=round(1400.0 + (i % 7) * 180.0, 2),
                )
            )
        funding.append(
            FundingHistoryPoint(
                symbol="BTC",
                timestamp_ms=ts,
                funding_rate_hourly=0.000012,
                premium=0.0001,
            )
        )

    # Prepend 60 historical 4h warmup candles before start_ms + aggregate 4h bars from 1h candles.
    candles_4h: list[Candle] = []
    warm_price = 84_000.0
    for j in range(60):
        ts4 = start_ms - (60 - j) * _FOUR_HOUR_MS
        nxt = warm_price + 65.0
        candles_4h.append(
            Candle(
                timestamp_ms=ts4,
                open=round(warm_price, 2),
                high=round(nxt + 220.0, 2),
                low=round(warm_price - 180.0, 2),
                close=round(nxt, 2),
                volume=5200.0,
            )
        )
        warm_price = nxt

    by_bucket: dict[int, list[Candle]] = {}
    for c in candles_1h:
        bucket = (c.timestamp_ms // _FOUR_HOUR_MS) * _FOUR_HOUR_MS
        by_bucket.setdefault(bucket, []).append(c)
    for bucket in sorted(by_bucket):
        grp = by_bucket[bucket]
        candles_4h.append(
            Candle(
                timestamp_ms=bucket,
                open=grp[0].open,
                high=max(x.high for x in grp),
                low=min(x.low for x in grp),
                close=grp[-1].close,
                volume=round(sum(x.volume for x in grp), 2),
            )
        )

    return {
        "BTC": {
            "candles": {"1h": candles_1h, "4h": candles_4h},
            "funding": funding,
        }
    }


def test_m5_arena_manifest_identical_replay_and_tamper_rejection() -> None:
    assert PAPER_ARENA_ONLY is True
    assert NO_AUTO_PROMOTION is True

    dataset = _build_fixture_dataset(bars_1h=160)
    res = run_strategy_arena(
        dataset,
        symbols=["BTC"],
        profiles=("baseline_legacy", "regime_filtered"),
        dataset_source="test_fixture",
        slippage_bps=5.0,
        taker_fee_bps=5.0,
        train_ratio=0.6,
        warmup_bars=55,
    )

    assert res.paper_only is True
    assert res.no_auto_promotion is True
    assert res.manifest.incomplete is False
    assert res.manifest.data_gaps == []
    assert len(res.manifest.dataset_hash) == 64
    assert len(res.manifest.assumptions_fingerprint) == 64
    assert len(res.participants) == 2

    # Synchronized equity curves across profiles on identical timestamps
    eq_base = [p.timestamp_utc for p in res.participants[0].equity_curve]
    eq_reg = [p.timestamp_utc for p in res.participants[1].equity_curve]
    assert eq_base == eq_reg
    assert len(eq_base) > 80

    # Bit-for-bit identical replay strictly from frozen manifest
    replayed = replay_from_manifest(res.manifest, dataset)
    check = verify_arena_replay_equivalence(res, replayed)
    assert check.equivalent is True, check.mismatches
    assert check.verified_profiles == ["baseline_legacy", "regime_filtered"]
    assert res.participants[0].result_fingerprint == replayed.participants[0].result_fingerprint
    assert res.participants[1].result_fingerprint == replayed.participants[1].result_fingerprint

    # Tampering a single candle MUST fail dataset_hash check on replay
    tampered = copy.deepcopy(dataset)
    c0 = tampered["BTC"]["candles"]["1h"][10]
    tampered["BTC"]["candles"]["1h"][10] = c0.model_copy(update={"close": c0.close + 1.0})
    with pytest.raises(ValueError, match="Dataset hash mismatch"):
        replay_from_manifest(res.manifest, tampered)


def test_m5_zero_lookahead_future_candle_mutation_does_not_alter_past_decisions() -> None:
    dataset_a = _build_fixture_dataset(bars_1h=160)
    res_a = run_strategy_arena(
        dataset_a,
        symbols=["BTC"],
        profiles=("baseline_legacy", "regime_filtered"),
        dataset_source="test_fixture",
        train_ratio=0.6,
        warmup_bars=55,
    )

    # Pick a cutoff timestamp well inside the evaluated window (bar index 115 of 160).
    candles_1h_a: list[Candle] = dataset_a["BTC"]["candles"]["1h"]  # type: ignore[index]
    cutoff_bar_ts = candles_1h_a[115].timestamp_ms
    cutoff_close_ms = cutoff_bar_ts + _HOUR_MS

    # Mutate ALL future 1h candles opening strictly after cutoff_bar_ts AND any 4h bar closing after cutoff_close_ms.
    dataset_b = copy.deepcopy(dataset_a)
    for idx, c in enumerate(dataset_b["BTC"]["candles"]["1h"]):
        if c.timestamp_ms > cutoff_bar_ts:
            shock = 1.45 if idx % 2 == 0 else 0.62
            dataset_b["BTC"]["candles"]["1h"][idx] = c.model_copy(
                update={
                    "open": round(c.open * shock, 2),
                    "high": round(c.high * shock * 1.03, 2),
                    "low": round(c.low * shock * 0.97, 2),
                    "close": round(c.close * shock, 2),
                }
            )
    for idx, c4 in enumerate(dataset_b["BTC"]["candles"]["4h"]):
        if c4.timestamp_ms + _FOUR_HOUR_MS > cutoff_close_ms:
            dataset_b["BTC"]["candles"]["4h"][idx] = c4.model_copy(
                update={
                    "open": round(c4.open * 1.4, 2),
                    "high": round(c4.high * 1.45, 2),
                    "low": round(c4.low * 1.35, 2),
                    "close": round(c4.close * 1.42, 2),
                }
            )

    res_b = run_strategy_arena(
        dataset_b,
        symbols=["BTC"],
        profiles=("baseline_legacy", "regime_filtered"),
        dataset_source="test_fixture",
        train_ratio=0.6,
        warmup_bars=55,
    )

    # Dataset hashes MUST differ, yet EVERY decision at or before cutoff_bar_ts MUST be 100% IDENTICAL!
    assert res_a.manifest.dataset_hash != res_b.manifest.dataset_hash
    for pa, pb in zip(res_a.participants, res_b.participants):
        past_a = [d for d in pa.decisions if d.bar_ts_ms <= cutoff_bar_ts]
        past_b = [d for d in pb.decisions if d.bar_ts_ms <= cutoff_bar_ts]
        assert len(past_a) == len(past_b) and len(past_a) > 30
        for da, db in zip(past_a, past_b):
            assert da.decision_key == db.decision_key
            assert da.bar_close_utc == db.bar_close_utc
            assert da.regime_1h == db.regime_1h
            assert da.proposal_side == db.proposal_side
            assert da.risk_gate_approved == db.risk_gate_approved
            assert da.regime_filter_blocked == db.regime_filter_blocked
            assert da.skeptic_vetoed == db.skeptic_vetoed
            assert da.opened_order_key == db.opened_order_key
            assert da.reason == db.reason

        # Synchronized equity curve points up to cutoff close timestamp must also match!
        cutoff_iso = datetime.fromtimestamp(cutoff_close_ms / 1000.0, tz=timezone.utc).isoformat()
        eq_past_a = [pt for pt in pa.equity_curve if pt.timestamp_utc <= cutoff_iso]
        eq_past_b = [pt for pt in pb.equity_curve if pt.timestamp_utc <= cutoff_iso]
        assert eq_past_a == eq_past_b


def test_m5_incomplete_data_gap_detection_and_comparability_guard() -> None:
    gapped_dataset = _build_fixture_dataset(bars_1h=160, drop_1h_indices=(90, 91, 92))
    gapped_res = run_strategy_arena(
        gapped_dataset,
        symbols=["BTC"],
        profiles=("baseline_legacy", "regime_filtered"),
        dataset_source="test_fixture",
    )
    assert gapped_res.manifest.incomplete is True
    assert any(g.timeframe == "1h" and g.missing_bars == 3 for g in gapped_res.manifest.data_gaps)
    assert any("TIDAK LENGKAP" in w for w in gapped_res.warnings)

    clean_dataset = _build_fixture_dataset(bars_1h=160)
    run_fee_5 = run_strategy_arena(
        clean_dataset,
        symbols=["BTC"],
        profiles=("baseline_legacy", "regime_filtered"),
        taker_fee_bps=5.0,
    )
    run_fee_12 = run_strategy_arena(
        clean_dataset,
        symbols=["BTC"],
        profiles=("baseline_legacy", "regime_filtered"),
        taker_fee_bps=12.0,
    )
    same_check = validate_run_comparability(run_fee_5.manifest, run_fee_5.manifest)
    assert same_check.comparable is True
    assert same_check.single_ranking_allowed is True
    assert same_check.differences == []

    diff_check = validate_run_comparability(run_fee_5.manifest, run_fee_12.manifest)
    assert diff_check.comparable is False
    assert diff_check.single_ranking_allowed is False
    assert any("taker_fee_bps" in d for d in diff_check.differences)


async def _register_and_login(client: AsyncClient, email: str) -> dict[str, str]:
    pw = "SecretPassword123!"
    reg = await client.post("/api/v1/auth/register", json={"email": email, "password": pw})
    assert reg.status_code == 200, reg.text
    login = await client.post("/api/v1/auth/login", json={"email": email, "password": pw})
    assert login.status_code == 200, login.text
    csrf = client.cookies.get("asteria_csrf_token") or ""
    assert csrf
    return {"csrf-token": csrf}


@pytest.mark.asyncio
async def test_m5_arena_http_api_persistence_isolation_replay_and_no_portfolio_mutation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_file = tmp_path / "m5_arena_api.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{db_file}")
    monkeypatch.setenv("COOKIE_SECURE", "false")
    monkeypatch.setenv("REDIS_URL", "")
    rate_limiter.reset()
    await dispose_engine()

    fixture_ds = _build_fixture_dataset(bars_1h=160)
    monkeypatch.setattr(arena_router, "load_arena_dataset", lambda _syms, _days: (fixture_ds, "test_fixture"))

    factory = get_session_factory()
    async with factory() as sess:
        conn = await sess.connection()
        await conn.run_sync(Base.metadata.create_all)
        await sess.commit()

    transport = ASGITransport(app=app)
    async with (
        AsyncClient(transport=transport, base_url="http://test") as alice_client,
        AsyncClient(transport=transport, base_url="http://test") as bob_client,
    ):
        alice_csrf = await _register_and_login(alice_client, "alice_m5@example.com")
        bob_csrf = await _register_and_login(bob_client, "bob_m5@example.com")

        # 1. Create Run A (slippage=5bps) as Alice
        r_a = await alice_client.post(
            "/api/v1/arena/runs",
            json={
                "symbols": ["BTC"],
                "profiles": ["baseline_legacy", "regime_filtered"],
                "days": 7,
                "slippage_bps": 5.0,
                "taker_fee_bps": 5.0,
            },
            headers=alice_csrf,
        )
        assert r_a.status_code == 200, r_a.text
        run_a = r_a.json()
        run_id_a = run_a["manifest"]["run_id"]
        assert run_a["paper_only"] is True
        assert run_a["no_auto_promotion"] is True
        assert len(run_a["participants"]) == 2

        # The optional M6 comparison reads only the saved dataset and leaves the run intact.
        study_url = f"/api/v1/arena/runs/{run_id_a}/regime-study"
        assert (await alice_client.post(study_url)).status_code == 403
        assert (await bob_client.post(study_url, headers=bob_csrf)).status_code == 404
        response = await alice_client.post(study_url, headers=alice_csrf)
        assert response.status_code == 200, response.text
        study = response.json()
        assert study["dataset_hash"] == run_a["manifest"]["dataset_hash"]
        assert study["paper_only"] and study["no_auto_promotion"]
        assert study["out_of_sample"]["low_sample_size"]
        assert (await alice_client.get(f"/api/v1/arena/runs/{run_id_a}")).json() == run_a

        # A frozen run with a funding gap is not comparable, even if candles are continuous.
        incomplete = copy.deepcopy(fixture_ds)
        incomplete["BTC"]["funding"].pop(85)
        with monkeypatch.context() as scoped:
            scoped.setattr(arena_router, "load_arena_dataset", lambda *_: (incomplete, "test_fixture"))
            gap_run = await alice_client.post(
                "/api/v1/arena/runs", json={"symbols": ["BTC"], "days": 7}, headers=alice_csrf
            )
        assert gap_run.status_code == 200
        gap_id = gap_run.json()["manifest"]["run_id"]
        refused = await alice_client.post(f"/api/v1/arena/runs/{gap_id}/regime-study", headers=alice_csrf)
        assert refused.status_code == 409 and "funding" in refused.json()["detail"]

        # Main portfolio & automation worker MUST remain completely untouched!
        port = (await alice_client.get("/api/v1/portfolio")).json()
        assert port["cash_balance"] == pytest.approx(10_000.0)
        assert port["positions"] == []
        auto_st = (await alice_client.get("/api/v1/automation/status")).json()
        assert auto_st["state"] == "stopped"
        assert auto_st["mode"] == "observe"
        assert auto_st["version"] == 1

        # 2. Verify replay bit-for-bit from stored frozen manifest & dataset
        rep_res = await alice_client.post(
            f"/api/v1/arena/runs/{run_id_a}/verify-replay",
            headers=alice_csrf,
        )
        assert rep_res.status_code == 200, rep_res.text
        rep_body = rep_res.json()
        assert rep_body["equivalent"] is True
        assert rep_body["mismatches"] == []

        # 3. Create Run B with different slippage -> compare must refuse single ranking
        r_b = await alice_client.post(
            "/api/v1/arena/runs",
            json={
                "symbols": ["BTC"],
                "profiles": ["baseline_legacy", "regime_filtered"],
                "days": 7,
                "slippage_bps": 15.0,
                "taker_fee_bps": 5.0,
            },
            headers=alice_csrf,
        )
        assert r_b.status_code == 200, r_b.text
        run_id_b = r_b.json()["manifest"]["run_id"]

        cmp_res = await alice_client.post(
            "/api/v1/arena/compare",
            json={"run_id_a": run_id_a, "run_id_b": run_id_b},
            headers=alice_csrf,
        )
        assert cmp_res.status_code == 200, cmp_res.text
        cmp_body = cmp_res.json()
        assert cmp_body["comparable"] is False
        assert cmp_body["single_ranking_allowed"] is False
        assert any("slippage_bps" in d for d in cmp_body["differences"])

        # 4. Strict anti-IDOR isolation: Bob sees zero of Alice's runs
        bob_list = await bob_client.get("/api/v1/arena/runs")
        assert bob_list.status_code == 200
        assert bob_list.json()["items"] == []
        assert (await bob_client.get(f"/api/v1/arena/runs/{run_id_a}")).status_code == 404
        assert (
            await bob_client.post(f"/api/v1/arena/runs/{run_id_a}/verify-replay", headers=bob_csrf)
        ).status_code == 404
        assert (
            await bob_client.delete(f"/api/v1/arena/runs/{run_id_a}", headers=bob_csrf)
        ).status_code == 404

        # 5. Alice deletes Run B cleanly
        del_res = await alice_client.delete(f"/api/v1/arena/runs/{run_id_b}", headers=alice_csrf)
        assert del_res.status_code == 200
        assert del_res.json()["deleted"] is True

    await dispose_engine()


def test_m5_fb05_migration_upgrade_downgrade_roundtrip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_file = tmp_path / "m5_alembic.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{db_file}")

    cfg = AlembicConfig(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "custom/storage/migrations"))

    alembic_command.upgrade(cfg, "head")
    alembic_command.downgrade(cfg, "fb04")
    alembic_command.upgrade(cfg, "head")

    with sqlite3.connect(db_file) as conn:
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert "arena_runs" in tables
        cols = {row[1] for row in conn.execute("PRAGMA table_info(arena_runs)")}
        assert {
            "run_id",
            "user_id",
            "dataset_hash",
            "assumptions_fingerprint",
            "incomplete",
            "manifest_json",
            "result_json",
            "dataset_json",
        }.issubset(cols)
