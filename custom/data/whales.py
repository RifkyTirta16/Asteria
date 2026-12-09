"""Hyperliquid whale/vault position tracker, delta detector, and optional Etherscan V2 flow monitor.

Strictly read-only. Never touches private keys or order-execution endpoints.
"""

from __future__ import annotations

import math
import os
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Literal, Optional, Sequence, Union

import httpx

from custom.data.hyperliquid import HyperliquidAPIError, post_info
from custom.data.schemas import (
    ExchangeFlowEvent,
    OnChainFlowSummary,
    WalletTypeLiteral,
    WhaleDeltaEvent,
    WhalePosition,
    WhaleWalletSnapshot,
)

ETHERSCAN_V2_URL = "https://api.etherscan.io/v2/api"
ETHEREUM_MAINNET_CHAIN_ID = 1

_ETH_ADDRESS_RE = re.compile(r"^0x[0-9a-fA-F]{40}$")
_RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504})

VALID_WALLET_TYPES: tuple[WalletTypeLiteral, ...] = (
    "directional_whale",
    "market_maker_vault",
    "allocator_vault",
    "unknown",
)

# Verified public Hyperliquid mainnet protocol & high-TVL vault addresses with role classification.
DEFAULT_WHALE_WATCHLIST_TYPED: tuple[tuple[str, str, WalletTypeLiteral], ...] = (
    ("HLP Parent Vault", "0xdfc24b077bc1425ad1dea75bcb6f8158e10df303", "allocator_vault"),
    ("HLP Strategy A", "0x010461c14e146ac35fe42271bdc1134ee31c703a", "market_maker_vault"),
    ("Growi HF Vault", "0x1e37a337ed460039d1b15bd3bc489de789768d5e", "market_maker_vault"),
    ("Systemic Strategies L/S", "0x07fd993f0fa3a185f7207adccd29f7a87404689d", "directional_whale"),
    ("DOUBLETOP Vault", "0x53f8f390fd4f70941c5d160a964f6893c8dbceff", "directional_whale"),
    ("Long HYPE/BTC Vault", "0xac26cf5f3c46b5e102048c65b977d2551b72a9c7", "directional_whale"),
)

# Backward-compatible 2-tuple watchlist `(label, address)`.
DEFAULT_WHALE_WATCHLIST: tuple[tuple[str, str], ...] = tuple(
    (label, addr) for label, addr, _ in DEFAULT_WHALE_WATCHLIST_TYPED
)

# Lowercased address -> canonical wallet_type lookup for default watchlist addresses.
DEFAULT_WHALE_WALLET_TYPES: dict[str, WalletTypeLiteral] = {
    addr.lower(): wtype for _, addr, wtype in DEFAULT_WHALE_WATCHLIST_TYPED
}

# Public Ethereum mainnet exchange hot wallets for optional Etherscan V2 flow tracking.
# Can be overridden via ETHERSCAN_EXCHANGE_WALLETS env var (`label:0x...,...`).
DEFAULT_EXCHANGE_HOT_WALLETS: tuple[tuple[str, str], ...] = (
    ("Binance 14", "0x28c6c06298d514db089934071355e5743bf21d60"),
    ("Coinbase 10", "0xa9d1e08c7793af67e9d92fe308d5697fb81d3e43"),
    ("Kraken 13", "0x267be1c1d684f78cb4f6a176c4911b741e4ffdc0"),
)

# Canonical Ethereum mainnet ERC-20 stablecoin contracts: lowercased_contract -> (symbol, decimals).
MAINNET_STABLECOIN_CONTRACTS: dict[str, tuple[str, int]] = {
    "0xdac17f958d2ee523a2206206994597c13d831ec7": ("USDT", 6),
    "0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48": ("USDC", 6),
}

WatchlistEntryInput = Union[tuple[str, str], tuple[str, str, WalletTypeLiteral]]


class EtherscanAPIError(RuntimeError):
    """Raised when an Etherscan V2 HTTP request or response validation fails."""

    def __init__(self, message: str, *, status_code: Optional[int] = None) -> None:
        super().__init__(message)
        self.status_code = status_code


def _validate_eth_address(address: str) -> str:
    """Validate an EVM 0x address and return it stripped."""
    cleaned = address.strip()
    if not _ETH_ADDRESS_RE.match(cleaned):
        raise ValueError(f"Invalid EVM wallet address: {address!r}")
    return cleaned


def _validate_wallet_type(wallet_type: str) -> WalletTypeLiteral:
    """Validate and narrow a wallet role tag."""
    cleaned = wallet_type.strip().lower()
    if cleaned not in VALID_WALLET_TYPES:
        raise ValueError(
            f"Invalid wallet_type {wallet_type!r}; expected one of {VALID_WALLET_TYPES}"
        )
    return cleaned  # type: ignore[return-value]


