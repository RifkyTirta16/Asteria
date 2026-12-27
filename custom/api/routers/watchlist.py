"""Per-user watchlist."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request, status

from custom.api.deps import CurrentUser, DBSession
from custom.api.schemas import WatchlistAddRequest
from custom.api.services.access import enforce_csrf
from custom.api.services.accounts import ensure_utc
from custom.api.services.market_data import load_quotes_map_for_symbols
from custom.storage.repositories import WatchlistAlertRepository

router = APIRouter()


@router.get("/api/v1/watchlist")
async def watchlist_list(current_user: CurrentUser, session: DBSession):
    repo = WatchlistAlertRepository(session)
    items = await repo.list_watchlist(current_user.id)
    quotes = await load_quotes_map_for_symbols(session, [i.symbol for i in items])
    out = []
    for it in items:
        q = quotes.get(it.symbol.upper(), {})
        out.append(
            {
                "id": it.id,
                "symbol": it.symbol,
                "note": it.note,
                "created_at": ensure_utc(it.created_at).isoformat(),
                "mark_price": q.get("mark_price"),
                "change_24h_pct": q.get("change_24h_pct"),
                "funding_rate_annualized_pct": q.get("funding_rate_annualized_pct"),
                "open_interest_usd": q.get("open_interest_usd"),
                "volume_24h_usd": q.get("volume_24h_usd"),
            }
        )
    return {"items": out, "count": len(out)}


@router.post("/api/v1/watchlist")
async def watchlist_add(
    req: WatchlistAddRequest,
    request: Request,
    current_user: CurrentUser,
    session: DBSession,
):
    enforce_csrf(request)
    sym = req.symbol.strip().upper()
    if not sym.isalnum():
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Simbol hanya boleh terdiri dari huruf dan angka.",
        )
    repo = WatchlistAlertRepository(session)
    item = await repo.add_watchlist(current_user.id, sym, req.note.strip())
    await session.commit()
    return {
        "id": item.id,
        "symbol": item.symbol,
        "note": item.note,
        "created_at": ensure_utc(item.created_at).isoformat(),
    }


@router.delete("/api/v1/watchlist/{symbol}")
async def watchlist_remove(
    symbol: str,
    request: Request,
    current_user: CurrentUser,
    session: DBSession,
):
    enforce_csrf(request)
    repo = WatchlistAlertRepository(session)
    removed = await repo.remove_watchlist(current_user.id, symbol)
    if not removed:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Symbol not in watchlist")
    await session.commit()
    return {"status": "removed", "symbol": symbol.strip().upper()}
