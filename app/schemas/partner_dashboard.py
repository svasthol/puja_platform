"""Partner header dashboard summary — GET /v1/me/dashboard-summary."""
from __future__ import annotations

import datetime as dt

from pydantic import BaseModel


class PartnerDashboardSummary(BaseModel):
    today_inr: str
    week_inr: str
    today_jobs: int
    week_jobs: int
    rating: str | None = None
    rating_count: int
    currency: str = "INR"
    timezone: str
    as_of: dt.datetime
    settlement_note: str | None = None