def _parse_float(value: Any, field_name: str) -> float:
    """Parse a required finite float."""
    if value is None or value == "":
        raise ValueError(f"Missing required float field '{field_name}'")
    try:
        parsed = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Invalid float for field '{field_name}': {value!r}") from exc
    if not math.isfinite(parsed):
        raise ValueError(f"Non-finite float for field '{field_name}': {value!r}")
    return parsed


def _parse_optional_float(value: Any, field_name: str) -> Optional[float]:
    """Parse an optional finite float (None or empty string -> None)."""
    if value is None or value == "":
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Invalid float for field '{field_name}': {value!r}") from exc
    if not math.isfinite(parsed):
        raise ValueError(f"Non-finite float for field '{field_name}': {value!r}")
    return parsed


def _redact_api_key(text: str, api_key: str) -> str:
    """Scrub API key values from error strings defensively."""
    if not api_key:
        return text
    return text.replace(api_key, "[REDACTED]")


def parse_whale_watchlist_env_typed(
    raw_env: Optional[str],
) -> list[tuple[str, str, WalletTypeLiteral]]:
    """Parse comma-separated `label:0x...`, `0x...`, or `label:0x...:wallet_type` specs.

    Custom entries without an explicit `:wallet_type` suffix default to `"directional_whale"`.
    Raises `ValueError` if any address or wallet type is invalid.
    """
    if raw_env is None or not raw_env.strip():
        return []

    parsed: list[tuple[str, str, WalletTypeLiteral]] = []
    for raw_item in raw_env.split(","):
        item = raw_item.strip()
        if not item:
            continue

        parts = [p.strip() for p in item.split(":")]
        if len(parts) == 1:
            addr = _validate_eth_address(parts[0])
            label = f"Whale {addr[:6]}...{addr[-4:]}"
            wtype: WalletTypeLiteral = "directional_whale"
        elif len(parts) == 2:
            if _ETH_ADDRESS_RE.match(parts[1]):
                addr = _validate_eth_address(parts[1])
                label = parts[0] or f"Whale {addr[:6]}...{addr[-4:]}"
                wtype = "directional_whale"
            elif _ETH_ADDRESS_RE.match(parts[0]):
                addr = _validate_eth_address(parts[0])
                label = f"Whale {addr[:6]}...{addr[-4:]}"
                wtype = _validate_wallet_type(parts[1])
            else:
                _validate_eth_address(parts[1])
                raise ValueError(f"Invalid wallet specification: {item!r}")
        else:
            if _ETH_ADDRESS_RE.match(parts[-2]):
                addr = _validate_eth_address(parts[-2])
                raw_label = ":".join(parts[:-2]).strip()
                label = raw_label or f"Whale {addr[:6]}...{addr[-4:]}"
                wtype = _validate_wallet_type(parts[-1])
            elif _ETH_ADDRESS_RE.match(parts[-1]):
                addr = _validate_eth_address(parts[-1])
                raw_label = ":".join(parts[:-1]).strip()
                label = raw_label or f"Whale {addr[:6]}...{addr[-4:]}"
                wtype = "directional_whale"
            else:
                _validate_eth_address(parts[-1])
                raise ValueError(f"Invalid wallet specification: {item!r}")

        parsed.append((label, addr, wtype))
    return parsed


def parse_whale_watchlist_env(raw_env: Optional[str]) -> list[tuple[str, str]]:
    """Parse comma-separated `label:0x...` or `0x...` wallet specifications into `(label, addr)`."""
    return [(label, addr) for label, addr, _ in parse_whale_watchlist_env_typed(raw_env)]


def resolve_whale_watchlist_typed(
    watchlist: Optional[Sequence[WatchlistEntryInput]] = None,
    *,
    env_var: str = "HYPERLIQUID_WHALE_WALLETS",
) -> tuple[list[tuple[str, str, WalletTypeLiteral]], list[str]]:
    """Resolve the active Hyperliquid whale watchlist with wallet roles and config warnings.

    Precedence: explicit `watchlist` arg -> env var `HYPERLIQUID_WHALE_WALLETS` -> `DEFAULT_WHALE_WATCHLIST_TYPED`.
    """
    if watchlist is not None:
        validated: list[tuple[str, str, WalletTypeLiteral]] = []
        for entry in watchlist:
            if len(entry) == 3:
                raw_label, raw_addr, raw_type = entry
                clean_addr = _validate_eth_address(raw_addr)
                clean_type = _validate_wallet_type(raw_type)
            elif len(entry) == 2:
                raw_label, raw_addr = entry
                clean_addr = _validate_eth_address(raw_addr)
                clean_type = DEFAULT_WHALE_WALLET_TYPES.get(
                    clean_addr.lower(), "directional_whale"
                )
            else:
                raise ValueError(f"Expected 2-tuple or 3-tuple watchlist entry, got {entry!r}")
            clean_label = raw_label.strip() or f"Whale {clean_addr[:6]}...{clean_addr[-4:]}"
            validated.append((clean_label, clean_addr, clean_type))
        return validated, []

    raw_env = os.getenv(env_var, "").strip()
    if raw_env:
        try:
            env_wallets = parse_whale_watchlist_env_typed(raw_env)
            if env_wallets:
                return env_wallets, []
        except ValueError as exc:
            warning = (
                f"Invalid {env_var} configuration ({exc}); falling back to default verified whale watchlist."
            )
            return list(DEFAULT_WHALE_WATCHLIST_TYPED), [warning]

    return list(DEFAULT_WHALE_WATCHLIST_TYPED), []


