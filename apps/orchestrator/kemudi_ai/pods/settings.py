"""A cluster's calendar and agreed limits, with the pilot's defaults."""

from datetime import date, time
from typing import Any

from sqlalchemy.orm import Session

from ..store import PodCluster
from .holidays import HOLIDAYS
from .workdays import WorkCalendar

# Working days a card may stand in a column before the pod talks about it.
# Agreed numbers, not forecasts: the SLE takes over once enough bets finished.
# Building has none: there the bet's own appetite is the limit.
LIMITS: dict[str, int] = {"intake": 5, "shaping": 5, "ready": 5,
                          # working hours
                          "review_hours": 8, "blocked_hours": 8}
SLA_DAYS = 3
DEFAULT_CALENDAR: dict[str, Any] = {"tz": "Asia/Jakarta", "start": "09:00", "end": "17:00",
                                    "holidays": HOLIDAYS}


def calendar_data(row: PodCluster | None) -> dict[str, Any]:
    return {**DEFAULT_CALENDAR, **((row.calendar if row else None) or {})}


def build_calendar(data: dict[str, Any]) -> WorkCalendar:
    return WorkCalendar((date.fromisoformat(d) for d in data["holidays"]), data["tz"],
                        time.fromisoformat(data["start"]), time.fromisoformat(data["end"]))


class ClusterRules:
    """What the numbers need to know about a cluster."""

    def __init__(self, row: PodCluster | None = None):
        self.calendar = build_calendar(calendar_data(row))
        self.limits = {**LIMITS, **((row.limits if row else None) or {})}


def load(db: Session, cluster_id: int) -> ClusterRules:
    return ClusterRules(db.get(PodCluster, cluster_id))
