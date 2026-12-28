"""M7 Interactive Replay Engine & API tests.

Verifies:
- Strict zero-lookahead on candles, equity curve, decisions, trades, markers,
  and open positions (zero future exit metadata leaked at intermediate cursors).
- Future-mutation invariance (tampering raises dataset hash mismatch; frame at
  cursor depends solely on closed data up to `cursor_close_utc`).
- Bit-for-bit replay state invariance across forward stepping, backward stepping,
  and random seeking.
- Final-bar exact equivalence with frozen Arena `overall` metrics.
- Multi-tenant HTTP API isolation (401 unauthenticated, 404 anti-IDOR, 400 invalid
  cursor/symbol, 409 missing dataset) and paper-only portfolio immutability.
"""

from __future__ import annotations

import copy
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import update

from custom.api.main import app
from custom.api.routers import arena as arena_router
from custom.api.security import rate_limiter
from custom.engine.arena import run_strategy_arena
from custom.engine.replay import PAPER_REPLAY_ONLY, build_replay_frame
from custom.storage.db import Base, dispose_engine, get_session_factory
from custom.storage.models import ArenaRun
from custom.tests.test_m5_strategy_arena import _build_fixture_dataset, _register_and_login

_FORBIDDEN_OPEN_POS_KEYS = frozenset(
    {"exit_time_utc", "exit_price", "close_reason", "net_pnl_usd", "realized_pnl_usd"}
)


def test_m7_zero_lookahead_and_open_position_leak_prevention() -> None:
    assert PAPER_REPLAY_ONLY is True

    dataset = _build_fixture_dataset(bars_1h=160)
    arena_res = run_strategy_arena(
        dataset,
        symbols=["BTC"],
        profiles=("baseline_legacy", "regime_filtered"),
        dataset_source="test_fixture",
        slippage_bps=5.0,
        taker_fee_bps=5.0,
        train_ratio=0.6,
        warmup_bars=55,
    )

    total_bars = len(arena_res.participants[0].equity_curve)
    assert total_bars > 80

    # Find at least one bar where a participant holds an open position.
    open_bar_idx = next(
        (idx for idx, pt in enumerate(arena_res.participants[0].equity_curve) if pt.open_exposure),
        None,
    )
    assert open_bar_idx is not None, "Fixture should produce at least one open-position bar"

    split_idx = next(
        idx for idx, pt in enumerate(arena_res.participants[0].equity_curve) if not pt.in_sample
    )

    saw_open_position = False
    for cursor in (0, open_bar_idx, split_idx):
        frame = build_replay_frame(arena_res, dataset, cursor=cursor, symbol="BTC")
        assert frame.paper_only is True
        assert frame.no_auto_promotion is True
        assert frame.cursor == cursor
        assert frame.total_bars == total_bars
        assert frame.is_final_bar is False
        assert frame.final_matches_frozen_run is None

        # Candles strictly closed at or before bar_close_utc
        assert frame.candles
        assert all(c.close_time_utc <= frame.bar_close_utc for c in frame.candles)
        assert frame.candles[-1].close_time_utc == frame.bar_close_utc

        for p in frame.participants:
            assert len(p.equity_curve) == cursor + 1
            assert p.equity_curve[-1].timestamp_utc == frame.bar_close_utc
            assert all(pt.timestamp_utc <= frame.bar_close_utc for pt in p.equity_curve)
            assert all(d.bar_close_utc <= frame.bar_close_utc for d in p.current_bar_decisions)
            assert all(d.bar_close_utc <= frame.bar_close_utc for d in p.recent_decisions)
            assert all(tr.exit_time_utc <= frame.bar_close_utc for tr in p.closed_trades)
            assert all(
                tr.entry_time_utc <= frame.bar_close_utc for tr in p.open_positions
            )
            # Chart markers must stay strictly ascending and never reference future exits.
            marker_times = [m.time for m in p.markers]
            assert marker_times == sorted(marker_times)
            assert all(
                (m.time + 3600) <= int(frame.candles[-1].time + 3600) for m in p.markers
            )
            if p.open_positions:
                saw_open_position = True
                for pos in p.open_positions:
                    dumped = pos.model_dump()
                    assert _FORBIDDEN_OPEN_POS_KEYS.isdisjoint(dumped.keys())

    assert saw_open_position is True

    # Tampering any future candle must fail dataset hash verification.
    tampered = copy.deepcopy(dataset)
    last_bar = tampered["BTC"]["candles"]["1h"][-1]
    tampered["BTC"]["candles"]["1h"][-1] = last_bar.model_copy(
        update={"close": round(last_bar.close * 1.15, 2), "high": round(last_bar.high * 1.15, 2)}
    )
    with pytest.raises(ValueError, match="Dataset hash mismatch"):
        build_replay_frame(arena_res, tampered, cursor=0, symbol="BTC")


