"""One card in somebody's hands: what is known about it, who may do what, and
the small steps every decision shares."""

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any, NoReturn

from fastapi import HTTPException
from sqlalchemy.orm import Session

from ..deps import actor
from ..store import PodAsk, PodRequest, record_decision
from . import board, changes, gates, words
from . import records as store_records
from .board import Records
from .clock import parse
from .flow import Ctx


# In Jayapura it is tomorrow two hours before it is in Jakarta.
AHEAD = timedelta(hours=2)


def fail(code: str, message: str, status: int = 422, **extra) -> NoReturn:
    """An answer the web app can translate (`code`) and anybody can read."""
    raise HTTPException(status, {"code": code, "message": message, **extra})


def interim_on(records: Records, cal) -> date | None:
    """The date of the client's interim approval of a CR."""
    rows = [a for a in records.asks if a.kind == "cr_interim" and a.answer == "approved"]
    return cal.local(parse(rows[-1].answered_at)).date() if rows else None


def work_allowed(ctx: Ctx, records: Records) -> bool:
    """Whether a CR candidate may be pulled already (pods/changes.py)."""
    if records.change is None:
        return False
    cal = ctx.rules.calendar
    return changes.work_allowed(records.change.state, interim_on(records, cal),
                                ctx.terms.get("buyer") or "", ctx.today, cal)


def view(ctx: Ctx, card: dict, records: Records) -> dict:
    return board.view(card, records, ctx.rules, ctx.internal, ctx.now,
                      work_allowed(ctx, records))


@dataclass
class Work:
    ctx: Ctx
    db: Session
    card: dict
    records: Records = field(default_factory=Records)

    # --- the card --------------------------------------------------------------
    @property
    def kind(self) -> str:
        return board.kind(self.card)

    @property
    def stage(self) -> str | None:
        return self.card.get("stage")

    @property
    def fields(self) -> dict:
        return self.card.get("fields") or {}

    @property
    def lane(self) -> int | None:
        """The pod's id; None for no lane and for the Expedite lane."""
        lane = self.card.get("lane")
        return lane if isinstance(lane, int) else None

    @property
    def passed(self) -> set[str]:
        return board.passed(self.records, self.card)

    @property
    def lang(self) -> str:
        return self.ctx.lang

    def facts(self, fields: dict | None = None, outcome: dict | None = None) -> gates.Facts:
        card = {**self.card, "fields": {**self.fields, **(fields or {})}}
        return board.facts(card, self.records, self.ctx.internal,
                           work_allowed(self.ctx, self.records), outcome)

    def view(self) -> dict:
        return view(self.ctx, self.card, self.records)

    # --- time ---------------------------------------------------------------------
    def when(self, given: datetime | None) -> datetime:
        """The time something happened, as a person says it: not later than
        now. "Today" without a time is today, whatever the hour is."""
        if given is None:
            return self.ctx.now
        cal = self.ctx.rules.calendar
        at = given if given.tzinfo else given.replace(tzinfo=cal.tz)
        if at > self.ctx.now:
            if cal.today(at) <= cal.today(self.ctx.now + AHEAD):
                return self.ctx.now
            fail("future", "that date is in the future")
        return at

    def after(self, given: datetime | None, before: Iterable[datetime | None]) -> datetime:
        """`when`, for a step that follows others: a date without a time, on
        the day of the step before it, comes after that step."""
        at, cal = self.when(given), self.ctx.rules.calendar
        return max([at, *(b for b in before if b is not None and cal.today(b) == cal.today(at))])

    def counts(self, at: datetime, since: datetime | None) -> None:
        """Refuses what is dated before the bet got the direction it has."""
        if since is not None and at < since:
            fail("before_restart", "the bet got a new direction, or came back from Live, on "
                                   f"{self.iso_day(since)}; what is older does not count for it",
                 since=self.iso_day(since))

    def day(self, at: datetime) -> str:
        return words.day(self.lang, self.ctx.rules.calendar.local(at))

    def iso_day(self, at: datetime) -> str:
        return self.ctx.rules.calendar.local(at).date().isoformat()

    # --- writing ----------------------------------------------------------------------
    @property
    def who(self) -> str:
        return self.ctx.user.full_name or self.ctx.user.username

    def change(self, **data: Any) -> None:
        """One request: column, lane, fields and comment together, or nothing."""
        self.card = self.ctx.flow.change(self.card["id"], **data)

    def keys(self) -> dict:
        """The columns every row about this card starts with."""
        return {"project_id": self.ctx.id, "story_id": self.card["id"]}

    def audit(self, action: str, detail: dict) -> None:
        record_decision(self.db, actor(self.ctx.user), action, self.ctx.slug,
                        {"card": self.card["ref"], **detail})

    def reload(self) -> None:
        request = self.records.request
        self.records = store_records.load(self.db, [self.ctx.id], self.card["id"])[
            self.card["id"]]
        self.records.request = self.records.request or request


def open_card(ctx: Ctx, db: Session, story_id: int) -> Work:
    card = ctx.flow.card(story_id)
    if card.get("project") != ctx.id:
        raise HTTPException(404, "no such card in this project")
    records = store_records.load(db, [ctx.id], story_id)[story_id]
    records.request = records.request or _on_the_card(ctx, card)
    return Work(ctx, db, card, records)


def _on_the_card(ctx: Ctx, card: dict) -> PodRequest | None:
    """A request somebody wrote down while this service was away: what the
    board form put on the card itself. Not stored; the card stays the source."""
    f = card.get("fields") or {}
    if not (f.get("requested_by") or f.get("source")):
        return None
    return PodRequest(quote=(ctx.flow.story(card["id"]).get("description") or "").strip(),
                      source=f.get("source") or "", requested_by=f.get("requested_by") or "",
                      received_on=str(f.get("received") or "")[:10], position="",
                      related_ref=None, evidence=[], by="", at=parse(card["created"]))


def open_ask(ctx: Ctx, db: Session, ask_id: int) -> tuple[Work, PodAsk]:
    row = db.get(PodAsk, ask_id)
    if row is None or row.project_id != ctx.id:
        raise HTTPException(404, "no such question")
    w = open_card(ctx, db, row.story_id)
    return w, next(a for a in w.records.asks if a.id == ask_id)


# --- who may do what, for the buttons -------------------------------------------------


def rights(w: Work) -> dict:
    ctx, decide = w.ctx, {}
    for gate, (role, _) in gates.GATES.items():
        may, owner = ctx.decider(role, w.lane)
        decide[gate] = {"role": role, "person": ctx.person(role, w.lane), "may": may,
                        "on_behalf": owner}
    label_roles = (("delivery_manager",) if "g0" in w.passed
                   else ("pd_business", "delivery_manager"))
    return {
        "decide": decide,
        "label": ctx.may(*label_roles),
        "ask": ctx.may("pd_business", "delivery_manager", "account_manager"),
        "tick": ctx.may("pd_business", "pd_technical", "tech_anchor", "delivery_manager"),
        "anchor": ctx.may("tech_anchor") or ctx.has("delivery_manager"),
        # The Delivery Manager names who stood in for the Tech Anchor.
        "stand_in": ctx.has("delivery_manager") and not ctx.may("tech_anchor"),
        "progress": ctx.may("pd_technical", "pd_business", "delivery_manager"),
        "release": ctx.may("pd_technical", "delivery_manager"),
        "estimate": ctx.may("pd_business", "pd_technical", "delivery_manager"),
        "am_position": ctx.may("account_manager"),
        "decide_cr": ctx.may("delivery_manager"),
        "money": ctx.sees_money,
        "override": bool(ctx.cfg["me"].get("may_override")),
    }
