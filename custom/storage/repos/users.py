"""Users, sessions, audit records and encrypted model credentials."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import and_, delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from custom.storage.encryption import EnvelopeCiphertext, EnvelopeEncryption
from custom.storage.models import AuditLog, RefreshSession, User, UserLLMCredential
from custom.storage.repos.base import RepositoryBase, _utc_now


class UserRepository(RepositoryBase):
    async def create_user(self, email: str, password_hash: str, role: str = "trader") -> User:
        existing = await self.get_by_email(email)
        if existing is not None:
            raise ValueError(f"User already registered: {email}")
        user = User(email=email.lower(), password_hash=password_hash, role=role)
        self.session.add(user)
        await self.session.flush()
        await self.session.refresh(user)
        return user

    async def get_by_email(self, email: str) -> Optional[User]:
        result = await self.session.execute(select(User).where(User.email == email.lower()))
        return result.scalar_one_or_none()

    async def get_by_id(self, user_id: int) -> Optional[User]:
        result = await self.session.execute(select(User).where(User.id == user_id))
        return result.scalar_one_or_none()

    async def set_password(self, user: User, password_hash: str) -> None:
        user.password_hash = password_hash
        await self.session.flush()

    async def create_refresh_session(
        self, user_id: int, token_hash: str, expires_at: datetime
    ) -> RefreshSession:
        session_row = RefreshSession(user_id=user_id, token_hash=token_hash, expires_at=expires_at)
        self.session.add(session_row)
        await self.session.flush()
        await self.session.refresh(session_row)
        return session_row

    async def get_active_refresh_session(self, user_id: int, token_hash: str) -> Optional[RefreshSession]:
        result = await self.session.execute(
            select(RefreshSession).where(
                and_(
                    RefreshSession.user_id == user_id,
                    RefreshSession.token_hash == token_hash,
                    RefreshSession.revoked_at.is_(None),
                )
            )
        )
        row = result.scalar_one_or_none()
        if row is None:
            return None
        expires_at = row.expires_at
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        if _utc_now() > expires_at:
            return None
        return row

    async def revoke_refresh_session(self, token_hash: str) -> None:
        await self.session.execute(
            update(RefreshSession)
            .where(RefreshSession.token_hash == token_hash)
            .values(revoked_at=_utc_now())
        )

    async def revoke_all_refresh_sessions(self, user_id: int) -> None:
        await self.session.execute(
            update(RefreshSession)
            .where(
                and_(
                    RefreshSession.user_id == user_id,
                    RefreshSession.revoked_at.is_(None),
                )
            )
            .values(revoked_at=_utc_now())
        )

    async def create_audit_log(
        self, user_id: int, action: str, target: Optional[str] = None, detail: Optional[dict] = None
    ) -> AuditLog:
        log = AuditLog(user_id=user_id, action=action, target=target, detail_json=detail or {})
        self.session.add(log)
        await self.session.flush()
        await self.session.refresh(log)
        return log

    async def get_audit_log_by_target(self, user_id: int, action: str, target: str) -> Optional[AuditLog]:
        result = await self.session.execute(
            select(AuditLog)
            .where(
                and_(
                    AuditLog.user_id == user_id,
                    AuditLog.action == action,
                    AuditLog.target == target,
                )
            )
            .order_by(AuditLog.created_at.desc())
            .limit(1)
        )
        return result.scalar_one_or_none()


# ---------------------------------------------------------------------------
# BYOK credentials (envelope encryption)
# ---------------------------------------------------------------------------


class BYOKRepository(RepositoryBase):
    """Pengelolaan `user_llm_credentials` dengan envelope AES-256-GCM."""

    def __init__(self, session: AsyncSession, encryption: EnvelopeEncryption) -> None:
        super().__init__(session)
        self.encryption = encryption

    async def store_credential(self, user_id: int, provider: str, secret_key: str) -> UserLLMCredential:
        # Revoke any existing credential for this user/provider.
        await self.session.execute(
            delete(UserLLMCredential).where(
                and_(
                    UserLLMCredential.user_id == user_id,
                    UserLLMCredential.provider == provider,
                )
            )
        )
        envelope: EnvelopeCiphertext = self.encryption.encrypt_secret(secret_key)
        cred = UserLLMCredential(
            user_id=user_id,
            provider=provider,
            encrypted_key_ciphertext=envelope.encrypted_key_ciphertext,
            encrypted_dek=envelope.encrypted_dek,
            key_hint_last4=envelope.key_hint_last4,
        )
        self.session.add(cred)
        await self.session.flush()
        await self.session.refresh(cred)
        return cred

    async def get_credential(self, user_id: int, provider: str) -> Optional[UserLLMCredential]:
        result = await self.session.execute(
            select(UserLLMCredential).where(
                and_(
                    UserLLMCredential.user_id == user_id,
                    UserLLMCredential.provider == provider,
                    UserLLMCredential.revoked_at.is_(None),
                )
            )
        )
        return result.scalar_one_or_none()

    async def decrypt_secret(self, user_id: int, provider: str) -> Optional[str]:
        cred = await self.get_credential(user_id, provider)
        if cred is None:
            return None
        return self.encryption.decrypt_secret(cred.encrypted_key_ciphertext, cred.encrypted_dek)

    async def revoke_credential(self, user_id: int, provider: str) -> bool:
        cred = await self.get_credential(user_id, provider)
        if cred is None:
            return False
        cred.revoked_at = _utc_now()
        await self.session.flush()
        return True

    async def list_hints(self, user_id: int) -> list[dict[str, Any]]:
        result = await self.session.execute(
            select(
                UserLLMCredential.provider, UserLLMCredential.key_hint_last4, UserLLMCredential.created_at
            ).where(
                and_(
                    UserLLMCredential.user_id == user_id,
                    UserLLMCredential.revoked_at.is_(None),
                )
            )
        )
        return [{"provider": row[0], "key_hint_last4": row[1], "created_at": row[2]} for row in result.all()]
