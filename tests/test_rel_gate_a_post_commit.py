"""REL-002 — post-commit enqueue for pujari-cancel rebroadcast, dispatch-choice, TDS."""
from __future__ import annotations

from unittest.mock import MagicMock

import pytest
from sqlalchemy import text

from app.db import post_commit

_GATE_A_TASKS = (
    (
        "app.workers.dispatch.rebroadcast_booking",
        ["booking-uuid", True],
    ),
    (
        "app.workers.dispatch.broadcast_booking",
        ["booking-uuid"],
    ),
    (
        "app.workers.tds_accrual.process_tds_accrual_intents",
        None,
    ),
)


@pytest.mark.asyncio
@pytest.mark.parametrize("task_name,task_args", _GATE_A_TASKS)
async def test_gate_a_task_not_sent_when_transaction_rolls_back(
    session, monkeypatch, task_name, task_args
):
    sent: list[str] = []
    mock_app = MagicMock()

    def _send_task(name, args=None, **kwargs):
        sent.append(name)

    mock_app.send_task = _send_task
    monkeypatch.setattr("app.workers.celery_app.celery_app", mock_app)

    try:
        async with session.begin():
            post_commit.enqueue_celery_task(
                session,
                task_name=task_name,
                args=task_args,
            )
            await session.execute(text("SELECT 1"))
            raise RuntimeError("force rollback")
    except RuntimeError:
        pass

    post_commit.discard_post_commit(session)
    await post_commit.flush_post_commit(session)
    assert sent == []