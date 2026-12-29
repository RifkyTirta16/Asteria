"""Read-only 24-hour soak & recovery monitor for Asteria (M9).

Probes /healthz, /readyz, and /api/v1/markets/latest without sending any
trading commands, credentials, or personal data. Produces JSONL samples and
a concise Indonesian Markdown readiness report.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import resource
import signal
import time
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.request import urlopen

STALE_SNAPSHOT_SECONDS = 90.0


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _fetch_json(url: str, timeout: float = 10.0) -> tuple[int, dict[str, Any] | None, float]:
    t0 = time.monotonic()
    try:
        with urlopen(url, timeout=timeout) as resp:
            status = int(resp.status)
            body = json.loads(resp.read(2_000_000).decode("utf-8"))
            latency_ms = round((time.monotonic() - t0) * 1000.0, 2)
            return status, body if isinstance(body, dict) else None, latency_ms
    except HTTPError as exc:
        latency_ms = round((time.monotonic() - t0) * 1000.0, 2)
        return int(exc.code), None, latency_ms
    except (URLError, TimeoutError, OSError, ValueError):
        latency_ms = round((time.monotonic() - t0) * 1000.0, 2)
        return 0, None, latency_ms


def _parse_iso_utc(raw: Any) -> datetime | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    text = raw.strip().replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def _db_file_size(db_path: Path | None) -> int | None:
    if db_path is None:
        return None
    total = 0
    found = False
    for suffix in ("", "-wal", "-shm"):
        candidate = Path(str(db_path) + suffix)
        if candidate.is_file():
            total += candidate.stat().st_size
            found = True
    return total if found else None


def probe_once(
    api_url: str,
    *,
    db_path: Path | None = None,
    fetcher: Callable[[str, float], tuple[int, dict[str, Any] | None, float]] = _fetch_json,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """Collect one sanitized health/readiness/freshness sample."""
    base = api_url.rstrip("/")
    now = now_utc or _utc_now()

    h_code, h_body, h_ms = fetcher(f"{base}/healthz", 10.0)
    r_code, r_body, r_ms = fetcher(f"{base}/readyz", 10.0)
    m_code, m_body, m_ms = fetcher(f"{base}/api/v1/markets/latest", 10.0)

    health_ok = h_code == 200 and bool(h_body) and h_body.get("status") == "ok"
    ready_ok = r_code == 200 and bool(r_body) and r_body.get("status") == "ready"
    paper_only = bool(h_body.get("paper_trading_only")) if h_body else None
    live_disabled = bool(h_body.get("live_execution_hard_disabled")) if h_body else None

    symbol_count = 0
    freshest_age_s: float | None = None
    snapshot_stale: bool | None = None
    if m_code == 200 and m_body and isinstance(m_body.get("markets"), dict):
        markets = m_body["markets"]
        symbol_count = len(markets)
        ages: list[float] = []
        for quote in markets.values():
            if not isinstance(quote, dict):
                continue
            ts = _parse_iso_utc(quote.get("recorded_at_utc"))
            if ts is not None:
                ages.append(round((now - ts).total_seconds(), 2))
        if ages:
            freshest_age_s = min(ages)
            snapshot_stale = freshest_age_s > STALE_SNAPSHOT_SECONDS or freshest_age_s < -30.0
        else:
            snapshot_stale = None

    if not health_ok or not ready_ok:
        state = "outage"
    elif m_code != 200 or snapshot_stale is True or paper_only is not True or live_disabled is not True:
        state = "degraded"
    else:
        state = "healthy"

    rss_kib = int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
    return {
        "timestamp_utc": now.isoformat(),
        "state": state,
        "health_http": h_code,
        "ready_http": r_code,
        "markets_http": m_code,
        "health_latency_ms": h_ms,
        "ready_latency_ms": r_ms,
        "markets_latency_ms": m_ms,
        "max_latency_ms": round(max(h_ms, r_ms, m_ms), 2),
        "database_backend": h_body.get("database_backend") if h_body else None,
        "redis_connected": bool(h_body.get("redis_connected")) if h_body else None,
        "paper_trading_only": paper_only,
        "live_execution_hard_disabled": live_disabled,
        "symbol_count": symbol_count,
        "freshest_snapshot_age_seconds": freshest_age_s,
        "snapshot_stale": snapshot_stale,
        "db_size_bytes": _db_file_size(db_path),
        "monitor_rss_kib": rss_kib,
    }


def summarize_soak_samples(samples: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute availability, recovery, latency, DB growth, and paper-only metrics."""
    total = len(samples)
    if total == 0:
        return {
            "total_samples": 0,
            "healthy_samples": 0,
            "degraded_samples": 0,
            "outage_samples": 0,
            "availability_pct": 0.0,
            "started_at_utc": None,
            "ended_at_utc": None,
            "elapsed_seconds": 0.0,
            "max_api_latency_ms": 0.0,
            "max_snapshot_age_seconds": None,
            "outage_streaks": 0,
            "recovery_count": 0,
            "db_size_start_bytes": None,
            "db_size_end_bytes": None,
            "db_growth_bytes": None,
            "db_growth_bytes_per_hour": None,
            "paper_only_verified": False,
        }

    healthy = sum(1 for s in samples if s.get("state") == "healthy")
    degraded = sum(1 for s in samples if s.get("state") == "degraded")
    outages = sum(1 for s in samples if s.get("state") == "outage")
    availability = round(((healthy + degraded) / total) * 100.0, 2)

    latencies = [float(s.get("max_latency_ms") or 0.0) for s in samples]
    ages = [
        float(s["freshest_snapshot_age_seconds"])
        for s in samples
        if s.get("freshest_snapshot_age_seconds") is not None
    ]
    db_sizes = [int(s["db_size_bytes"]) for s in samples if s.get("db_size_bytes") is not None]

    outage_streaks = 0
    recovery_count = 0
    prev_state: str | None = None
    for s in samples:
        cur = str(s.get("state") or "outage")
        if cur == "outage" and prev_state != "outage":
            outage_streaks += 1
        elif cur == "healthy" and prev_state in {"outage", "degraded"}:
            recovery_count += 1
        prev_state = cur

    reachable = [s for s in samples if s.get("health_http") == 200]
    paper_only_verified = bool(reachable) and all(
        s.get("paper_trading_only") is True and s.get("live_execution_hard_disabled") is True
        for s in reachable
    )

    started_at_utc = samples[0].get("timestamp_utc")
    ended_at_utc = samples[-1].get("timestamp_utc")
    start_dt = _parse_iso_utc(started_at_utc)
    end_dt = _parse_iso_utc(ended_at_utc)
    elapsed_seconds = (
        round(max(0.0, (end_dt - start_dt).total_seconds()), 2)
        if start_dt is not None and end_dt is not None
        else 0.0
    )
    db_growth_bytes = (
        (db_sizes[-1] - db_sizes[0]) if len(db_sizes) >= 2 else (0 if db_sizes else None)
    )
    db_growth_bytes_per_hour = (
        round(db_growth_bytes * (3600.0 / elapsed_seconds), 1)
        if db_growth_bytes is not None and elapsed_seconds >= 60.0
        else None
    )

    return {
        "total_samples": total,
        "healthy_samples": healthy,
        "degraded_samples": degraded,
        "outage_samples": outages,
        "availability_pct": availability,
        "started_at_utc": started_at_utc,
        "ended_at_utc": ended_at_utc,
        "elapsed_seconds": elapsed_seconds,
        "max_api_latency_ms": round(max(latencies), 2) if latencies else 0.0,
        "max_snapshot_age_seconds": round(max(ages), 2) if ages else None,
        "outage_streaks": outage_streaks,
        "recovery_count": recovery_count,
        "db_size_start_bytes": db_sizes[0] if db_sizes else None,
        "db_size_end_bytes": db_sizes[-1] if db_sizes else None,
        "db_growth_bytes": db_growth_bytes,
        "db_growth_bytes_per_hour": db_growth_bytes_per_hour,
        "paper_only_verified": paper_only_verified,
    }


