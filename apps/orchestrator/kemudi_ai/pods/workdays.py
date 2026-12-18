"""Working days and hours, the one calendar every number uses.

A working day is Monday to Friday minus the holiday list; working hours are
09:00 to 17:00 local time (WIB unless the cluster says otherwise).

Two ways of counting, on purpose:
- between two events (client SLA, lead time, days in a column) the start date
  is day 0: asked on Tuesday with an SLA of 3 is due on Friday;
- an appetite is spent by the day: a working day is used when the clock ran
  at any moment of its working hours, so the first day counts.
"""

from collections.abc import Iterable, Iterator
from datetime import UTC, date, datetime, time, timedelta, timezone, tzinfo
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

ONE_DAY = timedelta(days=1)


def zone(name: str) -> tzinfo:
    try:
        return ZoneInfo(name)
    except ZoneInfoNotFoundError:
        # Windows without the tzdata package (scripts/pod-baseline.py). WIB has
        # no daylight saving, so the offset is the zone.
        if name == "Asia/Jakarta":
            return timezone(timedelta(hours=7), "WIB")
        raise


def aware(ts: datetime) -> datetime:
    return ts if ts.tzinfo else ts.replace(tzinfo=UTC)


class WorkCalendar:
    def __init__(self, holidays: Iterable[date | str] = (), tz: str = "Asia/Jakarta",
                 start: time = time(9), end: time = time(17)):
        self.holidays = {d if isinstance(d, date) else date.fromisoformat(d) for d in holidays}
        self.tz = zone(tz)
        self.start, self.end = start, end

    # --- days -------------------------------------------------------------------
    def local(self, ts: datetime) -> datetime:
        return aware(ts).astimezone(self.tz)

    def today(self, now: datetime) -> date:
        return self.local(now).date()

    def is_workday(self, d: date) -> bool:
        return d.weekday() < 5 and d not in self.holidays

    def opens(self, d: date) -> datetime:
        return datetime.combine(d, self.start, self.tz)

    def closes(self, d: date) -> datetime:
        return datetime.combine(d, self.end, self.tz)

    def next_workday(self, d: date) -> date:
        """`d` itself when it is a working day, else the next one."""
        while not self.is_workday(d):
            d += ONE_DAY
        return d

    def add(self, d: date, n: int) -> date:
        """The n-th working day after `d` (n may be 0: the next workday)."""
        d = self.next_workday(d)
        step = ONE_DAY if n >= 0 else -ONE_DAY
        left = abs(n)
        while left:
            d += step
            if self.is_workday(d):
                left -= 1
        return d

    def _dates(self, a: date, b: date) -> Iterator[date]:
        while a <= b:
            yield a
            a += ONE_DAY

    # --- between two events -------------------------------------------------------
    def day0(self, ts: datetime) -> date:
        """The date an event counts from: after hours or on a day off, the
        next working day."""
        t = self.local(ts)
        d = t.date()
        if self.is_workday(d) and t < self.closes(d):
            return d
        return self.next_workday(d + ONE_DAY)

    def last(self, ts: datetime) -> date:
        """The working day an event ends on: on a day off, the one before."""
        d = self.local(ts).date()
        while not self.is_workday(d):
            d -= ONE_DAY
        return d

    def days(self, a: datetime, b: datetime) -> int:
        """Working days from `a` to `b`, the start date being day 0."""
        first, end = self.day0(a), self.last(b)
        if end <= first:
            return 0
        return sum(1 for d in self._dates(first + ONE_DAY, end) if self.is_workday(d))

    def due(self, a: datetime, n: int) -> date:
        """The n-th working day after the day something was asked."""
        return self.add(self.day0(a), n)

    def hours(self, a: datetime, b: datetime) -> float:
        """Working hours between two moments."""
        a, b = self.local(a), self.local(b)
        seconds = 0.0
        for d in self._dates(a.date(), b.date()):
            if self.is_workday(d):
                seconds += max(0.0, (min(b, self.closes(d))
                                     - max(a, self.opens(d))).total_seconds())
        return seconds / 3600

    # --- days used --------------------------------------------------------------------
    def used(self, runs: Iterable[tuple[datetime, datetime]]) -> list[date]:
        """The working days on which a clock ran during working hours."""
        out: set[date] = set()
        for a, b in runs:
            a, b = self.local(a), self.local(b)
            for d in self._dates(a.date(), b.date()):
                if self.is_workday(d) and min(b, self.closes(d)) > max(a, self.opens(d)):
                    out.add(d)
        return sorted(out)
