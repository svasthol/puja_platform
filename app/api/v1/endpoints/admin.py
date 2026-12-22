"""Admin panel endpoints (role=admin/support). Every mutation is audited.

RBAC (ADMIN.md matrix):
  * read actions  -> require_admin           (admin OR support)
  * write actions -> require_admin_role      (admin ONLY; support is read-mostly)

Role assignment and TOTP provisioning are admin-only and self-audited. Every
mutation writes an admin_audit_log row in the SAME transaction (A-AUDIT-LOG):
if the write rolls back, its audit row rolls back too.
"""
from __future__ import annotations

import datetime as dt
import json
import uuid

import structlog
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import bindparam, func, select, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.crypto import current_key_version, encrypt_secret
from app.core.dependencies import (
    ADMIN_ROLES,
    Principal,
    require_admin,
    require_admin_role,
)
from app.core import totp
from app.core.config import get_settings
from app.db.engine import get_db, get_db_txn
from app.models.admin import AdminCredential
from app.models.identity import User, UserRole
from app.models.lookups import Role
from app.schemas.admin import (
    AdvanceAmountResponse,
    AdvanceAmountUpdate,
    BookingFeeResponse,
    BookingFeeUpdate,
    AdminMeResponse,
    CredentialProvisionResponse,
    DispatchPolicyPreviewResponse,
    DispatchPolicyResponse,
    DispatchPolicyUpdate,
    KycVendorOption,
    KycVendorResponse,
    KycVendorUpdate,
    RoleAssignRequest,
    TdsFacilitationResponse,
    TdsFacilitationUpdate,
    UserRolesResponse,
)
from app.services.admin_dispatch_policy import (
    AUDIT_ENTITY_ID,
    DispatchPolicyView,
    compute_dispatch_policy_preview,
    fetch_dispatch_policy,
    persist_dispatch_policy,
)
from app.services.pricing import (
    ALLOWED_ENTITY_TYPES,
    TDS_FACILITATION_SETTINGS_KEY,
    default_tds_facilitation_config,
    parse_tds_facilitation_config,
)
from app.services.audit import record_admin_action
from app.services.kyc_vendor import (
    KYC_VENDOR_LABELS,
    KYC_VENDOR_SETTING_KEY,
    env_default_kyc_vendor,
    invalidate_active_kyc_vendor_cache,
    is_known_kyc_vendor,
    kyc_vendor_configured,
    read_kyc_vendor_setting,
)

router = APIRouter(prefix="/admin", tags=["admin"])
settings = get_settings()
log = structlog.get_logger()


async def _roles_for(db: AsyncSession, user_id: uuid.UUID) -> list[str]:
    rows = (
        await db.execute(
            select(Role.name)
            .join(UserRole, UserRole.role_id == Role.id)
            .where(UserRole.user_id == user_id)
            .order_by(Role.name)
        )
    ).scalars().all()
    return list(rows)


async def _require_user(db: AsyncSession, user_id: uuid.UUID) -> User:
    user = (await db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
    if user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "User not found.")
    return user


