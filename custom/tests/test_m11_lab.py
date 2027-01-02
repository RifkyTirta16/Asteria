"""M11 has no network or model dependency in CI."""

from contextlib import contextmanager
from copy import deepcopy
import json

import httpx
import pytest

from custom.research import m11_lab as lab
from custom.research import m11_local as local
from custom.research import m11_report as report
from custom.research.m10_dataset import build_versioned_dataset, save_versioned_dataset
from custom.tests.test_walk_forward_ranging import _build_multi_regime_dataset


@pytest.fixture()
def bundle(tmp_path):
    data = _build_multi_regime_dataset(symbols=("BTC",), n_1h_bars=240)
    return save_versioned_dataset(tmp_path, *build_versioned_dataset(data, symbols=["BTC"]))[1]


def record(model, signals, answer):
    return {
        "model": model,
        "digest": "a" * 64,
        "ollama": "1.2.3",
        "protocol": local.protocol(),
        "signals": local.fingerprint(signals),
        "votes": [{"id": s["id"], "seconds": 1, "answer": answer} for s in signals],
    }


def test_all_analyst_and_skeptic_combinations():
    for analyst in local.CHOICES["analyst"]:
        for skeptic in local.CHOICES["skeptic"]:
            approved = local.action({"analyst": analyst, "skeptic": skeptic}) == "APPROVE"
            assert approved == (analyst == "support" and skeptic == "clear")


def test_identical_schedule_full_replay_and_offline_journal(bundle, tmp_path, monkeypatch):
    windows, signals = lab.cohort([bundle])
    assert len(signals) == 1
    first, second, third = local.MODELS
    for model, risk in zip(local.MODELS, ("clear", "chop", "weak"), strict=True):
        local.save(
            tmp_path / local.filename(model), record(model, signals, {"analyst": "support", "skeptic": risk})
        )
    monkeypatch.setattr(httpx, "Client", lambda **kw: pytest.fail("Offline replay contacted model"))
    args = [
        "report",
        "--datasets",
        str(bundle),
        "--reviews",
        str(tmp_path),
        "--out",
        str(tmp_path / "report"),
    ]
    assert lab.main(args) == 0
    scores = json.loads((tmp_path / "report.json").read_text())["results"]
    assert scores[first]["periods"] == scores["no_ai"]["periods"]
    assert scores[first]["trades"] == 1 and scores[first]["delta_usd"] == 0
    for model in (second, third):
        score = scores[model]
        assert score["trades"] == 0 and score["status"] == "NO_TRADES"
        assert score["learning"]["avoided_losses"] + score["learning"]["missed_winners"] == 1
        assert score["journal"][0]["executed_net_usd"] is None
    assert "Tanpa AI" in (tmp_path / "report.md").read_text()
    assert windows[0].control["net_usd"] == scores["no_ai"]["periods"][0]["standard"]["net_usd"]


def test_no_future_price_or_outcome_reaches_model(bundle):
    windows, signals = lab.cohort([bundle])
    original = windows[0]
    data = deepcopy(original.dataset)
    first = original.setups[0]
    candles = data["BTC"]["candles"]["1h"]
    assert candles[-1].timestamp_ms > original.manifest["splits"]["test"]["start_ms"]
    candles[-1] = candles[-1].model_copy(update={"high": 2 * candles[-1].high})
    new_manifest, _ = build_versioned_dataset(data, symbols=["BTC"])
    altered = lab.baseline(new_manifest, data)
    assert altered.setups[0] == first
    assert altered.signals[0]["features"] == signals[0]["features"]
    body = local.request_body(local.MODELS[0], signals[0]["features"])
    assert set(json.loads(body["messages"][-1]["content"])) == {
        "direction",
        "regime_1h",
        "trend_1h",
        "trend_4h",
        "adx_1h",
        "adx_4h",
        "efficiency_1h",
        "atr_pct_1h",
        "stop_bps",
        "target_bps",
        "funding_bps",
        "round_trip_cost_bps",
    }
    assert "tools" not in body and first.close_utc not in str(body)


