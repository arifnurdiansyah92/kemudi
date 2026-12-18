"""A client's request becomes a card in Intake, with the client's own words
and the proof, or an incident in the Expedite lane. No
model is involved."""

from datetime import date, timedelta

from fastapi import HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..config import Settings
from ..store import PodRequest
from . import evidence, words
from .flow import Ctx
from .work import AHEAD, Work, fail, open_card

SOURCES = ("WhatsApp", "Email", "Meeting", "Phone", "Other")
ROLES = ("pd_business", "pd_technical", "delivery_manager", "account_manager", "tech_anchor")


class RequestBody(BaseModel):
    subject: str = Field(min_length=3, max_length=500)  # the client's words
    quote: str = Field("", max_length=8000)
    source: str = Field("", max_length=20)
    received_on: date | None = None
    requested_by: str = Field("", max_length=200)
    position: str = Field("", max_length=200)
    related_ref: int | None = Field(None, gt=0)
    service_class: str = Field("", max_length=20)
    due_date: date | None = None
    links: list[str] = Field(default_factory=list, max_length=10)


def create(ctx: Ctx, db: Session, body: RequestBody, files: list[tuple[str, bytes, str]],
           settings: Settings) -> dict:
    """{"card", "queued"}; `queued`: another Expedite is active, so this one
    waits in Intake for the Delivery Manager."""
    if not ctx.may(*ROLES):
        fail("role", "the pod and the account manager record requests", 403, roles=list(ROLES))
    incident = body.service_class == "Expedite"
    received = body.received_on or ctx.today
    if received > ctx.today:
        if received > ctx.rules.calendar.today(ctx.now + AHEAD):
            fail("future", "that date is in the future")
        received = ctx.today
    linked = evidence.links(body.links)
    client = not ctx.internal and not incident
    if client:
        # What an addendum will cite. An incident cannot wait for it.
        if body.source not in SOURCES:
            fail("source", "where did the request come in?")
        if not body.requested_by.strip():
            fail("requested_by", "who asked?")
        if not body.quote.strip():
            fail("quote", "paste the request as the client wrote it")
        if not files and not linked:
            fail("evidence", "attach the message, email or minutes")
    if body.service_class == "Fixed date" and body.due_date is None:
        fail("due_date", "a Fixed date request needs its date")

    lang, who = ctx.lang, body.requested_by.strip()
    asked_by = ", ".join(x for x in (who, body.position.strip()) if x)
    lines = []
    if who:
        lines.append(words.line(lang, "request", who=asked_by, source=body.source or "-",
                                day=words.day(lang, received)))
    if body.related_ref:
        lines.append(words.line(lang, "related", ref=body.related_ref))
    if incident:
        local = ctx.rules.calendar.local(ctx.now)
        lines.append(words.line(lang, "incident",
                                first=(local + timedelta(minutes=30)).strftime("%H:%M"),
                                two_hours=(local + timedelta(hours=2)).strftime("%H:%M")))
    quote = "\n".join(f"> {x}" for x in body.quote.strip().splitlines())
    fields = {"source": body.source or None, "received": received.isoformat(),
              "requested_by": asked_by or None, "service_class": body.service_class or None}
    card = {"project": ctx.id, "subject": body.subject, "description": quote,
            "fields": {k: v for k, v in fields.items() if v}, "comment": "\n".join(lines),
            "due_date": body.due_date.isoformat() if body.due_date else None}
    queued = False
    if incident:
        try:  # straight to work: an incident does not wait for Monday
            made = ctx.flow.create(**card, stage="building", lane="expedite")
        except HTTPException as e:
            if e.status_code != 409:
                raise
            queued = True
            made = ctx.flow.create(**card, stage="intake", lane="expedite")
    else:
        made = ctx.flow.create(**card, stage="intake")
    w = Work(ctx, db, made)
    proof = linked
    if files:
        proof = evidence.save(ctx, settings, made["id"], files,
                              words.line(lang, "request", who=asked_by or "-",
                                         source=body.source or "-",
                                         day=words.day(lang, received))) + linked
    db.add(PodRequest(**w.keys(), project_slug=ctx.slug, story_ref=made["ref"],
                      quote=body.quote.strip(), source=body.source,
                      received_on=received.isoformat(), requested_by=who,
                      position=body.position.strip(), related_ref=body.related_ref,
                      evidence=proof, by=w.who, at=ctx.now))
    db.commit()
    w.audit("pod_request", {"source": body.source, "received_on": received.isoformat(),
                            "incident": incident, "related": body.related_ref})
    return {"card": open_card(ctx, db, made["id"]).card, "queued": queued}