@router.get("/me", response_model=AdminMeResponse)
async def admin_me(p: Principal = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    """Current admin session — roles from DB (not JWT) for accurate RBAC nav."""
    user = await _require_user(db, p.user_id)
    roles = list(p.roles)
    return AdminMeResponse(
        user_id=p.user_id,
        phone=user.phone,
        roles=roles,
        is_admin="admin" in roles,
        is_support="support" in roles,
    )


# --------------------------------------------------------------------------- #
# Platform settings — advance booking amount
# --------------------------------------------------------------------------- #
@router.get("/settings/advance-booking-amount", response_model=AdvanceAmountResponse)
async def get_advance(_p: Principal = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    row = (
        await db.execute(
            text(
                "SELECT value_json, updated_at FROM platform_settings "
                "WHERE key='advance_booking_amount'"
            )
        )
    ).mappings().first()
    return AdvanceAmountResponse(
        amount=Decimal(str(row["value_json"]["amount"])),
        currency=row["value_json"].get("currency", "INR"),
        updated_at=str(row["updated_at"]),
    )


@router.put("/settings/advance-booking-amount", response_model=AdvanceAmountResponse)
async def set_advance(
    payload: AdvanceAmountUpdate,
    request: Request,
    p: Principal = Depends(require_admin_role),
    db: AsyncSession = Depends(get_db_txn),
):
    before = (
        await db.execute(
            text("SELECT value_json FROM platform_settings WHERE key='advance_booking_amount'")
        )
    ).scalar_one_or_none()
    await db.execute(
        text(
            "UPDATE platform_settings SET "
            "value_json = jsonb_build_object('amount', CAST(:amt AS numeric), 'currency', 'INR'), "
            "updated_at = now() WHERE key='advance_booking_amount'"
        ),
        {"amt": str(payload.amount)},
    )
    await record_admin_action(
        db,
        actor_user_id=p.user_id,
        action="update",
        entity_type="platform_settings",
        entity_id="advance_booking_amount",
        before={"value": before} if before is not None else None,
        after={"amount": str(payload.amount), "currency": "INR"},
        change_reason=payload.change_reason,
        ip=request.client.host if request.client else None,
    )
    return AdvanceAmountResponse(amount=payload.amount, currency="INR")


@router.get("/settings/booking-fee", response_model=BookingFeeResponse)
async def get_booking_fee(_p: Principal = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    row = (
        await db.execute(
            text(
                "SELECT value_json, updated_at FROM platform_settings WHERE key='booking_fee'"
            )
        )
    ).mappings().first()
    if row is None:
        from app.services.pricing import BOOKING_FEE_LABEL

        return BookingFeeResponse(
            amount=Decimal(str(settings.DEFAULT_BOOKING_FEE)),
            currency="INR",
            label=BOOKING_FEE_LABEL,
        )
    payload = row["value_json"]
    return BookingFeeResponse(
        amount=Decimal(str(payload["amount"])),
        currency=payload.get("currency", "INR"),
        label=payload.get("label", "Muhurat & Slot Lock Token"),
        updated_at=str(row["updated_at"]) if row.get("updated_at") else None,
    )


@router.put("/settings/booking-fee", response_model=BookingFeeResponse)
async def set_booking_fee(
    payload: BookingFeeUpdate,
    request: Request,
    p: Principal = Depends(require_admin_role),
    db: AsyncSession = Depends(get_db_txn),
):
    before = (
        await db.execute(
            text("SELECT value_json FROM platform_settings WHERE key='booking_fee'")
        )
    ).scalar_one_or_none()
    label = payload.label or (before or {}).get("label") or "Muhurat & Slot Lock Token"
    value_json = {
        "amount": str(payload.amount),
        "currency": "INR",
        "label": label,
    }
    # Single JSONB bind — avoids PG "could not determine data type of parameter $N"
    # when :label is used inside jsonb_build_object (psycopg + PG 16 on staging).
    stmt = text(
        """
        INSERT INTO platform_settings (key, value_json, updated_at)
        VALUES ('booking_fee', :vj, now())
        ON CONFLICT (key) DO UPDATE SET
            value_json = :vj,
            updated_at = now()
        """
    ).bindparams(bindparam("vj", type_=JSONB))
    await db.execute(stmt, {"vj": value_json})
    await record_admin_action(
        db,
        actor_user_id=p.user_id,
        action="update",
        entity_type="platform_settings",
        entity_id="booking_fee",
        before={"value": before} if before is not None else None,
        after={"amount": str(payload.amount), "currency": "INR", "label": label},
        change_reason=payload.change_reason,
        ip=request.client.host if request.client else None,
    )
    return BookingFeeResponse(amount=payload.amount, currency="INR", label=label)


# --------------------------------------------------------------------------- #
# Platform settings — KYC vendor (DigiLocker + PAN) for new requests
# --------------------------------------------------------------------------- #
def _kyc_vendor_response(stored: str | None, updated_at: str | None) -> KycVendorResponse:
    env_default = env_default_kyc_vendor()
    console_choice = (
        stored
        if stored and is_known_kyc_vendor(stored) and kyc_vendor_configured(stored)
        else None
    )
    effective = console_choice or env_default
    stored_misconfigured = bool(
        stored and is_known_kyc_vendor(stored) and not kyc_vendor_configured(stored)
    )
    if stored_misconfigured and effective == env_default:
        log.warning(
            "kyc_vendor_console_choice_unusable",
            stored=stored,
            effective=effective,
        )
    return KycVendorResponse(
        active_vendor=effective,
        source="console" if console_choice else "env",
        env_default=env_default,
        vendors=[
            KycVendorOption(name=name, label=label, configured=kyc_vendor_configured(name))
            for name, label in KYC_VENDOR_LABELS.items()
        ],
        updated_at=updated_at,
    )


@router.get("/settings/kyc-vendor", response_model=KycVendorResponse)
async def get_kyc_vendor_setting(
    _p: Principal = Depends(require_admin), db: AsyncSession = Depends(get_db)
):
    stored, updated_at = await read_kyc_vendor_setting(db)
    return _kyc_vendor_response(stored, updated_at)


@router.put("/settings/kyc-vendor", response_model=KycVendorResponse)
async def set_kyc_vendor_setting(
    payload: KycVendorUpdate,
    request: Request,
    p: Principal = Depends(require_admin_role),
    db: AsyncSession = Depends(get_db_txn),
):
    """Switch the vendor for NEW KYC/PAN calls; in-flight requests finish on their own vendor."""
    vendor = payload.vendor.strip().lower()
    if not is_known_kyc_vendor(vendor):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            f"vendor must be one of: {', '.join(KYC_VENDOR_LABELS)}.",
        )
    if not kyc_vendor_configured(vendor):
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"{KYC_VENDOR_LABELS[vendor]} credentials are not configured on this server.",
        )
    before, _ = await read_kyc_vendor_setting(db)
    stmt = text(
        """
        INSERT INTO platform_settings (key, value_json, updated_at)
        VALUES (:key, :vj, now())
        ON CONFLICT (key) DO UPDATE SET
            value_json = :vj,
            updated_at = now()
        """
    ).bindparams(bindparam("vj", type_=JSONB))
    await db.execute(stmt, {"key": KYC_VENDOR_SETTING_KEY, "vj": {"vendor": vendor}})
    await record_admin_action(
        db,
        actor_user_id=p.user_id,
        action="update",
        entity_type="platform_settings",
        entity_id=KYC_VENDOR_SETTING_KEY,
        before={"vendor": before or env_default_kyc_vendor()},
        after={"vendor": vendor},
        change_reason=payload.change_reason,
        ip=request.client.host if request.client else None,
    )
    invalidate_active_kyc_vendor_cache()
    _, updated_at = await read_kyc_vendor_setting(db)
    return _kyc_vendor_response(vendor, updated_at)


def _tds_facilitation_response(
    cfg,
    *,
    updated_at: str | None = None,
) -> TdsFacilitationResponse:
    return TdsFacilitationResponse(
        no_pan_rate_pct=cfg.no_pan_rate_pct,
        pan_entity_rate_pct=cfg.pan_entity_rate_pct,
        individual_fy_threshold_inr=cfg.individual_fy_threshold_inr,
        fy_turnover_warn_inr=cfg.fy_turnover_warn_inr,
        fy_turnover_block_inr=cfg.fy_turnover_block_inr,
        always_taxed_entity_types=sorted(cfg.always_taxed_entity_types),
        updated_at=updated_at,
    )


@router.get("/settings/tds-facilitation", response_model=TdsFacilitationResponse)
async def get_tds_facilitation(
    _p: Principal = Depends(require_admin), db: AsyncSession = Depends(get_db)
):
    row = (
        await db.execute(
            text(
                "SELECT value_json, updated_at FROM platform_settings "
                "WHERE key=:key"
            ),
            {"key": TDS_FACILITATION_SETTINGS_KEY},
        )
    ).mappings().first()
    cfg = parse_tds_facilitation_config(row["value_json"] if row else None)
    updated_at = str(row["updated_at"]) if row and row.get("updated_at") else None
    return _tds_facilitation_response(cfg, updated_at=updated_at)


@router.put("/settings/tds-facilitation", response_model=TdsFacilitationResponse)
async def set_tds_facilitation(
    payload: TdsFacilitationUpdate,
    request: Request,
    p: Principal = Depends(require_admin_role),
    db: AsyncSession = Depends(get_db_txn),
):
    if payload.fy_turnover_warn_inr >= payload.fy_turnover_block_inr:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "fy_turnover_warn_inr must be less than fy_turnover_block_inr",
        )
    invalid = [t for t in payload.always_taxed_entity_types if t not in ALLOWED_ENTITY_TYPES]
    if invalid:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            f"Invalid entity types: {', '.join(invalid)}",
        )
    before = (
        await db.execute(
            text("SELECT value_json FROM platform_settings WHERE key=:key"),
            {"key": TDS_FACILITATION_SETTINGS_KEY},
        )
    ).scalar_one_or_none()
    value_json = {
        "no_pan_rate_pct": str(payload.no_pan_rate_pct),
        "pan_entity_rate_pct": str(payload.pan_entity_rate_pct),
        "individual_fy_threshold_inr": str(payload.individual_fy_threshold_inr),
        "fy_turnover_warn_inr": str(payload.fy_turnover_warn_inr),
        "fy_turnover_block_inr": str(payload.fy_turnover_block_inr),
        "always_taxed_entity_types": payload.always_taxed_entity_types,
    }
    await db.execute(
        text(
            """
            INSERT INTO platform_settings (key, value_json, updated_at)
            VALUES (:key, CAST(:value_json AS jsonb), now())
            ON CONFLICT (key) DO UPDATE SET
                value_json = CAST(:value_json AS jsonb),
                updated_at = now()
            """
        ),
        {"key": TDS_FACILITATION_SETTINGS_KEY, "value_json": json.dumps(value_json)},
    )
    cfg = parse_tds_facilitation_config(value_json)
    await record_admin_action(
        db,
        actor_user_id=p.user_id,
        action="update",
        entity_type="platform_settings",
        entity_id=TDS_FACILITATION_SETTINGS_KEY,
        before={"value": before} if before is not None else None,
        after=value_json,
        change_reason=payload.change_reason,
        ip=request.client.host if request.client else None,
    )
    return _tds_facilitation_response(cfg)


