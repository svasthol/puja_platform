"""Unified profile — GET/PUT /v1/me (customer + partner). Trust card + published photo when flag on."""
from __future__ import annotations

import datetime as dt
import unicodedata
import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status as http
from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator, model_validator
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import Principal, require_customer_or_pujari
from app.db.engine import get_db, get_db_txn
from app.models.identity import User
from app.services.trust_card import (
    fetch_partner_profile_header,
    load_feature_trust_card_enabled,
    normalize_public_name_candidate,
    partner_trust_profile_block,
)

router = APIRouter(prefix="/me", tags=["profile"])


class PartnerMeBlock(BaseModel):
    pujari_id: uuid.UUID
    duty_on: bool = False
    display_name: str
    header_subtitle: str = ""
    public_name: str | None = None
    public_name_pending: str | None = None
    identity_verified: bool
    verification_status: str
    trust_card_enabled: bool = False
    profile_photo_url: str | None = None
    profile_photo_url_expires_in: int | None = None
    public_name_ops_approved: bool = False
    trusted_on_platform: bool = False


class AccountBlock(BaseModel):
    """Login identity (`users` row) — same shape in both apps."""

    full_name: str | None = None  # null = never set (OTP signup placeholder)
    phone: str
    email: str | None = None
    name_locked: bool = False  # true once a pujaris row exists — name is KYC-owned


class MeResponse(BaseModel):
    app_context: str
    user_id: uuid.UUID
    account: AccountBlock | None = None
    partner: PartnerMeBlock | None = None
    model_config = {"extra": "ignore"}


# Cf (format) characters are NOT banned wholesale: Telugu/Indic text needs ZWJ/ZWNJ.
_BIDI_CONTROLS = frozenset("\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069")


class MeUpdateRequest(BaseModel):
    """Only full_name + email. Unknown keys (e.g. phone) are a 422, never ignored.

    Omitted field = unchanged. `email: null` clears it. `full_name: null` is a 422.
    """

    model_config = ConfigDict(extra="forbid")

    full_name: str | None = Field(default=None, max_length=150)
    email: EmailStr | None = Field(default=None, max_length=150)

    @field_validator("full_name")
    @classmethod
    def _clean_name(cls, value: str | None) -> str:
        if value is None:
            raise ValueError("Name cannot be empty.")
        if any(unicodedata.category(c) == "Cc" or c in _BIDI_CONTROLS for c in value):
            raise ValueError("Name contains invalid characters.")
        name = " ".join(unicodedata.normalize("NFC", value).split())
        # Do not reuse partner_kyc_service._is_placeholder_name: it strips non-ASCII,
        # so it reports every Telugu name as a placeholder.
        if normalize_public_name_candidate(name) is None or not any(c.isalpha() for c in name):
            raise ValueError("Enter your name.")
        return name

    @field_validator("email")
    @classmethod
    def _lower_email(cls, value: str | None) -> str | None:
        # users.email UNIQUE is case-sensitive; store one canonical form.
        return value.lower() if value else None

    @model_validator(mode="after")
    def _not_empty(self) -> MeUpdateRequest:
        if not self.model_fields_set:
            raise ValueError("Nothing to update.")
        return self


async def _account_block(db: AsyncSession, user_id: uuid.UUID) -> AccountBlock:
    row = (
        await db.execute(
            text(
                """
                SELECT u.full_name, u.phone, u.email,
                       EXISTS (SELECT 1 FROM pujaris p WHERE p.user_id = u.id) AS name_locked
                FROM users u WHERE u.id = :uid
                """
            ),
            {"uid": str(user_id)},
        )
    ).mappings().one()
    is_placeholder = normalize_public_name_candidate(row["full_name"]) is None
    return AccountBlock(
        full_name=None if is_placeholder else row["full_name"],
        phone=row["phone"],
        email=row["email"],
        name_locked=row["name_locked"],
    )


