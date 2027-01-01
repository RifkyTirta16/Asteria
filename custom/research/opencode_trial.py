"""One bounded BTC paper replay using an isolated OpenCode v2 process and local Ollama."""

from __future__ import annotations

import argparse
from dataclasses import asdict
import json
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
from time import monotonic
from typing import Callable

from custom.engine.backtester import PaperSetup
from custom.research.m10_benchmark import _checked_windows, check_window, prepare_window
from custom.research.m10_dataset import load_and_verify_versioned_dataset

MODEL = "qwen2.5-coder:3b"
PROVIDER = "asterialocal"
MODEL_ID = f"{PROVIDER}/{MODEL}"
MAX_VOTES = 9
TASK = (
    "Review one proposed simulated BTC position. No actions, tools or explanations. "
    "Reply with exactly one JSON object, either "
    '{"vote":"APPROVE"}'
    " or "
    '{"vote":"HOLD"}. '
    "Use HOLD if uncertain. Never change the order."
)


def _config() -> dict:
    return {
        "model": MODEL_ID,
        "providers": {
            PROVIDER: {
                "name": "Asteria local replay",
                "env": ["LOCAL_ONLY"],
                "package": "@opencode/ai/providers/openai-compatible",
                "settings": {"baseURL": "http://127.0.0.1:11434/v1"},
                "models": {MODEL: {"name": MODEL}},
            }
        },
        "permissions": [{"action": "*", "resource": "*", "effect": "deny"}],
        "agents": {"reviewer": {"description": "Paper vote", "prompt": TASK, "steps": 2}},
    }


def _parse_vote(output: str) -> str:
    events = [json.loads(line) for line in output.splitlines() if line.strip()]
    if [event["type"] for event in events] != ["step_start", "text", "step_finish"]:
        raise ValueError("Expected one completed answer")
    if events[-1]["part"]["reason"] != "stop":
        raise ValueError("Incomplete answer")
    answer = events[1]["part"]["text"].strip()
    # The small local model sometimes wraps the whole object in one Markdown fence.
    if answer.startswith("```json") and answer.endswith("```"):
        answer = answer[7:-3].strip()
    match = re.fullmatch(r'\{\s*"vote"\s*:\s*"(APPROVE|HOLD)"\s*\}', answer)
    if not match:
        raise ValueError("Unexpected vote")
    return match[1]


def local_vote(setup: PaperSetup) -> tuple[str, str]:
    binary = shutil.which("opencode") or str(Path.home() / ".opencode/bin/opencode")
    try:
        with TemporaryDirectory(prefix="asteria-local-vote-") as home:
            # No project, inherited API keys, chat sessions, plugins or user's OpenCode settings.
            env = {
                "HOME": home,
                "PATH": "/usr/bin:/bin",
                "LOCAL_ONLY": "local",
                "XDG_CONFIG_HOME": home + "/config",
                "XDG_CACHE_HOME": home + "/cache",
                "XDG_DATA_HOME": home + "/data",
                "XDG_STATE_HOME": home + "/state",
                "NO_PROXY": "127.0.0.1,localhost",
                "HTTP_PROXY": "http://127.0.0.1:1",
                "HTTPS_PROXY": "http://127.0.0.1:1",
            }
            (Path(home) / "opencode.json").write_text(json.dumps(_config()), encoding="utf-8")
            prompt = TASK + " Input: " + json.dumps(asdict(setup), allow_nan=False)
            run = subprocess.run(
                [
                    binary,
                    "run",
                    "--standalone",
                    "--format",
                    "json",
                    "--agent",
                    "reviewer",
                    "--model",
                    MODEL_ID,
                    "--title",
                    "Asteria paper vote",
                    prompt,
                ],
                cwd=home,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                timeout=90,
                check=False,
            )
            if run.returncode:
                return "HOLD", "unavailable"
            return _parse_vote(run.stdout), "model"
    except subprocess.TimeoutExpired:
        return "HOLD", "timeout"
    except OSError:
        return "HOLD", "unavailable"
    except ValueError, KeyError, TypeError, AttributeError:
        return "HOLD", "invalid_response"


def run_trial(
    dataset: dict,
    manifest: dict,
    *,
    limit: int = 1,
    reviewer: Callable[[PaperSetup], tuple[str, str]] = local_vote,
) -> dict:
    if type(limit) is not int or not 1 <= limit <= MAX_VOTES:
        raise ValueError(f"Choose 1 to {MAX_VOTES} votes per trial")
    _, start = _checked_windows(dataset, manifest, None)
    if "BTC" not in manifest["symbols"]:
        raise ValueError("BTC data is required")
    window = manifest["splits"]["test"]
    engine, data = prepare_window(dataset, ["BTC"], "regime_filtered", start, window["end_ms"])
    votes = []
    skipped = 0
    after_error = 0

    def review(setup: PaperSetup) -> str:
        nonlocal skipped, after_error
        # A stressed laptop or missing provider must not cause repeated long waits.
        if votes and votes[-1]["source"] != "model":
            after_error += 1
            return "HOLD"
        if len(votes) >= limit:
            skipped += 1
            return "HOLD"
        before = monotonic()
        vote, reason = reviewer(setup)
        if vote not in ("APPROVE", "HOLD"):
            reason = "invalid_response"
        if reason != "model":
            vote = "HOLD"
        votes.append(
            {
                "close_utc": setup.close_utc,
                "side": setup.side,
                "vote": vote,
                "source": reason,
                "elapsed_s": round(monotonic() - before, 2),
            }
        )
        return vote

    engine.review_setup = review
    result, trace = engine.run_detailed(data, symbols=["BTC"])
    check_window(result.overall, window)
    if len(trace.all_trades) != sum(v["vote"] == "APPROVE" for v in votes):
        raise ValueError("Paper ledger does not match approvals")
    clean_run = all(v["source"] == "model" for v in votes)
    net = sum(t.realized_pnl_usd for t in trace.all_trades)
    baseline, _ = prepare_window(dataset, ["BTC"], "regime_filtered", start, window["end_ms"])
    control, original = baseline.run_detailed(data, symbols=["BTC"])
    check_window(control.overall, window)
    original_net = sum(t.realized_pnl_usd for t in original.all_trades)
    comparable = bool(votes) and clean_run and skipped == 0
    return {
        "paper_only": True,
        "historical": True,
        "model": MODEL_ID,
        "dataset_id": manifest["dataset_id"],
        "profile": result.strategy_profile,
        "votes": votes,
        "held_after_limit": skipped,
        "held_after_error": after_error,
        "net_usd": round(net, 2),
        "baseline_full_window": {"trades": len(original.all_trades), "net_usd": round(original_net, 2)},
        "difference_usd": round(net - original_net, 2) if comparable else None,
        "paper_trades": [
            {
                "opened_utc": t.opened_at_utc.isoformat(),
                "side": t.side,
                "exit": t.close_reason,
                "net_usd": round(t.realized_pnl_usd, 2),
            }
            for t in trace.all_trades
        ],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--limit", type=int, choices=range(1, MAX_VOTES + 1), default=1)
    args = parser.parse_args(argv)
    manifest, dataset = load_and_verify_versioned_dataset(args.dataset)
    result = run_trial(dataset, manifest, limit=args.limit)
    print(json.dumps(result, indent=2, allow_nan=False))
    return 0 if result["votes"] and all(v["source"] == "model" for v in result["votes"]) else 2


if __name__ == "__main__":
    raise SystemExit(main())