def _dispatch_policy_response(view: DispatchPolicyView) -> DispatchPolicyResponse:
    preview = compute_dispatch_policy_preview(view)
    return DispatchPolicyResponse(
        min_booking_lead_hours=view.min_booking_lead_hours,
        instant_lead_hours=view.instant_lead_hours,
        instant_dispatch_minutes=view.instant_dispatch_minutes,
        advance_dispatch_start_hours=view.advance_dispatch_start_hours,
        advance_dispatch_fail_hours=view.advance_dispatch_fail_hours,
        reoffer_cooldown_minutes=view.reoffer_cooldown_minutes,
        dispatch_buffer_minutes=view.dispatch_buffer_minutes,
        immediate_dispatch_on_payment=view.immediate_dispatch_on_payment,
        instant_offer_ttl_seconds=view.instant_offer_ttl_seconds,
        advance_offer_ttl_hours=view.advance_offer_ttl_hours,
        max_live_advance_offers_per_pujari=view.max_live_advance_offers_per_pujari,
        rm_escalation_hours_no_accept=view.rm_escalation_hours_no_accept,
        rm_escalation_t24_hours=view.rm_escalation_t24_hours,
        max_offer_rounds=view.max_offer_rounds,
        urgency_escalation_lead_hours=view.urgency_escalation_lead_hours,
        escalated_offer_ttl_seconds=view.escalated_offer_ttl_seconds,
        rebroadcast_on_urgency_flip=view.rebroadcast_on_urgency_flip,
        advance_duty_stale_hours=view.advance_duty_stale_hours,
        advance_duty_union_enabled=view.advance_duty_union_enabled,
        night_bookings_enabled=view.night_bookings_enabled,
        reconfirm_lead_hours=view.reconfirm_lead_hours,
        reconfirm_quiet_hours_start=view.reconfirm_quiet_hours_start,
        reconfirm_quiet_hours_end=view.reconfirm_quiet_hours_end,
        preview=DispatchPolicyPreviewResponse(
            slot=preview.slot,
            urgent_at=preview.urgent_at,
            stops_at=preview.stops_at,
        ),
        updated_at=view.updated_at,
    )


