"""Unit tests for Agent JSON configs (upstream FinceptTerminal compatibility),
AI Trading Desk deterministic fallback, Skeptic crowding/whale checks, LLM error
transparency, API-key non-leakage regression, and CLI rendering.
"""

from __future__ import annotations

import importlib.util
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
import pytest
from rich.console import Console

from custom.cli import _build_console, build_arg_parser, main, run_once
from custom.data.hyperliquid import compute_timeframe_indicators
from custom.data.schemas import (
    Candle,
    MarketWhaleSnapshot,
    OnChainFlowSummary,
    OrderbookSummary,
    PerpMarketData,
    WhalePosition,
    WhaleWalletSnapshot,
)
from custom.engine.ai_desk import (
    ANALYST_CONFIG_FILENAME,
    DEFAULT_CLOUD_TIMEOUT_SECONDS,
    DEFAULT_CONFIGS_DIR,
    DEFAULT_OLLAMA_NUM_PREDICT,
    DEFAULT_OLLAMA_TIMEOUT_SECONDS,
    SKEPTIC_CONFIG_FILENAME,
    AITradingDesk,
    LLMProviderError,
    _strip_json_fences,
)
from custom.integration.upstream import AGENT_LOADER as UPSTREAM_AGENT_LOADER


# ---------------------------------------------------------------------------
# Helpers to Build Deterministic MarketWhaleSnapshots for Testing
# ---------------------------------------------------------------------------


def _trend_candles(start: float, step: float, count: int = 60, spread: float = 150.0) -> list[Candle]:
    base_ts = 1_700_000_000_000
    candles: list[Candle] = []
    for i in range(count):
        close = start + i * step
        open_px = close - step * 0.5
        candles.append(
            Candle(
                timestamp_ms=base_ts + i * 3_600_000,
                open=open_px,
                high=max(open_px, close) + spread,
                low=min(open_px, close) - spread,
                close=close,
                volume=500.0,
            )
        )
    return candles


def _make_snapshot(
    *,
    symbol: str = "BTC",
    direction: str = "bullish",
    funding_hourly: float = 0.00001,
    imbalance_ratio: float = 0.25,
    spread_bps: float = 1.0,
    whale_long_usd: float = 1_000_000.0,
    whale_short_usd: float = 100_000.0,
    whale_long_upnl_usd: float = 20_000.0,
    whale_short_upnl_usd: float = -5_000.0,
    whale_long_entry_mult: float = 0.98,
    whale_short_entry_mult: float = 1.02,
) -> MarketWhaleSnapshot:
    if direction == "bullish":
        step = 100.0
        base = 75_000.0
    elif direction == "bearish":
        step = -100.0
        base = 85_000.0
    else:
        step = 0.0
        base = 80_000.0

    c_4h = _trend_candles(base, step, count=60, spread=200.0)
    c_1h = _trend_candles(base, step, count=60, spread=200.0)
    c_15m = _trend_candles(base, step, count=60, spread=100.0)

    tf_4h = compute_timeframe_indicators("4h", c_4h)
    tf_1h = compute_timeframe_indicators("1h", c_1h)
    tf_15m = compute_timeframe_indicators("15m", c_15m)
    mark = tf_1h.last_close

    half_spread = mark * (spread_bps / 20_000.0)
    bid_ntl = 500_000.0 * (1.0 + imbalance_ratio)
    ask_ntl = 500_000.0 * (1.0 - imbalance_ratio)
    ob = OrderbookSummary(
        best_bid=mark - half_spread,
        best_ask=mark + half_spread,
        mid_price=mark,
        spread_bps=spread_bps,
        bid_notional_top_n=max(0.0, bid_ntl),
        ask_notional_top_n=max(0.0, ask_ntl),
        imbalance_ratio=imbalance_ratio,
        levels=10,
    )

    market = PerpMarketData(
        symbol=symbol,
        mark_price=mark,
        oracle_price=mark,
        mid_price=mark,
        funding_rate_hourly=funding_hourly,
        funding_rate_annualized_pct=funding_hourly * 24.0 * 365.0 * 100.0,
        open_interest_coins=10_000.0,
        open_interest_usd=10_000.0 * mark,
        volume_24h_usd=1_500_000_000.0,
        prev_day_price=mark * 0.99,
        change_24h_pct=1.0,
        orderbook=ob,
        timeframes={"4h": tf_4h, "1h": tf_1h, "15m": tf_15m},
    )

    positions: list[WhalePosition] = []
    if whale_long_usd > 0:
        positions.append(
            WhalePosition(
                wallet="0x010461c14e146ac35fe42271bdc1134ee31c703a",
                label="Whale Long",
                symbol=symbol,
                side="LONG",
                size_coins=whale_long_usd / mark,
                notional_usd=whale_long_usd,
                entry_price=mark * whale_long_entry_mult,
                liquidation_price=mark * 0.70,
                unrealized_pnl_usd=whale_long_upnl_usd,
            )
        )
    if whale_short_usd > 0:
        positions.append(
            WhalePosition(
                wallet="0x1e37a337ed460039d1b15bd3bc489de789768d5e",
                label="Whale Short",
                symbol=symbol,
                side="SHORT",
                size_coins=whale_short_usd / mark,
                notional_usd=whale_short_usd,
                entry_price=mark * whale_short_entry_mult,
                liquidation_price=mark * 1.30,
                unrealized_pnl_usd=whale_short_upnl_usd,
            )
        )

    whale_snap = WhaleWalletSnapshot(
        wallet="0x010461c14e146ac35fe42271bdc1134ee31c703a",
        label="Combined Test Whale",
        account_value_usd=10_000_000.0,
        total_notional_usd=whale_long_usd + whale_short_usd,
        withdrawable_usd=5_000_000.0,
        positions=positions,
        fetch_error=None,
    )

    return MarketWhaleSnapshot(
        collected_at_utc=datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc),
        symbols=[symbol],
        markets={symbol: market},
        whales=[whale_snap],
        onchain_flows=OnChainFlowSummary(
            status="disabled_no_api_key",
            reason="ETHERSCAN_API_KEY not configured in .env",
            monitored_wallets=3,
        ),
        warnings=[],
    )


