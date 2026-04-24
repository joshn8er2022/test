"""CLI entry point.

Usage:
  python -m audit.cli fetch   [--lookback-days 90] [--max-messages 2000]
  python -m audit.cli score   [--window-days 7] [--hit-multiple 2.0] \\
                              [--drawdown-floor-pct -60] [--min-liquidity 10000]
  python -m audit.cli all     # fetch then score
"""
from __future__ import annotations

import argparse
import json
from dataclasses import asdict
from pathlib import Path

import httpx

from . import fetch as fetch_mod
from . import score as score_mod


def _channels(path: Path) -> list[str]:
    return [
        line.strip().lstrip("@").removeprefix("https://t.me/")
        for line in path.read_text().splitlines()
        if line.strip() and not line.startswith("#")
    ]


def cmd_fetch(args):
    chans = _channels(Path(args.channels))
    fetch_mod.run(chans, Path(args.data_dir), args.lookback_days, args.max_messages)


def cmd_score(args):
    chans = _channels(Path(args.channels))
    data_dir = Path(args.data_dir)
    reports = []
    all_calls = []
    with httpx.Client(headers={"User-Agent": "tg-audit/0.1"}) as client:
        for ch in chans:
            print(f"[score] {ch}")
            msgs = data_dir / "messages" / f"{ch}.jsonl"
            report, calls = score_mod.score_channel(
                ch, msgs, data_dir, client,
                window_days=args.window_days,
                hit_multiple=args.hit_multiple,
                drawdown_floor_pct=args.drawdown_floor_pct,
                min_liquidity_usd=args.min_liquidity,
            )
            reports.append(report)
            all_calls.extend(calls)
            print(f"        resolved={report.calls_resolved} "
                  f"hit_rate={report.hit_rate} "
                  f"target_rate={report.target_rate}")
    out_json = data_dir / "report.json"
    out_md = data_dir / "report.md"
    out_calls = data_dir / "calls.jsonl"
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps([asdict(r) for r in reports], indent=2))
    with out_calls.open("w") as f:
        for c in all_calls:
            f.write(json.dumps(asdict(c)) + "\n")
    score_mod.write_markdown(reports, out_md)
    print(f"\nWrote {out_json}, {out_md}, {out_calls}")


def cmd_all(args):
    cmd_fetch(args)
    cmd_score(args)


def main():
    p = argparse.ArgumentParser("tg-audit")
    p.add_argument("--channels", default="channels.txt")
    p.add_argument("--data-dir", default="data")
    sub = p.add_subparsers(dest="cmd", required=True)

    pf = sub.add_parser("fetch", help="Pull message history via Telethon")
    pf.add_argument("--lookback-days", type=int, default=90)
    pf.add_argument("--max-messages", type=int, default=2000)
    pf.set_defaults(func=cmd_fetch)

    ps = sub.add_parser("score", help="Resolve prices and score channels")
    ps.add_argument("--window-days", type=int, default=7)
    ps.add_argument("--hit-multiple", type=float, default=2.0)
    ps.add_argument("--drawdown-floor-pct", type=float, default=-60.0)
    ps.add_argument("--min-liquidity", type=float, default=10000.0)
    ps.set_defaults(func=cmd_score)

    pa = sub.add_parser("all", help="fetch then score")
    pa.add_argument("--lookback-days", type=int, default=90)
    pa.add_argument("--max-messages", type=int, default=2000)
    pa.add_argument("--window-days", type=int, default=7)
    pa.add_argument("--hit-multiple", type=float, default=2.0)
    pa.add_argument("--drawdown-floor-pct", type=float, default=-60.0)
    pa.add_argument("--min-liquidity", type=float, default=10000.0)
    pa.set_defaults(func=cmd_all)

    args = p.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
