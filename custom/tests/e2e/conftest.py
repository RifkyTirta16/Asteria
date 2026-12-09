"""Shared fixtures, local mock Hyperliquid HTTP+WS servers, AST/repo scanners, and deterministic builders for E2E tests."""

from __future__ import annotations

import ast
import http.server
import importlib
import inspect
import json
import math
import os
import pkgutil
import shutil
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator, Mapping, Optional, Sequence

import pytest
from pydantic import BaseModel
from websockets.exceptions import ConnectionClosed
from websockets.sync.server import serve as ws_serve

from custom.data.hyperliquid import TIMEFRAME_INTERVAL_MS, compute_timeframe_indicators
from custom.data.schemas import (
    Candle,
    FundingHistoryPoint,
    MarketWhaleSnapshot,
    OnChainFlowSummary,
    OrderbookSummary,
    PerpMarketData,
    WhaleWalletSnapshot,
)
from custom.engine.models import ClosedTrade, PaperPosition, TradeProposal

PROJECT_ROOT = Path(__file__).resolve().parents[3]
CUSTOM_DIR = PROJECT_ROOT / "custom"
FINCEPT_TERMINAL_DIR = PROJECT_ROOT / "FinceptTerminal"
REPORTS_DIR = CUSTOM_DIR / "reports"
_VENV_CANDIDATE = PROJECT_ROOT / ".venv" / "bin" / "python"
VENV_PYTHON = _VENV_CANDIDATE if _VENV_CANDIDATE.exists() else Path(sys.executable)

_MS_PER_HOUR = 3_600_000
_FUNDING_PAGE_LIMIT = 500
_MAX_HYPERLIQUID_CANDLES = 5000


def pytest_configure(config: pytest.Config) -> None:
    """Register custom pytest markers without touching repo-root config files."""
    config.addinivalue_line(
        "markers",
        "live: tests that call real external public APIs (Hyperliquid).",
    )


# ---------------------------------------------------------------------------
# Strict JSON & Resilient Inspection Helpers
# ---------------------------------------------------------------------------


def reject_nonfinite_json_constant(constant: str) -> Any:
    """`json.loads(..., parse_constant=...)` callback rejecting NaN/Infinity."""
    raise ValueError(f"Non-finite JSON constant not allowed: {constant!r}")


def strict_json_loads(raw_text: str) -> Any:
    """Parse JSON while strictly forbidding NaN, Infinity, and -Infinity."""
    return json.loads(raw_text, parse_constant=reject_nonfinite_json_constant)


def assert_all_numbers_finite(obj: Any, path: str = "$") -> None:
    """Recursively verify every float in a JSON-decoded structure is finite."""
    if isinstance(obj, float):
        assert math.isfinite(obj), f"Non-finite float at {path}: {obj!r}"
        return
    if isinstance(obj, dict):
        for k, v in obj.items():
            assert_all_numbers_finite(v, f"{path}.{k}")
        return
    if isinstance(obj, list):
        for idx, item in enumerate(obj):
            assert_all_numbers_finite(item, f"{path}[{idx}]")


def collect_keys_and_strings(obj: Any) -> tuple[set[str], set[str]]:
    """Collect all dictionary keys and string values (lowercased) from a JSON tree."""
    keys: set[str] = set()
    strings: set[str] = set()

    def _walk(node: Any) -> None:
        if isinstance(node, dict):
            for k, v in node.items():
                keys.add(str(k).lower())
                _walk(v)
        elif isinstance(node, list):
            for item in node:
                _walk(item)
        elif isinstance(node, str):
            strings.add(node.lower())

    _walk(obj)
    return keys, strings


def get_attr_or_key(record: Any, name: str, default: Any = None) -> Any:
    """Read attribute from model/dataclass or key from dict/Row."""
    if isinstance(record, Mapping):
        return record.get(name, default)
    if hasattr(record, name):
        return getattr(record, name)
    try:
        return record[name]
    except (KeyError, IndexError, TypeError):
        return default


def call_with_supported_kwargs(fn: Any, **candidate_kwargs: Any) -> Any:
    """Call `fn` passing only parameters accepted by its signature (plus aliases).

    Supports `as_of_ms` / `end_ms` interoperability for SnapshotStore queries while
    preserving strict parameter passing.
    """
    sig = inspect.signature(fn)
    params = sig.parameters
    accepts_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
    if accepts_var_kw:
        return fn(**{k: v for k, v in candidate_kwargs.items() if v is not None})

    resolved: dict[str, Any] = {}
    for key, val in candidate_kwargs.items():
        if val is None:
            continue
        if key in params:
            resolved[key] = val
        elif key == "as_of_ms" and "end_ms" in params:
            resolved["end_ms"] = val
        elif key == "as_of_ms" and "max_timestamp_ms" in params:
            resolved["max_timestamp_ms"] = val
        elif key == "as_of_ms" and "to_ms" in params:
            resolved["to_ms"] = val
    return fn(**resolved)


# ---------------------------------------------------------------------------
# Subprocess Runner & Process-Tree Cleanup Helpers
# ---------------------------------------------------------------------------