def resolve_whale_watchlist(
    watchlist: Optional[Sequence[WatchlistEntryInput]] = None,
    *,
    env_var: str = "HYPERLIQUID_WHALE_WALLETS",
) -> tuple[list[tuple[str, str]], list[str]]:
    """Backward-compatible watchlist resolver returning `(list[(label, addr)], warnings)`."""
    typed_wallets, warnings = resolve_whale_watchlist_typed(watchlist, env_var=env_var)
    return [(label, addr) for label, addr, _ in typed_wallets], warnings


# ---------------------------------------------------------------------------
# Pure Parsers & Delta Detection (No Network I/O)
# ---------------------------------------------------------------------------


def parse_clearinghouse_state(
    wallet: str,
    label: str,
    raw_json: Any,
    *,
    wallet_type: WalletTypeLiteral = "unknown",
) -> WhaleWalletSnapshot:
    """Parse a Hyperliquid `clearinghouseState` JSON response into `WhaleWalletSnapshot`.

    - Positive `szi` -> `side="LONG"`, negative `szi` -> `side="SHORT"`, zero `szi` skipped.
    - `size_coins` and `notional_usd` are non-negative magnitudes.
    - Handles `liquidationPx: null` safely as `None`.
    - Sorts open positions by `notional_usd` descending.
    """
    if not isinstance(raw_json, dict):
        raise ValueError("Malformed clearinghouseState payload: expected JSON object")

    margin = raw_json.get("marginSummary")
    if not isinstance(margin, dict):
        margin = raw_json.get("crossMarginSummary")
    if not isinstance(margin, dict):
        raise ValueError("Malformed clearinghouseState payload: missing marginSummary")

    asset_positions = raw_json.get("assetPositions")
    if not isinstance(asset_positions, list):
        raise ValueError("Malformed clearinghouseState payload: missing assetPositions list")

    validated_type = _validate_wallet_type(wallet_type)
    account_value_usd = _parse_float(margin.get("accountValue", 0.0), "marginSummary.accountValue")
    total_notional_usd = abs(_parse_float(margin.get("totalNtlPos", 0.0), "marginSummary.totalNtlPos"))
    withdrawable_usd = _parse_float(raw_json.get("withdrawable", 0.0), "withdrawable")

    positions: list[WhalePosition] = []
    for idx, entry in enumerate(asset_positions):
        if not isinstance(entry, dict):
            raise ValueError(f"Malformed assetPositions[{idx}]: expected object")
        pos = entry.get("position", entry)
        if not isinstance(pos, dict):
            raise ValueError(f"Malformed assetPositions[{idx}].position: expected object")

        szi = _parse_float(pos.get("szi"), f"assetPositions[{idx}].szi")
        if szi == 0.0:
            continue

        coin = str(pos.get("coin", "")).strip().upper()
        if not coin:
            raise ValueError(f"Missing coin in assetPositions[{idx}]")

        side: Literal["LONG", "SHORT"] = "LONG" if szi > 0 else "SHORT"
        size_coins = abs(szi)
        notional_usd = abs(_parse_float(pos.get("positionValue"), f"assetPositions[{idx}].positionValue"))
        entry_price = _parse_float(pos.get("entryPx"), f"assetPositions[{idx}].entryPx")
        liquidation_price = _parse_optional_float(
            pos.get("liquidationPx"), f"assetPositions[{idx}].liquidationPx"
        )
        unrealized_pnl_usd = _parse_float(
            pos.get("unrealizedPnl", 0.0), f"assetPositions[{idx}].unrealizedPnl"
        )

        leverage_raw = pos.get("leverage")
        leverage_value: Optional[float] = None
        leverage_type: Optional[str] = None
        if isinstance(leverage_raw, dict):
            leverage_value = _parse_optional_float(
                leverage_raw.get("value"), f"assetPositions[{idx}].leverage.value"
            )
            raw_type = leverage_raw.get("type")
            leverage_type = str(raw_type) if raw_type is not None else None
        elif leverage_raw is not None:
            leverage_value = _parse_optional_float(leverage_raw, f"assetPositions[{idx}].leverage")

        margin_used_usd = _parse_optional_float(
            pos.get("marginUsed"), f"assetPositions[{idx}].marginUsed"
        )

        positions.append(
            WhalePosition(
                wallet=wallet,
                label=label,
                symbol=coin,
                side=side,
                size_coins=size_coins,
                notional_usd=notional_usd,
                entry_price=entry_price,
                liquidation_price=liquidation_price,
                unrealized_pnl_usd=unrealized_pnl_usd,
                leverage_value=leverage_value,
                leverage_type=leverage_type,
                margin_used_usd=margin_used_usd,
            )
        )

    positions.sort(key=lambda p: p.notional_usd, reverse=True)

    return WhaleWalletSnapshot(
        wallet=wallet,
        label=label,
        wallet_type=validated_type,
        account_value_usd=account_value_usd,
        total_notional_usd=total_notional_usd,
        withdrawable_usd=withdrawable_usd,
        positions=positions,
        fetch_error=None,
    )


