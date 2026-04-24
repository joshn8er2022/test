"""Resolve token price action after a call using Dexscreener.

Dexscreener doesn't offer historical price by timestamp directly, but
/latest/dex/tokens/{addr} returns current liquidity + pairs, and per-pair
OHLCV is exposed via /latest/dex/pairs/{chain}/{pair}. We use a lightweight
strategy: for each token we fetch current pair metadata and the h24/h6/h1
percent changes, then walk backwards from the call timestamp using the
pair's chart endpoint to compute max multiple and max drawdown within a
window.

If a proper historical backfill is needed, swap in Birdeye (needs API key)
or GeckoTerminal (/networks/{net}/pools/{addr}/ohlcv/{timeframe}).
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, asdict
from pathlib import Path

import httpx

DEXSCREENER_TOKEN = "https://api.dexscreener.com/latest/dex/tokens/{addr}"
GECKOTERMINAL_OHLCV = (
    "https://api.geckoterminal.com/api/v2/networks/{net}/pools/{pool}/ohlcv/{tf}"
    "?aggregate=1&before_timestamp={before}&limit=1000&currency=usd"
)

CHAIN_TO_GT_NETWORK = {
    "solana": "solana",
    "evm": "eth",  # overridden per-pair by dexscreener chainId
}


@dataclass
class PriceSnapshot:
    chain: str
    address: str
    symbol: str | None
    name: str | None
    pair_address: str | None
    pair_chain: str | None
    price_usd: float | None
    liquidity_usd: float | None
    fdv_usd: float | None
    created_at: int | None  # unix seconds
    error: str | None = None


@dataclass
class OutcomeWindow:
    entry_price: float | None
    max_price: float | None
    min_price_after_entry: float | None
    max_multiple: float | None
    max_drawdown_pct: float | None
    samples: int
    error: str | None = None


def _cache_path(data_dir: Path, chain: str, address: str) -> Path:
    return data_dir / "prices" / f"{chain}_{address}.json"


def fetch_token_meta(chain: str, address: str, client: httpx.Client) -> PriceSnapshot:
    try:
        r = client.get(DEXSCREENER_TOKEN.format(addr=address), timeout=15)
        r.raise_for_status()
        data = r.json()
    except Exception as e:
        return PriceSnapshot(chain, address, None, None, None, None, None, None, None, str(e))

    pairs = data.get("pairs") or []
    if not pairs:
        return PriceSnapshot(chain, address, None, None, None, None, None, None, None, "no_pairs")

    pairs.sort(key=lambda p: (p.get("liquidity") or {}).get("usd") or 0, reverse=True)
    p = pairs[0]
    base = p.get("baseToken") or {}
    return PriceSnapshot(
        chain=chain,
        address=address,
        symbol=base.get("symbol"),
        name=base.get("name"),
        pair_address=p.get("pairAddress"),
        pair_chain=p.get("chainId"),
        price_usd=float(p["priceUsd"]) if p.get("priceUsd") else None,
        liquidity_usd=((p.get("liquidity") or {}).get("usd")),
        fdv_usd=p.get("fdv"),
        created_at=(p.get("pairCreatedAt") or 0) // 1000 or None,
    )


def fetch_outcome_window(
    snap: PriceSnapshot,
    call_ts: int,
    window_days: int,
    client: httpx.Client,
) -> OutcomeWindow:
    """Pull OHLCV from GeckoTerminal for the call window and compute
    entry price, max multiple, and max drawdown."""
    if not snap.pair_address or not snap.pair_chain:
        return OutcomeWindow(None, None, None, None, None, 0, "no_pair")
    net = snap.pair_chain  # dexscreener chainId maps 1:1 for common networks
    end_ts = call_ts + window_days * 86400
    url = GECKOTERMINAL_OHLCV.format(
        net=net, pool=snap.pair_address, tf="hour", before=end_ts
    )
    try:
        r = client.get(url, timeout=20)
        r.raise_for_status()
        data = r.json()
    except Exception as e:
        return OutcomeWindow(None, None, None, None, None, 0, str(e))

    ohlcv = ((data.get("data") or {}).get("attributes") or {}).get("ohlcv_list") or []
    # GeckoTerminal returns [[ts, o, h, l, c, v], ...] newest first.
    in_window = [row for row in ohlcv if call_ts <= row[0] <= end_ts]
    if not in_window:
        return OutcomeWindow(None, None, None, None, None, 0, "no_candles_in_window")
    in_window.sort(key=lambda r: r[0])

    entry = in_window[0][1]  # open of first candle at/after call
    highs = [row[2] for row in in_window]
    lows_after_entry: list[float] = []
    running_max = entry
    max_dd = 0.0
    for row in in_window:
        running_max = max(running_max, row[2])
        dd = (row[3] - running_max) / running_max if running_max else 0
        if dd < max_dd:
            max_dd = dd
        lows_after_entry.append(row[3])

    max_price = max(highs)
    min_price = min(lows_after_entry)
    mult = max_price / entry if entry else None
    return OutcomeWindow(
        entry_price=entry,
        max_price=max_price,
        min_price_after_entry=min_price,
        max_multiple=mult,
        max_drawdown_pct=max_dd * 100,
        samples=len(in_window),
    )


def load_or_fetch_meta(
    chain: str, address: str, data_dir: Path, client: httpx.Client
) -> PriceSnapshot:
    p = _cache_path(data_dir, chain, address)
    if p.exists():
        try:
            return PriceSnapshot(**json.loads(p.read_text()))
        except Exception:
            pass
    snap = fetch_token_meta(chain, address, client)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(asdict(snap)))
    time.sleep(0.25)  # gentle rate limit
    return snap
