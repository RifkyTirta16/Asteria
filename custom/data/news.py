"""Live crypto & macro news wire connector using public RSS/Atom feeds.

Read-only, zero API key required, zero fabricated headlines. If a feed times out
or is unreachable, its failure is reported explicitly in `sources_status`.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import html
import re
from typing import Any, Optional
import xml.etree.ElementTree as ET

import httpx

from custom.logging import get_logger

logger = get_logger("asteria.news")

NEWS_SOURCES: tuple[tuple[str, str], ...] = (
    ("CoinDesk", "https://www.coindesk.com/arc/outboundfeeds/rss/"),
    ("Cointelegraph", "https://cointelegraph.com/rss"),
    ("Decrypt", "https://decrypt.co/feed"),
    ("The Block", "https://www.theblock.co/rss.xml"),
)

_TAG_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("BTC", re.compile(r"\b(bitcoin|btc|satoshi|lightning network|spot bitcoin)\b", re.IGNORECASE)),
    ("ETH", re.compile(r"\b(ethereum|eth|vitalik|ether|eip-|layer.?2|arbitrum|optimism|base)\b", re.IGNORECASE)),
    ("SOL", re.compile(r"\b(solana|sol|jupiter|jito|phantom|pump\.fun)\b", re.IGNORECASE)),
    ("DERIVATIVES", re.compile(r"\b(futures|perpetual|perp|funding rate|open interest|liquidation|options|hyperliquid|deribit)\b", re.IGNORECASE)),
    ("MACRO", re.compile(r"\b(fed|fomc|cpi|inflation|interest rate|treasury|powell|gdp|recession|tariff|dollar|yield)\b", re.IGNORECASE)),
    ("REGULATION", re.compile(r"\b(sec|cftc|etf|lawsuit|regulation|congress|senate|doj|compliance|ban|license)\b", re.IGNORECASE)),
    ("DEFI", re.compile(r"\b(defi|dex|aave|uniswap|stablecoin|usdc|usdt|tether|tvl|staking|yield|protocol)\b", re.IGNORECASE)),
    ("WHALES", re.compile(r"\b(whale|inflow|outflow|accumulation|treasury|microstrategy|strategy|blackrock|institutional)\b", re.IGNORECASE)),
)

_BULLISH_WORDS = re.compile(
    r"\b(surge|surges|rally|rallies|soar|soars|breakout|record high|all-time high|ath|approval|approved|inflows?|bullish|adoption|rebound|gain|gains|launch|launches)\b",
    re.IGNORECASE,
)
_BEARISH_WORDS = re.compile(
    r"\b(crash|crashes|plunge|plunges|dump|slump|hack|hacked|exploit|exploited|bankruptcy|liquidation|liquidated|outflows?|bearish|drop|drops|lawsuit|crackdown|warning|fear|sell-off|selloff)\b",
    re.IGNORECASE,
)
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_WHITESPACE_RE = re.compile(r"\s+")
_XML_DANGEROUS_RE = re.compile(r"<!\s*(DOCTYPE|ENTITY)\b", re.IGNORECASE)


def _strip_html(text: str) -> str:
    cleaned = _HTML_TAG_RE.sub(" ", text or "")
    cleaned = html.unescape(cleaned)
    cleaned = _WHITESPACE_RE.sub(" ", cleaned).strip()
    return cleaned


def _parse_pub_date(raw: Optional[str]) -> Optional[datetime]:
    if not raw or not raw.strip():
        return None
    val = raw.strip()
    try:
        dt = parsedate_to_datetime(val)
        if dt.tzinfo is None:
            return dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except (TypeError, ValueError):
        dt = None
    if dt is None:
        try:
            iso_val = val.replace("Z", "+00:00")
            dt = datetime.fromisoformat(iso_val)
            if dt.tzinfo is None:
                return dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(timezone.utc)
        except ValueError:
            return None
    return None


def classify_headline(title: str, summary: str = "") -> tuple[list[str], str]:
    """Return deterministic category tags and transparent keyword-heuristic sentiment."""
    blob = f"{title} {summary}"
    tags = [tag for tag, pat in _TAG_PATTERNS if pat.search(blob)]
    if not tags:
        tags = ["MARKET"]

    bull = len(_BULLISH_WORDS.findall(blob))
    bear = len(_BEARISH_WORDS.findall(blob))
    if bull > bear:
        sentiment = "BULLISH"
    elif bear > bull:
        sentiment = "BEARISH"
    else:
        sentiment = "NEUTRAL"
    return tags, sentiment


def parse_rss_xml(xml_text: str, *, source_name: str, max_items: int = 25) -> list[dict[str, Any]]:
    """Safely parse RSS 2.0 or Atom XML text into normalized news items."""
    if not xml_text or not xml_text.strip():
        return []
    # Defensively strip DOCTYPE/ENTITY declarations to prevent entity expansion attacks.
    if _XML_DANGEROUS_RE.search(xml_text):
        raise ValueError(f"Rejected unsafe XML DTD/ENTITY declaration from {source_name}")

    root = ET.fromstring(xml_text)
    items: list[dict[str, Any]] = []

    def _local_name(tag: str) -> str:
        return tag.rsplit("}", 1)[-1].lower()

    def _child_text(elem: ET.Element, *names: str) -> str:
        wanted = {n.lower() for n in names}
        for child in elem:
            if _local_name(child.tag) in wanted and child.text:
                return child.text.strip()
        return ""

    # Support RSS <item> and Atom <entry>
    nodes = [el for el in root.iter() if _local_name(el.tag) in ("item", "entry")]
    for node in nodes[:max_items]:
        title = _strip_html(_child_text(node, "title"))
        if not title:
            continue

        link = _child_text(node, "link")
        if not link:
            for child in node:
                if _local_name(child.tag) == "link":
                    href = child.attrib.get("href")
                    if href:
                        link = href.strip()
                        break

        summary_raw = _child_text(node, "description", "summary", "content")
        summary = _strip_html(summary_raw)[:260]
        raw_date = _child_text(node, "pubdate", "published", "updated", "date")
        dt = _parse_pub_date(raw_date)
        published_at_utc = dt.isoformat() if dt is not None else None
        published_ts = int(dt.timestamp()) if dt is not None else 0

        tags, sentiment = classify_headline(title, summary)
        items.append(
            {
                "source": source_name,
                "title": title,
                "link": link,
                "summary": summary,
                "published_at_utc": published_at_utc,
                "published_ts": published_ts,
                "tags": tags,
                "sentiment_heuristic": sentiment,
            }
        )
    return items


async def _fetch_single_source(
    client: httpx.AsyncClient,
    source_name: str,
    url: str,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    try:
        resp = await client.get(url)
        if resp.status_code >= 400:
            return [], {
                "source": source_name,
                "status": "error",
                "count": 0,
                "error": f"HTTP {resp.status_code}",
            }
        parsed = parse_rss_xml(resp.text, source_name=source_name, max_items=25)
        return parsed, {
            "source": source_name,
            "status": "ok",
            "count": len(parsed),
            "error": None,
        }
    except (httpx.HTTPError, ET.ParseError, ValueError) as exc:
        logger.warning("News feed %s failed: %r", source_name, exc)
        return [], {
            "source": source_name,
            "status": "error",
            "count": 0,
            "error": str(exc)[:140],
        }


async def fetch_live_crypto_news(
    *,
    sources: tuple[tuple[str, str], ...] = NEWS_SOURCES,
    timeout: float = 6.0,
) -> dict[str, Any]:
    """Fetch and merge live headlines across configured public RSS feeds."""
    headers = {
        "User-Agent": "AsteriaTerminal/1.0 (+https://github.com/RifkyTirta16/Asteria)",
        "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml;q=0.9, */*;q=0.5",
    }
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=True, headers=headers) as client:
        results = await asyncio.gather(
            *[_fetch_single_source(client, name, url) for name, url in sources]
        )

    merged: list[dict[str, Any]] = []
    sources_status: list[dict[str, Any]] = []
    seen_titles: set[str] = set()

    for items, status_obj in results:
        sources_status.append(status_obj)
        for item in items:
            key = re.sub(r"[^a-z0-9]+", "", item["title"].lower())[:80]
            if not key or key in seen_titles:
                continue
            seen_titles.add(key)
            merged.append(item)

    merged.sort(key=lambda x: x.get("published_ts", 0), reverse=True)
    return {
        "fetched_at_utc": datetime.now(timezone.utc).isoformat(),
        "sources_status": sources_status,
        "items": merged,
        "sentiment_note": "Tag sentimen (BULLISH/BEARISH/NEUTRAL) dihitung lewat heuristik kata kunci deterministik, bukan prediksi harga.",
    }


__all__ = [
    "NEWS_SOURCES",
    "classify_headline",
    "fetch_live_crypto_news",
    "parse_rss_xml",
]