def _fmt_bytes(value: int | None) -> str:
    if value is None:
        return "—"
    if abs(value) >= 1_048_576:
        return f"{value / 1_048_576:.2f} MiB"
    if abs(value) >= 1024:
        return f"{value / 1024:.1f} KiB"
    return f"{value} B"


def render_soak_markdown(
    summary: dict[str, Any],
    *,
    incidents: list[dict[str, Any]] | None = None,
) -> str:
    """Render a sanitized Bahasa Indonesia Markdown report from soak summary metrics."""
    incident_rows = incidents or []
    crash_count = sum(1 for item in incident_rows if item.get("event") == "crashed")
    restart_count = sum(1 for item in incident_rows if item.get("event") == "restarted")
    crash_loop_aborts = sum(1 for item in incident_rows if item.get("event") == "crash_loop_abort")
    paper_badge = "YA (TERVERIFIKASI)" if summary.get("paper_only_verified") else "PERLU PEMERIKSAAN"
    total_samples = int(summary.get("total_samples", 0) or 0)
    availability_pct = float(summary.get("availability_pct", 0.0) or 0.0)
    growth_rate = summary.get("db_growth_bytes_per_hour")
    growth_rate_label = _fmt_bytes(round(float(growth_rate))) if growth_rate is not None else "—"

    samples_status = "LULUS" if total_samples >= 1400 else f"BERJALAN ({total_samples}/1400)"
    avail_status = "LULUS" if availability_pct >= 99.0 else f"BELUM LULUS ({availability_pct:.2f}%)"
    paper_status = "LULUS" if summary.get("paper_only_verified") else "PERLU PEMERIKSAAN"
    crash_loop_status = "LULUS" if crash_loop_aborts == 0 else f"GAGAL ({crash_loop_aborts})"

    lines = [
        "# Laporan Uji Ketahanan (Soak) Asteria · M9",
        "",
        f"- **Periode UTC**: `{summary.get('started_at_utc') or '—'}` → `{summary.get('ended_at_utc') or '—'}`",
        f"- **Paper-Only & Hard-Lock Live**: **{paper_badge}**",
        "",
        "## Ringkasan Ketersediaan",
        "",
        "| Metrik | Nilai |",
        "| --- | --- |",
        f"| Total sampel | {total_samples} |",
        f"| Sehat (`healthy`) | {summary.get('healthy_samples', 0)} |",
        f"| Degraded (snapshot lama/kosong) | {summary.get('degraded_samples', 0)} |",
        f"| Outage (`/healthz` atau `/readyz` gagal) | {summary.get('outage_samples', 0)} |",
        f"| Ketersediaan API | {availability_pct:.2f}% |",
        f"| Latensi maksimum API | {summary.get('max_api_latency_ms', 0.0):.2f} ms |",
        f"| Umur snapshot maksimum | {summary.get('max_snapshot_age_seconds') if summary.get('max_snapshot_age_seconds') is not None else '—'} dtk |",
        f"| Rangkaian outage | {summary.get('outage_streaks', 0)} |",
        f"| Pemulihan teramati | {summary.get('recovery_count', 0)} |",
        f"| Ukuran DB awal → akhir | {_fmt_bytes(summary.get('db_size_start_bytes'))} → {_fmt_bytes(summary.get('db_size_end_bytes'))} |",
        f"| Pertumbuhan DB | {_fmt_bytes(summary.get('db_growth_bytes'))} |",
        f"| Pertumbuhan DB / jam | {growth_rate_label} |",
        f"| Crash / restart supervisor | {crash_count} / {restart_count} |",
        "",
        "## Evaluasi Kriteria M9-SOAK-24H",
        "",
        "| Kriteria | Status |",
        "| --- | --- |",
        f"| Total sampel >= 1.400 | {samples_status} |",
        f"| Ketersediaan API >= 99,0% | {avail_status} |",
        f"| Paper-Only & Hard-Lock Live | {paper_status} |",
        f"| Crash-loop supervisor = 0 | {crash_loop_status} |",
        "",
        "## Catatan",
        "",
        "- Laporan ini tidak memuat kredensial, token, email, identitas chat, atau data saldo pengguna.",
        "- Hasil soak dipakai untuk menilai stabilitas proses dan pertumbuhan disk sebelum memilih VPS.",
    ]
    return "\n".join(lines) + "\n"


