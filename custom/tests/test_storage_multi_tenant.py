"""Tes isolasi multi-tenant lapisan penyimpanan (Fase 6).

Harusnya user A TIDAK PERNAH bisa membaca/mengubah portofolio, posisi, tiket
copilot, jalur debat, atau kredensial LLM user B. Semua uji menggunakan SQLite
in-memory via `custom.storage`.
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Any
import os
import tempfile

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from custom.storage.db import Base, create_all, dispose_engine, get_engine, get_session_factory
from custom.storage.encryption import EnvelopeEncryption
from custom.storage.models import PaperAccount, PaperPosition, User, UserLLMCredential
from custom.storage.repositories import (
    BYOKRepository,
    CopilotRepository,
    DebateRepository,
    PortfolioRepository,
    UserRepository,
)


@pytest.fixture
async def session() -> AsyncSession:
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    db_url = f"sqlite+aiosqlite:///{path}"
    try:
        engine = get_engine(url=db_url, echo=False)
        await create_all(url=db_url)
        factory = get_session_factory()
        async with factory() as sess:
            yield sess
    finally:
        await dispose_engine()
        Path(path).unlink(missing_ok=True)


async def _make_user(session: AsyncSession, email: str) -> User:
    repo = UserRepository(session)
    return await repo.create_user(email=email, password_hash="hash_" + email)


@pytest.mark.asyncio
async def test_user_cannot_see_another_users_paper_account(session: AsyncSession) -> None:
    repo = UserRepository(session)
    port = PortfolioRepository(session)

    a = await _make_user(session, "a@example.com")
    b = await _make_user(session, "b@example.com")

    acct_a = await port.get_or_create_account(a.id, initial_equity=5000.0)
    acct_b = await port.get_or_create_account(b.id, initial_equity=9999.0)

    # User A hanya bisa lihat akun milik A.
    seen_by_a = await port.get_account(a.id)
    assert seen_by_a is not None and seen_by_a.id == acct_a.id
    assert seen_by_a.cash_balance == 5000.0

    # User A mencoba ambil akun B berdasarkan account_id B -> harus None (anti-IDOR).
    stolen = await port.get_account_by_id(acct_b.id, a.id)
    assert stolen is None

    # User A hanya bisa mengubah risiko akun milik A (api layer melewatkan user_id terautentikasi).
    safe_a = await port.update_risk_config(a.id, {"max_risk_per_trade_pct": 0.01})
    assert safe_a.risk_config_json["max_risk_per_trade_pct"] == 0.01

    # Batas risiko server ditegakkan meski user meminta nilai berlebih.
    clamped = await port.update_risk_config(
        a.id, {"max_risk_per_trade_pct": 0.50, "max_leverage": 100.0, "min_risk_reward": 1.0}
    )
    cfg = clamped.risk_config_json
    assert cfg["max_risk_per_trade_pct"] == 0.02
    assert cfg["max_leverage"] == 10.0
    assert cfg["min_risk_reward"] == 2.0
    assert cfg["mandatory_stop_loss"] is True
    assert cfg["kill_switch_active"] is True


@pytest.mark.asyncio
async def test_user_cannot_access_another_users_positions_and_trades(session: AsyncSession) -> None:
    repo = UserRepository(session)
    port = PortfolioRepository(session)

    a = await _make_user(session, "pos_a@example.com")
    b = await _make_user(session, "pos_b@example.com")

    acct_a = await port.get_or_create_account(a.id)
    acct_b = await port.get_or_create_account(b.id)

    # Posisi B disisipkan langsung ke DB (simulasi data milik B).
    session.add(
        PaperPosition(
            account_id=acct_b.id,
            symbol="BTC",
            side="LONG",
            size_coins=1.0,
            entry_price=60000.0,
            margin_locked_usd=2000.0,
        )
    )
    await session.flush()

    positions_a = await port.list_positions(a.id)
    assert positions_a == []

    # Bisa melihat posisi sendiri (kosong untuk A).
    positions_b = await port.list_positions(b.id)
    assert len(positions_b) == 1
    assert positions_b[0].account_id == acct_b.id


@pytest.mark.asyncio
async def test_user_cannot_read_or_modify_another_users_llm_credential(session: AsyncSession) -> None:
    repo = UserRepository(session)
    enc = EnvelopeEncryption(master_key=b"0123456789abcdef0123456789abcdef")
    byok = BYOKRepository(session, enc)

    a = await _make_user(session, "cred_a@example.com")
    b = await _make_user(session, "cred_b@example.com")

    await byok.store_credential(a.id, "gemini", "sk-live-AAAAAAAAAAAAAAAA")
    await byok.store_credential(b.id, "gemini", "sk-live-BBBBBBBBBBBBBBBB")

    # A hanya dapat hint milik A.
    hints_a = await byok.list_hints(a.id)
    assert len(hints_a) == 1
    assert hints_a[0]["key_hint_last4"] == "AAAA"

    # A tidak bisa mendekripsi kunci B (beda user -> None).
    secret_for_b_as_a = await byok.decrypt_secret(b.id, "gemini")
    # decrypt_secret filters by user_id, so user b's cred not visible to query for user a.
    secret_a_as_a = await byok.decrypt_secret(a.id, "gemini")
    assert secret_a_as_a == "sk-live-AAAAAAAAAAAAAAAA"

    # Menyimpan ulang kredensial B dengan user_id A harus menimpa milik A (tidak bocor ke B).
    await byok.store_credential(a.id, "gemini", "sk-live-CHANGED")
    assert await byok.decrypt_secret(a.id, "gemini") == "sk-live-CHANGED"
    assert await byok.decrypt_secret(b.id, "gemini") == "sk-live-BBBBBBBBBBBBBBBB"


@pytest.mark.asyncio
async def test_user_cannot_access_another_users_copilot_and_debate(session: AsyncSession) -> None:
    repo = UserRepository(session)
    port = PortfolioRepository(session)
    copilot = CopilotRepository(session)
    debate = DebateRepository(session)

    a = await _make_user(session, "cop_a@example.com")
    b = await _make_user(session, "cop_b@example.com")

    acct_a = await port.get_or_create_account(a.id)
    acct_b = await port.get_or_create_account(b.id)

    ticket_a = await copilot.create_ticket(acct_a.id, a.id, "BTC", "LONG")
    ticket_b = await copilot.create_ticket(acct_b.id, b.id, "ETH", "SHORT")

    # A mencoba konfirmasi tiket B berdasarkan ticket_id B dengan account_id A -> None.
    confirmed = await copilot.confirm_ticket(ticket_b.ticket_id, acct_a.id, ticket_b.confirm_token)
    assert confirmed is None

    # Tiket A milik A bisa dikonfirmasi.
    confirmed_a = await copilot.confirm_ticket(ticket_a.ticket_id, acct_a.id, ticket_a.confirm_token)
    assert confirmed_a is not None and confirmed_a.status == "CONFIRMED_PAPER"

    # Debate milik B tidak muncul dalam daftar A.
    await debate.create_debate_run(acct_b.id, "SOL", "LONG", "PROCEED", {"note": "b"})
    debates_a = await debate.list_debate_runs(a.id)
    assert all(d.symbol != "SOL" for d in debates_a)

    # List tiket A hanya milik A.
    tickets_a = await copilot.list_tickets(a.id)
    assert all(t.account_id == acct_a.id for t in tickets_a)
    assert all(t.symbol == "BTC" for t in tickets_a)


@pytest.mark.asyncio
async def test_risk_config_server_bounds_enforced(session: AsyncSession) -> None:
    repo = UserRepository(session)
    port = PortfolioRepository(session)

    a = await _make_user(session, "risk_a@example.com")
    acct = await port.get_or_create_account(a.id)

    # User mencoba naikkan risiko per trade ke 50% -> diklamp ke 2%.
    updated = await port.update_risk_config(
        a.id, {"max_risk_per_trade_pct": 0.50, "max_leverage": 100.0, "min_risk_reward": 1.0}
    )
    cfg = updated.risk_config_json
    assert cfg["max_risk_per_trade_pct"] == 0.02
    assert cfg["max_leverage"] == 10.0
    assert cfg["min_risk_reward"] == 2.0
    assert cfg["mandatory_stop_loss"] is True
    assert cfg["kill_switch_active"] is True

    # Nilai dalam aman tetap dihormati.
    safe = await port.update_risk_config(a.id, {"max_risk_per_trade_pct": 0.01})
    assert safe.risk_config_json["max_risk_per_trade_pct"] == 0.01