# ---------------------------------------------------------------------------
# 1. Upstream FinceptTerminal AgentCard.from_dict() Compatibility Tests
# ---------------------------------------------------------------------------


def test_agent_configs_load_cleanly_via_upstream_agent_loader() -> None:
    assert UPSTREAM_AGENT_LOADER.exists(), f"Missing upstream loader: {UPSTREAM_AGENT_LOADER}"

    spec = importlib.util.spec_from_file_location("upstream_agent_loader", UPSTREAM_AGENT_LOADER)
    assert spec is not None and spec.loader is not None
    loader_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loader_mod)
    AgentCard = loader_mod.AgentCard

    for filename, expected_id in (
        (ANALYST_CONFIG_FILENAME, "crypto_futures_analyst"),
        (SKEPTIC_CONFIG_FILENAME, "bear_skeptic_agent"),
    ):
        cfg_path = DEFAULT_CONFIGS_DIR / filename
        assert cfg_path.exists()
        raw = json.loads(cfg_path.read_text(encoding="utf-8"))
        card = AgentCard.from_dict(raw)

        assert card.id == expected_id
        assert card.name
        assert card.description
        assert card.category == "trading"
        assert card.version
        assert card.provider == "local"
        assert isinstance(card.capabilities, list) and len(card.capabilities) >= 3
        assert isinstance(card.config, dict)
        assert isinstance(card.config.get("model"), dict)
        assert card.config["model"].get("provider")
        assert card.config["model"].get("model_id")
        assert isinstance(card.config.get("instructions"), str) and len(card.config["instructions"]) > 100
        assert "healthy_net_notional_usd" in card.config["instructions"]
        assert "bagholder_warning" in card.config["instructions"]
        assert isinstance(card.config.get("tools"), list) and len(card.config["tools"]) >= 1
        assert card.config.get("output_format") in ("json", "text")

        # Round-trip to_dict()
        as_dict = card.to_dict()
        assert as_dict["id"] == expected_id


# ---------------------------------------------------------------------------
# 2. Deterministic Fallback End-to-End Tests (Zero API Keys)
# ---------------------------------------------------------------------------


def test_deterministic_fallback_runs_with_zero_api_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in ("LLM_PROVIDER", "GEMINI_API_KEY", "OPENAI_API_KEY", "DEEPSEEK_API_KEY"):
        monkeypatch.delenv(var, raising=False)

    desk = AITradingDesk(mode="auto")

    # Bullish setup -> LONG proposal
    bull_snap = _make_snapshot(direction="bullish", funding_hourly=0.00001, imbalance_ratio=0.30)
    res_bull = desk.analyze_symbol(bull_snap, "BTC")
    assert res_bull.analysis_mode == "deterministic_fallback"
    assert res_bull.provider_used == "deterministic"
    assert res_bull.analyst_opinion.stance == "LONG"
    assert res_bull.skeptic_opinion.role == "skeptic"
    assert res_bull.vetoed_by_skeptic is False
    assert res_bull.proposal.side == "LONG"
    assert res_bull.proposal.entry_price is not None
    assert res_bull.proposal.stop_loss is not None and res_bull.proposal.stop_loss < res_bull.proposal.entry_price
    assert res_bull.proposal.take_profit is not None and res_bull.proposal.take_profit > res_bull.proposal.entry_price
    assert any("No LLM API key configured" in n for n in res_bull.notes)

    # Bearish setup -> SHORT proposal
    bear_snap = _make_snapshot(
        direction="bearish",
        funding_hourly=-0.00001,
        imbalance_ratio=-0.30,
        whale_long_usd=50_000.0,
        whale_short_usd=1_000_000.0,
    )
    res_bear = desk.analyze_symbol(bear_snap, "BTC")
    assert res_bear.proposal.side == "SHORT"
    assert res_bear.proposal.stop_loss > res_bear.proposal.entry_price
    assert res_bear.proposal.take_profit < res_bear.proposal.entry_price

    # Neutral setup -> PASS proposal
    neut_snap = _make_snapshot(direction="neutral", imbalance_ratio=0.0, whale_long_usd=0.0, whale_short_usd=0.0)
    res_neut = desk.analyze_symbol(neut_snap, "BTC")
    assert res_neut.analyst_opinion.stance == "PASS"
    assert res_neut.proposal.side == "PASS"


