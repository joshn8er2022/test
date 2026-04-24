"""Extract token references from Telegram message text."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable

import base58

EVM_RE = re.compile(r"\b0x[a-fA-F0-9]{40}\b")
# Solana addresses: base58, 32-44 chars, no 0/O/I/l. Conservatively also require
# the string to successfully base58-decode to 32 bytes.
SOL_CANDIDATE_RE = re.compile(r"\b[1-9A-HJ-NP-Za-km-z]{32,44}\b")
TICKER_RE = re.compile(r"(?<![A-Za-z0-9])\$([A-Z][A-Z0-9]{1,9})\b")
# Multiples stated as targets: "10x", "100x target", "aiming 50X"
TARGET_RE = re.compile(r"\b(\d{1,4})\s*[xX]\b")

DEX_LINK_RE = re.compile(
    r"https?://(?:dexscreener\.com|birdeye\.so|pump\.fun|geckoterminal\.com|"
    r"photon-sol\.tinyastro\.io|bullx\.io|gmgn\.ai)/\S+",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class TokenRef:
    chain: str  # "solana" | "evm"
    address: str


@dataclass
class Extraction:
    tokens: list[TokenRef]
    tickers: list[str]
    target_multiples: list[int]
    dex_links: list[str]


def _is_valid_solana(candidate: str) -> bool:
    try:
        return len(base58.b58decode(candidate)) == 32
    except Exception:
        return False


def _dedupe(items: Iterable):
    seen = set()
    out = []
    for x in items:
        if x in seen:
            continue
        seen.add(x)
        out.append(x)
    return out


def extract(text: str) -> Extraction:
    if not text:
        return Extraction([], [], [], [])

    tokens: list[TokenRef] = []
    for m in EVM_RE.findall(text):
        tokens.append(TokenRef("evm", m.lower()))
    for m in SOL_CANDIDATE_RE.findall(text):
        if m.startswith("0x"):
            continue
        if _is_valid_solana(m):
            tokens.append(TokenRef("solana", m))

    tickers = _dedupe(TICKER_RE.findall(text))
    targets = _dedupe(int(m) for m in TARGET_RE.findall(text) if 2 <= int(m) <= 1000)
    links = _dedupe(DEX_LINK_RE.findall(text))

    return Extraction(_dedupe(tokens), tickers, targets, links)
