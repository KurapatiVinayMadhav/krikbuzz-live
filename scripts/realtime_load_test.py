#!/usr/bin/env python3
"""Realtime WebSocket load test for Krikbuzz Live.

Spawns N concurrent native WebSocket clients against a running server, records
real delivery behaviour while the simulator is producing balls, then forces a
subset of clients to drop their connection, wait offline, and reconnect with
``since=<their last seq>`` to exercise the replay -> buffered -> live hand-off.

Measured and reported (nothing is estimated):
  * connect -> sync latency (ms), p50/p95/max
  * broadcast fan-out skew per ball seq: last receiver minus first receiver (ms)
  * duplicate / out-of-order / missed ball counts per client
  * reconnect open + sync latency and number of replayed balls
  * balls received per client and total unique balls observed

Usage (against a running backend, default http://127.0.0.1:8000):
    backend/.venv/Scripts/python.exe scripts/realtime_load_test.py \
        --clients 50 --duration 25 --reconnect 10 --output scripts/load_test_results.json

Requires the `websockets` package (already in backend/requirements.txt).
"""
from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import sys
import time
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

try:
    from websockets.asyncio.client import connect as ws_connect
except ImportError as exc:  # pragma: no cover
    print("The 'websockets' package is required. Run with the backend virtualenv.", file=sys.stderr)
    raise SystemExit(2) from exc


def percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return round(ordered[0], 2)
    rank = (len(ordered) - 1) * (pct / 100.0)
    low = int(rank)
    high = min(low + 1, len(ordered) - 1)
    frac = rank - low
    return round(ordered[low] + (ordered[high] - ordered[low]) * frac, 2)


def summarize(values: list[float]) -> dict[str, Any]:
    return {
        "count": len(values),
        "min": round(min(values), 2) if values else 0.0,
        "p50": percentile(values, 50),
        "p95": percentile(values, 95),
        "p99": percentile(values, 99),
        "max": round(max(values), 2) if values else 0.0,
        "mean": round(statistics.fmean(values), 2) if values else 0.0,
    }


def http_json(url: str, timeout: float = 10.0) -> Any:
    with urllib.request.urlopen(url, timeout=timeout) as response:  # noqa: S310 - explicit test target
        return json.loads(response.read().decode("utf-8"))


@dataclass
class ClientResult:
    index: int
    connected: bool = False
    error: str | None = None
    initial_sync_ms: float | None = None
    initial_replay_balls: int = 0
    balls: list[int] = field(default_factory=list)
    ball_arrivals: list[tuple[int, float]] = field(default_factory=list)
    live_arrivals: list[tuple[int, float]] = field(default_factory=list)
    duplicates: int = 0
    out_of_order: int = 0
    last_seq: int = 0
    reconnect: dict[str, Any] | None = None
    message_types: dict[str, int] = field(default_factory=dict)


async def _consume_phase(
    ws,
    result: ClientResult,
    seen: set[int],
    phase: str,
    connect_started: float,
    stop_at: float,
    reconnect_at: float | None,
) -> None:
    """Read socket messages for one connection until it's time to leave this phase."""
    sync_high_water: int | None = None
    phase_saw_live = False

    while True:
        now = time.perf_counter()
        remaining = stop_at - now
        if remaining <= 0:
            return
        if phase == "initial" and reconnect_at is not None:
            until_drop = reconnect_at - now
            if until_drop <= 0:
                return
            remaining = min(remaining, until_drop)
        # Poll in short waits so a quiet socket still notices the stop/drop time.
        try:
            raw = await asyncio.wait_for(ws.recv(), timeout=max(0.05, min(remaining, 2.0)))
        except asyncio.TimeoutError:
            continue

        now = time.perf_counter()
        try:
            message = json.loads(raw)
        except (TypeError, ValueError):
            continue
        kind = message.get("type", "unknown")
        result.message_types[kind] = result.message_types.get(kind, 0) + 1

        if kind == "sync":
            result.connected = True
            if phase == "initial":
                result.initial_sync_ms = round((now - connect_started) * 1000, 2)
            elif result.reconnect is not None:
                result.reconnect["sync_ms"] = round((now - connect_started) * 1000, 2)
                result.reconnect["high_water"] = message.get("high_water")
                result.reconnect["server_last_seq"] = message.get("server_last_seq")
            sync_high_water = int(message.get("high_water") or 0)
            continue

        if kind != "ball":
            continue
        seq = message.get("seq")
        if not isinstance(seq, int):
            continue

        # Strictly increasing seq per client, no duplicates, across reconnect too.
        if seq in seen:
            result.duplicates += 1
        else:
            seen.add(seq)
        if seq <= result.last_seq:
            result.out_of_order += 1
        else:
            result.last_seq = seq

        # Fan-out skew only uses real-time deliveries, never replay/recovery
        # traffic (a reconnect's replayed ball is expected to arrive later).
        is_live_delivery = sync_high_water is None or seq > sync_high_water
        if is_live_delivery:
            result.live_arrivals.append((seq, now))

        if phase == "initial":
            if sync_high_water is not None and seq <= sync_high_water:
                result.initial_replay_balls += 1
        elif result.reconnect is not None and not phase_saw_live:
            if sync_high_water is not None and seq <= sync_high_water:
                result.reconnect["replay_balls"] += 1
                if result.reconnect["first_replay_seq"] is None:
                    result.reconnect["first_replay_seq"] = seq
                result.reconnect["last_replay_seq"] = seq
            else:
                phase_saw_live = True
                result.reconnect["first_live_seq"] = seq
                result.reconnect["first_live_after_sync_ms"] = round(
                    (now - connect_started) * 1000, 2
                )

        result.balls.append(seq)
        result.ball_arrivals.append((seq, now))