def test_reject_duplicate_windows_and_tampered_manifest(bundle):
    with pytest.raises(ValueError, match="Overlapping"):
        lab.cohort([bundle, bundle])
    data = json.loads(bundle.read_text())
    data["manifest"]["splits"]["test"]["start_ms"] += 3600000
    bundle.write_text(json.dumps(data))
    with pytest.raises(ValueError):
        lab.cohort([bundle])


def test_schedule_rejection(bundle):
    windows, _ = lab.cohort([bundle])
    with pytest.raises(ValueError, match="outside"):
        report.replay(windows[0], {"unknown"})


@pytest.mark.parametrize(
    "tamper", ["model", "digest", "protocol", "signals", "time", "id", "duplicated", "late", "extra"]
)
def test_vote_validation_rejects_mismatch_or_extra_instructions(tamper):
    signals = [{"id": "signal"}]
    model = local.MODELS[0]
    result = record(model, signals, {"analyst": "support", "skeptic": "clear"})
    vote = result["votes"][0]
    if tamper in result:
        result[tamper] = "wrong"
    elif tamper == "id":
        vote["id"] = "other"
    elif tamper == "time":
        vote["seconds"] = float("nan")
    elif tamper == "duplicated":
        result["votes"].append(vote)
    elif tamper == "late":
        vote["seconds"] = local.TIMEOUT
    else:
        vote["answer"]["size"] = 100
    with pytest.raises(ValueError):
        local.validate(result, model, signals)


def test_invalid_and_timeout_stop_after_one_call(tmp_path, monkeypatch):
    model = local.MODELS[0]
    signals = [{"id": str(i), "features": {"direction": "LONG"}} for i in range(4)]
    calls = []

    def handler(request):
        calls.append(request)
        raise httpx.ReadTimeout("test")

    @contextmanager
    def session(name):
        with httpx.Client(base_url=local.URL, transport=httpx.MockTransport(handler)) as client:
            yield client, "c" * 64, "1.2.3"

    monkeypatch.setattr(local, "session", session)
    assert not local.collect(model, signals, tmp_path)
    assert len(calls) == 1
    partial = json.loads((tmp_path / local.filename(model)).read_text())
    assert partial["votes"][0]["answer"] == {"error": "timeout"}
    assert not local.validate(partial, model, signals)
    with pytest.raises(FileExistsError):
        local.collect(model, signals, tmp_path)
    partial["votes"].append({**partial["votes"][0], "id": "1"})
    with pytest.raises(ValueError, match="Must stop"):
        local.validate(partial, model, signals)


@pytest.mark.parametrize("error", ["length", "tool", "mismatch", "duplicate", "malformed", "timeout", "none"])
def test_local_request_contract(error):
    model = local.MODELS[1]

    def handler(request):
        assert str(request.url) == "http://127.0.0.1:11434/api/chat"
        body = json.loads(request.content)
        assert body["model"] == model and body["stream"] is False
        assert body["think"] is False and body["format"] == local.FORMAT
        payload = {
            "done": True,
            "done_reason": "stop",
            "model": model,
            "message": {"role": "assistant", "content": '{"analyst":"mixed","skeptic":"cost"}'},
        }
        if error == "length":
            payload["done_reason"] = "length"
        elif error == "tool":
            payload["message"]["tool_calls"] = [{"name": "untrusted"}]
        elif error == "mismatch":
            payload["model"] = "wrong"
        elif error == "duplicate":
            payload["message"]["content"] = '{"analyst":"mixed","analyst":"support","skeptic":"clear"}'
        elif error == "malformed":
            payload["message"]["content"] = None
        elif error == "timeout":
            raise httpx.ReadTimeout("late")
        return httpx.Response(200, json=payload)

    with httpx.Client(base_url=local.URL, transport=httpx.MockTransport(handler)) as client:
        result = local.review(client, model, {})
    if error == "none":
        assert result["answer"] == {"analyst": "mixed", "skeptic": "cost"}
    else:
        assert result["answer"] == {"error": "timeout" if error == "timeout" else "invalid_response"}