def compute_whale_deltas(
    previous: Sequence[WhaleWalletSnapshot],
    current: Sequence[WhaleWalletSnapshot],
    *,
    min_delta_usd: float = 10_000.0,
    observed_at_utc: Optional[datetime] = None,
) -> list[WhaleDeltaEvent]:
    """Detect position changes (`NEW_OPEN`, `INCREASED`, `REDUCED`, `CLOSED`, `FLIPPED`).

    Skips any wallet with `fetch_error` in either `previous` or `current` so transient
    network/API glitches never fabricate false `CLOSED` or `NEW_OPEN` alerts.
    Returns events sorted by `abs(delta_notional_usd)` descending.
    """
    if min_delta_usd < 0.0:
        raise ValueError("min_delta_usd must be >= 0.0")

    obs_utc = observed_at_utc if observed_at_utc is not None else datetime.now(timezone.utc)
    if obs_utc.tzinfo is None:
        obs_utc = obs_utc.replace(tzinfo=timezone.utc)
    else:
        obs_utc = obs_utc.astimezone(timezone.utc)

    prev_healthy = {
        w.wallet.strip().lower(): w for w in previous if not w.fetch_error
    }
    curr_healthy = {
        w.wallet.strip().lower(): w for w in current if not w.fetch_error
    }

    events: list[WhaleDeltaEvent] = []
    for w_key, curr_wallet in curr_healthy.items():
        prev_wallet = prev_healthy.get(w_key)
        if prev_wallet is None:
            continue

        prev_by_sym = {p.symbol.upper(): p for p in prev_wallet.positions}
        curr_by_sym = {p.symbol.upper(): p for p in curr_wallet.positions}
        all_symbols = sorted(set(prev_by_sym) | set(curr_by_sym))

        label = curr_wallet.label or prev_wallet.label or curr_wallet.wallet
        wallet_type = (
            curr_wallet.wallet_type
            if curr_wallet.wallet_type != "unknown"
            else prev_wallet.wallet_type
        )

        for sym in all_symbols:
            p_pos = prev_by_sym.get(sym)
            c_pos = curr_by_sym.get(sym)

            if p_pos is None and c_pos is not None:
                if c_pos.notional_usd >= min_delta_usd:
                    events.append(
                        WhaleDeltaEvent(
                            wallet=curr_wallet.wallet,
                            label=label,
                            wallet_type=wallet_type,
                            symbol=sym,
                            event_type="NEW_OPEN",
                            side=c_pos.side,
                            prev_notional_usd=0.0,
                            curr_notional_usd=round(c_pos.notional_usd, 2),
                            delta_notional_usd=round(c_pos.notional_usd, 2),
                            observed_at_utc=obs_utc,
                        )
                    )
            elif p_pos is not None and c_pos is None:
                if p_pos.notional_usd >= min_delta_usd:
                    events.append(
                        WhaleDeltaEvent(
                            wallet=curr_wallet.wallet,
                            label=label,
                            wallet_type=wallet_type,
                            symbol=sym,
                            event_type="CLOSED",
                            side=p_pos.side,
                            prev_notional_usd=round(p_pos.notional_usd, 2),
                            curr_notional_usd=0.0,
                            delta_notional_usd=round(-p_pos.notional_usd, 2),
                            observed_at_utc=obs_utc,
                        )
                    )
            elif p_pos is not None and c_pos is not None:
                if p_pos.side != c_pos.side:
                    prev_signed = p_pos.notional_usd if p_pos.side == "LONG" else -p_pos.notional_usd
                    curr_signed = c_pos.notional_usd if c_pos.side == "LONG" else -c_pos.notional_usd
                    signed_swing = curr_signed - prev_signed
                    if abs(signed_swing) >= min_delta_usd:
                        events.append(
                            WhaleDeltaEvent(
                                wallet=curr_wallet.wallet,
                                label=label,
                                wallet_type=wallet_type,
                                symbol=sym,
                                event_type="FLIPPED",
                                side=c_pos.side,
                                prev_notional_usd=round(p_pos.notional_usd, 2),
                                curr_notional_usd=round(c_pos.notional_usd, 2),
                                delta_notional_usd=round(signed_swing, 2),
                                observed_at_utc=obs_utc,
                            )
                        )
                else:
                    diff = c_pos.notional_usd - p_pos.notional_usd
                    if diff >= min_delta_usd:
                        events.append(
                            WhaleDeltaEvent(
                                wallet=curr_wallet.wallet,
                                label=label,
                                wallet_type=wallet_type,
                                symbol=sym,
                                event_type="INCREASED",
                                side=c_pos.side,
                                prev_notional_usd=round(p_pos.notional_usd, 2),
                                curr_notional_usd=round(c_pos.notional_usd, 2),
                                delta_notional_usd=round(diff, 2),
                                observed_at_utc=obs_utc,
                            )
                        )
                    elif diff <= -min_delta_usd:
                        events.append(
                            WhaleDeltaEvent(
                                wallet=curr_wallet.wallet,
                                label=label,
                                wallet_type=wallet_type,
                                symbol=sym,
                                event_type="REDUCED",
                                side=c_pos.side,
                                prev_notional_usd=round(p_pos.notional_usd, 2),
                                curr_notional_usd=round(c_pos.notional_usd, 2),
                                delta_notional_usd=round(diff, 2),
                                observed_at_utc=obs_utc,
                            )
                        )

    events.sort(key=lambda e: abs(e.delta_notional_usd), reverse=True)
    return events