def _dispatch_view_from_update(
    payload: DispatchPolicyUpdate, current: DispatchPolicyView
) -> DispatchPolicyView:
    return DispatchPolicyView(
        min_booking_lead_hours=payload.min_booking_lead_hours,
        instant_lead_hours=payload.instant_lead_hours,
        instant_dispatch_minutes=payload.instant_dispatch_minutes,
        advance_dispatch_start_hours=payload.advance_dispatch_start_hours,
        advance_dispatch_fail_hours=payload.advance_dispatch_fail_hours,
        reoffer_cooldown_minutes=payload.reoffer_cooldown_minutes,
        dispatch_buffer_minutes=payload.dispatch_buffer_minutes,
        immediate_dispatch_on_payment=payload.immediate_dispatch_on_payment,
        instant_offer_ttl_seconds=payload.instant_offer_ttl_seconds,
        advance_offer_ttl_hours=payload.advance_offer_ttl_hours,
        max_live_advance_offers_per_pujari=payload.max_live_advance_offers_per_pujari,
        rm_escalation_hours_no_accept=payload.rm_escalation_hours_no_accept,
        rm_escalation_t24_hours=payload.rm_escalation_t24_hours,
        max_offer_rounds=(
            payload.max_offer_rounds
            if payload.max_offer_rounds is not None
            else current.max_offer_rounds
        ),
        urgency_escalation_lead_hours=(
            payload.urgency_escalation_lead_hours
            if payload.urgency_escalation_lead_hours is not None
            else current.urgency_escalation_lead_hours
        ),
        escalated_offer_ttl_seconds=(
            payload.escalated_offer_ttl_seconds
            if payload.escalated_offer_ttl_seconds is not None
            else current.escalated_offer_ttl_seconds
        ),
        rebroadcast_on_urgency_flip=(
            payload.rebroadcast_on_urgency_flip
            if payload.rebroadcast_on_urgency_flip is not None
            else current.rebroadcast_on_urgency_flip
        ),
        advance_duty_stale_hours=(
            payload.advance_duty_stale_hours
            if payload.advance_duty_stale_hours is not None
            else current.advance_duty_stale_hours
        ),
        advance_duty_union_enabled=(
            payload.advance_duty_union_enabled
            if payload.advance_duty_union_enabled is not None
            else current.advance_duty_union_enabled
        ),
        night_bookings_enabled=payload.night_bookings_enabled,
        reconfirm_lead_hours=payload.reconfirm_lead_hours,
        reconfirm_ping_hours_before_slot=current.reconfirm_ping_hours_before_slot,
        reconfirm_quiet_hours_start=payload.reconfirm_quiet_hours_start,
        reconfirm_quiet_hours_end=payload.reconfirm_quiet_hours_end,
    )


