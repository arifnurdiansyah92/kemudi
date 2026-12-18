"""From a card's history to stages, the appetite clock and the times the
scorecard needs. Pure: cards come from kemudi-back (`kemudi-flow/cards`),
gates and client requests from this service, and `now` from the caller.

Taiga's own `is_closed` and `finish_date` are never used: Taiga closes a
story when its last sub-task closes, whatever column it stands in.
"""

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from .workdays import ONE_DAY, WorkCalendar, aware

ORDER = ("intake", "shaping", "ready", "building", "review", "client", "live", "reviewed",
         "archived")
RANK = {s: i for i, s in enumerate(ORDER)}
BUILD = ("building", "review")
APPETITE_DAYS = {"S": 5, "M": 10, "L": 20}
# A card dragged to the wrong column and back within this time never moved.
SLIP = timedelta(minutes=10)


def parse(ts) -> datetime | None:
    if ts is None or isinstance(ts, datetime):
        return aware(ts) if ts else None
    text = str(ts)
    if len(text) == 10:
        return aware(datetime.fromisoformat(text))
    return aware(datetime.fromisoformat(text.replace("Z", "+00:00")))


@dataclass(frozen=True)
class Stay:
    """One visit to a column. `leave` is None while the card is still there."""

    stage: str
    enter: datetime
    leave: datetime | None = None

    def until(self, now: datetime) -> datetime:
        return self.leave or now


@dataclass(frozen=True)
class Wait:
    """A question that is or was with the client."""

    kind: str
    asked: datetime
    answered: datetime | None = None
    answer: str | None = None


def moves(card: dict) -> list[tuple[datetime, str, str]]:
    """(when, from, to), without slipped drags and without columns that mean
    nothing to the workflow."""
    rows = [(parse(e["at"]), e["stage"][0], e["stage"][1])
            for e in card.get("log") or [] if e.get("stage") and e["stage"][1]]
    rows = [r for r in rows if r[1] != r[2]]
    i = 0
    while i + 1 < len(rows):
        (t1, a, b), (t2, c, d) = rows[i], rows[i + 1]
        if b == c and a == d and t2 - t1 < SLIP:
            del rows[i:i + 2]
            i = max(0, i - 1)
        else:
            i += 1
    return rows


def stays(card: dict) -> list[Stay]:
    rows = moves(card)
    created = parse(card["created"])
    first = card.get("first_stage") or (rows[0][1] if rows else card.get("stage"))
    points = [(created, first)] + [(t, to) for t, _, to in rows]
    out = []
    for i, (t, stage) in enumerate(points):
        if stage is None:
            continue
        leave = points[i + 1][0] if i + 1 < len(points) else None
        out.append(Stay(stage, t, leave))
    return out


# --- the appetite ----------------------------------------------------------------


@dataclass(frozen=True)
class Clock:
    """`state`: idle (not building yet), running, paused (with the client),
    ended (G2 passed or Live)."""

    size: str | None
    total: int | None
    used: int
    state: str
    started: datetime | None = None
    days: tuple[date, ...] = field(default=(), repr=False)
    # The last day of the appetite: passed already, or expected if the clock
    # keeps running. None while it stands still.
    last_day: date | None = None
    spent: bool = False

    @property
    def past_half(self) -> bool:
        return bool(self.total) and self.used > self.total // 2

    def out(self) -> dict:
        return {"size": self.size, "total": self.total, "used": self.used, "state": self.state,
                "started": self.started, "last_day": self.last_day, "spent": self.spent,
                "past_half": self.past_half,
                "on_last_day": bool(self.total) and self.used == self.total and not self.spent}


def cycle(visits: list[Stay]) -> list[Stay]:
    """The visits since the card last came out of Intake or Shaping: a bet
    that goes back to be shaped again starts a new appetite."""
    start = 0
    for i, s in enumerate(visits):
        if s.stage in ("intake", "shaping"):
            start = i + 1
    return visits[start:]


def _minus(a: datetime, b: datetime, holes: list[tuple[datetime, datetime]]):
    """[a, b) without the holes."""
    parts = [(a, b)]
    for lo, hi in holes:
        parts = [p for x, y in parts for p in ((x, min(y, lo)), (max(x, hi), y)) if p[0] < p[1]]
    return parts


def runs(visits: list[Stay], waits: list[Wait], passed_g2: list[datetime],
         now: datetime) -> list[tuple[datetime, datetime]]:
    """When the appetite clock ran in this cycle.

    It starts in Building and runs in Waiting for review; putting the card
    back in Ready does not stop it. In Waiting for client it
    stands still while a question is open, and goes on when the client has
    answered even if nobody moved the card. A visit there with no question on
    record pauses for its whole length (the board says the question is
    missing). G2 ends it, until the bet is sent back to the pod."""
    open_for = [(w.asked, w.answered or now) for w in waits]
    out: list[tuple[datetime, datetime]] = []
    started = False
    for s in visits:
        a, b = s.enter, s.until(now)
        started = started or s.stage in BUILD
        if s.stage in BUILD or (s.stage == "ready" and started):
            out.append((a, b))
        elif s.stage == "client":
            holes = [(max(a, x), min(b, y)) for x, y in open_for if x < b and y > a]
            if holes:
                # What was asked just before or after the move belongs to it.
                first = min(h[0] for h in holes)
                holes.append((a, first))
                out += _minus(a, b, holes)
    if passed_g2:
        cuts = [(at, sent_back(visits, at) or now + timedelta(days=36500)) for at in passed_g2]
        out = [p for a, b in out for p in _minus(a, b, cuts)]
    return out