def terminate_process_tree(
    proc: subprocess.Popen[Any],
    *,
    sig: int = signal.SIGTERM,
    timeout: float = 5.0,
) -> Optional[int]:
    """Terminate a process group cleanly (`SIGTERM` then `SIGKILL` on timeout)."""
    try:
        pgid = os.getpgid(proc.pid)
    except ProcessLookupError:
        return proc.poll()

    if proc.poll() is None:
        try:
            os.killpg(pgid, sig)
        except ProcessLookupError:
            return proc.poll()
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(pgid, signal.SIGKILL)
            except ProcessLookupError:
                return proc.poll()
            proc.wait(timeout=5.0)
    return proc.returncode


@pytest.fixture
def managed_processes() -> Iterator[list[subprocess.Popen[Any]]]:
    """Track spawned `Popen` process groups and guarantee clean teardown."""
    procs: list[subprocess.Popen[Any]] = []
    try:
        yield procs
    finally:
        for proc in reversed(procs):
            if proc.poll() is None:
                terminate_process_tree(proc, sig=signal.SIGTERM, timeout=5.0)


def assert_process_group_gone(pgid: int) -> None:
    """Assert no live process remains in `pgid`."""
    with pytest.raises(ProcessLookupError):
        os.killpg(pgid, 0)


def find_lingering_processes(cmdline_substring: str) -> list[tuple[int, str]]:
    """Scan `/proc/<pid>/cmdline` for non-zombie processes matching `cmdline_substring`."""
    matches: list[tuple[int, str]] = []
    self_pid = os.getpid()
    proc_root = Path("/proc")
    if not proc_root.exists():
        return matches

    for entry in proc_root.iterdir():
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        if pid == self_pid:
            continue
        try:
            stat_raw = (entry / "stat").read_text(encoding="utf-8", errors="ignore")
            rparen = stat_raw.rfind(")")
            if rparen != -1 and len(stat_raw) > rparen + 2:
                state_char = stat_raw[rparen + 2]
                if state_char == "Z":
                    continue
            cmdline_bytes = (entry / "cmdline").read_bytes()
        except (FileNotFoundError, PermissionError, ProcessLookupError, OSError):
            continue
        if not cmdline_bytes:
            continue
        cmdline = cmdline_bytes.replace(b"\x00", b" ").decode("utf-8", errors="replace").strip()
        if cmdline_substring in cmdline:
            matches.append((pid, cmdline))
    return matches