@router.get("/settings/dispatch-policy", response_model=DispatchPolicyResponse)
async def get_dispatch_policy(
    _p: Principal = Depends(require_admin), db: AsyncSession = Depends(get_db)
):
    """Read launch dispatch policy keys (support may view; admin writes)."""
    view = await fetch_dispatch_policy(db)
    return _dispatch_policy_response(view)


@router.put("/settings/dispatch-policy", response_model=DispatchPolicyResponse)
async def set_dispatch_policy(
    payload: DispatchPolicyUpdate,
    request: Request,
    p: Principal = Depends(require_admin_role),
    db: AsyncSession = Depends(get_db_txn),
):
    """Replace launch dispatch platform_settings (audited). Does not retro-edit booking_dispatch_state rows."""
    before_view = await fetch_dispatch_policy(db)
    before = _dispatch_policy_response(before_view).model_dump()
    after_view = await persist_dispatch_policy(
        db, _dispatch_view_from_update(payload, before_view)
    )
    after = _dispatch_policy_response(after_view).model_dump()
    await record_admin_action(
        db,
        actor_user_id=p.user_id,
        action="update",
        entity_type="platform_settings",
        entity_id=AUDIT_ENTITY_ID,
        before=before,
        after=after,
        change_reason=payload.change_reason,
        ip=request.client.host if request.client else None,
    )
    return _dispatch_policy_response(after_view)