def test_incomplete_or_missing_runs_are_not_ranked(tmp_path, bundle):
    windows, signals = lab.cohort([bundle])
    first, second, third = local.MODELS
    local.save(tmp_path / local.filename(first), record(first, signals, {"error": "unavailable"}))
    result = report.compare(windows, signals, tmp_path)
    assert result["results"][first] == {"status": "INCOMPLETE"}
    assert result["results"][second] == result["results"][third] == {"status": "MISSING"}
    assert not result["worker_activation_allowed"]
    assert result["observations"][first]["errors"] == 1
    with pytest.raises(ValueError):
        local.request_body("remote", {})


@pytest.mark.parametrize("mode", ["idle", "busy", "cloud", "missing", "swapped"])
def test_loopback_session_cannot_pull_or_unload_a_foreign_model(mode, monkeypatch):
    model = local.MODELS[0]
    tag = {"name": model, "digest": "a" * 64}
    calls = []
    active = False

    def handler(request):
        nonlocal active
        url = request.url
        assert (url.scheme, url.host, url.port) == ("http", "127.0.0.1", 11434)
        calls.append(url.path)
        if url.path == "/api/tags":
            return httpx.Response(200, json={"models": [] if mode == "missing" else [tag]})
        if url.path == "/api/show":
            data = {"details": {"format": "gguf"}}
            if mode == "cloud":
                data["remote_host"] = "external"
            return httpx.Response(200, json=data)
        if url.path == "/api/version":
            return httpx.Response(200, json={"version": "1.2.3"})
        if url.path == "/api/ps":
            running = {**tag, "digest": "b" * 64} if mode == "swapped" else tag
            return httpx.Response(200, json={"models": [running] if active or mode == "busy" else []})
        assert url.path == "/api/generate" and mode == "idle" and active
        assert json.loads(request.content) == {"model": model, "keep_alive": 0}
        return httpx.Response(200, json={})

    client = httpx.Client

    def build(**kwargs):
        assert kwargs["trust_env"] is False and kwargs["follow_redirects"] is False
        return client(transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(local.httpx, "Client", build)
    if mode in {"missing", "cloud", "busy"}:
        with pytest.raises(ValueError):
            with local.session(model):
                pytest.fail("unexpected session")
    else:
        with local.session(model):
            active = True
    assert calls.count("/api/generate") == int(mode == "idle")


def test_learning_counts_outcomes_separately_from_risk_denials():
    def entry(decision, net, executed=None):
        return {
            "side": "LONG",
            "regime_1h": "trending",
            "decision": decision,
            "baseline_net_usd": net,
            "executed": executed is not None,
            "executed_net_usd": executed,
        }

    summary = report.journal_summary(
        [entry("HOLD", -120), entry("HOLD", 90), entry("APPROVE", -70), entry("APPROVE", 50, 43)]
    )
    assert summary["avoided_losses"] == summary["missed_winners"] == 1
    assert summary["blocked_after_approval"] == 1
    assert summary["avoided_loss_usd_at_control_size"] == 120
    assert summary["missed_profit_usd_at_control_size"] == 90
    assert summary["by_context"][0]["net_usd"] == 43


def test_preload_uses_no_examples_or_labels():
    model = local.MODELS[1]

    def handler(request):
        body = json.loads(request.content)
        assert body["messages"] == [] and "prompt" not in body
        assert body["options"] == local.OPTIONS and body["model"] == model
        return httpx.Response(200, json={"done": True, "model": model})

    with httpx.Client(base_url=local.URL, transport=httpx.MockTransport(handler)) as client:
        assert local.preload(client, model) >= 0


def test_paired_comparison_only_includes_whole_shared_periods(tmp_path, bundle):
    windows, _ = lab.cohort([bundle])
    early = windows[0]
    later = deepcopy(early)
    later.manifest["dataset_id"] = "synthetic_later"
    later.signals[0]["id"] = "synthetic_later/signal"
    signals = early.signals + later.signals
    for i, model in enumerate(local.MODELS):
        decisions = record(model, signals, {"analyst": "support", "skeptic": "clear"})
        if i:
            decisions["votes"][1]["answer"] = {"error": "timeout"}
        local.save(tmp_path / local.filename(model), decisions)
    result = report.compare([early, later], signals, tmp_path)
    assert result["results"][local.MODELS[-1]] == {"status": "INCOMPLETE"}
    paired = result["common_complete_windows"]
    assert paired["datasets"] == [early.manifest["dataset_id"]]
    assert paired["signals"] == 1
    assert all(row["trades"] == 1 for row in paired["results"].values())
    assert "Periode yang diselesaikan semua model" in report.render(result)
    assert result["results"][local.MODELS[0]]["trades"] == 2


def test_mmap_changes_runtime_only_and_rejects_other_overrides():
    model = local.MODELS[1]
    features = {"direction": "SHORT"}
    expected = local.request_body(model, features)

    def handler(request):
        body = json.loads(request.content)
        assert body == {**expected, "options": {**local.OPTIONS, **local.MAPPED}}
        return httpx.Response(503)

    with httpx.Client(base_url=local.URL, transport=httpx.MockTransport(handler)) as client:
        assert local.review(client, model, features, mmap=True)["answer"] == {"error": "unavailable"}
    signals = [{"id": "s"}]
    saved = record(model, signals, {"analyst": "mixed", "skeptic": "chop"})
    saved["runtime_options"] = {"temperature": 1}
    with pytest.raises(ValueError):
        local.validate(saved, model, signals)


def test_gguf_review_contract_and_timeout():
    from custom.research import m11_gguf as gguf

    model = local.MODELS[1]
    features = {"direction": "LONG"}

    def make_client(handler):
        return httpx.Client(base_url="http://localhost", transport=httpx.MockTransport(handler))

    def ok_handler(request):
        body = json.loads(request.content)
        assert body["model"] == model
        assert body["response_format"]["json_schema"]["strict"] is True
        return httpx.Response(
            200,
            json={
                "model": model,
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {
                            "role": "assistant",
                            "content": '{"analyst":"support","skeptic":"cost"}',
                        },
                    }
                ],
            },
        )

    with make_client(ok_handler) as client:
        out = gguf.review(client, model, features)
    assert out["answer"] == {"analyst": "support", "skeptic": "cost"}

    def timeout_handler(request):
        raise httpx.ReadTimeout("slow")

    with make_client(timeout_handler) as client:
        assert gguf.review(client, model, features)["answer"] == {"error": "timeout"}

    with make_client(lambda req: httpx.Response(503)) as client:
        assert gguf.review(client, model, features)["answer"] == {"error": "unavailable"}

    with make_client(lambda req: httpx.Response(200, json={"choices": []})) as client:
        assert gguf.review(client, model, features)["answer"] == {"error": "invalid_response"}


def test_validate_rejects_bad_text_gguf_digest():
    model = local.MODELS[1]
    signals = [{"id": "s"}]
    valid_rec = record(model, signals, {"analyst": "oppose", "skeptic": "chop"})
    valid_rec["text_gguf"] = "b" * 64
    assert local.validate(valid_rec, model, signals) is True

    for bad in ("short", "Z" * 64, 123, None):
        bad_rec = {**valid_rec, "text_gguf": bad}
        with pytest.raises(ValueError, match="text GGUF digest"):
            local.validate(bad_rec, model, signals)