# ---------------------------------------------------------------------------
# 3. Bear Skeptic Crowding & Contrary Whale Veto/Flag Tests
# ---------------------------------------------------------------------------


def test_skeptic_vetoes_extreme_funding_crowding() -> None:
    desk = AITradingDesk(mode="deterministic")
    crowded_snap = _make_snapshot(
        direction="bullish",
        funding_hourly=0.0006,  # 0.06%/hr (~525% APR) extreme crowding against LONG!
        imbalance_ratio=0.35,
        whale_long_usd=1_500_000.0,
        whale_short_usd=100_000.0,
    )
    res = desk.analyze_symbol(crowded_snap, "BTC")
    assert res.analyst_opinion.stance == "LONG"
    assert res.skeptic_opinion.stance == "VETO"
    assert res.vetoed_by_skeptic is True
    assert res.proposal.side == "PASS"
    assert any("funding" in f.lower() for f in res.skeptic_opinion.risk_flags)


def test_skeptic_flags_and_vetoes_contrary_whale_exposure() -> None:
    desk = AITradingDesk(mode="deterministic")

    # Moderate contrary whales ($600k short vs $100k long -> excess $500k >= $250k, < $1M) -> CAUTION
    caution_snap = _make_snapshot(
        direction="bullish",
        funding_hourly=0.00001,
        imbalance_ratio=0.30,
        whale_long_usd=100_000.0,
        whale_short_usd=600_000.0,
    )
    res_caution = desk.analyze_symbol(caution_snap, "BTC")
    assert res_caution.analyst_opinion.stance == "LONG"
    assert any("contrary whale" in f.lower() for f in res_caution.skeptic_opinion.risk_flags)
    assert res_caution.skeptic_opinion.stance in ("CAUTION", "VETO")

    # Massive contrary whales ($3.5M short vs $500k long -> excess $3M >= $2M) -> VETO
    veto_snap = _make_snapshot(
        direction="bullish",
        funding_hourly=0.00001,
        imbalance_ratio=0.30,
        whale_long_usd=500_000.0,
        whale_short_usd=3_500_000.0,
    )
    res_veto = desk.analyze_symbol(veto_snap, "BTC")
    assert res_veto.analyst_opinion.stance == "LONG"
    assert res_veto.skeptic_opinion.stance == "VETO"
    assert res_veto.vetoed_by_skeptic is True
    assert res_veto.proposal.side == "PASS"
    assert any("contrary whale" in f.lower() for f in res_veto.skeptic_opinion.risk_flags)


# ---------------------------------------------------------------------------
# 4. Transparent LLM Provider Errors & API-Key Non-Leakage Regression (#8/#9)
# ---------------------------------------------------------------------------


def test_invalid_and_missing_llm_provider_surfaces_in_notes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    snap = _make_snapshot()

    # Invalid provider name with fallback -> notes explain exact error
    desk_invalid = AITradingDesk(mode="unknown_provider", allow_fallback=True)
    res_invalid = desk_invalid.analyze_symbol(snap, "BTC")
    assert res_invalid.analysis_mode == "deterministic_fallback"
    assert any("Invalid LLM provider" in n for n in res_invalid.notes)

    # Missing key with fallback -> notes explain missing key
    desk_missing_key = AITradingDesk(mode="openai", allow_fallback=True)
    res_missing = desk_missing_key.analyze_symbol(snap, "BTC")
    assert res_missing.analysis_mode == "deterministic_fallback"
    assert any("OPENAI_API_KEY is not configured" in n for n in res_missing.notes)

    # allow_fallback=False raises LLMProviderError explicitly
    desk_strict = AITradingDesk(mode="openai", allow_fallback=False)
    with pytest.raises(LLMProviderError, match="OPENAI_API_KEY"):
        desk_strict.analyze_symbol(snap, "BTC")