async def run_client(
    index: int,
    ws_base: str,
    match_id: str,
    since: int,
    start_delay: float,
    stop_at: float,
    reconnect_at: float | None,
    reconnect_gap: float,
) -> ClientResult:
    result = ClientResult(index=index, last_seq=since)
    await asyncio.sleep(start_delay)
    seen: set[int] = set()
    url = f"{ws_base}/ws?matchId={match_id}&since={since}"

    try:
        should_reconnect = False
        quit_initial = False
        async with ws_connect(url, open_timeout=10, close_timeout=2, max_queue=1024) as ws:
            connect_started = time.perf_counter()
            await _consume_phase(ws, result, seen, "initial", connect_started, stop_at, reconnect_at)
            # Planned drop only if we are still inside the test window.
            should_reconnect = (
                reconnect_at is not None
                and result.connected
                and time.perf_counter() < stop_at
                and reconnect_at <= stop_at
            )
            quit_initial = True
            if should_reconnect:
                result.reconnect = {
                    "since": result.last_seq,
                    "sync_ms": None,
                    "offline_ms": round(reconnect_gap * 1000, 2),
                    "open_ms": None,
                    "replay_balls": 0,
                    "first_replay_seq": None,
                    "last_replay_seq": None,
                    "first_live_seq": None,
                    "first_live_after_sync_ms": None,
                }
        if should_reconnect and quit_initial and time.perf_counter() < stop_at:
            # Stay offline for reconnect_gap seconds, as a user losing signal would.
            await asyncio.sleep(reconnect_gap)
            if time.perf_counter() >= stop_at:
                return result
            since_after_drop = result.last_seq
            result.reconnect["since"] = since_after_drop
            reconnect_url = f"{ws_base}/ws?matchId={match_id}&since={since_after_drop}"
            reconnect_started = time.perf_counter()
            async with ws_connect(
                reconnect_url, open_timeout=10, close_timeout=2, max_queue=1024
            ) as ws:
                result.reconnect["open_ms"] = round((time.perf_counter() - reconnect_started) * 1000, 2)
                await _consume_phase(ws, result, seen, "reconnect", reconnect_started, stop_at, None)
    except Exception as exc:  # network failure path
        message = f"{type(exc).__name__}: {exc}"
        if result.reconnect is not None and result.reconnect.get("sync_ms") is not None:
            result.reconnect["error"] = message
        elif result.reconnect is not None:
            result.reconnect["error"] = message
        else:
            result.error = message
    return result


