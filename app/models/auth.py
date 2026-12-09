import uuid
from datetime import datetime
from sqlalchemy import (
    Boolean,
    DateTime,
    String,
    Text,
    ForeignKey,
    UniqueConstraint,
    Index, CheckConstraint, Nullable, desc
)
from sqlalchemy.dialects import postgresql
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import text

from app.core.database import Base


class User(Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    email: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    phone: Mapped[str | None] = mapped_column(String(15), nullable=True)
    name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    platform_role: Mapped[str | None] = mapped_column(String(30), nullable=True)
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="true"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("NOW()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("NOW()")
    )

    # Relationships
    merchant_users: Mapped[list["MerchantUser"]] = relationship(
        "MerchantUser",
        foreign_keys="MerchantUser.user_id",
        back_populates="user",
        lazy="noload",
    )
    invitations_sent: Mapped[list["MerchantUser"]] = relationship(
        "MerchantUser",
        foreign_keys="MerchantUser.invited_by",
        back_populates="inviter",
        lazy="noload",
    )
    tokens: Mapped[list["Token"]] = relationship(
        "Token",
        foreign_keys="Token.user_id",
        back_populates="user",
        lazy="noload",
    )
    tokens_revoked: Mapped[list["Token"]] = relationship(
        "Token",
        foreign_keys="Token.revoked_by",
        back_populates="revoker",
        lazy="noload",
    )
    refunds_initiated: Mapped[list["Refund"]] = relationship(  # type: ignore[name-defined]
        "Refund", back_populates="initiator", lazy="noload"
    )
    fraud_reviews: Mapped[list["FraudScore"]] = relationship(  # type: ignore[name-defined]
        "FraudScore", back_populates="reviewer", lazy="noload"
    )


class MerchantUser(Base):
    __tablename__ = "merchant_users"

    __table_args__ = (
        UniqueConstraint(
            "merchant_id", "user_id", name="uq_merchant_users_merchant_user"
        ),
        # One role per user per merchant
    )

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    merchant_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("merchants.id"), nullable=False
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id"), nullable=False
    )

    role: Mapped[str] = mapped_column(String(30), nullable=False)
    # 'merchant_admin', 'staff', 'settlement_viewer', 'refund_manager'
    # Fixed enum — no dynamic roles table needed for this system

    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="true"
    )
    invited_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id"), nullable=True
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("NOW()")
    )

    # Relationships
    merchant: Mapped["Merchant"] = relationship(  # type: ignore[name-defined]
        "Merchant", back_populates="merchant_users", lazy="noload"
    )
    user: Mapped["User"] = relationship(
        "User",
        foreign_keys=[user_id],
        back_populates="merchant_users",
        lazy="noload",
    )
    inviter: Mapped["User | None"] = relationship(
        "User",
        foreign_keys=[invited_by],
        back_populates="invitations_sent",
        lazy="noload",
    )


class Token(Base):
    __tablename__ = "tokens"

    __table_args__ = (Index('Idx_Parent_tkn', 'parent_token_id', postgresql_where=text('parent_token_id IS NOT NULL')),
                      CheckConstraint("token_type IN ('session','api_key')", name='chk_token_type'),
                      CheckConstraint("(token_type != 'api_key' or name IS NOT NULL)", name='chk_api_key_name'),
                      Index('Idx_User_id_Created_at','user_id',desc('created_at'))
                      )

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    jti: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    # JWT ID claim — unique per token

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id"), nullable=False
    )
    merchant_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("merchants.id"), nullable=True
    )
    # NULL for platform admins

    # Attenuation tree — entire lineage in one self-referential column
    parent_token_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("tokens.id"), nullable=True
    )
    # NULL = root token

    # What this token can do — scoped per token, not just per role
    scopes: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    # e.g. ['payments:read', 'refunds:write', 'settlements:read']
    token_type: Mapped[str] = mapped_column(String(20), nullable=False, server_default=text("session"))
    # Revocation
    is_revoked: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="false"
    )
    revoked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    revoked_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id"), nullable=True
    )
    revocation_reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("NOW()")
    )

    # Relationships
    user: Mapped["User"] = relationship(
        "User",
        foreign_keys=[user_id],
        back_populates="tokens",
        lazy="noload",
    )
    merchant: Mapped["Merchant | None"] = relationship(  # type: ignore[name-defined]
        "Merchant", back_populates="tokens", lazy="noload"
    )
    revoker: Mapped["User | None"] = relationship(
        "User",
        foreign_keys=[revoked_by],
        back_populates="tokens_revoked",
        lazy="noload",
    )
    # Self-referential attenuation tree
    parent_token: Mapped["Token | None"] = relationship(
        "Token",
        foreign_keys=[parent_token_id],
        back_populates="child_tokens",
        remote_side="Token.id",
        lazy="noload",
    )
    child_tokens: Mapped[list["Token"]] = relationship(
        "Token",
        foreign_keys=[parent_token_id],
        back_populates="parent_token",
        lazy="noload",
    )
