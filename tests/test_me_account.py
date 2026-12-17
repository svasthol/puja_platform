"""GET/PUT /v1/me account block — real HTTP stack + real Postgres (auth, txn, error mapping)."""
from __future__ import annotations

import asyncio
import uuid

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import text

from app.core.security import create_access_token
from app.services.trust_card import customer_booking_pujari_payload


async def _mk_user(session, name: str = "New User") -> uuid.UUID:
    uid = uuid.uuid4()
    await session.execute(
        text("INSERT INTO users (id, full_name, phone) VALUES (:id, :n, :ph)"),
        {"id": str(uid), "n": name, "ph": "+9196" + str(uid.int)[:8]},
    )
    await session.commit()
    return uid


async def _mk_pujari(session, uid: uuid.UUID, status: str = "verified") -> uuid.UUID:
    pid = uuid.uuid4()
    await session.execute(
        text("INSERT INTO pujaris (id, user_id, verification_status) VALUES (:p, :u, :s)"),
        {"p": str(pid), "u": str(uid), "s": status},
    )
    await session.commit()
    return pid


def _auth(uid: uuid.UUID, ctx: str = "customer") -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(subject=str(uid), app_context=ctx)}"}


@pytest_asyncio.fixture
async def client():
    from app.db.engine import engine as app_engine
    from app.main import app

    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
        yield c
    await app_engine.dispose()  # pool is bound to this test's event loop


async def test_new_user_placeholder_is_null_then_persists(client, session):
    uid = await _mk_user(session)
    r = await client.get("/v1/me", headers=_auth(uid))
    assert r.status_code == 200
    assert r.json()["account"]["full_name"] is None
    assert r.json()["account"]["name_locked"] is False
    assert r.json()["partner"] is None

    mail = f"Ravi.{uid.hex[:8]}@Gmail.com"
    r = await client.put(
        "/v1/me", headers=_auth(uid), json={"full_name": "  Ravi   Kumar ", "email": mail}
    )
    assert r.status_code == 200, r.text
    acc = (await client.get("/v1/me", headers=_auth(uid))).json()["account"]
    assert (acc["full_name"], acc["email"]) == ("Ravi Kumar", mail.lower())


async def test_partial_update_and_clear_email(client, session):
    uid = await _mk_user(session, "Ravi")
    h = _auth(uid)
    await client.put("/v1/me", headers=h, json={"email": f"{uid.hex}@gmail.com"})
    r = await client.put("/v1/me", headers=h, json={"full_name": "Ravi K"})
    assert r.json()["account"]["email"] == f"{uid.hex}@gmail.com"  # omitted → unchanged
    r = await client.put("/v1/me", headers=h, json={"email": None})
    assert r.json()["account"]["email"] is None
    assert r.json()["account"]["full_name"] == "Ravi K"


async def test_telugu_name_round_trips(client, session):
    uid = await _mk_user(session)
    name = "శ్రీనివాస్ శర్మ"
    r = await client.put("/v1/me", headers=_auth(uid), json={"full_name": name})
    assert r.status_code == 200, r.text
    assert r.json()["account"]["full_name"] == name


@pytest.mark.parametrize(
    "body",
    [
        {"phone": "+919999999999"},
        {"full_name": "Ravi", "phone": "+919999999999"},
        {},
        {"full_name": None},
        {"full_name": "   "},
        {"full_name": "New User"},
        {"full_name": "12345"},
        {"full_name": "Ravi‮imaR"},
        {"full_name": "Ravi\nKumar"},
        {"full_name": "x" * 151},
        {"email": "not-an-email"},
        {"email": ""},
    ],
)
async def test_rejected_bodies_change_nothing(client, session, body):
    uid = await _mk_user(session, "Original")
    r = await client.put("/v1/me", headers=_auth(uid), json=body)
    assert r.status_code == 422, r.text
    acc = (await client.get("/v1/me", headers=_auth(uid))).json()["account"]
    assert (acc["full_name"], acc["email"]) == ("Original", None)


async def test_duplicate_email_any_case_is_409(client, session):
    a, b = await _mk_user(session, "A B"), await _mk_user(session, "C D")
    mail = f"{a.hex}@gmail.com"
    assert (await client.put("/v1/me", headers=_auth(a), json={"email": mail})).status_code == 200
    r = await client.put(
        "/v1/me", headers=_auth(b), json={"full_name": "Changed", "email": mail.upper()}
    )
    assert r.status_code == 409
    assert r.json()["detail"]["code"] == "EMAIL_IN_USE"
    acc = (await client.get("/v1/me", headers=_auth(b))).json()["account"]
    assert acc["full_name"] == "C D"  # whole request rolled back


@pytest.mark.parametrize("ctx", ["customer", "pujari"])
@pytest.mark.parametrize("status", ["pending", "verified"])
async def test_pujari_name_locked_from_both_apps(client, session, ctx, status):
    uid = await _mk_user(session, "Verified Sharma")
    pid = await _mk_pujari(session, uid, status)
    h = _auth(uid, ctx)
    me = (await client.get("/v1/me", headers=h)).json()
    assert me["account"]["name_locked"] is True
    assert (me["partner"] is not None) is (ctx == "pujari")

    r = await client.put("/v1/me", headers=h, json={"full_name": "Famous Guruji"})
    assert r.status_code == 409
    assert r.json()["detail"]["code"] == "PROFILE_NAME_LOCKED"

    shown = await customer_booking_pujari_payload(
        session, pujari_id=pid, assignment_version=1, trust_enabled=True
    )
    assert shown["display_name"] == "Verified Sharma"

    # Form that re-sends the unchanged name with a new email must still work.
    r = await client.put(
        "/v1/me", headers=h, json={"full_name": "Verified Sharma", "email": f"{uid.hex}@gmail.com"}
    )
    assert r.status_code == 200, r.text


async def test_register_as_pujari_race_is_serialised(client, session, engine):
    """PUT waits for an in-flight pujaris INSERT, then sees it and refuses the rename."""
    uid = await _mk_user(session, "Race Name")
    async with engine.connect() as conn:
        tx = await conn.begin()
        await conn.execute(
            text("INSERT INTO pujaris (id, user_id, verification_status) VALUES (:p,:u,'pending')"),
            {"p": str(uuid.uuid4()), "u": str(uid)},
        )
        task = asyncio.create_task(
            client.put("/v1/me", headers=_auth(uid), json={"full_name": "Sneaky"})
        )
        await asyncio.sleep(0.3)
        assert not task.done()
        await tx.commit()
    assert (await task).status_code == 409


async def test_auth_required_and_admin_context_denied(client, session):
    uid = await _mk_user(session)
    assert (await client.put("/v1/me", json={"full_name": "X Y"})).status_code == 401
    r = await client.put("/v1/me", headers=_auth(uid, "admin"), json={"full_name": "X Y"})
    assert r.status_code == 403