def _validate_etherscan_envelope(raw_json: Any, action_label: str) -> Optional[list[Any]]:
    """Validate Etherscan V2 response envelope.

    Returns `[]` on `"No transactions found"`, `list` on `status="1"`, or raises `EtherscanAPIError`.
    """
    if not isinstance(raw_json, dict):
        raise EtherscanAPIError(f"Malformed Etherscan {action_label} payload: expected JSON object")

    status = str(raw_json.get("status", "")).strip()
    message = str(raw_json.get("message", "")).strip()
    result = raw_json.get("result")

    if status == "0":
        if "no transactions found" in message.lower() and (result == [] or result in ("", None)):
            return []
        raise EtherscanAPIError(
            f"Etherscan V2 error (status=0, message={message!r}): {str(result)[:200]}"
        )

    if status != "1" or not isinstance(result, list):
        raise EtherscanAPIError(
            f"Unexpected Etherscan V2 response (status={status!r}, message={message!r})"
        )

    return result


def parse_etherscan_txlist(
    raw_json: Any,
    *,
    exchange_label: str,
    wallet_address: str,
    lookback_hours: int = 24,
    now_utc: Optional[datetime] = None,
    min_eth_amount: float = 0.0,
) -> list[ExchangeFlowEvent]:
    """Parse an Etherscan V2 `account/txlist` payload into native ETH INFLOW/OUTFLOW events.

    - Treats `status="0"` with `"No transactions found"` as an empty list.
    - Raises `EtherscanAPIError` for any other `status="0"` / NOTOK error (e.g. bad API key or rate limit).
    - Skips reverted/failed transactions, zero-value calls, self-transfers, and transfers older than `lookback_hours`.
    """
    result = _validate_etherscan_envelope(raw_json, "txlist")
    if not result:
        return []

    ref_now = now_utc if now_utc is not None else datetime.now(timezone.utc)
    if ref_now.tzinfo is None:
        ref_now = ref_now.replace(tzinfo=timezone.utc)
    cutoff_ts = int((ref_now - timedelta(hours=lookback_hours)).timestamp()) if lookback_hours > 0 else 0

    wallet_lower = wallet_address.strip().lower()
    events: list[ExchangeFlowEvent] = []

    for idx, tx in enumerate(result):
        if not isinstance(tx, dict):
            raise EtherscanAPIError(f"Malformed Etherscan tx[{idx}]: expected object")

        if str(tx.get("isError", "0")) != "0" or str(tx.get("txreceipt_status", "1")) == "0":
            continue

        try:
            tx_ts = int(tx["timeStamp"])
            value_wei = int(tx["value"])
        except (KeyError, TypeError, ValueError) as exc:
            raise EtherscanAPIError(f"Malformed timestamp/value in Etherscan tx[{idx}]") from exc

        if tx_ts < cutoff_ts:
            continue

        amount_eth = value_wei / 1e18
        if amount_eth <= 0.0 or amount_eth < min_eth_amount:
            continue

        from_addr = str(tx.get("from", "")).strip()
        to_addr = str(tx.get("to", "")).strip()
        from_lower = from_addr.lower()
        to_lower = to_addr.lower()

        if to_lower == wallet_lower and from_lower != wallet_lower:
            direction: Literal["INFLOW", "OUTFLOW"] = "INFLOW"
        elif from_lower == wallet_lower and to_lower != wallet_lower:
            direction = "OUTFLOW"
        else:
            continue

        tx_hash = str(tx.get("hash", "")).strip()
        if not tx_hash:
            raise EtherscanAPIError(f"Missing tx hash in Etherscan tx[{idx}]")

        events.append(
            ExchangeFlowEvent(
                tx_hash=tx_hash,
                timestamp_utc=datetime.fromtimestamp(tx_ts, tz=timezone.utc),
                exchange_label=exchange_label,
                wallet_address=wallet_address,
                direction=direction,
                asset="ETH",
                amount=amount_eth,
                from_address=from_addr,
                to_address=to_addr,
            )
        )

    events.sort(key=lambda e: e.timestamp_utc, reverse=True)
    return events


