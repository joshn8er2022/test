"""Pull message history from Telegram channels using Telethon.

Credentials come from environment (TG_API_ID, TG_API_HASH, TG_PHONE, TG_SESSION).
A local .session file is created on first login; it is gitignored.
"""
from __future__ import annotations

import asyncio
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

from dotenv import load_dotenv
from telethon import TelegramClient
from telethon.errors import ChannelPrivateError, FloodWaitError, UsernameNotOccupiedError

DEFAULT_LOOKBACK_DAYS = 90
DEFAULT_MAX_MESSAGES = 2000


def _client() -> TelegramClient:
    load_dotenv()
    api_id = os.environ.get("TG_API_ID")
    api_hash = os.environ.get("TG_API_HASH")
    session = os.environ.get("TG_SESSION", "audit")
    if not api_id or not api_hash:
        raise SystemExit("TG_API_ID and TG_API_HASH must be set in .env")
    return TelegramClient(session, int(api_id), api_hash)


async def _fetch_one(
    client: TelegramClient,
    username: str,
    since: datetime,
    max_messages: int,
    out_path: Path,
) -> tuple[str, int, str | None]:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    try:
        entity = await client.get_entity(username)
    except (UsernameNotOccupiedError, ValueError) as e:
        return username, 0, f"not_found: {e}"
    except ChannelPrivateError as e:
        return username, 0, f"private: {e}"

    with out_path.open("w", encoding="utf-8") as f:
        try:
            async for msg in client.iter_messages(entity, limit=max_messages):
                if msg.date and msg.date < since:
                    break
                if not msg.message:
                    continue
                f.write(json.dumps({
                    "id": msg.id,
                    "date": msg.date.isoformat() if msg.date else None,
                    "text": msg.message,
                    "views": getattr(msg, "views", None),
                    "forwards": getattr(msg, "forwards", None),
                }) + "\n")
                count += 1
        except FloodWaitError as e:
            return username, count, f"flood_wait: sleep {e.seconds}s then retry"
    return username, count, None


async def fetch_all(
    channels: list[str],
    data_dir: Path,
    lookback_days: int = DEFAULT_LOOKBACK_DAYS,
    max_messages: int = DEFAULT_MAX_MESSAGES,
) -> list[tuple[str, int, str | None]]:
    load_dotenv()
    phone = os.environ.get("TG_PHONE")
    since = datetime.now(timezone.utc) - timedelta(days=lookback_days)
    results: list[tuple[str, int, str | None]] = []
    client = _client()
    await client.start(phone=phone)
    try:
        for ch in channels:
            out = data_dir / "messages" / f"{ch}.jsonl"
            print(f"[fetch] {ch} -> {out}")
            res = await _fetch_one(client, ch, since, max_messages, out)
            print(f"[fetch] {ch}: {res[1]} messages{' (' + res[2] + ')' if res[2] else ''}")
            results.append(res)
    finally:
        await client.disconnect()
    return results


def run(channels: list[str], data_dir: Path, lookback_days: int, max_messages: int):
    return asyncio.run(fetch_all(channels, data_dir, lookback_days, max_messages))