def test_gemini_http_error_uses_header_and_never_leaks_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    secret_key = "SUPER_SECRET_GEMINI_KEY_XYZ987654"
    monkeypatch.setenv("GEMINI_API_KEY", secret_key)

    captured_requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured_requests.append(request)
        return httpx.Response(403, json={"error": {"message": f"Forbidden for {secret_key}"}})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    try:
        desk = AITradingDesk(mode="gemini", allow_fallback=True, http_client=client)
        res = desk.analyze_symbol(_make_snapshot(), "BTC")
    finally:
        client.close()

    assert len(captured_requests) == 1
    req = captured_requests[0]
    # Header auth used, NOT query string
    assert req.headers.get("x-goog-api-key") == secret_key
    assert "key=" not in str(req.url)
    assert secret_key not in str(req.url)

    # Fallback error surfaced cleanly in notes, WITHOUT leaking the secret key anywhere!
    assert res.analysis_mode == "deterministic_fallback"
    assert any("LLM call failed" in n for n in res.notes)
    assert any("Forbidden" in n for n in res.notes)
    dumped = res.model_dump_json()
    assert secret_key not in dumped


def test_gemini_35_flash_lite_payload_and_thought_skip(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GEMINI_MODEL", raising=False)
    monkeypatch.setenv("GEMINI_API_KEY", "test-gemini-key")
    captured_requests: list[httpx.Request] = []
    call_count = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal call_count
        call_count += 1
        captured_requests.append(request)
        assert str(request.url) == (
            "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.5-flash-lite:generateContent"
        )
        assert request.headers.get("x-goog-api-key") == "test-gemini-key"
        assert "key=" not in str(request.url)
        body = json.loads(request.content.decode("utf-8"))
        gen_cfg = body["generationConfig"]
        assert gen_cfg["thinkingConfig"] == {"thinkingLevel": "MINIMAL"}
        assert "temperature" not in gen_cfg
        assert "thinkingBudget" not in gen_cfg["thinkingConfig"]
        if call_count == 1:
            payload_text = json.dumps(
                {
                    "stance": "LONG",
                    "thesis": "Gemini 3.5 Flash-Lite bullish confluence.",
                    "entry_price": 80900.0,
                    "stop_loss": 79900.0,
                    "take_profit": 83100.0,
                    "invalidation_condition": "Break below 79900",
                    "key_drivers": ["4h/1h bullish"],
                    "risk_flags": [],
                }
            )
        else:
            payload_text = json.dumps(
                {
                    "verdict": "PROCEED",
                    "thesis": "Clean risk geometry.",
                    "key_drivers": ["Healthy whales"],
                    "risk_flags": [],
                    "invalidation_triggers": ["Break below 79900"],
                }
            )
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {"thought": True, "text": "internal scratchpad"},
                                {"text": payload_text},
                            ]
                        }
                    }
                ]
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    try:
        desk = AITradingDesk(mode="gemini", allow_fallback=False, http_client=client)
        res = desk.analyze_symbol(_make_snapshot(), "BTC")
    finally:
        client.close()

    assert len(captured_requests) == 2
    assert res.analysis_mode == "llm"
    assert res.provider_used == "gemini:gemini-3.5-flash-lite"
    assert res.analyst_opinion.stance == "LONG"
    assert res.skeptic_opinion.stance == "PROCEED"


def test_mocked_llm_debate_happy_path_and_skeptic_veto(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "test-openai-key")
    call_count = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            content = json.dumps(
                {
                    "stance": "LONG",
                    "thesis": "Mock LLM bullish confluence on BTC.",
                    "entry_price": 80900.0,
                    "stop_loss": 79900.0,
                    "take_profit": 83100.0,
                    "invalidation_condition": "Break below 79900",
                    "key_drivers": ["4h/1h bullish"],
                    "risk_flags": [],
                }
            )
        else:
            content = json.dumps(
                {
                    "verdict": "VETO",
                    "thesis": "Mock Bear Skeptic vetoes due to liquidity trap.",
                    "key_drivers": ["Stop-hunt risk"],
                    "risk_flags": ["Trap above swing high"],
                    "invalidation_triggers": ["Rejection at 81000"],
                }
            )
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    try:
        desk = AITradingDesk(mode="openai", allow_fallback=False, http_client=client)
        res = desk.analyze_symbol(_make_snapshot(), "BTC")
    finally:
        client.close()

    assert res.analysis_mode == "llm"
    assert res.provider_used.startswith("openai:")
    assert res.analyst_opinion.stance == "LONG"
    assert res.skeptic_opinion.stance == "VETO"
    assert res.vetoed_by_skeptic is True
    assert res.proposal.side == "PASS"


# ---------------------------------------------------------------------------
# 5. CLI Dashboard Smoke Test (Mocked Snapshot, Rich & JSON Output)
# ---------------------------------------------------------------------------