def parse_etherscan_tokentx(
    raw_json: Any,
    *,
    exchange_label: str,
    wallet_address: str,
    lookback_hours: int = 24,
    now_utc: Optional[datetime] = None,
    min_usd_amount: float = 0.0,
    allowed_contracts: Optional[dict[str, tuple[str, int]]] = None,
) -> list[ExchangeFlowEvent]:
    """Parse an Etherscan V2 `account/tokentx` payload into ERC-20 stablecoin flow events.

    Strictly filters by canonical Ethereum mainnet contract addresses (`USDT` & `USDC`
    by default) so spoofed spam tokens sharing the same symbol are ignored.
    """
    result = _validate_etherscan_envelope(raw_json, "tokentx")
    if not result:
        return []

    contracts = {
        addr.strip().lower(): (sym.upper(), int(dec))
        for addr, (sym, dec) in (allowed_contracts or MAINNET_STABLECOIN_CONTRACTS).items()
    }

    ref_now = now_utc if now_utc is not None else datetime.now(timezone.utc)
    if ref_now.tzinfo is None:
        ref_now = ref_now.replace(tzinfo=timezone.utc)
    cutoff_ts = int((ref_now - timedelta(hours=lookback_hours)).timestamp()) if lookback_hours > 0 else 0

    wallet_lower = wallet_address.strip().lower()
    events: list[ExchangeFlowEvent] = []

    for idx, tx in enumerate(result):
        if not isinstance(tx, dict):
            raise EtherscanAPIError(f"Malformed Etherscan tokentx[{idx}]: expected object")

        contract_addr = str(tx.get("contractAddress", "")).strip().lower()
        token_meta = contracts.get(contract_addr)
        if token_meta is None:
            continue
        canonical_symbol, canonical_decimals = token_meta

        try:
            tx_ts = int(tx["timeStamp"])
            raw_value = int(tx["value"])
            decimals = (
                int(tx["tokenDecimal"])
                if tx.get("tokenDecimal") not in (None, "")
                else canonical_decimals
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise EtherscanAPIError(
                f"Malformed timestamp/value/tokenDecimal in Etherscan tokentx[{idx}]"
            ) from exc

        if decimals < 0 or decimals > 36:
            raise EtherscanAPIError(
                f"Invalid tokenDecimal={decimals} in Etherscan tokentx[{idx}]"
            )

        if tx_ts < cutoff_ts:
            continue

        amount_tokens = raw_value / (10**decimals)
        if amount_tokens <= 0.0 or amount_tokens < min_usd_amount:
            continue

        from_addr = str(tx.get("from", "")).strip()
        to_addr = str(tx.get("to", "")).strip()
        from_lower = from_addr.lower()
        to_lower = to_addr.lower()

        if to_lower == wallet_lower and from_lower != wallet_lower:
            direction: Literal["INFLOW", "OUTFLOW"] = "INFLOW"
        elif from_lower == wallet_lower and to_lower != wallet_lower:
            direction = "OUTFLOW"
        else:
            continue

        tx_hash = str(tx.get("hash", "")).strip()
        if not tx_hash:
            raise EtherscanAPIError(f"Missing tx hash in Etherscan tokentx[{idx}]")

        events.append(
            ExchangeFlowEvent(
                tx_hash=tx_hash,
                timestamp_utc=datetime.fromtimestamp(tx_ts, tz=timezone.utc),
                exchange_label=exchange_label,
                wallet_address=wallet_address,
                direction=direction,
                asset=canonical_symbol,
                amount=amount_tokens,
                from_address=from_addr,
                to_address=to_addr,
            )
        )

    events.sort(key=lambda e: e.timestamp_utc, reverse=True)
    return events


# ---------------------------------------------------------------------------
# Live Fetchers
# ---------------------------------------------------------------------------


def fetch_whale_wallet(
    wallet: str,
    label: str,
    *,
    wallet_type: Optional[WalletTypeLiteral] = None,
    client: Optional[httpx.Client] = None,
    timeout: float = 15.0,
) -> WhaleWalletSnapshot:
    """Fetch live Hyperliquid `clearinghouseState` for one wallet.

    API or parsing failures are captured explicitly in `WhaleWalletSnapshot.fetch_error`
    so a single wallet error never crashes the rest of the watchlist or fails silently.
    """
    resolved_type: WalletTypeLiteral = (
        _validate_wallet_type(wallet_type)
        if wallet_type is not None
        else DEFAULT_WHALE_WALLET_TYPES.get(wallet.strip().lower(), "unknown")
    )
    try:
        clean_wallet = _validate_eth_address(wallet)
        raw = post_info(
            {"type": "clearinghouseState", "user": clean_wallet},
            client=client,
            timeout=timeout,
        )
        return parse_clearinghouse_state(
            clean_wallet, label, raw, wallet_type=resolved_type
        )
    except (HyperliquidAPIError, ValueError) as exc:
        return WhaleWalletSnapshot(
            wallet=wallet,
            label=label,
            wallet_type=resolved_type,
            account_value_usd=0.0,
            total_notional_usd=0.0,
            withdrawable_usd=0.0,
            positions=[],
            fetch_error=str(exc),
        )


def fetch_whale_watchlist(
    watchlist: Optional[Sequence[WatchlistEntryInput]] = None,
    *,
    client: Optional[httpx.Client] = None,
    timeout: float = 15.0,
) -> list[WhaleWalletSnapshot]:
    """Fetch live `WhaleWalletSnapshot` entries (with role tags) for all watchlist wallets."""
    resolved_wallets, _ = resolve_whale_watchlist_typed(watchlist)
    owns_client = client is None
    active_client = client if client is not None else httpx.Client(timeout=timeout)
    try:
        return [
            fetch_whale_wallet(
                wallet,
                label,
                wallet_type=wtype,
                client=active_client,
                timeout=timeout,
            )
            for label, wallet, wtype in resolved_wallets
        ]
    finally:
        if owns_client:
            active_client.close()


def _get_etherscan_account_json(
    wallet_address: str,
    api_key: str,
    *,
    action: Literal["txlist", "tokentx"],
    client: httpx.Client,
    url: str = ETHERSCAN_V2_URL,
    chain_id: int = ETHEREUM_MAINNET_CHAIN_ID,
    offset: int = 50,
    timeout: float = 15.0,
    max_retries: int = 2,
    backoff_base: float = 0.5,
) -> Any:
    """Perform an Etherscan V2 `account` GET request (`txlist` or `tokentx`) with retry."""
    params = {
        "chainid": chain_id,
        "module": "account",
        "action": action,
        "address": wallet_address,
        "startblock": 0,
        "endblock": 99999999,
        "page": 1,
        "offset": offset,
        "sort": "desc",
        "apikey": api_key,
    }
    last_error: Optional[Exception] = None

    for attempt in range(max_retries + 1):
        try:
            response = client.get(url, params=params, timeout=timeout)
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            last_error = exc
            if attempt < max_retries:
                time.sleep(backoff_base * (2**attempt))
                continue
            raise EtherscanAPIError(
                _redact_api_key(
                    f"Etherscan V2 {action} network error for {wallet_address}: {exc}",
                    api_key,
                )
            ) from exc

        if response.status_code in _RETRYABLE_STATUS_CODES:
            last_error = EtherscanAPIError(
                f"Etherscan V2 {action} HTTP {response.status_code} for {wallet_address}",
                status_code=response.status_code,
            )
            if attempt < max_retries:
                time.sleep(backoff_base * (2**attempt))
                continue
            raise last_error

        if response.status_code >= 400:
            raise EtherscanAPIError(
                _redact_api_key(
                    f"Etherscan V2 {action} HTTP {response.status_code} for {wallet_address}: "
                    f"{response.text[:200]}",
                    api_key,
                ),
                status_code=response.status_code,
            )

        try:
            payload = response.json()
        except ValueError as exc:
            raise EtherscanAPIError(
                _redact_api_key(
                    f"Etherscan V2 {action} invalid JSON for {wallet_address}: {response.text[:200]}",
                    api_key,
                ),
                status_code=response.status_code,
            ) from exc

        # Retry transient Etherscan JSON-level rate-limit error.
        if (
            isinstance(payload, dict)
            and str(payload.get("status")) == "0"
            and "rate limit" in str(payload.get("result", "")).lower()
            and attempt < max_retries
        ):
            time.sleep(backoff_base * (2**attempt))
            continue

        return payload

    raise EtherscanAPIError(
        _redact_api_key(f"Etherscan V2 {action} failed for {wallet_address}: {last_error}", api_key)
    )


def fetch_etherscan_exchange_flows(
    *,
    api_key: Optional[str] = None,
    wallets: Optional[Sequence[tuple[str, str]]] = None,
    lookback_hours: int = 24,
    min_eth_amount: float = 1.0,
    include_stablecoins: bool = False,
    min_stablecoin_usd: float = 10_000.0,
    client: Optional[httpx.Client] = None,
    timeout: float = 15.0,
) -> OnChainFlowSummary:
    """Fetch recent ETH (and optionally ERC-20 USDT/USDC) exchange hot-wallet flows via Etherscan V2.

    If `ETHERSCAN_API_KEY` is unset/blank, degrades honestly with
    `status="disabled_no_api_key"`, `net_inflow_eth=None`, and `net_inflow_usd_stablecoins=None`.
    """
    if wallets is not None:
        resolved_wallets = list(wallets)
    else:
        raw_env_wallets = os.getenv("ETHERSCAN_EXCHANGE_WALLETS", "").strip()
        if raw_env_wallets:
            try:
                resolved_wallets = parse_whale_watchlist_env(raw_env_wallets)
            except ValueError as exc:
                return OnChainFlowSummary(
                    status="error",
                    reason=f"Invalid ETHERSCAN_EXCHANGE_WALLETS: {exc}",
                    lookback_hours=lookback_hours,
                    monitored_wallets=0,
                    events=[],
                    net_inflow_eth=None,
                    net_inflow_usd_stablecoins=None,
                )
        else:
            resolved_wallets = list(DEFAULT_EXCHANGE_HOT_WALLETS)

    resolved_key = (
        api_key.strip() if api_key is not None else os.getenv("ETHERSCAN_API_KEY", "").strip()
    )
    if not resolved_key:
        return OnChainFlowSummary(
            status="disabled_no_api_key",
            reason="ETHERSCAN_API_KEY not configured in .env",
            lookback_hours=lookback_hours,
            monitored_wallets=len(resolved_wallets),
            events=[],
            net_inflow_eth=None,
            net_inflow_usd_stablecoins=None,
        )

    owns_client = client is None
    active_client = client if client is not None else httpx.Client(timeout=timeout)
    all_events: list[ExchangeFlowEvent] = []
    errors: list[str] = []
    now_utc = datetime.now(timezone.utc)

    try:
        for idx, (label, address) in enumerate(resolved_wallets):
            if idx > 0 and owns_client:
                # Polite spacing for Etherscan free-tier rate limits.
                time.sleep(0.25)
            try:
                clean_addr = _validate_eth_address(address)
                raw_tx = _get_etherscan_account_json(
                    clean_addr,
                    resolved_key,
                    action="txlist",
                    client=active_client,
                    timeout=timeout,
                )
                wallet_events = parse_etherscan_txlist(
                    raw_tx,
                    exchange_label=label,
                    wallet_address=clean_addr,
                    lookback_hours=lookback_hours,
                    now_utc=now_utc,
                    min_eth_amount=min_eth_amount,
                )
                all_events.extend(wallet_events)

                if include_stablecoins:
                    if owns_client:
                        time.sleep(0.25)
                    raw_tokentx = _get_etherscan_account_json(
                        clean_addr,
                        resolved_key,
                        action="tokentx",
                        client=active_client,
                        timeout=timeout,
                    )
                    stable_events = parse_etherscan_tokentx(
                        raw_tokentx,
                        exchange_label=label,
                        wallet_address=clean_addr,
                        lookback_hours=lookback_hours,
                        now_utc=now_utc,
                        min_usd_amount=min_stablecoin_usd,
                    )
                    all_events.extend(stable_events)
            except (EtherscanAPIError, ValueError) as exc:
                errors.append(f"{label} ({address}): {_redact_api_key(str(exc), resolved_key)}")
    finally:
        if owns_client:
            active_client.close()

    all_events.sort(key=lambda e: e.timestamp_utc, reverse=True)

    if errors:
        return OnChainFlowSummary(
            status="error",
            reason="; ".join(errors),
            lookback_hours=lookback_hours,
            monitored_wallets=len(resolved_wallets),
            events=all_events,
            net_inflow_eth=None,
            net_inflow_usd_stablecoins=None,
        )

    net_inflow_eth = sum(
        (e.amount if e.direction == "INFLOW" else -e.amount)
        for e in all_events
        if e.asset == "ETH"
    )
    net_inflow_stablecoins: Optional[float] = None
    if include_stablecoins:
        net_inflow_stablecoins = round(
            sum(
                (e.amount if e.direction == "INFLOW" else -e.amount)
                for e in all_events
                if e.asset in ("USDT", "USDC")
            ),
            2,
        )

    return OnChainFlowSummary(
        status="ok",
        reason=None,
        lookback_hours=lookback_hours,
        monitored_wallets=len(resolved_wallets),
        events=all_events,
        net_inflow_eth=round(net_inflow_eth, 6),
        net_inflow_usd_stablecoins=net_inflow_stablecoins,
    )


__all__ = [
    "DEFAULT_EXCHANGE_HOT_WALLETS",
    "DEFAULT_WHALE_WALLET_TYPES",
    "DEFAULT_WHALE_WATCHLIST",
    "DEFAULT_WHALE_WATCHLIST_TYPED",
    "ETHEREUM_MAINNET_CHAIN_ID",
    "ETHERSCAN_V2_URL",
    "EtherscanAPIError",
    "MAINNET_STABLECOIN_CONTRACTS",
    "VALID_WALLET_TYPES",
    "WatchlistEntryInput",
    "compute_whale_deltas",
    "fetch_etherscan_exchange_flows",
    "fetch_whale_wallet",
    "fetch_whale_watchlist",
    "parse_clearinghouse_state",
    "parse_etherscan_tokentx",
    "parse_etherscan_txlist",
    "parse_whale_watchlist_env",
    "parse_whale_watchlist_env_typed",
    "resolve_whale_watchlist",
    "resolve_whale_watchlist_typed",
]