@router.put("", response_model=MeResponse)
async def put_me(
    payload: MeUpdateRequest,
    p: Principal = Depends(require_customer_or_pujari),
    db: AsyncSession = Depends(get_db_txn),
):
    """Update name/email. Phone is the login identity and is not writable here."""
    # FOR UPDATE (not NO KEY UPDATE): blocks a concurrent pujaris INSERT, whose FK check
    # needs KEY SHARE on this row, so register-as-pujari cannot slip past the lock check.
    user = (
        await db.execute(
            select(User)
            .where(User.id == p.user_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one()
    sent = payload.model_fields_set

    if "full_name" in sent and payload.full_name != user.full_name:
        # One users row backs both apps. A pujari's name is KYC-reviewed and is shown to
        # customers next to the verified tick, so neither app may rewrite it.
        is_pujari = (
            await db.execute(
                text("SELECT 1 FROM pujaris WHERE user_id = :uid"), {"uid": str(p.user_id)}
            )
        ).scalar_one_or_none()
        if is_pujari:
            raise HTTPException(
                http.HTTP_409_CONFLICT,
                detail={
                    "code": "PROFILE_NAME_LOCKED",
                    "message": "Your name is verified by KYC. Contact support to change it.",
                },
            )
        user.full_name = payload.full_name
    if "email" in sent:
        user.email = payload.email
    user.updated_at = dt.datetime.now(dt.UTC)
    await db.flush()  # users_email_key violation → shared handler → 409 EMAIL_IN_USE
    return await get_me(p, db)


@router.get("", response_model=MeResponse)
async def get_me(
    p: Principal = Depends(require_customer_or_pujari),
    db: AsyncSession = Depends(get_db),
):
    account = await _account_block(db, p.user_id)
    if p.app_context == "customer":
        return MeResponse(app_context="customer", user_id=p.user_id, account=account)

    pid = (
        await db.execute(
            text("SELECT id FROM pujaris WHERE user_id = :uid"),
            {"uid": str(p.user_id)},
        )
    ).scalar_one_or_none()
    if pid is None:
        raise HTTPException(http.HTTP_403_FORBIDDEN, "Not a pujari account.")

    row = (
        await db.execute(
            text(
                """
                SELECT p.id, p.duty_on, p.public_name, p.public_name_pending, p.verification_status,
                       u.full_name
                FROM pujaris p
                JOIN users u ON u.id = p.user_id
                WHERE p.id = :pid
                """
            ),
            {"pid": str(pid)},
        )
    ).mappings().first()
    if row is None:
        raise HTTPException(http.HTTP_403_FORBIDDEN, "Not a pujari account.")

    display, subtitle = await fetch_partner_profile_header(db, row["id"])
    public_name = normalize_public_name_candidate(row["public_name"])
    pending = normalize_public_name_candidate(row["public_name_pending"])

    trust_on = await load_feature_trust_card_enabled(db)
    trust_block: dict[str, Any] | None = None
    if trust_on:
        trust_block = await partner_trust_profile_block(
            db, pujari_id=row["id"], trust_enabled=True
        )

    partner = PartnerMeBlock(
        pujari_id=row["id"],
        duty_on=bool(row["duty_on"]),
        display_name=display,
        header_subtitle=subtitle,
        public_name=public_name,
        public_name_pending=pending,
        identity_verified=row["verification_status"] == "verified",
        verification_status=row["verification_status"],
        trust_card_enabled=trust_on,
        profile_photo_url=(trust_block or {}).get("profile_photo_url"),
        profile_photo_url_expires_in=(trust_block or {}).get("profile_photo_url_expires_in"),
        public_name_ops_approved=bool((trust_block or {}).get("public_name_ops_approved")),
        trusted_on_platform=bool((trust_block or {}).get("trusted_on_platform")),
    )
    return MeResponse(
        app_context="pujari",
        user_id=p.user_id,
        account=account,
        partner=partner,
    )