def test_m7_step_scrub_invariance_and_final_bar_equivalence() -> None:
    dataset = _build_fixture_dataset(bars_1h=160)
    arena_res = run_strategy_arena(
        dataset,
        symbols=["BTC"],
        profiles=("baseline_legacy", "regime_filtered"),
        dataset_source="test_fixture",
        slippage_bps=7.0,
        taker_fee_bps=9.0,
        train_ratio=0.6,
        warmup_bars=55,
    )

    total_bars = len(arena_res.participants[0].equity_curve)
    last_idx = total_bars - 1
    split_idx = next(
        idx for idx, pt in enumerate(arena_res.participants[0].equity_curve) if not pt.in_sample
    )

    # Forward pass hashes
    forward_hashes = {
        idx: build_replay_frame(arena_res, dataset, cursor=idx).replay_state_hash
        for idx in (0, 1, split_idx, last_idx)
    }

    # Reverse / jump scrubbing must yield bit-for-bit identical frame hashes
    for idx in (last_idx, split_idx, 0, 1, last_idx):
        frame = build_replay_frame(arena_res, dataset, cursor=idx)
        assert frame.replay_state_hash == forward_hashes[idx]

    final_frame = build_replay_frame(arena_res, dataset, cursor=last_idx)
    assert final_frame.is_final_bar is True
    assert final_frame.final_matches_frozen_run is True
    for ps, orig_p in zip(final_frame.participants, arena_res.participants, strict=True):
        assert ps.open_positions == []
        assert ps.running_metrics.current_equity_usd == pytest.approx(orig_p.overall.end_equity_usd, abs=1e-3)
        assert ps.running_metrics.running_net_return_pct == pytest.approx(
            orig_p.overall.net_return_pct, abs=0.01
        )
        assert ps.running_metrics.running_max_drawdown_pct == pytest.approx(
            orig_p.overall.max_drawdown_pct, abs=0.01
        )
        assert ps.running_metrics.closed_trades_count == orig_p.overall.total_trades
        assert ps.running_metrics.wins == orig_p.overall.winning_trades
        assert ps.running_metrics.losses == orig_p.overall.losing_trades
        assert ps.running_metrics.cumulative_fees_usd == pytest.approx(
            orig_p.overall.total_fees_usd, abs=0.01
        )
        assert ps.running_metrics.cumulative_funding_usd == pytest.approx(
            orig_p.overall.total_funding_usd, abs=0.01
        )

    # Bounds & symbol validation
    with pytest.raises(ValueError, match="out of range"):
        build_replay_frame(arena_res, dataset, cursor=total_bars)
    with pytest.raises(ValueError, match="out of range"):
        build_replay_frame(arena_res, dataset, cursor=-1)
    with pytest.raises(ValueError, match="not part of Arena run"):
        build_replay_frame(arena_res, dataset, cursor=0, symbol="NOPE")


@pytest.mark.asyncio
async def test_m7_replay_api_isolation_errors_and_paper_only(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_file = tmp_path / "m7_replay_api.db"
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
        AsyncClient(transport=transport, base_url="http://test") as guest_client,
        AsyncClient(transport=transport, base_url="http://test") as alice_client,
        AsyncClient(transport=transport, base_url="http://test") as bob_client,
    ):
        alice_csrf = await _register_and_login(alice_client, "alice_m7@example.com")
        await _register_and_login(bob_client, "bob_m7@example.com")

        created = await alice_client.post(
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
        assert created.status_code == 200, created.text
        run_a = created.json()
        run_id_a = run_a["manifest"]["run_id"]
        total_bars = len(run_a["participants"][0]["equity_curve"])

        # 1. Unauthenticated -> 401
        assert (await guest_client.get(f"/api/v1/arena/runs/{run_id_a}/replay?cursor=0")).status_code == 401

        # 2. Cross-account anti-IDOR -> 404
        assert (await bob_client.get(f"/api/v1/arena/runs/{run_id_a}/replay?cursor=0")).status_code == 404

        # 3. Initial frame -> 200, intermediate invariants
        r0 = await alice_client.get(f"/api/v1/arena/runs/{run_id_a}/replay?cursor=0")
        assert r0.status_code == 200, r0.text
        f0 = r0.json()
        assert f0["paper_only"] is True
        assert f0["no_auto_promotion"] is True
        assert f0["cursor"] == 0
        assert f0["total_bars"] == total_bars
        assert f0["final_matches_frozen_run"] is None

        # 4. Final frame -> 200, verified equivalence
        rlast = await alice_client.get(f"/api/v1/arena/runs/{run_id_a}/replay?cursor={total_bars - 1}")
        assert rlast.status_code == 200, rlast.text
        flast = rlast.json()
        assert flast["is_final_bar"] is True
        assert flast["final_matches_frozen_run"] is True

        # 5. Invalid cursor / unknown symbol -> 400
        assert (await alice_client.get(f"/api/v1/arena/runs/{run_id_a}/replay?cursor=99999")).status_code == 400
        assert (
            await alice_client.get(f"/api/v1/arena/runs/{run_id_a}/replay?cursor=0&symbol=NOPE")
        ).status_code == 400

        # 6. Main portfolio remains strictly untouched
        port = (await alice_client.get("/api/v1/portfolio")).json()
        assert port["cash_balance"] == pytest.approx(10_000.0)
        assert port["positions"] == []

        # 7. Run without stored frozen dataset -> 409
        async with factory() as sess:
            await sess.execute(
                update(ArenaRun).where(ArenaRun.run_id == run_id_a).values(dataset_json=None)
            )
            await sess.commit()
        r_missing = await alice_client.get(f"/api/v1/arena/runs/{run_id_a}/replay?cursor=0")
        assert r_missing.status_code == 409

    await dispose_engine()