def run_cli_subprocess(
    args: Sequence[str],
    *,
    env: Optional[Mapping[str, str]] = None,
    timeout: float = 30.0,
    stdin_text: Optional[str] = None,
    module: str = "custom.cli",
) -> subprocess.CompletedProcess[str]:
    """Run `python -m <module> ...` in an isolated session with guaranteed cleanup."""
    child_env = os.environ.copy()
    child_env.setdefault("ETHERSCAN_API_KEY", "")
    child_env.setdefault("NO_PROXY", "127.0.0.1,localhost")
    if env:
        child_env.update(env)

    proc = subprocess.Popen(
        [str(VENV_PYTHON), "-m", module, *args],
        cwd=str(PROJECT_ROOT),
        env=child_env,
        stdin=subprocess.PIPE if stdin_text is not None else subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    try:
        stdout, stderr = proc.communicate(input=stdin_text, timeout=timeout)
    except subprocess.TimeoutExpired:
        terminate_process_tree(proc, sig=signal.SIGKILL, timeout=5.0)
        raise
    return subprocess.CompletedProcess(
        args=proc.args,
        returncode=proc.returncode if proc.returncode is not None else -1,
        stdout=stdout,
        stderr=stderr,
    )


# ---------------------------------------------------------------------------
# Local Mock Hyperliquid HTTP + WebSocket Server (Offline Subprocess E2E)
# ---------------------------------------------------------------------------

_MOCK_BOOTSTRAP_SCRIPT = """
import os
import runpy
import sys
import custom.data.hyperliquid as hl
import custom.data.ws_feed as wsf

info_url = os.environ["MOCK_HL_INFO_URL"]
ws_url = os.environ["MOCK_HL_WS_URL"]
hl.HYPERLIQUID_INFO_URL = info_url
hl.post_info.__kwdefaults__ = {**(hl.post_info.__kwdefaults__ or {}), "url": info_url}
wsf.HYPERLIQUID_WS_URL = ws_url
wsf.HyperliquidWebSocketFeed.__init__.__kwdefaults__ = {
    **(wsf.HyperliquidWebSocketFeed.__init__.__kwdefaults__ or {}),
    "url": ws_url,
}
sys.argv = ["custom.cli", *sys.argv[1:]]
runpy.run_module("custom.cli", run_name="__main__")
"""


@dataclass
class MockHyperliquidState:
    """Mutable state controlling offline mock Hyperliquid HTTP + WS servers."""

    marks: dict[str, float] = field(
        default_factory=lambda: {"BTC": 60500.0, "ETH": 2500.0, "SOL": 150.0}
    )
    funding_hourly: float = 0.00001
    ws_mode: str = "normal"  # "normal" | "empty"
    mutate_whale_on_cycle2: bool = True
    flaky_wallet_error: bool = False
    flaky_wallet_address: str = "0x53f8f390fd4f70941c5d160a964f6893c8dbceff"
    directional_wallet_address: str = "0x07fd993f0fa3a185f7207adccd29f7a87404689d"
    http_requests: list[dict[str, Any]] = field(default_factory=list)
    ws_frames_sent: int = 0
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _wallet_calls: dict[str, int] = field(default_factory=dict)

    def next_wallet_call(self, wallet: str) -> int:
        key = wallet.lower()
        with self._lock:
            cnt = self._wallet_calls.get(key, 0) + 1
            self._wallet_calls[key] = cnt
            return cnt

    def record_http_request(self, payload: dict[str, Any]) -> None:
        with self._lock:
            self.http_requests.append(payload)

    def inc_ws_frames(self) -> None:
        with self._lock:
            self.ws_frames_sent += 1


class MockHyperliquidServer:
    """Combined local HTTP + WS Hyperliquid mock with subprocess runner helpers."""

    def __init__(
        self,
        *,
        state: MockHyperliquidState,
        info_url: str,
        ws_url: str,
        managed_procs: list[subprocess.Popen[Any]],
    ) -> None:
        self.state = state
        self.info_url = info_url
        self.ws_url = ws_url
        self._managed_procs = managed_procs

    def _child_env(self, extra_env: Optional[Mapping[str, str]] = None) -> dict[str, str]:
        env = os.environ.copy()
        env["MOCK_HL_INFO_URL"] = self.info_url
        env["MOCK_HL_WS_URL"] = self.ws_url
        env["ETHERSCAN_API_KEY"] = ""
        env["NO_PROXY"] = "127.0.0.1,localhost"
        env["no_proxy"] = "127.0.0.1,localhost"
        if extra_env:
            env.update(extra_env)
        return env

    def popen_cli(
        self,
        args: Sequence[str],
        *,
        env: Optional[Mapping[str, str]] = None,
    ) -> subprocess.Popen[str]:
        """Launch `custom.cli` in a new session routed to local mock HTTP+WS servers."""
        proc = subprocess.Popen(
            [str(VENV_PYTHON), "-c", _MOCK_BOOTSTRAP_SCRIPT, *args],
            cwd=str(PROJECT_ROOT),
            env=self._child_env(env),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            start_new_session=True,
        )
        self._managed_procs.append(proc)
        return proc

    def run_cli(
        self,
        args: Sequence[str],
        *,
        timeout: float = 30.0,
        env: Optional[Mapping[str, str]] = None,
    ) -> subprocess.CompletedProcess[str]:
        """Run `custom.cli` synchronously against local mock HTTP+WS servers."""
        proc = self.popen_cli(args, env=env)
        try:
            stdout, stderr = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            terminate_process_tree(proc, sig=signal.SIGKILL, timeout=5.0)
            raise
        return subprocess.CompletedProcess(
            args=proc.args,
            returncode=proc.returncode if proc.returncode is not None else -1,
            stdout=stdout,
            stderr=stderr,
        )


def _generate_mock_candles(
    coin: str,
    interval: str,
    start_ms: int,
    end_ms: int,
    base_px: float,
) -> list[dict[str, Any]]:
    interval_ms = TIMEFRAME_INTERVAL_MS.get(interval, _MS_PER_HOUR)
    if end_ms < start_ms:
        return []
    first_ts = ((start_ms + interval_ms - 1) // interval_ms) * interval_ms
    if first_ts > end_ms:
        return []
    total_possible = ((end_ms - first_ts) // interval_ms) + 1
    count = min(total_possible, _MAX_HYPERLIQUID_CANDLES)
    # Keep recent window if capped at 5000 bars
    if total_possible > _MAX_HYPERLIQUID_CANDLES:
        first_ts = first_ts + (total_possible - _MAX_HYPERLIQUID_CANDLES) * interval_ms

    out: list[dict[str, Any]] = []
    prev_close = max(1.0, base_px * 0.85)
    for idx in range(count):
        ts = first_ts + idx * interval_ms
        # Deterministic trend + slight oscillation
        wave = 0.002 * ((idx % 7) - 3)
        drift = 0.00015 * idx
        close_px = max(1.0, base_px * (0.85 + drift) * (1.0 + wave))
        high_px = max(prev_close, close_px) * 1.003
        low_px = min(prev_close, close_px) * 0.997
        out.append(
            {
                "t": ts,
                "T": ts + interval_ms - 1,
                "s": coin,
                "i": interval,
                "o": f"{prev_close:.4f}",
                "h": f"{high_px:.4f}",
                "l": f"{low_px:.4f}",
                "c": f"{close_px:.4f}",
                "v": "1500.0",
            }
        )
        prev_close = close_px
    return out


def _generate_mock_funding(
    coin: str,
    start_ms: int,
    end_ms: int,
    hourly_rate: float,
) -> list[dict[str, Any]]:
    if end_ms < start_ms:
        return []
    first_ts = ((start_ms + _MS_PER_HOUR - 1) // _MS_PER_HOUR) * _MS_PER_HOUR
    out: list[dict[str, Any]] = []
    ts = first_ts
    while ts <= end_ms and len(out) < _FUNDING_PAGE_LIMIT:
        out.append(
            {
                "coin": coin,
                "fundingRate": f"{hourly_rate:.8f}",
                "premium": "0.00001",
                "time": ts,
            }
        )
        ts += _MS_PER_HOUR
    return out


@pytest.fixture
def mock_hyperliquid_server(
    managed_processes: list[subprocess.Popen[Any]],
) -> Iterator[MockHyperliquidServer]:
    """Start local 127.0.0.1 HTTP `/info` and WebSocket mock servers for offline E2E."""
    state = MockHyperliquidState()

    class _Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            # Silence BaseHTTPRequestHandler stderr noise without bare pass
            _ = (format, args)

        def _send_json(self, status: int, payload: Any) -> None:
            raw = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            raw_body = self.rfile.read(length) if length > 0 else b"{}"
            body = json.loads(raw_body.decode("utf-8"))
            state.record_http_request(body)
            req_type = body.get("type")

            if req_type == "metaAndAssetCtxs":
                syms = list(state.marks.keys())
                universe = [{"name": s} for s in syms]
                ctxs = []
                for s in syms:
                    px = state.marks[s]
                    ctxs.append(
                        {
                            "markPx": f"{px:.4f}",
                            "oraclePx": f"{px:.4f}",
                            "midPx": f"{px:.4f}",
                            "funding": f"{state.funding_hourly:.8f}",
                            "openInterest": "12000.0",
                            "dayNtlVlm": "500000000.0",
                            "prevDayPx": f"{px * 0.99:.4f}",
                        }
                    )
                self._send_json(200, [{"universe": universe}, ctxs])
                return

            if req_type == "l2Book":
                coin = str(body.get("coin", "BTC")).upper()
                px = state.marks.get(coin, 100.0)
                bid_px = px * 0.9999
                ask_px = px * 1.0001
                self._send_json(
                    200,
                    {
                        "coin": coin,
                        "time": int(time.time() * 1000),
                        "levels": [
                            [{"px": f"{bid_px:.4f}", "sz": "10.0", "n": 2}],
                            [{"px": f"{ask_px:.4f}", "sz": "8.0", "n": 2}],
                        ],
                    },
                )
                return

            if req_type == "candleSnapshot":
                req = body.get("req") or {}
                coin = str(req.get("coin", "BTC")).upper()
                interval = str(req.get("interval", "1h"))
                start_ms = int(req.get("startTime", 0))
                end_ms = int(req.get("endTime", int(time.time() * 1000)))
                px = state.marks.get(coin, 100.0)
                candles = _generate_mock_candles(coin, interval, start_ms, end_ms, px)
                self._send_json(200, candles)
                return

            if req_type == "fundingHistory":
                coin = str(body.get("coin", "BTC")).upper()
                start_ms = int(body.get("startTime", 0))
                end_ms = int(body.get("endTime", int(time.time() * 1000)))
                pts = _generate_mock_funding(coin, start_ms, end_ms, state.funding_hourly)
                self._send_json(200, pts)
                return

            if req_type == "clearinghouseState":
                user = str(body.get("user", "")).lower()
                call_num = state.next_wallet_call(user)
                if state.flaky_wallet_error and user == state.flaky_wallet_address.lower():
                    self._send_json(503, {"error": "simulated 503 for flaky whale wallet"})
                    return
                if user == state.directional_wallet_address.lower():
                    notional = (
                        650_000.0
                        if (state.mutate_whale_on_cycle2 and call_num >= 2)
                        else 500_000.0
                    )
                    entry_px = 60_000.0
                    szi = notional / entry_px
                    self._send_json(
                        200,
                        {
                            "marginSummary": {
                                "accountValue": "2500000.0",
                                "totalNtlPos": f"{notional:.2f}",
                            },
                            "withdrawable": "2000000.0",
                            "assetPositions": [
                                {
                                    "position": {
                                        "coin": "BTC",
                                        "szi": f"{szi:.6f}",
                                        "positionValue": f"{notional:.2f}",
                                        "entryPx": f"{entry_px:.2f}",
                                        "liquidationPx": "35000.0",
                                        "unrealizedPnl": "5000.0",
                                        "leverage": {"type": "isolated", "value": 3},
                                        "marginUsed": f"{notional / 3.0:.2f}",
                                    }
                                }
                            ],
                        },
                    )
                    return

                self._send_json(
                    200,
                    {
                        "marginSummary": {
                            "accountValue": "1000000.0",
                            "totalNtlPos": "0.0",
                        },
                        "withdrawable": "1000000.0",
                        "assetPositions": [],
                    },
                )
                return

            self._send_json(400, {"error": f"Unknown request type: {req_type!r}"})

    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    http_port = httpd.server_address[1]
    http_thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    http_thread.start()

    def _ws_handler(websocket: Any) -> None:
        try:
            for raw in websocket:
                msg = json.loads(raw)
                method = msg.get("method")
                if method == "ping":
                    websocket.send(json.dumps({"channel": "pong"}))
                    continue
                if method == "subscribe":
                    sub = msg.get("subscription") or {}
                    websocket.send(json.dumps({"channel": "subscriptionResponse", "data": sub}))
                    if state.ws_mode == "empty":
                        continue
                    sub_type = sub.get("type")
                    now_ms = int(time.time() * 1000)
                    if sub_type == "allMids":
                        mids = {s: f"{px:.4f}" for s, px in state.marks.items()}
                        websocket.send(json.dumps({"channel": "allMids", "data": {"mids": mids}}))
                        state.inc_ws_frames()
                    elif sub_type == "l2Book":
                        coin = str(sub.get("coin", "BTC")).upper()
                        px = state.marks.get(coin, 100.0)
                        frame = {
                            "channel": "l2Book",
                            "data": {
                                "coin": coin,
                                "time": now_ms,
                                "levels": [
                                    [{"px": f"{px * 0.9999:.4f}", "sz": "12.0", "n": 2}],
                                    [{"px": f"{px * 1.0001:.4f}", "sz": "8.0", "n": 2}],
                                ],
                            },
                        }
                        websocket.send(json.dumps(frame))
                        state.inc_ws_frames()
        except ConnectionClosed as exc:
            _ = exc

    ws_server = ws_serve(_ws_handler, "127.0.0.1", 0)
    ws_port = ws_server.socket.getsockname()[1]
    ws_thread = threading.Thread(target=ws_server.serve_forever, daemon=True)
    ws_thread.start()

    try:
        yield MockHyperliquidServer(
            state=state,
            info_url=f"http://127.0.0.1:{http_port}/info",
            ws_url=f"ws://127.0.0.1:{ws_port}",
            managed_procs=managed_processes,
        )
    finally:
        for proc in reversed(managed_processes):
            if proc.poll() is None:
                terminate_process_tree(proc, sig=signal.SIGTERM, timeout=5.0)
        ws_server.shutdown()
        httpd.shutdown()
        httpd.server_close()
        ws_thread.join(timeout=3.0)
        http_thread.join(timeout=3.0)


# ---------------------------------------------------------------------------
# Static AST, Import & Repository Hygiene Scanners
# ---------------------------------------------------------------------------


def iter_custom_python_files(*, include_tests: bool = True) -> list[Path]:
    """Return sorted `.py` files inside `custom/` (excluding `__pycache__`)."""
    files: list[Path] = []
    for path in sorted(CUSTOM_DIR.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        if not include_tests and "tests" in path.relative_to(CUSTOM_DIR).parts:
            continue
        files.append(path)
    return files


def find_bare_or_silent_excepts(paths: Sequence[Path]) -> list[str]:
    """Detect any `except:` or `except ...: pass` / `...` across `paths`."""
    violations: list[str] = []
    for py_path in paths:
        rel = str(py_path.relative_to(PROJECT_ROOT))
        source = py_path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=rel)
        for node in ast.walk(tree):
            if not isinstance(node, ast.ExceptHandler):
                continue
            if node.type is None:
                violations.append(f"{rel}:{node.lineno}: bare except:")
                continue
            body = [
                stmt
                for stmt in node.body
                if not (
                    isinstance(stmt, ast.Expr)
                    and isinstance(stmt.value, ast.Constant)
                    and isinstance(stmt.value.value, str)
                )
            ]
            if not body:
                violations.append(f"{rel}:{node.lineno}: empty except body")
            elif all(
                isinstance(stmt, ast.Pass)
                or (
                    isinstance(stmt, ast.Expr)
                    and isinstance(stmt.value, ast.Constant)
                    and stmt.value.value is Ellipsis
                )
                for stmt in body
            ):
                violations.append(f"{rel}:{node.lineno}: silent except body (pass/... only)")
    return violations


def extract_module_imports(py_path: Path) -> set[str]:
    """Return all imported module/package names in `py_path` via AST."""
    tree = ast.parse(py_path.read_text(encoding="utf-8"), filename=str(py_path))
    imports: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imports.add(alias.name)
                imports.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            imports.add(node.module)
            imports.add(node.module.split(".")[0])
    return imports


def _is_strict_config_call(expr: ast.AST) -> bool:
    if not isinstance(expr, ast.Call):
        return False
    func_name = (
        expr.func.id
        if isinstance(expr.func, ast.Name)
        else expr.func.attr if isinstance(expr.func, ast.Attribute) else ""
    )
    if func_name != "ConfigDict":
        return False
    for kw in expr.keywords:
        if (
            kw.arg == "allow_inf_nan"
            and isinstance(kw.value, ast.Constant)
            and kw.value.value is False
        ):
            return True
    return False


def audit_pydantic_allow_inf_nan(*, include_tests: bool = False) -> tuple[list[str], int]:
    """Audit all Pydantic BaseModel subclasses via static AST + runtime `pkgutil`."""
    violations: list[str] = []
    targets = iter_custom_python_files(include_tests=include_tests)

    # Pass 1: Static AST inheritance resolution
    class_bases: dict[str, list[str]] = {}
    class_strict: dict[str, bool] = {}
    class_loc: dict[str, str] = {}
    for py_path in targets:
        rel = str(py_path.relative_to(PROJECT_ROOT))
        tree = ast.parse(py_path.read_text(encoding="utf-8"), filename=rel)
        for node in ast.walk(tree):
            if not isinstance(node, ast.ClassDef):
                continue
            bases: list[str] = []
            for base in node.bases:
                if isinstance(base, ast.Name):
                    bases.append(base.id)
                elif isinstance(base, ast.Attribute):
                    bases.append(base.attr)
            has_strict = False
            for stmt in node.body:
                if isinstance(stmt, ast.Assign):
                    for t in stmt.targets:
                        if isinstance(t, ast.Name) and t.id == "model_config":
                            if _is_strict_config_call(stmt.value):
                                has_strict = True
                elif (
                    isinstance(stmt, ast.AnnAssign)
                    and isinstance(stmt.target, ast.Name)
                    and stmt.target.id == "model_config"
                    and stmt.value is not None
                ):
                    if _is_strict_config_call(stmt.value):
                        has_strict = True
            key = f"{rel}:{node.name}"
            class_bases[key] = bases
            class_strict[key] = has_strict
            class_loc[key] = f"{rel}:{node.lineno}"

    by_short_name: dict[str, list[str]] = {}
    for full_key in class_bases:
        short = full_key.split(":", 1)[1]
        by_short_name.setdefault(short, []).append(full_key)

    def _inherits_base_model(full_key: str, seen: set[str]) -> bool:
        if full_key in seen:
            return False
        seen.add(full_key)
        for base in class_bases.get(full_key, []):
            if base == "BaseModel":
                return True
            for parent_key in by_short_name.get(base, []):
                if _inherits_base_model(parent_key, seen):
                    return True
        return False

    def _has_strict_in_chain(full_key: str, seen: set[str]) -> bool:
        if full_key in seen:
            return False
        seen.add(full_key)
        if class_strict.get(full_key):
            return True
        for base in class_bases.get(full_key, []):
            for parent_key in by_short_name.get(base, []):
                if _has_strict_in_chain(parent_key, seen):
                    return True
        return False

    for full_key in class_bases:
        if _inherits_base_model(full_key, set()):
            if not _has_strict_in_chain(full_key, set()):
                violations.append(f"AST: {class_loc[full_key]} ({full_key}) missing ConfigDict(allow_inf_nan=False)")

    # Pass 2: Runtime pkgutil walk
    audited_classes: set[type[BaseModel]] = set()
    for mod_info in pkgutil.walk_packages([str(CUSTOM_DIR)], prefix="custom."):
        mod_name = mod_info.name
        if not include_tests and (mod_name == "custom.tests" or mod_name.startswith("custom.tests.")):
            continue
        mod = importlib.import_module(mod_name)
        for attr in vars(mod).values():
            if (
                isinstance(attr, type)
                and issubclass(attr, BaseModel)
                and attr is not BaseModel
                and attr.__module__.startswith("custom.")
            ):
                if not include_tests and attr.__module__.startswith("custom.tests."):
                    continue
                audited_classes.add(attr)
                if attr.model_config.get("allow_inf_nan") is not False:
                    violations.append(
                        f"Runtime: {attr.__module__}.{attr.__name__} model_config={attr.model_config!r}"
                    )

    return violations, len(audited_classes)


def assert_fincept_terminal_clean() -> None:
    """Assert `FinceptTerminal/` has clean git status and zero C++20/Qt6 build artifacts."""
    proc = subprocess.run(
        ["git", "-C", str(FINCEPT_TERMINAL_DIR), "status", "--porcelain"],
        capture_output=True,
        text=True,
        timeout=15.0,
    )
    assert proc.returncode == 0, f"git status failed: {proc.stderr}"
    assert proc.stdout.strip() == "", f"FinceptTerminal/ is dirty:\n{proc.stdout}"

    forbidden_artifacts: list[str] = []
    forbidden_suffixes = (".o", ".obj", ".so", ".a", ".dylib", ".exe")
    for path in FINCEPT_TERMINAL_DIR.rglob("*"):
        if ".git" in path.parts:
            continue
        name = path.name
        if name == "CMakeCache.txt" or name.startswith("cmake-build-"):
            forbidden_artifacts.append(str(path))
        elif path.is_dir() and name in ("build", "CMakeFiles"):
            forbidden_artifacts.append(str(path))
        elif path.is_file() and name.endswith(forbidden_suffixes):
            forbidden_artifacts.append(str(path))
    assert not forbidden_artifacts, f"Found forbidden C++/Qt6 build artifacts: {forbidden_artifacts}"


# ---------------------------------------------------------------------------
# Deterministic Synthetic Builders (Shared Across R1 / R2 / R3)
# ---------------------------------------------------------------------------


def make_candles_from_closes(
    closes: Sequence[float],
    *,
    interval_ms: int = 3_600_000,
    wick: float = 0.8,
    start_ts: int = 1_700_000_000_000,
) -> list[Candle]:
    """Build deterministic OHLCV candles from explicit close series."""
    out: list[Candle] = []
    for i, c in enumerate(closes):
        o = closes[i - 1] if i > 0 else c
        out.append(
            Candle(
                timestamp_ms=start_ts + i * interval_ms,
                open=float(o),
                high=float(max(o, c) + wick),
                low=float(max(0.01, min(o, c) - wick)),
                close=float(c),
                volume=1_000.0,
            )
        )
    return out


def make_synthetic_candles(
    count: int = 60,
    *,
    regime: str = "trending",
    direction: str = "bullish",
    interval_ms: int = 3_600_000,
    base_price: float = 100.0,
    start_ts: int = 1_700_000_000_000,
) -> list[Candle]:
    """Generate deterministic `trending`, `ranging`, or `flat` candle series."""
    closes: list[float] = []
    if regime == "flat":
        closes = [base_price for _ in range(count)]
        return make_candles_from_closes(closes, interval_ms=interval_ms, wick=0.1, start_ts=start_ts)
    if regime == "ranging":
        for i in range(count):
            closes.append(base_price + (2.0 if i % 2 == 0 else -2.0))
        return make_candles_from_closes(closes, interval_ms=interval_ms, wick=0.9, start_ts=start_ts)
    step = 0.45 if direction == "bullish" else -0.45
    for i in range(count):
        closes.append(max(5.0, base_price + i * step))
    return make_candles_from_closes(closes, interval_ms=interval_ms, wick=1.0, start_ts=start_ts)


def make_synthetic_dataset(
    symbols: Sequence[str] = ("BTC", "ETH", "SOL"),
    *,
    n_1h_bars: int = 180,
    regime_pattern: str = "mixed",
    include_15m: bool = True,
    start_ts: int = 1_700_000_000_000,
) -> dict[str, dict[str, Any]]:
    """Build aligned synthetic `1h`/`4h` (and optional `15m`) dataset with 60-bar `4h` warmup."""
    h1_ms = 3_600_000
    h4_ms = 4 * h1_ms
    m15_ms = 900_000
    warmup_4h = 60
    start_4h = start_ts - warmup_4h * h4_ms

    dataset: dict[str, dict[str, Any]] = {}
    for s_idx, raw_sym in enumerate(symbols):
        sym = raw_sym.strip().upper()
        base = 100.0 * (s_idx + 1)

        if regime_pattern == "flat":
            closes_1h = [base for _ in range(n_1h_bars)]
            c_1h = make_candles_from_closes(closes_1h, interval_ms=h1_ms, wick=0.05, start_ts=start_ts)
            n_4h = warmup_4h + (n_1h_bars // 4) + 2
            c_4h = make_candles_from_closes(
                [base for _ in range(n_4h)], interval_ms=h4_ms, wick=0.05, start_ts=start_4h
            )
        elif regime_pattern == "ranging":
            # Build initial bullish trend then oscillating ranging tail
            closes_1h = []
            for i in range(n_1h_bars):
                if i < 35:
                    closes_1h.append(base + i * 1.1)
                else:
                    j = i - 35
                    closes_1h.append(base + 38.0 + (2.5 if j % 2 == 0 else -2.0) + 0.05 * j)
            c_1h = make_candles_from_closes(closes_1h, interval_ms=h1_ms, wick=0.8, start_ts=start_ts)
            n_4h = warmup_4h + (n_1h_bars // 4) + 2
            c_4h = make_candles_from_closes(
                [base + i * 0.8 for i in range(n_4h)], interval_ms=h4_ms, wick=0.5, start_ts=start_4h
            )
        else:
            # Mixed phases: trending up -> ranging -> trending down -> trending up
            closes_1h = []
            px = base
            for i in range(n_1h_bars):
                phase = (i // 45) % 4
                if phase == 0:
                    px += 0.9
                elif phase == 1:
                    px = px + (1.8 if i % 2 == 0 else -1.8)
                elif phase == 2:
                    px = max(10.0, px - 0.85)
                else:
                    px += 1.0
                closes_1h.append(px)
            c_1h = make_candles_from_closes(closes_1h, interval_ms=h1_ms, wick=0.5, start_ts=start_ts)
            n_4h = warmup_4h + (n_1h_bars // 4) + 2
            closes_4h = []
            for idx_4h in range(n_4h):
                if idx_4h < warmup_4h:
                    closes_4h.append(base - (warmup_4h - idx_4h) * 0.3)
                else:
                    h1_idx = min(n_1h_bars - 1, (idx_4h - warmup_4h) * 4)
                    closes_4h.append(closes_1h[h1_idx])
            c_4h = make_candles_from_closes(closes_4h, interval_ms=h4_ms, wick=0.6, start_ts=start_4h)

        candles_map: dict[str, list[Candle]] = {"1h": c_1h, "4h": c_4h}
        if include_15m:
            closes_15m: list[float] = []
            for bar_idx in range(n_1h_bars):
                target = c_1h[bar_idx].close
                prev = c_1h[bar_idx - 1].close if bar_idx > 0 else target
                for q in range(4):
                    frac = (q + 1) / 4.0
                    closes_15m.append(prev + (target - prev) * frac)
            candles_map["15m"] = make_candles_from_closes(
                closes_15m, interval_ms=m15_ms, wick=0.2, start_ts=start_ts
            )

        funding = [
            FundingHistoryPoint(
                symbol=sym,
                timestamp_ms=start_ts + i * h1_ms,
                funding_rate_hourly=0.00001,
                premium=0.0,
            )
            for i in range(n_1h_bars)
        ]
        dataset[sym] = {"candles": candles_map, "funding": funding}

    return dataset


def make_synthetic_snapshot(
    symbol: str = "BTC",
    *,
    direction: str = "bullish",
    regime: str = "trending",
    funding_hourly: float = 0.00001,
    imbalance_ratio: float = 0.30,
    whales: Optional[list[WhaleWalletSnapshot]] = None,
    collected_at_utc: Optional[datetime] = None,
) -> MarketWhaleSnapshot:
    """Create a complete validated `MarketWhaleSnapshot` for deterministic offline testing."""
    sym = symbol.strip().upper()
    c_4h = make_synthetic_candles(60, regime=regime, direction=direction, interval_ms=4 * _MS_PER_HOUR)
    c_1h = make_synthetic_candles(60, regime=regime, direction=direction, interval_ms=_MS_PER_HOUR)
    c_15m = make_synthetic_candles(60, regime=regime, direction=direction, interval_ms=900_000)

    tf_4h = compute_timeframe_indicators("4h", c_4h)
    tf_1h = compute_timeframe_indicators("1h", c_1h)
    tf_15m = compute_timeframe_indicators("15m", c_15m)
    mark = tf_1h.last_close

    ob = OrderbookSummary(
        best_bid=mark * 0.9999,
        best_ask=mark * 1.0001,
        mid_price=mark,
        spread_bps=2.0,
        bid_notional_top_n=500_000.0 * (1.0 + imbalance_ratio),
        ask_notional_top_n=500_000.0 * (1.0 - imbalance_ratio),
        imbalance_ratio=imbalance_ratio,
        levels=10,
    )
    market = PerpMarketData(
        symbol=sym,
        mark_price=mark,
        oracle_price=mark,
        mid_price=mark,
        funding_rate_hourly=funding_hourly,
        funding_rate_annualized_pct=funding_hourly * 24.0 * 365.0 * 100.0,
        open_interest_coins=1_000.0,
        open_interest_usd=1_000.0 * mark,
        volume_24h_usd=50_000_000.0,
        prev_day_price=mark * 0.99,
        change_24h_pct=1.0,
        orderbook=ob,
        timeframes={"4h": tf_4h, "1h": tf_1h, "15m": tf_15m},
    )
    ts = collected_at_utc or datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)
    return MarketWhaleSnapshot(
        collected_at_utc=ts,
        symbols=[sym],
        markets={sym: market},
        whales=list(whales) if whales is not None else [],
        onchain_flows=OnChainFlowSummary(
            status="disabled_no_api_key",
            reason="ETHERSCAN_API_KEY not configured",
            monitored_wallets=3,
        ),
    )


def make_valid_proposal(symbol: str = "BTC", side: str = "LONG", **overrides: Any) -> TradeProposal:
    """Create a valid `TradeProposal` satisfying default `RiskGate` constraints."""
    defaults: dict[str, Any] = {
        "symbol": symbol,
        "side": side,
        "entry_price": 100.0,
        "stop_loss": 95.0 if side == "LONG" else 105.0,
        "take_profit": 110.0 if side == "LONG" else 90.0,
        "requested_leverage": 3.0,
        "atr_value": 2.5,
        "thesis": "Deterministic test setup",
    }
    defaults.update(overrides)
    return TradeProposal(**defaults)


def make_open_position(symbol: str = "ETH", side: str = "LONG", **overrides: Any) -> PaperPosition:
    """Create a valid `PaperPosition` for RiskGate portfolio tests."""
    now = datetime(2026, 6, 1, 10, 0, 0, tzinfo=timezone.utc)
    defaults: dict[str, Any] = {
        "position_id": f"POS-{symbol}-1",
        "symbol": symbol,
        "side": side,
        "size_coins": 20.0,
        "entry_price": 100.0,
        "entry_fill_price": 100.0,
        "mark_price": 100.0,
        "stop_loss": 95.0 if side == "LONG" else 105.0,
        "take_profit": 110.0 if side == "LONG" else 90.0,
        "liquidation_price": 67.17 if side == "LONG" else 132.83,
        "leverage": 3.0,
        "notional_usd": 2_000.0,
        "margin_locked_usd": 666.67,
        "entry_fee_usd": 1.0,
        "opened_at_utc": now,
        "updated_at_utc": now,
    }
    defaults.update(overrides)
    return PaperPosition(**defaults)


def make_closed_trade(
    symbol: str = "BTC",
    side: str = "LONG",
    pnl: float = -100.0,
    reason: str = "STOP_LOSS",
    closed_at: Optional[datetime] = None,
) -> ClosedTrade:
    """Create a valid `ClosedTrade` for cooldown & circuit-breaker tests."""
    c_at = closed_at or datetime(2026, 6, 1, 11, 0, 0, tzinfo=timezone.utc)
    return ClosedTrade(
        trade_id=f"TRD-{symbol}-{int(c_at.timestamp())}",
        position_id=f"POS-{symbol}-1",
        symbol=symbol,
        side=side,  # type: ignore[arg-type]
        size_coins=1.0,
        entry_price=100.0,
        entry_fill_price=100.0,
        exit_price=95.0 if pnl < 0 else 110.0,
        exit_fill_price=95.0 if pnl < 0 else 110.0,
        stop_loss=95.0,
        take_profit=110.0,
        liquidation_price=67.0,
        leverage=3.0,
        entry_notional_usd=100.0,
        exit_notional_usd=95.0,
        margin_locked_usd=33.33,
        entry_fee_usd=0.05,
        exit_fee_usd=0.05,
        total_fee_usd=0.10,
        total_funding_usd=0.0,
        gross_pnl_usd=pnl,
        realized_pnl_usd=pnl,
        return_on_margin_pct=(pnl / 33.33) * 100.0,
        bankruptcy_capped=False,
        close_reason=reason,  # type: ignore[arg-type]
        opened_at_utc=c_at - timedelta(hours=1),
        closed_at_utc=c_at,
    )
