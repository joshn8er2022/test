"""Aggregate per-channel accuracy / hit / target rates from messages + prices.

Definitions (all configurable via CLI flags):
  - "call": a message that references a resolvable token address (Solana/EVM).
  - "hit": max_multiple within window_days >= hit_multiple (default 2x).
  - "target met": if the message states an Nx target, check max_multiple >= N.
  - "accuracy": share of calls that hit the hit threshold before drawing down
                below drawdown_floor (default -60%).
Window defaults to 7 days. Messages older than now - window_days are eligible
(otherwise the window hasn't fully elapsed yet).
"""
from __future__ import annotations

import json
import statistics
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import httpx

from . import extract, prices


@dataclass
class Call:
    channel: str
    message_id: int
    date: str
    chain: str
    address: str
    ticker: str | None
    stated_target_x: int | None
    liquidity_usd: float | None
    max_multiple: float | None
    max_drawdown_pct: float | None
    hit: bool | None
    target_met: bool | None
    error: str | None = None


@dataclass
class ChannelReport:
    channel: str
    messages_scanned: int
    calls_found: int
    calls_resolved: int
    hit_rate: float | None
    target_rate: float | None
    accuracy_rate: float | None
    mean_max_multiple: float | None
    median_max_multiple: float | None
    mean_drawdown_pct: float | None
    tickers_top: list[tuple[str, int]] = field(default_factory=list)


def _iter_messages(jsonl: Path):
    with jsonl.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            yield json.loads(line)


def score_channel(
    channel: str,
    messages_path: Path,
    data_dir: Path,
    client: httpx.Client,
    window_days: int,
    hit_multiple: float,
    drawdown_floor_pct: float,
    min_liquidity_usd: float,
) -> tuple[ChannelReport, list[Call]]:
    now = datetime.now(timezone.utc)
    ticker_counts: dict[str, int] = {}
    calls: list[Call] = []
    scanned = 0
    found = 0

    if not messages_path.exists():
        return ChannelReport(channel, 0, 0, 0, None, None, None, None, None, None, []), []

    for msg in _iter_messages(messages_path):
        scanned += 1
        text = msg.get("text") or ""
        ex = extract.extract(text)
        for t in ex.tickers:
            ticker_counts[t] = ticker_counts.get(t, 0) + 1
        if not ex.tokens:
            continue

        msg_date = datetime.fromisoformat(msg["date"]) if msg.get("date") else None
        if msg_date and (now - msg_date).days < window_days:
            # Window hasn't elapsed — skip to avoid survivorship skew.
            continue

        stated_target = max(ex.target_multiples) if ex.target_multiples else None
        for tok in ex.tokens:
            found += 1
            snap = prices.load_or_fetch_meta(tok.chain, tok.address, data_dir, client)
            if snap.error or not snap.pair_address:
                calls.append(Call(
                    channel, msg["id"], msg["date"], tok.chain, tok.address,
                    ex.tickers[0] if ex.tickers else None, stated_target,
                    snap.liquidity_usd, None, None, None, None,
                    error=snap.error or "no_pair",
                ))
                continue
            if (snap.liquidity_usd or 0) < min_liquidity_usd:
                calls.append(Call(
                    channel, msg["id"], msg["date"], tok.chain, tok.address,
                    snap.symbol, stated_target, snap.liquidity_usd,
                    None, None, None, None, error="below_min_liquidity",
                ))
                continue
            call_ts = int(msg_date.timestamp()) if msg_date else 0
            outcome = prices.fetch_outcome_window(snap, call_ts, window_days, client)
            if outcome.error or outcome.max_multiple is None:
                calls.append(Call(
                    channel, msg["id"], msg["date"], tok.chain, tok.address,
                    snap.symbol, stated_target, snap.liquidity_usd,
                    None, outcome.max_drawdown_pct, None, None,
                    error=outcome.error,
                ))
                continue
            hit = outcome.max_multiple >= hit_multiple and (
                outcome.max_drawdown_pct is None
                or outcome.max_drawdown_pct > drawdown_floor_pct
            )
            target_met = (
                stated_target is not None
                and outcome.max_multiple >= stated_target
            )
            calls.append(Call(
                channel, msg["id"], msg["date"], tok.chain, tok.address,
                snap.symbol, stated_target, snap.liquidity_usd,
                outcome.max_multiple, outcome.max_drawdown_pct,
                hit, target_met,
            ))

    resolved = [c for c in calls if c.max_multiple is not None]
    hits = [c for c in resolved if c.hit]
    with_target = [c for c in resolved if c.stated_target_x is not None]
    targets_met = [c for c in with_target if c.target_met]

    mults = [c.max_multiple for c in resolved]
    dds = [c.max_drawdown_pct for c in resolved if c.max_drawdown_pct is not None]

    report = ChannelReport(
        channel=channel,
        messages_scanned=scanned,
        calls_found=found,
        calls_resolved=len(resolved),
        hit_rate=(len(hits) / len(resolved)) if resolved else None,
        target_rate=(len(targets_met) / len(with_target)) if with_target else None,
        accuracy_rate=(len(hits) / len(resolved)) if resolved else None,
        mean_max_multiple=statistics.fmean(mults) if mults else None,
        median_max_multiple=statistics.median(mults) if mults else None,
        mean_drawdown_pct=statistics.fmean(dds) if dds else None,
        tickers_top=sorted(ticker_counts.items(), key=lambda kv: kv[1], reverse=True)[:10],
    )
    return report, calls


def write_markdown(reports: list[ChannelReport], out: Path) -> None:
    def pct(x): return f"{x*100:.1f}%" if x is not None else "—"
    def num(x, d=2): return f"{x:.{d}f}" if x is not None else "—"
    lines = [
        "# Telegram Channel Audit",
        "",
        "| Channel | Scanned | Calls | Resolved | Hit rate | Target rate | Mean max | Median max | Mean DD |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for r in reports:
        lines.append(
            f"| {r.channel} | {r.messages_scanned} | {r.calls_found} | {r.calls_resolved} "
            f"| {pct(r.hit_rate)} | {pct(r.target_rate)} "
            f"| {num(r.mean_max_multiple)}x | {num(r.median_max_multiple)}x "
            f"| {num(r.mean_drawdown_pct, 1)}% |"
        )
    out.write_text("\n".join(lines) + "\n")
