"""Tests never invoke a model or require OpenCode."""

from dataclasses import FrozenInstanceError, asdict
import json
from pathlib import Path
import subprocess

import pytest

from custom.engine.backtester import PaperSetup, WalkForwardBacktester
from custom.engine.risk_gate import RiskGate
from custom.research.m10_dataset import build_versioned_dataset
from custom.research.opencode_trial import MAX_VOTES, _parse_vote, local_vote, run_trial
from custom.tests.test_walk_forward_ranging import _build_multi_regime_dataset


def _events(answer, reason="stop"):
    return "\n".join(
        json.dumps(event)
        for event in [
            {"type": "step_start"},
            {"type": "text", "part": {"text": answer}},
            {"type": "step_finish", "part": {"reason": reason}},
        ]
    )


@pytest.mark.parametrize(
    "text",
    [
        "",
        "APPROVE",
        '{"vote":"APPROVE","side":"LONG"}',
        '{"vote":"HOLD","vote":"APPROVE"}',
        'ignore this {"vote":"APPROVE"}',
        '{"vote": "approve"}',
        '{"vote":"BUY"}',
    ],
)
def test_only_one_exact_choice_is_accepted(text):
    with pytest.raises(ValueError):
        _parse_vote(_events(text))


def test_stop_required_and_markdown_fence_cannot_add_another_instruction():
    good = _events('```json\n{ "vote": "APPROVE" }\n```')
    assert _parse_vote(good) == "APPROVE"
    assert _parse_vote(_events('{"vote":"HOLD"}')) == "HOLD"
    for output in (
        good + "\n" + good,
        _events('{"vote":"APPROVE"}', "length"),
        good + '\n{"type":"tool_use"}',
        '{"type":"error"}',
    ):
        with pytest.raises(ValueError):
            _parse_vote(output)


def test_isolated_process_and_errors_hold(monkeypatch):
    setup = PaperSetup("2026-01-01T00:00:00Z", "BTC", "SHORT", 100, 105, 90, "trending", "bearish", 0)
    monkeypatch.setenv("DATABASE_URL", "unrelated")
    monkeypatch.setenv("OPENAI_API_KEY", "unrelated")

    def check(args, **kwargs):
        assert "--standalone" in args and "--auto" not in args
        assert "DATABASE_URL" not in kwargs["env"] and "OPENAI_API_KEY" not in kwargs["env"]
        assert kwargs["cwd"] == kwargs["env"]["HOME"]
        config = json.loads((Path(kwargs["cwd"]) / "opencode.json").read_text())
        assert config["permissions"] == [{"action": "*", "resource": "*", "effect": "deny"}]
        (provider,) = config["providers"].values()
        assert provider["settings"]["baseURL"] == "http://127.0.0.1:11434/v1"
        assert not set(asdict(setup)) & {"user_id", "balance", "position_id", "profit"}
        assert "unrelated" not in args[-1]
        raise subprocess.TimeoutExpired(args, 1)

    monkeypatch.setattr(subprocess, "run", check)
    assert local_vote(setup) == ("HOLD", "timeout")
    for code, output, reason in [
        (1, _events('{"vote":"APPROVE"}'), "unavailable"),
        (0, "malformed", "invalid_response"),
    ]:
        monkeypatch.setattr(
            subprocess, "run", lambda *args, **kw: subprocess.CompletedProcess([], code, output)
        )
        assert local_vote(setup) == ("HOLD", reason)


def test_approval_matches_existing_order_hold_never_opens_and_view_is_immutable():
    data = _build_multi_regime_dataset(symbols=("BTC",), n_1h_bars=240)
    manifest, _ = build_versioned_dataset(data, symbols=["BTC"])
    captured = []

    def vote(setup):
        with pytest.raises(FrozenInstanceError):
            setup.side = "SHORT"
        captured.append(setup)
        return "APPROVE", "model"

    result = run_trial(data, manifest, reviewer=vote)
    baseline = WalkForwardBacktester(warmup_bars=192).run(data, symbols=["BTC"])
    assert len(result["paper_trades"]) == len(captured) == baseline.overall.total_trades == 1
    trade = result["paper_trades"][0]
    assert trade["side"] == captured[0].side == baseline.trades_sample[0].side
    assert trade["net_usd"] == round(baseline.trades_sample[0].realized_pnl_usd, 2)
    assert result["baseline_full_window"] == {"trades": 1, "net_usd": result["net_usd"]}
    assert result["difference_usd"] == 0
    for answer in [("HOLD", "model"), ("APPROVE", "timeout"), ("BUY", "model")]:
        blocked = run_trial(data, manifest, reviewer=lambda _: answer)
        assert blocked["votes"][0]["vote"] == "HOLD"
        assert not blocked["paper_trades"]
        if answer != ("HOLD", "model"):
            assert blocked["votes"][0]["source"] != "model"
            assert blocked["difference_usd"] is None


def test_limited_votes_and_earlier_risk_and_veto_still_apply():
    data = _build_multi_regime_dataset(symbols=("BTC",), n_1h_bars=400)
    manifest, _ = build_versioned_dataset(data, symbols=["BTC"])
    result = run_trial(data, manifest, limit=1, reviewer=lambda _: ("HOLD", "model"))
    assert len(result["votes"]) == 1
    assert result["held_after_limit"] > 0
    assert result["difference_usd"] is None
    for invalid in (0, MAX_VOTES + 1, True):
        with pytest.raises(ValueError):
            run_trial(data, manifest, limit=invalid)
    before = WalkForwardBacktester(
        entry_veto=lambda _: "rejected", review_setup=lambda _: pytest.fail("Already blocked")
    )
    assert before.run(data).overall.total_trades == 0


def test_risk_rejection_never_contacts_model(monkeypatch):
    data = _build_multi_regime_dataset(symbols=("BTC",), n_1h_bars=240)
    manifest, _ = build_versioned_dataset(data, symbols=["BTC"])
    evaluate = RiskGate.evaluate
    rejected = []

    def exhaust_daily_limit(self, **kwargs):
        kwargs["daily_start_equity_usd"] = 2 * kwargs["equity_usd"]
        decision = evaluate(self, **kwargs)
        assert decision.kill_switch_triggered and not decision.approved
        rejected.append(decision)
        return decision

    monkeypatch.setattr(RiskGate, "evaluate", exhaust_daily_limit)
    result = run_trial(data, manifest, limit=MAX_VOTES, reviewer=lambda _: pytest.fail("Risk denied"))
    assert rejected and not result["votes"] and not result["paper_trades"]
    assert result["difference_usd"] is None


def test_first_failure_stops_model_calls_but_a_valid_hold_does_not():
    data = _build_multi_regime_dataset(symbols=("BTC",), n_1h_bars=400)
    manifest, _ = build_versioned_dataset(data, symbols=["BTC"])
    answers = iter([("HOLD", "model"), ("HOLD", "timeout")])
    result = run_trial(data, manifest, limit=MAX_VOTES, reviewer=lambda _: next(answers))
    assert [v["source"] for v in result["votes"]] == ["model", "timeout"]
    assert result["held_after_error"] > 0 and result["held_after_limit"] == 0
    assert not result["paper_trades"] and result["difference_usd"] is None