def _write_report_atomic(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(path.name + ".tmp")
    tmp_path.write_text(content, encoding="utf-8")
    os.replace(tmp_path, path)


def _load_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    rows: list[dict[str, Any]] = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                parsed = json.loads(line)
            except ValueError:
                continue
            if isinstance(parsed, dict):
                rows.append(parsed)
    return rows


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api-url", default="http://127.0.0.1:8000")
    parser.add_argument("--db-path", type=Path, default=None)
    parser.add_argument("--interval-seconds", type=float, default=60.0)
    parser.add_argument("--duration-seconds", type=float, default=86400.0)
    parser.add_argument("--once", action="store_true")
    parser.add_argument(
        "--summarize-only",
        action="store_true",
        help="Summarize existing JSONL samples and incidents into report-out without probing.",
    )
    parser.add_argument("--jsonl-out", type=Path, default=Path("runtime/soak_samples.jsonl"))
    parser.add_argument("--incidents-in", type=Path, default=Path("runtime/soak_incidents.jsonl"))
    parser.add_argument("--report-out", type=Path, default=Path("runtime/soak_report.md"))
    args = parser.parse_args(argv)

    if args.summarize_only:
        existing_samples = _load_jsonl(args.jsonl_out)
        summary = summarize_soak_samples(existing_samples)
        incidents = _load_jsonl(args.incidents_in)
        report = render_soak_markdown(summary, incidents=incidents)
        _write_report_atomic(args.report_out, report)
        print(
            f"Ringkasan soak diperbarui: {summary['total_samples']} sampel, "
            f"availability={summary['availability_pct']:.2f}%, "
            f"report={args.report_out}"
        )
        return 0 if summary["total_samples"] > 0 else 1

    interval = max(1.0, float(args.interval_seconds))
    duration = 0.0 if args.once else max(interval, float(args.duration_seconds))
    args.jsonl_out.parent.mkdir(parents=True, exist_ok=True)
    args.report_out.parent.mkdir(parents=True, exist_ok=True)

    stop_requested = False

    def _request_stop(_signum: int, _frame: Any) -> None:
        nonlocal stop_requested
        stop_requested = True

    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, _request_stop)

    samples: list[dict[str, Any]] = []
    deadline = time.monotonic() + duration
    while not stop_requested:
        sample = probe_once(args.api_url, db_path=args.db_path)
        samples.append(sample)
        with open(args.jsonl_out, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(sample, sort_keys=True) + "\n")
        live_summary = summarize_soak_samples(samples)
        live_incidents = _load_jsonl(args.incidents_in)
        _write_report_atomic(
            args.report_out,
            render_soak_markdown(live_summary, incidents=live_incidents),
        )
        if args.once or stop_requested or time.monotonic() >= deadline:
            break
        sleep_until = min(deadline, time.monotonic() + interval)
        while not stop_requested:
            remaining = sleep_until - time.monotonic()
            if remaining <= 0:
                break
            time.sleep(min(0.5, remaining))

    summary = summarize_soak_samples(samples)
    incidents = _load_jsonl(args.incidents_in)
    report = render_soak_markdown(summary, incidents=incidents)
    _write_report_atomic(args.report_out, report)
    print(
        f"Soak selesai: {summary['total_samples']} sampel, "
        f"availability={summary['availability_pct']:.2f}%, "
        f"report={args.report_out}"
    )
    return 0 if summary["availability_pct"] > 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