def sent_back(visits: list[Stay], after: datetime, of: str = "client") -> datetime | None:
    """When the bet first came back to the pod after `after`, out of column
    `of` or a later one."""
    for before, s in zip(visits, visits[1:], strict=False):
        if (s.enter > after and s.stage in BUILD and before.stage != "archived"
                and RANK[before.stage] >= RANK[of]):
            return s.enter
    return None


def appetite(cal: WorkCalendar, card: dict, size: str | None, waits: list[Wait],
             passed_g2: list[datetime], now: datetime) -> Clock:
    visits = cycle(stays(card))
    total = APPETITE_DAYS.get(size or "")
    ran = runs(visits, waits, passed_g2, now)
    days = cal.used(ran)
    started = next((s.enter for s in visits if s.stage in BUILD), None)
    if started is None:
        return Clock(size, total, 0, "idle")
    here = visits[-1].stage
    if here in ("live", "reviewed", "archived"):
        state = "ended"
    elif any(b >= now for _, b in ran):
        state = "running"
    elif any(at <= now for at in passed_g2) and here != "client":
        state = "ended"
    elif here == "client" and not any(at <= now for at in passed_g2):
        state = "paused"
    else:
        state = "ended"
    used = len(days)
    last = None
    spent = False
    if total:
        if used >= total:
            last = days[total - 1]
            # With the client the clock stands still: the day the pod stopped on
            # is not over until somebody works on the bet again.
            spent = used > total or (state == "running" and now >= cal.closes(last))
        elif state == "running":
            today = cal.today(now)
            # Before 9 today can still be used; after 17 it is gone.
            still = (cal.is_workday(today) and not (days and days[-1] == today)
                     and now < cal.closes(today))
            d, left = today - ONE_DAY if still else today, total - used
            while left:
                d += ONE_DAY
                left -= cal.is_workday(d)
            last = d
    if state == "ended" and total:
        spent = used > total
    return Clock(size, total, used, state, started, tuple(days), last, spent)


# --- the times of the scorecard ------------------------------------------------------


@dataclass(frozen=True)
class Lead:
    """G1 to Live. `days` None: not live yet, or never."""

    start: datetime | None
    live: datetime | None
    days: int | None
    stopped: bool
    rework: bool
    skipped: tuple[str, ...] = ()


def lead(cal: WorkCalendar, card: dict, waits: list[Wait] = ()) -> Lead:
    """Working days from the first time the bet was Ready (or further) to the
    first time it was Live. Going back later does not change it."""
    visits = stays(card)
    start = live = None
    stopped = rework = False
    seen: set[str] = set()
    for i, s in enumerate(visits):
        prev = visits[i - 1] if i else None
        if s.stage == "archived":
            stopped = live is None
            seen.add(s.stage)
            continue
        if start is None and RANK["ready"] <= RANK[s.stage] < RANK["archived"]:
            start = s.enter
        if live is None and s.stage in ("live", "reviewed"):
            live = s.enter
        if prev is not None and RANK[s.stage] < RANK["client"]:
            if prev.stage in ("live", "reviewed"):
                rework = True
            elif prev.stage == "client" and _was_uat(prev, waits):
                rework = True
        seen.add(s.stage)
    skipped = tuple(x for x in ("ready", "client") if live is not None and x not in seen)
    days = cal.days(start, live) if start and live else None
    return Lead(start, live, days, stopped, rework, skipped)


def _was_uat(visit: Stay, waits: list[Wait]) -> bool:
    """Whether a visit to Waiting for client was the acceptance test: coming
    back from that is rework, coming back from a clarification is not."""
    here = [w for w in waits if w.asked < (visit.leave or w.asked + SLIP)
            and (w.answered is None or w.answered > visit.enter)]
    if not here:
        return True  # nothing recorded: the column's normal use
    return any(w.kind == "uat" and w.answer != "approved" for w in here)


def entered(card: dict) -> datetime:
    """When the card came into the column it stands in. One that was made in a
    column outside the workflow has no visits."""
    visits = stays(card)
    return visits[-1].enter if visits else parse(card["created"])


def blocked_since(card: dict) -> datetime | None:
    if not card.get("blocked"):
        return None
    at = None
    for e in card.get("log") or []:
        if "blocked" in e:
            at = parse(e["at"]) if e["blocked"] else None
    return at or parse(card["created"])
