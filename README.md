# Telegram Channel Audit

Pulls message history from a list of Telegram channels, extracts token calls
(Solana + EVM addresses, $TICKERS, stated Nx targets), resolves post-call
price action via Dexscreener + GeckoTerminal, and reports per-channel hit /
target / accuracy rates.

**Credentials never touch the tool.** You run it locally against your own
Telegram session. Set them in `.env` (gitignored) — see `.env.example`.

## One-time setup

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# fill in TG_API_ID, TG_API_HASH, TG_PHONE from https://my.telegram.org/apps
```

If you ever shared your `api_hash` publicly, **rotate it** on that page before
running this.

## Run

```bash
# 1. Pull 90 days of messages from every channel in channels.txt.
#    First run prompts for your SMS/2FA code; creates audit.session locally.
python -m audit.cli fetch --lookback-days 90

# 2. Resolve prices and score.
python -m audit.cli score --window-days 7 --hit-multiple 2.0

# or do both:
python -m audit.cli all
```

Outputs land in `data/`:
- `data/messages/<channel>.jsonl` — raw messages
- `data/prices/<chain>_<addr>.json` — cached token metadata
- `data/calls.jsonl` — every resolved call with outcome
- `data/report.json` / `data/report.md` — per-channel summary

## Scoring knobs

| Flag | Default | Meaning |
|---|---|---|
| `--window-days` | 7 | How long after a call to measure outcome |
| `--hit-multiple` | 2.0 | A call "hits" if max price ≥ this × entry |
| `--drawdown-floor-pct` | -60 | Disqualify a hit if it drew down past this first |
| `--min-liquidity` | 10000 | Skip calls on pairs with less USD liquidity |

Messages within `window_days` of *now* are skipped — their window hasn't
elapsed yet, so including them would bias the hit rate upward.

## Caveats

- Dexscreener rug/scam flags aren't checked — you may want to filter.
- GeckoTerminal OHLCV is free but rate-limited; heavy runs may need a sleep.
- EVM chain is inferred from Dexscreener's pair metadata; a token deployed on
  multiple chains picks the highest-liquidity pair.
- "Accuracy rate" here == hit rate with a drawdown guard. Adjust in
  `audit/score.py` if you want a stricter definition (e.g., time-to-target).
