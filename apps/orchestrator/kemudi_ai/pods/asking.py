"""Questions to the client: asking, reminding, and recording the answer with
its proof. Kemudi sends nothing itself; a person does, and says so here."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from ..config import Settings
from ..store import PodAsk, PodGate
from . import asks, board, evidence, words
from .clock import parse
from .work import Work, fail

Kind = Literal["clarification", "g1", "uat", "cr_offer", "cr_interim", "addendum", "bast"]
ROLES = ("pd_business", "delivery_manager", "account_manager")
CR_KINDS = ("cr_offer", "cr_interim", "addendum")


class Link(BaseModel):
    label: str = Field("", max_length=200)
    url: str = Field(min_length=1, max_length=1000)


class AskBody(BaseModel):
    kind: Kind
    question: str = Field("", max_length=4000)
    package: list[Link] = Field(default_factory=list, max_length=20)
    recipient: str = Field("", max_length=200)
    channel: Literal["email", "whatsapp", "meeting", "letter", ""] = "email"
    asked_at: datetime | None = None
    sla_days: int | None = Field(None, ge=1, le=30)
    move: bool = True  # UAT: the card goes to Waiting for client


def prepare(w: Work, body: AskBody, kind: str, change_id: int | None = None,
            at: datetime | None = None) -> tuple[PodAsk, str]:
    """(the row, the lines for the card), neither saved yet. `at`: when it was
    asked, unless the form says."""
    ctx, lang = w.ctx, w.lang
    if any(a.kind == kind and a.answer is None for a in w.records.asks):
        fail("asked_already", "the client still has this question", 409)
    since = board.counts_from(kind, w.card, w.records) if kind in ("g1", "uat") else None
    asked = w.after(body.asked_at or at, [since])
    w.counts(asked, since)
    sla = body.sla_days or ctx.sla
    package = [p.model_dump() for p in body.package if p.url.strip()]
    if kind == "g1" and not package:
        # The spec and the tests, as linked in the checklist.
        package = [{"label": words.name(lang, item), "url": row.evidence}
                   for item in ("spec", "tests")
                   if (row := w.records.checks.get(("g1", item))) is not None and row.done]
    if kind == "uat" and not package:
        fail("package", "link the UAT script: a UAT without a written one does not count")
    if kind == "bast" and not package:
        fail("package", "link the BAST that was sent")
    row = PodAsk(**w.keys(), project_slug=ctx.slug, story_ref=w.card["ref"], kind=kind,
                 question=body.question.strip(), package=package, change_id=change_id,
                 asked_at=asked, asked_by=w.who, recipient=body.recipient.strip(),
                 channel=body.channel, sla_days=sla, counts={}, evidence=[])
    due = ctx.rules.calendar.due(asked, sla)
    text = words.join(
        words.line(lang, "asked", kind=words.name(lang, f"ask_{kind}"), recipient=row.recipient),
        words.line(lang, "due", day=words.day(lang, due, weekday=True), sla=sla),
        *(f"- {p['label']}: {p['url']}" if p["label"] else f"- {p['url']}" for p in package))
    return row, text


def ask(w: Work, body: AskBody) -> PodAsk:
    if not w.ctx.may(*ROLES):
        fail("role", "PD Business talks to the client", 403, roles=list(ROLES))
    change = w.records.change if body.kind in CR_KINDS else None
    if body.kind in CR_KINDS:
        from .crs import may_ask

        may_ask(w, change, body.kind)
    if body.kind == "g1" and "g1" not in w.passed:
        fail("gate_order", "G1 is not recorded yet", 409, gate="g1")
    if body.kind == "uat" and w.stage not in ("building", "review", "client"):
        fail("stage", "a UAT is about something that was built", 409)
    row, text = prepare(w, body, body.kind, change.id if change else None)
    move = {}
    if body.kind == "uat" and body.move and w.stage in ("building", "review"):
        move = {"stage": "client"}
        text = words.join(text, words.line(w.lang, "clock_stops"))
    w.change(from_stage=w.stage, comment=text, **move)
    w.db.add(row)
    w.db.commit()
    if change is not None:
        from .crs import asked

        asked(w, change, body.kind)
    w.audit("pod_ask", {"kind": row.kind, "recipient": row.recipient, "sla_days": row.sla_days})
    w.reload()
    return row


def remind(w: Work, row: PodAsk, escalate: bool = False) -> None:
    """Somebody reminded the client, or passed it on to the account manager."""
    if not w.ctx.may(*ROLES):
        fail("role", "PD Business talks to the client", 403, roles=list(ROLES))
    if row.answer is not None:
        fail("answered", "the client has answered already", 409)
    due = w.ctx.rules.calendar.due(parse(row.asked_at), row.sla_days)
    text = words.line(w.lang, "escalated" if escalate else "reminded",
                      kind=words.name(w.lang, f"ask_{row.kind}"),
                      asked=w.day(parse(row.asked_at)), due=words.day(w.lang, due))
    am = w.ctx.person("account_manager")
    if escalate and am is not None:
        text = f"@{am['username']} {text}"
    w.change(comment=text)
    if escalate:
        row.escalated_at = w.ctx.now
    else:
        row.reminded_at = w.ctx.now
    w.db.commit()
    w.audit("pod_remind", {"ask": row.id, "kind": row.kind, "escalated": escalate})


class AnswerBody(BaseModel):
    answer: Literal["approved", "approved_with_notes", "rejected", "postponed", "withdrawn"]
    answered_at: datetime | None = None
    signer: str = Field("", max_length=200)
    position: str = Field("", max_length=200)
    method: str = Field("", max_length=20)
    notes: str = Field("", max_length=4000)
    passed: int | None = Field(None, ge=0, le=9999)
    failed: int | None = Field(None, ge=0, le=9999)
    undecided: int | None = Field(None, ge=0, le=9999)
    links: list[str] = Field(default_factory=list, max_length=10)
    move: bool = True
    number: str = Field("", max_length=100)  # the addendum's, when that was signed


def answer(w: Work, row: PodAsk, body: AnswerBody, files: list[tuple[str, bytes, str]],
           settings: Settings) -> PodAsk:
    """Records what the client decided. The card changes in one request and
    the records in one commit, so a step that fails can simply be repeated."""
    ctx, lang, cal = w.ctx, w.lang, w.ctx.rules.calendar
    if not ctx.may(*ROLES):
        fail("role", "PD Business records the client's answer", 403, roles=list(ROLES))
    if row.answer is not None:
        fail("answered", "this question has an answer; ask again if it changed", 409)
    at, asked = w.when(body.answered_at), parse(row.asked_at)
    if at < asked and cal.today(at) == cal.today(asked):
        at = asked  # a date without a time, on the day it was asked
    linked = evidence.links(body.links)
    given = asks.Answer(answer=body.answer, answered_at=at, signer=body.signer,
                        position=body.position, method=body.method,
                        evidence=tuple(linked) + tuple(f[0] for f in files), notes=body.notes,
                        passed=body.passed, failed=body.failed, undecided=body.undecided)
    try:
        asks.check_answer(row.kind, given, asked_at=asked, now=ctx.now, internal=ctx.internal,
                          signatories=ctx.signatories, our_names=ctx.our_names())
    except asks.AskError as e:
        fail(e.code, str(e))
    if row.kind == "addendum" and body.answer == "approved" and not body.number.strip():
        fail("number", "which addendum was signed? Enter its number")

    kind, notes = words.name(lang, f"ask_{row.kind}"), body.notes.strip()
    effect = None
    if row.kind in CR_KINDS and w.records.change is not None:
        from . import crs

        effect = crs.effect(w, w.records.change, row.kind, body.answer, at, body.number.strip())
    proof = linked
    if files:
        # A signed offer holds the price, and every member opens attachments.
        proof = evidence.save(ctx, settings, w.card["id"], files, kind,
                              attach=row.kind not in CR_KINDS) + linked
    if body.answer == "withdrawn":
        text = words.line(lang, "withdrawn", kind=kind, text=notes)
    else:
        signer = ", ".join(x for x in (body.signer.strip(), body.position.strip()) if x)
        text = words.join(
            words.line(lang, "answered", kind=kind, answer=words.name(lang, body.answer),
                       signer=signer, day=w.day(at), method=words.name(lang, body.method)),
            words.line(lang, "counts", passed=body.passed, failed=body.failed,
                       undecided=body.undecided or 0) if row.kind == "uat" else "",
            words.line(lang, "notes", text=notes) if notes else "",
            words.line(lang, "evidence", names=", ".join(e["url"] or e["name"] for e in proof)),
            words.line(lang, "late") if asks.recorded_late(at, ctx.now, cal) else "")
    move = _where_to(w, row, body) if body.move else {}
    if move.get("stage") == "ready":
        text = words.join(text, words.line(lang, "signed_ready"))
    if effect is not None:
        move, text = effect.card, words.join(text, *effect.lines)
    w.change(from_stage=w.stage, comment=text, **move)

    row.answer, row.answered_at = body.answer, at
    row.signer, row.position = body.signer.strip(), body.position.strip()
    row.method, row.evidence, row.notes = body.method, proof, notes
    counts: dict = {}
    if row.kind == "uat" and body.answer != "withdrawn":
        counts = {"passed": body.passed, "failed": body.failed, "undecided": body.undecided or 0}
    if body.answer == "approved_with_notes":
        counts["open_notes"] = True
    row.counts = counts
    row.recorded_by, row.recorded_at = w.who, ctx.now
    if row.kind == "g1" and body.answer in ("rejected", "postponed"):
        # The direction is open again: the pod takes it through G1 once more.
        w.db.add(PodGate(**w.keys(), project_slug=ctx.slug, story_ref=w.card["ref"], gate="g1",
                         outcome="return", decided_at=at, recorded_at=ctx.now,
                         recorded_by_id=ctx.user.id, recorded_by=w.who, on_behalf=row.signer,
                         notes=notes, open_items=[],
                         data={"by_client": True}))
    if effect is not None:
        crs.settle(w, w.records.change, effect, row)
    w.db.commit()
    w.audit("pod_answer", {"ask": row.id, "kind": row.kind, "answer": row.answer,
                           "signer": row.signer, "method": row.method,
                           "evidence": [e["sha256"] or e["url"] for e in proof]})
    w.reload()
    return row


def _where_to(w: Work, row: PodAsk, body: AnswerBody) -> dict:
    if row.kind == "g1" and body.answer == "approved" and w.stage == "shaping":
        return {"stage": "ready"}
    if row.kind == "uat" and body.answer == "rejected" and w.stage == "client":
        return {"stage": "building"}
    return {}


def close_notes(w: Work, row: PodAsk, text: str) -> None:
    """The notes of an "approved with notes" are dealt with."""
    if not w.ctx.may("pd_business", "pd_technical", "delivery_manager"):
        fail("role", "the pod closes the notes", 403, roles=["pd_business"])
    if not (row.counts or {}).get("open_notes"):
        fail("no_notes", "there are no open notes", 409)
    if not text.strip():
        fail("notes", "say what was done about the notes")
    comment = words.line(w.lang, "notes_closed", kind=words.name(w.lang, f"ask_{row.kind}"),
                         text=text.strip())
    move = {}
    if row.kind == "g1" and w.stage == "shaping":
        move = {"stage": "ready"}
        comment = words.join(comment, words.line(w.lang, "signed_ready"))
    w.change(from_stage=w.stage, comment=comment, **move)
    row.counts = {**row.counts, "open_notes": False, "closed_by": w.who,
                  "closed_at": w.ctx.now.isoformat(), "closed_with": text.strip()}
    w.db.commit()
    w.audit("pod_notes_closed", {"ask": row.id, "kind": row.kind})
    w.reload()