def test_cli_run_once_renders_rich_and_json(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    snap = _make_snapshot(symbol="BTC", direction="bullish")
    monkeypatch.setattr("custom.cli.collect_market_whale_snapshot", lambda **kwargs: snap)

    db_file = tmp_path / "cli_paper.db"
    console = Console(record=True, width=140)
    code = run_once(
        symbols=["BTC"],
        mode="deterministic",
        leverage=3.0,
        db_path=str(db_file),
        initial_balance_usd=10_000.0,
        paper_execute="BTC",
        as_json=False,
        console=console,
    )
    assert code == 0
    rendered = console.export_text()
    assert "PAPER ONLY (NO LIVE EXECUTION)" in rendered
    assert "DETERMINISTIC FALLBACK" in rendered
    assert "ETHERSCAN: DISABLED" in rendered
    assert "BTC" in rendered

    # Clear stdout buffer from the Rich render call before testing strict --json output
    capsys.readouterr()

    # JSON output mode must emit strict parseable JSON
    code_json = run_once(
        symbols=["BTC"],
        mode="deterministic",
        leverage=3.0,
        db_path=str(db_file),
        initial_balance_usd=10_000.0,
        as_json=True,
    )
    assert code_json == 0
    captured = capsys.readouterr()
    payload: dict[str, Any] = json.loads(
        captured.out,
        parse_constant=lambda c: (_ for _ in ()).throw(ValueError(f"Non-JSON constant: {c}")),
    )
    assert payload["paper_trading_only"] is True
    assert "BTC" in payload["snapshot"]["markets"]
    assert "BTC" in payload["risk_decisions"]
    # Verify paper_execute opened the BTC position and paper_close closes it cleanly
    open_positions = payload["account_state"]["open_positions"]
    if open_positions:
        pos_id = open_positions[0]["position_id"]
        code_close = run_once(
            symbols=["BTC"],
            mode="deterministic",
            leverage=3.0,
            db_path=str(db_file),
            initial_balance_usd=10_000.0,
            paper_close=pos_id,
            as_json=True,
        )
        assert code_close == 0
        close_payload = json.loads(capsys.readouterr().out)
        assert close_payload["paper_action"]["action"] == "paper_close"
        assert close_payload["paper_action"]["success"] is True
        assert close_payload["account_state"]["open_positions"] == []


# ---------------------------------------------------------------------------
# 6. Whale Conviction Quality: Bagholders vs In-Profit Whales in AI Desk
# ---------------------------------------------------------------------------


def test_analyst_withholds_whale_bonus_for_underwater_bagholders_and_skeptic_flags_overhang() -> None:
    desk = AITradingDesk(mode="deterministic")

    # Baseline: in-profit LONG whales ($2M LONG, +$150k uPnL) -> Analyst gets +0.50 whale credit
    snap_in_profit = _make_snapshot(
        direction="bullish",
        imbalance_ratio=0.0,
        whale_long_usd=2_000_000.0,
        whale_short_usd=0.0,
        whale_long_upnl_usd=150_000.0,
        whale_long_entry_mult=0.92,
    )
    res_profit = desk.analyze_symbol(snap_in_profit, "BTC")
    score_profit = res_profit.analyst_opinion.raw_metrics_used["composite_score"]

    # Bagholder scenario: identical market, $2M LONG whales are deeply underwater (-$400k uPnL)
    snap_bagholder = _make_snapshot(
        direction="bullish",
        imbalance_ratio=0.0,
        whale_long_usd=2_000_000.0,
        whale_short_usd=0.0,
        whale_long_upnl_usd=-400_000.0,
        whale_long_entry_mult=1.25,
    )
    res_bag = desk.analyze_symbol(snap_bagholder, "BTC")
    score_bag = res_bag.analyst_opinion.raw_metrics_used["composite_score"]

    # Bullish whale credit (+0.50) must be withheld for underwater bagholders!
    assert score_profit - score_bag == pytest.approx(0.50)
    assert res_bag.analyst_opinion.raw_metrics_used["whale_bagholder_warning"] is True
    assert res_bag.analyst_opinion.raw_metrics_used["whale_signal_quality"] == "underwater_bagholders"
    assert any("bagholder" in f.lower() for f in res_bag.analyst_opinion.risk_flags)

    # Bear Skeptic must flag Underwater Bagholder Overhang
    assert any("underwater bagholder overhang" in f.lower() for f in res_bag.skeptic_opinion.risk_flags)
    assert res_bag.skeptic_opinion.stance in ("CAUTION", "VETO")


def test_skeptic_flags_and_vetoes_in_profit_whale_divergence_even_when_raw_net_aligned() -> None:
    desk = AITradingDesk(mode="deterministic")

    # Raw net is +$2.5M LONG, BUT all $3M LONGs are underwater bagholders (-$600k uPnL)
    # while $500k SHORTs are IN PROFIT (+$80k uPnL) -> healthy_net = -$500k (CAUTION)
    snap_div_caution = _make_snapshot(
        direction="bullish",
        imbalance_ratio=0.30,
        whale_long_usd=3_000_000.0,
        whale_short_usd=500_000.0,
        whale_long_upnl_usd=-600_000.0,
        whale_short_upnl_usd=80_000.0,
        whale_long_entry_mult=1.25,
        whale_short_entry_mult=1.18,
    )
    res_caution = desk.analyze_symbol(snap_div_caution, "BTC")
    assert res_caution.analyst_opinion.stance == "LONG"
    assert res_caution.analyst_opinion.raw_metrics_used["whale_healthy_net_notional_usd"] == pytest.approx(-500_000.0)
    assert any("in-profit whale divergence" in f.lower() for f in res_caution.skeptic_opinion.risk_flags)
    assert any("underwater bagholder overhang" in f.lower() for f in res_caution.skeptic_opinion.risk_flags)

    # Strong in-profit SHORT whale dominance ($1.5M in-profit SHORT vs $0 in-profit LONG,
    # even though raw LONG bagholders are $3M) -> Bear Skeptic must VETO!
    snap_div_veto = _make_snapshot(
        direction="bullish",
        imbalance_ratio=0.30,
        whale_long_usd=3_000_000.0,
        whale_short_usd=1_500_000.0,
        whale_long_upnl_usd=-600_000.0,
        whale_short_upnl_usd=250_000.0,
        whale_long_entry_mult=1.25,
        whale_short_entry_mult=1.18,
    )
    res_veto = desk.analyze_symbol(snap_div_veto, "BTC")
    assert res_veto.analyst_opinion.stance == "LONG"
    assert res_veto.skeptic_opinion.stance == "VETO"
    assert res_veto.vetoed_by_skeptic is True
    assert res_veto.proposal.side == "PASS"
    assert any("in-profit whale divergence" in f.lower() for f in res_veto.skeptic_opinion.risk_flags)


# ---------------------------------------------------------------------------
# 7. Responsive CLI Rendering Tests (width=80 & width=140)
# ---------------------------------------------------------------------------


def test_cli_responsive_rendering_80_and_140_cols_no_truncation(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    # Verify _build_console honors explicit COLUMNS env var even when TERM=dumb
    monkeypatch.setenv("TERM", "dumb")
    monkeypatch.setenv("COLUMNS", "140")
    assert _build_console().width == 140
    monkeypatch.setenv("COLUMNS", "80")
    assert _build_console().width == 80

    # Build multi-symbol snapshot (BTC, ETH, SOL) with underwater bagholders & in-profit SHORT
    btc_snap = _make_snapshot(
        symbol="BTC",
        direction="bullish",
        whale_long_usd=3_000_000.0,
        whale_short_usd=500_000.0,
        whale_long_upnl_usd=-650_000.0,
        whale_short_upnl_usd=120_000.0,
        whale_long_entry_mult=1.25,
        whale_short_entry_mult=1.20,
    )
    eth_snap = _make_snapshot(
        symbol="ETH",
        direction="neutral",
        whale_long_usd=2_000_000.0,
        whale_short_usd=0.0,
        whale_long_upnl_usd=180_000.0,
        whale_long_entry_mult=0.90,
    )
    sol_snap = _make_snapshot(
        symbol="SOL",
        direction="bullish",
        whale_long_usd=1_000_000.0,
        whale_short_usd=350_000.0,
        whale_long_upnl_usd=-95_000.0,
        whale_short_upnl_usd=65_000.0,
        whale_long_entry_mult=1.10,
        whale_short_entry_mult=1.20,
    )

    # Set distinct realistic mark prices on BTC, ETH, SOL
    btc_mkt = btc_snap.markets["BTC"].model_copy(update={"mark_price": 60500.0})
    eth_mkt = eth_snap.markets["ETH"].model_copy(update={"mark_price": 1688.50})
    sol_mkt = sol_snap.markets["SOL"].model_copy(update={"mark_price": 73.85})

    combined = MarketWhaleSnapshot(
        collected_at_utc=datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc),
        symbols=["BTC", "ETH", "SOL"],
        markets={"BTC": btc_mkt, "ETH": eth_mkt, "SOL": sol_mkt},
        whales=[*btc_snap.whales, *eth_snap.whales, *sol_snap.whales],
        onchain_flows=OnChainFlowSummary(
            status="disabled_no_api_key",
            reason="ETHERSCAN_API_KEY not configured in .env",
            monitored_wallets=3,
        ),
    )

    monkeypatch.setattr("custom.cli.collect_market_whale_snapshot", lambda **kwargs: combined)
    db_file = tmp_path / "responsive_cli.db"

    for width in (80, 140):
        console = Console(width=width, height=50, record=True)
        code = run_once(
            symbols=["BTC", "ETH", "SOL"],
            mode="deterministic",
            leverage=3.0,
            db_path=str(db_file),
            initial_balance_usd=10_000.0,
            as_json=False,
            console=console,
        )
        assert code == 0
        text = console.export_text()

        # All symbols and full mark prices render cleanly with ZERO `$…` truncation!
        for expected in ("BTC", "ETH", "SOL", "$60,500.00", "$1,688.50", "$73.850", "LONG", "SHORT"):
            assert expected in text, f"Missing {expected!r} at width={width}"
        assert "$…" not in text, f"Found currency truncation '$…' at width={width}"

        # Whale quality badges render cleanly for both underwater bagholders & in-profit whales
        assert "BAGHOLDERS" in text, f"Missing BAGHOLDERS badge at width={width}"
        assert "IN-PROFIT LONG" in text, f"Missing IN-PROFIT LONG badge at width={width}"


# ---------------------------------------------------------------------------
# 8. Ollama CPU Support: Provider-Aware Timeouts, Payload Options, <think> Strip, CLI --llm-timeout
# ---------------------------------------------------------------------------


def test_provider_aware_timeout_defaults_env_override_and_validation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("LLM_TIMEOUT_SECONDS", raising=False)
    desk = AITradingDesk(mode="auto")

    assert desk._resolve_timeout("ollama") == pytest.approx(DEFAULT_OLLAMA_TIMEOUT_SECONDS)
    assert desk._resolve_timeout("ollama") == pytest.approx(180.0)
    for cloud in ("gemini", "openai", "deepseek"):
        assert desk._resolve_timeout(cloud) == pytest.approx(DEFAULT_CLOUD_TIMEOUT_SECONDS)
        assert desk._resolve_timeout(cloud) == pytest.approx(30.0)

    # Env override takes precedence over provider defaults
    monkeypatch.setenv("LLM_TIMEOUT_SECONDS", "240.5")
    assert desk._resolve_timeout("ollama") == pytest.approx(240.5)
    assert desk._resolve_timeout("gemini") == pytest.approx(240.5)

    # Explicit constructor arg takes precedence over env override
    desk_explicit = AITradingDesk(mode="ollama", http_timeout_seconds=95.0)
    assert desk_explicit._resolve_timeout("ollama") == pytest.approx(95.0)

    # Invalid explicit timeout rejected at construction
    for bad_arg in (0.0, -10.0, float("nan"), float("inf")):
        with pytest.raises(ValueError, match="http_timeout_seconds"):
            AITradingDesk(mode="ollama", http_timeout_seconds=bad_arg)

    # Invalid LLM_TIMEOUT_SECONDS env raises ValueError loudly (not silently swallowed!)
    for bad_env in ("not_a_number", "0", "-15", "nan", "inf"):
        monkeypatch.setenv("LLM_TIMEOUT_SECONDS", bad_env)
        with pytest.raises(ValueError, match="LLM_TIMEOUT_SECONDS"):
            desk._resolve_timeout("ollama")


def test_ollama_payload_options_num_predict_and_think_handling(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("LLM_TIMEOUT_SECONDS", raising=False)
    monkeypatch.setenv("OLLAMA_MODEL", "qwen2.5-coder:3b")
    monkeypatch.setenv("OLLAMA_NUM_PREDICT", "384")
    monkeypatch.setenv("OLLAMA_THINK", "false")

    sent_payloads: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        sent_payloads.append(body)
        if len(sent_payloads) == 1:
            content = json.dumps(
                {
                    "stance": "PASS",
                    "thesis": "Mock Ollama Analyst PASS.",
                    "entry_price": None,
                    "stop_loss": None,
                    "take_profit": None,
                    "invalidation_condition": "None",
                    "key_drivers": ["Mixed TFs"],
                    "risk_flags": [],
                }
            )
        else:
            content = json.dumps(
                {
                    "verdict": "PROCEED",
                    "thesis": "Mock Ollama Skeptic confirms PASS.",
                    "key_drivers": ["No directional trade"],
                    "risk_flags": ["Bagholders noted"],
                    "invalidation_triggers": [],
                }
            )
        return httpx.Response(200, json={"message": {"content": content}})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    try:
        desk = AITradingDesk(mode="ollama", allow_fallback=False, http_client=client)
        res = desk.analyze_symbol(_make_snapshot(symbol="SOL"), "SOL")
    finally:
        client.close()

    assert res.analysis_mode == "llm"
    assert res.provider_used == "ollama:qwen2.5-coder:3b"
    assert len(sent_payloads) == 2
    for payload in sent_payloads:
        assert payload["model"] == "qwen2.5-coder:3b"
        assert payload["stream"] is False
        assert payload["format"] == "json"
        assert payload["think"] is False
        assert payload["options"]["num_predict"] == 384

    # When OLLAMA_THINK=true and OLLAMA_NUM_PREDICT exceeds max_tokens, cap at min(max_tokens, num_predict)
    monkeypatch.setenv("OLLAMA_THINK", "true")
    monkeypatch.setenv("OLLAMA_NUM_PREDICT", "9999")
    sent_payloads.clear()
    client2 = httpx.Client(transport=httpx.MockTransport(handler))
    try:
        desk2 = AITradingDesk(mode="ollama", allow_fallback=False, http_client=client2)
        desk2.analyze_symbol(_make_snapshot(symbol="SOL"), "SOL")
    finally:
        client2.close()
    assert sent_payloads[0]["think"] is True
    assert sent_payloads[0]["options"]["num_predict"] == 2048  # capped by config max_tokens=2048

    # Invalid OLLAMA_NUM_PREDICT or OLLAMA_THINK must raise ValueError loudly
    monkeypatch.setenv("OLLAMA_NUM_PREDICT", "-5")
    client3 = httpx.Client(transport=httpx.MockTransport(handler))
    try:
        desk3 = AITradingDesk(mode="ollama", allow_fallback=True, http_client=client3)
        with pytest.raises(ValueError, match="OLLAMA_NUM_PREDICT"):
            desk3.analyze_symbol(_make_snapshot(symbol="SOL"), "SOL")
    finally:
        client3.close()

    monkeypatch.setenv("OLLAMA_NUM_PREDICT", str(DEFAULT_OLLAMA_NUM_PREDICT))
    monkeypatch.setenv("OLLAMA_THINK", "maybe")
    client4 = httpx.Client(transport=httpx.MockTransport(handler))
    try:
        desk4 = AITradingDesk(mode="ollama", allow_fallback=True, http_client=client4)
        with pytest.raises(ValueError, match="OLLAMA_THINK"):
            desk4.analyze_symbol(_make_snapshot(symbol="SOL"), "SOL")
    finally:
        client4.close()


def test_strip_think_tags_before_json_parsing_unit_and_ollama_e2e(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    raw = (
        "<THINK>\nStep 1: check {fake: brace} inside reasoning\nStep 2: decide PASS\n</THINK>\n"
        "```json\n{\"stance\": \"PASS\", \"thesis\": \"Clean JSON\"}\n```"
    )
    cleaned = _strip_json_fences(raw)
    assert json.loads(cleaned) == {"stance": "PASS", "thesis": "Clean JSON"}

    # End-to-end mocked Ollama returning <think>...</think> + JSON
    monkeypatch.setenv("OLLAMA_MODEL", "qwen3.5:4b")
    monkeypatch.delenv("OLLAMA_NUM_PREDICT", raising=False)
    monkeypatch.delenv("OLLAMA_THINK", raising=False)
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            txt = (
                "<think>Reasoning about SOL...</think>\n"
                '{"stance":"PASS","thesis":"Think-stripped Analyst PASS.","entry_price":null,'
                '"stop_loss":null,"take_profit":null,"invalidation_condition":"N/A",'
                '"key_drivers":["4h bullish, 1h neutral"],"risk_flags":[]}'
            )
        else:
            txt = (
                "<think>Checking whales...</think>\n"
                '{"verdict":"PROCEED","thesis":"Think-stripped Skeptic confirms PASS.",'
                '"key_drivers":["Bagholders"],"risk_flags":["Underwater longs"],'
                '"invalidation_triggers":[]}'
            )
        return httpx.Response(200, json={"message": {"content": txt}})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    try:
        desk = AITradingDesk(mode="ollama", allow_fallback=False, http_client=client)
        res = desk.analyze_symbol(_make_snapshot(symbol="SOL"), "SOL")
    finally:
        client.close()

    assert res.analysis_mode == "llm"
    assert res.analyst_opinion.thesis == "Think-stripped Analyst PASS."
    assert res.skeptic_opinion.thesis == "Think-stripped Skeptic confirms PASS."


def test_cli_llm_timeout_parsing_and_validation(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    parser = build_arg_parser()
    parsed_default = parser.parse_args(["--symbols", "SOL", "--mode", "ollama"])
    assert parsed_default.llm_timeout is None

    parsed_custom = parser.parse_args(["--symbols", "SOL", "--mode", "ollama", "--llm-timeout", "240"])
    assert parsed_custom.llm_timeout == pytest.approx(240.0)

    # Non-positive --llm-timeout rejected cleanly with exit code 2
    assert main(["--symbols", "SOL", "--mode", "ollama", "--llm-timeout", "0"]) == 2
    assert main(["--symbols", "SOL", "--mode", "ollama", "--llm-timeout", "-5"]) == 2

    # Verify run_once forwards llm_timeout into AITradingDesk(http_timeout_seconds=...)
    captured_timeouts: list[Any] = []
    real_init = AITradingDesk.__init__

    def spy_init(self: AITradingDesk, *args: Any, **kwargs: Any) -> None:
        captured_timeouts.append(kwargs.get("http_timeout_seconds"))
        real_init(self, *args, **kwargs)

    snap = _make_snapshot(symbol="SOL", direction="neutral")
    monkeypatch.setattr("custom.cli.collect_market_whale_snapshot", lambda **kwargs: snap)
    monkeypatch.setattr(AITradingDesk, "__init__", spy_init)

    code = run_once(
        symbols=["SOL"],
        mode="deterministic",
        leverage=3.0,
        db_path=str(tmp_path / "timeout_test.db"),
        initial_balance_usd=10_000.0,
        llm_timeout=210.0,
        console=Console(width=100, height=40, record=True),
    )
    assert code == 0
    assert captured_timeouts == [210.0]