async def main_async(args: argparse.Namespace) -> int:
    base = args.base_url.rstrip("/")
    if base.startswith("https://"):
        ws_base = "wss://" + base[len("https://") :]
    elif base.startswith("http://"):
        ws_base = "ws://" + base[len("http://") :]
    else:
        ws_base = base

    health = http_json(f"{base}/api/health")
    if health.get("status") != "ok":
        print(f"Health check failed: {health}", file=sys.stderr)
        return 1
    matches = http_json(f"{base}/api/matches")
    match = next((m for m in matches if m.get("id") == args.match_id), None)
    if match is None:
        print(f"Match '{args.match_id}' not found on {base}", file=sys.stderr)
        return 1
    baseline_seq = int(match.get("last_seq") or 0)
    try:
        meta = http_json(f"{base}/api/meta")
    except Exception:
        meta = None

    print(f"Target: {base}  match={args.match_id}  baseline_seq={baseline_seq}")
    print(
        f"Clients: {args.clients}  duration: {args.duration}s  reconnect: {args.reconnect} clients "
        f"after {args.reconnect_at}s offline for {args.reconnect_gap}s"
    )

    now_perf = time.perf_counter()
    stop_at = now_perf + args.duration
    reconnect_at = now_perf + args.reconnect_at if args.reconnect > 0 else None

    tasks = []
    for i in range(args.clients):
        delay = (i / max(1, args.clients)) * args.ramp_seconds
        want_reconnect = reconnect_at if (reconnect_at is not None and i < args.reconnect) else None
        tasks.append(
            asyncio.create_task(
                run_client(
                    index=i,
                    ws_base=ws_base,
                    match_id=args.match_id,
                    since=baseline_seq,
                    start_delay=delay,
                    stop_at=stop_at,
                    reconnect_at=want_reconnect,
                    reconnect_gap=args.reconnect_gap,
                )
            )
        )
    results: list[ClientResult] = await asyncio.gather(*tasks)
    wall_seconds = round(time.perf_counter() - now_perf, 2)

    connected = [r for r in results if r.connected]
    failed = [r for r in results if not r.connected and r.reconnect is None]
    failed_reconnects = [r for r in results if r.reconnect is not None and "sync_ms" not in r.reconnect]
    ball_counts = [float(len(r.balls)) for r in connected]
    sync_latencies = [r.initial_sync_ms for r in connected if r.initial_sync_ms is not None]

    arrivals: dict[int, list[float]] = {}
    live_arrivals: dict[int, list[float]] = {}
    for r in connected:
        for seq, ts in r.ball_arrivals:
            arrivals.setdefault(seq, []).append(ts)
        for seq, ts in r.live_arrivals:
            live_arrivals.setdefault(seq, []).append(ts)
    # Fan-out skew per ball seq: last live receiver minus first live receiver.
    # Require at least half of the clients to have received that live ball.
    skews_ms = [
        (max(times) - min(times)) * 1000.0
        for times in live_arrivals.values()
        if len(times) >= max(2, len(connected) // 2)
    ]
    unique_seqs = sorted(arrivals.keys())
    duplicate_total = sum(r.duplicates for r in connected)
    out_of_order_total = sum(r.out_of_order for r in connected)

    expected_contiguous = list(range(unique_seqs[0], unique_seqs[-1] + 1)) if unique_seqs else []
    missed_by_client: dict[int, list[int]] = {}
    for r in connected:
        received = set(r.balls)
        missing = [s for s in expected_contiguous if s not in received]
        if missing:
            missed_by_client[r.index] = missing[:10]
    final_max = max((r.last_seq for r in connected), default=baseline_seq)
    not_caught_up = [r.index for r in connected if r.last_seq < final_max]

    reconnectors = [r for r in results if r.reconnect is not None]
    reconnected = [r for r in reconnectors if "sync_ms" in r.reconnect and r.reconnect.get("sync_ms") is not None]
    reconnect_sync = [r.reconnect["sync_ms"] for r in reconnected]
    reconnect_open = [r.reconnect["open_ms"] for r in reconnected if r.reconnect.get("open_ms") is not None]
    replay_counts = [float(r.reconnect["replay_balls"]) for r in reconnected]
    reconnect_errors = [
        {"client": r.index, "error": r.reconnect.get("error") or r.error or "did not reconnect"}
        for r in reconnectors
        if r.reconnect.get("sync_ms") is None or r.reconnect.get("error")
    ]
    reconnect_oi_errors = sum(r.out_of_order for r in connected) + sum(r.duplicates for r in connected)
    initial_replay_total = sum(r.initial_replay_balls for r in connected)

    summary = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "target": base,
        "match_id": args.match_id,
        "ai_mode": (meta or {}).get("ai", {}).get("mode") if isinstance(meta, dict) else None,
        "simulator": (meta or {}).get("simulator") if isinstance(meta, dict) else None,
        "config": {
            "clients": args.clients,
            "duration_seconds": args.duration,
            "ramp_seconds": args.ramp_seconds,
            "reconnect_clients": args.reconnect,
            "reconnect_at_seconds": args.reconnect_at,
            "reconnect_gap_seconds": args.reconnect_gap,
        },
        "baseline_seq": baseline_seq,
        "wall_seconds": wall_seconds,
        "clients_connected": len(connected),
        "clients_failed": len(failed),
        "client_errors": [{"client": r.index, "error": r.error} for r in failed if r.error][:10],
        "unique_balls_observed": len(unique_seqs),
        "unique_seq_range": [unique_seqs[0], unique_seqs[-1]] if unique_seqs else None,
        "final_max_seq": final_max,
        "initial_replay_balls_total": initial_replay_total,
        "balls_per_client": summarize(ball_counts),
        "ball_messages_total": sum(len(r.balls) for r in connected),
        "ball_messages_per_second": round(sum(len(r.balls) for r in connected) / wall_seconds, 2)
        if wall_seconds
        else 0.0,
        "initial_sync_ms": summarize(sync_latencies),
        "fanout_skew_ms": summarize(skews_ms),
        "duplicates_total": duplicate_total,
        "out_of_order_total": out_of_order_total,
        "clients_with_gaps": len(missed_by_client),
        "gaps_sample": {str(k): v for k, v in list(missed_by_client.items())[:3]},
        "clients_not_at_final_seq": len(not_caught_up),
        "reconnect": {
            "clients_requested": args.reconnect,
            "clients_reconnected": len(reconnected),
            "open_ms": summarize(reconnect_open),
            "sync_ms": summarize(reconnect_sync),
            "replay_balls": summarize(replay_counts),
            "replay_ball_total": int(sum(replay_counts)),
            "errors": reconnect_errors,
            "duplicates_or_out_of_order_total": reconnect_oi_errors,
        },
    }

    Path(args.output).parent.mkdir(parents=True, exist_ok=True)
    Path(args.output).write_text(json.dumps(summary, indent=2), encoding="utf-8")

    print("\n=== Krikbuzz Live realtime load test (measured) ===")
    print(f"Clients connected        : {len(connected)}/{args.clients}")
    print(f"Wall time                : {wall_seconds}s")
    seq_range = f"{unique_seqs[0]}..{unique_seqs[-1]}" if unique_seqs else "-"
    print(f"Unique balls observed    : {len(unique_seqs)}  seq {seq_range}")
    print(
        f"Balls per client         : min {summary['balls_per_client']['min']}  "
        f"p50 {summary['balls_per_client']['p50']}  max {summary['balls_per_client']['max']}"
    )
    print(
        f"Initial connect->sync    : p50 {summary['initial_sync_ms']['p50']}ms  "
        f"p95 {summary['initial_sync_ms']['p95']}ms  max {summary['initial_sync_ms']['max']}ms"
    )
    print(
        f"Fan-out skew per ball    : p50 {summary['fanout_skew_ms']['p50']}ms  "
        f"p95 {summary['fanout_skew_ms']['p95']}ms  max {summary['fanout_skew_ms']['max']}ms"
    )
    print(f"Duplicates / out-of-order: {duplicate_total} / {out_of_order_total}")
    print(f"Clients with seq gaps    : {len(missed_by_client)}")
    print(f"Clients not at final seq : {len(not_caught_up)}")
    rec = summary["reconnect"]
    print(
        f"Reconnect ({rec['clients_reconnected']}/{args.reconnect}): open p50 {rec['open_ms']['p50']}ms  "
        f"sync p50 {rec['sync_ms']['p50']}ms  replay balls p50 {rec['replay_balls']['p50']}  "
        f"errors {len(rec['errors'])}  dup/ooo {rec['duplicates_or_out_of_order_total']}"
    )
    print(f"JSON report written to   : {args.output}")

    ok = (
        len(failed) == 0
        and not failed_reconnects
        and len(reconnected) == args.reconnect
        and duplicate_total == 0
        and out_of_order_total == 0
        and len(missed_by_client) == 0
        and len(not_caught_up) == 0
        and not reconnect_errors
        and len(unique_seqs) > 0
    )
    print(f"RESULT: {'PASS' if ok else 'CHECK REQUIRED'}")
    return 0 if ok else 1


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--match-id", default="demo")
    parser.add_argument("--clients", type=int, default=50)
    parser.add_argument("--duration", type=float, default=25.0, help="total test duration in seconds")
    parser.add_argument("--ramp-seconds", type=float, default=1.0, help="stagger client starts over this time")
    parser.add_argument("--reconnect", type=int, default=10, help="number of clients that drop and reconnect")
    parser.add_argument("--reconnect-at", type=float, default=10.0, help="seconds after start when they drop")
    parser.add_argument("--reconnect-gap", type=float, default=3.2, help="how long they stay offline")
    parser.add_argument("--output", default="scripts/load_test_results.json")
    return parser.parse_args(argv)


def main() -> None:
    args = parse_args()
    if args.clients < 1:
        print("--clients must be >= 1", file=sys.stderr)
        raise SystemExit(2)
    args.reconnect = min(args.reconnect, args.clients)
    if args.reconnect > 0 and not (0 < args.reconnect_at < args.duration):
        print("--reconnect-at must be within the test duration", file=sys.stderr)
        raise SystemExit(2)
    raise SystemExit(asyncio.run(main_async(args)))


if __name__ == "__main__":
    main()
