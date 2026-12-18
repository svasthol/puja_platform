"""Refresh-token reuse over HTTP. The direct-call test cannot see get_db_txn's rollback."""
from __future__ import annotations

import asyncio
import datetime as dt
import uuid

import httpx
import pytest_asyncio
from sqlalchemy import text

from app.api.v1.endpoints import auth as auth_ep


@pytest_asyncio.fixture
async def client():
    from app.db.engine import engine as app_engine
    from app.main import app

    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
        yield c
    await app_engine.dispose()


async def _login(session) -> tuple[uuid.UUID, str]:
    uid = uuid.uuid4()
    await session.execute(
        text("INSERT INTO users (id, full_name, phone) VALUES (:id, 'R', :ph)"),
        {"id": str(uid), "ph": "+9195" + str(uid.int)[:8]},
    )
    pair = await auth_ep._issue_token_pair(
        session, user_id=uid, app_context="customer", device_id=None, now=dt.datetime.now(dt.UTC)
    )
    await session.commit()
    return uid, pair.refresh_token


async def _live(session, uid) -> int:
    await session.commit()
    q = "SELECT count(*) FROM auth_sessions WHERE user_id = :u AND revoked_at IS NULL"
    return (await session.execute(text(q), {"u": str(uid)})).scalar_one()


async def _refresh(client, token) -> int:
    return (await client.post("/v1/auth/refresh", json={"refresh_token": token})).status_code


async def test_replay_after_grace_revokes_all_sessions_and_commits(client, session):
    uid, token = await _login(session)
    assert await _refresh(client, token) == 200
    assert await _live(session, uid) == 1
    await session.execute(
        text("UPDATE auth_sessions SET revoked_at = now() - interval '5 minutes' "
             "WHERE user_id = :u AND revoked_at IS NOT NULL"),
        {"u": str(uid)},
    )
    await session.commit()
    assert await _refresh(client, token) == 401
    assert await _live(session, uid) == 0


async def test_parallel_refresh_from_one_phone_keeps_the_winner(client, session):
    uid, token = await _login(session)
    codes = await asyncio.gather(*(_refresh(client, token) for _ in range(3)))
    assert sorted(codes) == [200, 401, 401]
    assert await _live(session, uid) == 1


async def test_logout_needs_the_refresh_token(client, session):
    uid, token = await _login(session)
    assert (await client.post("/v1/auth/logout")).status_code == 422
    assert await _live(session, uid) == 1
    r = await client.post("/v1/auth/logout", json={"refresh_token": token})
    assert r.status_code == 200
    assert await _live(session, uid) == 0