# --------------------------------------------------------------------------- #
# Role management (P-ADMIN-SEED) — admin only
# --------------------------------------------------------------------------- #
@router.get("/users/{user_id}/roles", response_model=UserRolesResponse)
async def list_user_roles(
    user_id: uuid.UUID,
    _p: Principal = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    await _require_user(db, user_id)
    return UserRolesResponse(user_id=user_id, roles=await _roles_for(db, user_id))


@router.post(
    "/users/{user_id}/roles",
    response_model=UserRolesResponse,
    status_code=status.HTTP_201_CREATED,
)
async def assign_role(
    user_id: uuid.UUID,
    payload: RoleAssignRequest,
    request: Request,
    p: Principal = Depends(require_admin_role),
    db: AsyncSession = Depends(get_db_txn),
):
    await _require_user(db, user_id)
    role_id = (
        await db.execute(select(Role.id).where(Role.name == payload.role))
    ).scalar_one_or_none()
    if role_id is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Unknown role '{payload.role}'.")

    exists = (
        await db.execute(
            select(UserRole).where(
                UserRole.user_id == user_id, UserRole.role_id == role_id
            )
        )
    ).scalar_one_or_none()
    if exists is None:
        db.add(
            UserRole(
                user_id=user_id,
                role_id=role_id,
                assigned_at=dt.datetime.now(dt.UTC),
            )
        )
        await db.flush()
        await record_admin_action(
            db,
            actor_user_id=p.user_id,
            action="role_assign",
            entity_type="user_roles",
            entity_id=str(user_id),
            after={"role": payload.role},
            change_reason=payload.change_reason,
            ip=request.client.host if request.client else None,
        )
    return UserRolesResponse(user_id=user_id, roles=await _roles_for(db, user_id))


@router.delete("/users/{user_id}/roles/{role}", response_model=UserRolesResponse)
async def revoke_role(
    user_id: uuid.UUID,
    role: str,
    request: Request,
    p: Principal = Depends(require_admin_role),
    db: AsyncSession = Depends(get_db_txn),
):
    await _require_user(db, user_id)
    role_id = (
        await db.execute(select(Role.id).where(Role.name == role))
    ).scalar_one_or_none()
    if role_id is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Unknown role '{role}'.")

    # Lockout guard: never remove the last 'admin' in the system. Losing every
    # admin bricks the whole control plane (only an admin can grant roles).
    if role == "admin":
        admin_count = (
            await db.execute(
                select(func.count())
                .select_from(UserRole)
                .join(Role, Role.id == UserRole.role_id)
                .where(Role.name == "admin")
            )
        ).scalar_one()
        target_is_admin = (
            await db.execute(
                select(UserRole).where(
                    UserRole.user_id == user_id, UserRole.role_id == role_id
                )
            )
        ).scalar_one_or_none() is not None
        if target_is_admin and admin_count <= 1:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                "Cannot remove the last admin. Assign another admin first.",
            )

    result = await db.execute(
        text("DELETE FROM user_roles WHERE user_id = :uid AND role_id = :rid"),
        {"uid": str(user_id), "rid": role_id},
    )
    if result.rowcount:
        await record_admin_action(
            db,
            actor_user_id=p.user_id,
            action="role_revoke",
            entity_type="user_roles",
            entity_id=str(user_id),
            before={"role": role},
            ip=request.client.host if request.client else None,
        )
    return UserRolesResponse(user_id=user_id, roles=await _roles_for(db, user_id))


# --------------------------------------------------------------------------- #
# TOTP credential provisioning (P-ADMIN-AUTH) — admin only, admin-vouched
# --------------------------------------------------------------------------- #
@router.post(
    "/users/{user_id}/credential",
    response_model=CredentialProvisionResponse,
    status_code=status.HTTP_201_CREATED,
)
async def provision_credential(
    user_id: uuid.UUID,
    request: Request,
    p: Principal = Depends(require_admin_role),
    db: AsyncSession = Depends(get_db_txn),
):
    """Generate (or reset) a target admin's TOTP secret. Secret shown ONCE.

    Admin-vouched provisioning replaces phone-only self-enrolment — it closes
    the enrolment race and keeps SMS/DLT out of the admin path entirely. Used
    for onboarding a new admin and for resetting a lost authenticator.
    """
    user = await _require_user(db, user_id)
    roles = await _roles_for(db, user_id)
    if not any(r in ADMIN_ROLES for r in roles):
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Assign an admin/support role before provisioning a credential.",
        )

    secret = totp.generate_secret()
    now = dt.datetime.now(dt.UTC)
    cred = (
        await db.execute(
            select(AdminCredential).where(AdminCredential.user_id == user_id).with_for_update()
        )
    ).scalar_one_or_none()
    reset = cred is not None
    if cred is None:
        cred = AdminCredential(user_id=user_id, enrolled_at=now)
        db.add(cred)
    cred.totp_secret_enc = encrypt_secret(secret)
    cred.key_version = current_key_version()
    cred.activated_at = None          # re-activate on first successful login
    cred.last_used_step = 0
    cred.updated_at = now

    await record_admin_action(
        db,
        actor_user_id=p.user_id,
        action="credential_reset" if reset else "credential_provision",
        entity_type="admin_credentials",
        entity_id=str(user_id),
        change_reason=None,
        ip=request.client.host if request.client else None,
    )

    uri = totp.provisioning_uri(
        secret,
        account_name=user.phone,
        issuer=settings.TOTP_ISSUER,
        step=settings.TOTP_STEP_SECONDS,
    )
    return CredentialProvisionResponse(user_id=user_id, provisioning_uri=uri, secret=secret)
