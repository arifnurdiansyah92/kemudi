"""Change requests on a card: opened by the label, held until the
client agrees in writing, closed by a signed addendum.

The card shows what happened and never what it costs: every project member
reads comments. Money is in the estimate, for the people who make the price.
"""

from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field
from sqlalchemy import func

from ..store import Contract, PodAsk, PodChange, PodLabel
from . import changes, labels, words
from .board import CR_HOLD
from .clock import parse
from .flow import Ctx
from .records import iso
from .work import Work, fail

BEFORE_OFFER = ("recorded", "estimating", "deciding", "postponed")


def code(change: PodChange) -> str:
    return f"CR-{change.number:03d}"


def _set_state(change: PodChange, state: str, now: datetime) -> None:
    if change.state != state:
        change.state, change.state_since = state, now
    change.updated_at = now


def _held(w: Work) -> bool:
    """Whether the card is blocked by its CR (and not by something else)."""
    return bool(w.card.get("blocked")) and str(w.card.get("blocked_note") or "").startswith(
        CR_HOLD)


def _release(w: Work) -> dict:
    return {"blocked": False} if _held(w) else {}


def _dropped(w: Work) -> dict:
    """A CR nobody wants: the card is not held for it any more, and a request
    that never started is filed."""
    return _release(w) | ({"stage": "archived"} if w.stage == "intake" else {})


def follow_label(w: Work, label: str) -> tuple[PodChange | None, dict, str]:
    """What a new label does to the card's CR: (the CR to save, changes to the
    card, a line for the comment)."""
    change = w.records.change
    active = change is not None and change.state not in changes.CLOSED
    if label == "cr_candidate":
        if not active:
            last = (w.db.query(func.max(PodChange.number)).filter_by(project_id=w.ctx.id)
                    .scalar() or 0)
            change = PodChange(**w.keys(), project_slug=w.ctx.slug, story_ref=w.card["ref"],
                               number=last + 1, title=w.card["subject"], state="recorded",
                               state_since=w.ctx.now, created_by=w.who, created_at=w.ctx.now,
                               estimate={}, versions=[], am_position={}, decisions=[],
                               addendum={})
        if w.card.get("blocked") and not _held(w):
            return change, {}, ""  # blocked by something else already
        return (change, {"blocked": True, "blocked_note": CR_HOLD + code(change)[3:]},
                "" if active else words.line(w.lang, "cr_held", cr=code(change)))
    if not active:
        return None, _release(w), ""
    if change.state not in BEFORE_OFFER:
        fail("cr_offered", f"the client has an offer for {code(change)}: withdraw it first", 409)
    _set_state(change, "withdrawn", w.ctx.now)
    return change, _release(w), words.line(w.lang, "cr_gone", cr=code(change))


# --- the estimate ------------------------------------------------------------------


class EstimateBody(BaseModel):
    lines: list[dict] = Field(default_factory=list, max_length=40)
    ai_idr: int | None = None
    buffer_pct: int | None = None
    note: str = Field("", max_length=2000)
    schedule_effect: str = Field("", max_length=4000)
    scope_in: str = Field("", max_length=4000)
    scope_out: str = Field("", max_length=4000)
    submit: bool = False


def _change(w: Work) -> PodChange:
    if w.records.change is None:
        fail("no_change", "this card has no change request", 404)
    return w.records.change


def save_estimate(w: Work, body: EstimateBody) -> PodChange:
    change = _change(w)
    roles = ("pd_business", "pd_technical", "delivery_manager")
    if not w.ctx.may(*roles):
        fail("role", "the pod estimates", 403, roles=list(roles))
    if change.state not in ("recorded", "estimating", "deciding"):
        fail("state", f"{code(change)} is past its estimate", 409, state=change.state)
    try:
        estimate = changes.clean_estimate(
            {"lines": body.lines, "ai_idr": body.ai_idr, "buffer_pct": body.buffer_pct,
             "note": body.note}, tier=int(w.fields.get("risk_tier") or 2),
            man_month=w.ctx.terms.get("type") == "man_month")
    except changes.ChangeError as e:
        fail(e.code, str(e))
    if body.submit:
        missing = [k for k, v in (("lines", estimate["lines"]),
                                  ("scope_in", body.scope_in.strip()),
                                  ("schedule_effect", body.schedule_effect.strip())) if not v]
        if missing:
            fail("missing", "not complete yet: " + ", ".join(missing),
                 items=[{"key": k, "why": "missing"} for k in missing])
    change.estimate = estimate
    change.schedule_effect = body.schedule_effect.strip()
    change.scope_in, change.scope_out = body.scope_in.strip(), body.scope_out.strip()
    if body.submit:
        w.change(comment=words.line(w.lang, "cr_submitted", cr=code(change), who=w.who))
        change.am_position = {}
    _set_state(change, "deciding" if body.submit else "estimating", w.ctx.now)
    if body.submit:
        change.state_since = w.ctx.now  # the account manager reads the new numbers first
    w.db.commit()
    w.audit("pod_cr_estimate", {"cr": code(change), "submit": body.submit})
    return change


# --- the decision --------------------------------------------------------------------


class PositionBody(BaseModel):
    position: Literal["agree", "object"]
    note: str = Field("", max_length=2000)


def set_position(w: Work, body: PositionBody) -> PodChange:
    """The account manager's view, before the Delivery Manager decides."""
    change = _change(w)
    if not w.ctx.may("account_manager"):
        fail("role", "this is the account manager's", 403, roles=["account_manager"])
    if change.state != "deciding":
        fail("state", f"{code(change)} is not waiting for a decision", 409, state=change.state)
    if body.position == "object" and not body.note.strip():
        fail("notes", "say what you object to")
    change.am_position = {"position": body.position, "note": body.note.strip(), "by": w.who,
                          "at": w.ctx.now.isoformat()}
    change.updated_at = w.ctx.now
    w.db.commit()
    w.audit("pod_cr_position", {"cr": code(change), "position": body.position})
    return change


class DecisionBody(BaseModel):
    outcome: Literal["accept", "negotiate", "postpone", "reject", "free"]
    reason: str = Field("", max_length=2000)
    until: date | None = None
    pmo_ref: str = Field("", max_length=200)


def decide(w: Work, body: DecisionBody) -> PodChange:
    """The Delivery Manager decides, with the account manager."""
    ctx, change, reason = w.ctx, _change(w), body.reason.strip()
    if not ctx.may("delivery_manager"):
        fail("role", "the Delivery Manager decides a CR", 403, roles=["delivery_manager"])
    if change.state != "deciding":
        fail("state", f"{code(change)} is not waiting for a decision", 409, state=change.state)
    if not reason:
        fail("notes", "write down the reason")
    if not change.am_position and ctx.person("account_manager") is not None:
        waited = ctx.rules.calendar.days(parse(change.state_since), ctx.now)
        if waited < 2 and not ctx.has("account_manager"):
            fail("am_first", "the account manager has not answered yet; after 2 working days "
                             "you decide without them", 409)
        if not ctx.has("account_manager"):
            change.am_position = {"position": "silent", "note": "", "by": "",
                                  "at": ctx.now.isoformat()}
    total = changes.totals(change.estimate)["total_idr"]
    share = None
    if body.outcome == "accept":
        share = changes.share_of_contract(ctx.terms.get("value_idr"),
                                          [*_agreed_amounts(w, change), total])
        over = share is not None and share > changes.CAP
        if over and ctx.terms.get("buyer") == "government" and not body.pmo_ref.strip():
            fail("pmo", f"with this CR the contract changes by {share:.1%}, over the 10% limit: "
                        "name the PMO's decision", share=share)
    move: dict = {}
    if body.outcome == "accept":
        change.versions = [*(change.versions or []), {
            "number": len(change.versions or []) + 1, "estimate": change.estimate,
            "totals": changes.totals(change.estimate), "scope_in": change.scope_in,
            "scope_out": change.scope_out, "schedule_effect": change.schedule_effect,
            "at": ctx.now.isoformat(), "by": w.who}]
        state = "offered"
    elif body.outcome == "negotiate":
        state = "estimating"
    elif body.outcome == "postpone":
        state = "postponed"
    elif body.outcome == "reject":
        state, move = "rejected", _dropped(w)
    else:
        state, move = "free", _release(w)
    w.change(from_stage=w.stage, **move, comment=words.join(
        words.line(w.lang, "cr_decided", cr=code(change),
                   outcome=words.name(w.lang, f"cr_{body.outcome}"), who=w.who),
        words.line(w.lang, "reason", text=reason)))
    change.decisions = [*(change.decisions or []), {
        "outcome": body.outcome, "reason": reason, "by": w.who, "at": ctx.now.isoformat(),
        "until": body.until.isoformat() if body.until else None,
        "pmo_ref": body.pmo_ref.strip(), "version": len(change.versions or [])}]
    _set_state(change, state, ctx.now)
    w.db.commit()
    w.audit("pod_cr_decision", {"cr": code(change), "outcome": body.outcome, "reason": reason,
                                "pmo_ref": body.pmo_ref.strip()})
    return change


def reopen(w: Work) -> PodChange:
    """A postponed CR goes back to the pod for a fresh estimate."""
    change = _change(w)
    if not w.ctx.may("delivery_manager", "pd_business"):
        fail("role", "the Delivery Manager reopens a CR", 403, roles=["delivery_manager"])
    if change.state != "postponed":
        fail("state", f"{code(change)} is not postponed", 409, state=change.state)
    _set_state(change, "estimating", w.ctx.now)
    w.db.commit()
    w.audit("pod_cr_reopen", {"cr": code(change)})
    return change


def withdraw(w: Work, reason: str) -> PodChange:
    change = _change(w)
    if not w.ctx.may("delivery_manager"):
        fail("role", "the Delivery Manager withdraws a CR", 403, roles=["delivery_manager"])
    if change.state in changes.CLOSED:
        fail("state", f"{code(change)} is closed", 409, state=change.state)
    if not reason.strip():
        fail("notes", "write down the reason")
    # Nothing is waited for any more; what holds the bet back is its label.
    w.change(**_release(w), comment=words.join(
        words.line(w.lang, "cr_withdrawn", cr=code(change), who=w.who),
        words.line(w.lang, "reason", text=reason.strip())))
    for a in w.records.asks:
        if a.change_id == change.id and a.answer is None:
            a.answer, a.answered_at, a.notes = "withdrawn", w.ctx.now, reason.strip()
            a.recorded_by, a.recorded_at = w.who, w.ctx.now
    _set_state(change, "withdrawn", w.ctx.now)
    w.db.commit()
    w.audit("pod_cr_withdraw", {"cr": code(change), "reason": reason.strip()})
    return change


# --- the client's part ----------------------------------------------------------------


def may_ask(w: Work, change: PodChange | None, kind: str) -> None:
    allowed = {"cr_offer": ("offered",), "cr_interim": ("offered", "drafting", "signing"),
               "addendum": ("drafting", "signing")}[kind]
    if change is None:
        fail("no_change", "this card has no change request", 404)
    if change.state not in allowed:
        fail("state", f"{code(change)} is not that far", 409, state=change.state)
    if kind == "cr_interim" and w.ctx.terms.get("buyer") == "government":
        fail("government", "for a government contract work starts after the signed addendum, "
                           "not on an interim approval")


def asked(w: Work, change: PodChange, kind: str) -> None:
    _set_state(change, "signing" if kind == "addendum" else change.state, w.ctx.now)
    if kind == "cr_offer":
        change.state_since = w.ctx.now  # the client's time starts here
    w.db.commit()


@dataclass
class Effect:
    """What the client's answer does to the CR and its card."""

    state: str | None = None
    card: dict = field(default_factory=dict)
    lines: list[str] = field(default_factory=list)
    clause: str = ""  # of the signed addendum
    number: str = ""


def effect(w: Work, change: PodChange, kind: str, answer: str, at: datetime, number: str
           ) -> Effect:
    cal, lang = w.ctx.rules.calendar, w.lang
    if kind == "cr_offer":
        state = {"approved": "drafting", "approved_with_notes": "estimating",
                 "rejected": "rejected", "postponed": "postponed"}.get(answer)
        return Effect(state, _dropped(w) if state == "rejected" else {})
    if kind == "cr_interim" and answer == "approved":
        until = cal.add(cal.local(at).date(), changes.INTERIM_DAYS)
        return Effect(None, _release(w), [words.line(
            lang, "cr_interim_ok", cr=code(change), until=words.day(lang, until))])
    if kind == "addendum" and answer == "approved":
        clause = labels.clean_clause(f"Adendum {number}")
        return Effect("signed", {**_release(w), "fields": {
            "contract_label": labels.FIELD_VALUE["in_baseline"], "clause": clause}},
            [words.line(lang, "cr_signed", cr=code(change), clause=clause)], clause, number)
    # Not signed, whatever the reason: the addendum is written or sent again.
    return Effect("drafting") if kind == "addendum" else Effect()


def settle(w: Work, change: PodChange, effect: Effect, ask: PodAsk) -> None:
    """The records of an Effect; the caller commits them with the answer."""
    now = w.ctx.now
    if effect.state:
        _set_state(change, effect.state, now)
    if effect.state == "signed":
        change.addendum = {"number": effect.number, "date": iso(ask.answered_at),
                           "evidence": ask.evidence}
        w.db.add(PodLabel(
            **w.keys(), project_slug=w.ctx.slug, story_ref=w.card["ref"], label="in_baseline",
            clause=effect.clause, reason=code(change), by_id=w.ctx.user.id, by=w.who,
            role="delivery_manager", at=now))


# --- reading ----------------------------------------------------------------------------


def amount(change: PodChange) -> int:
    """What the CR costs the client: the offered version, else the estimate."""
    versions = change.versions or []
    totals = versions[-1]["totals"] if versions else changes.totals(change.estimate or {})
    return totals["total_idr"]


def _agreed_amounts(w: Work, but: PodChange) -> list[int]:
    rows = (w.db.query(PodChange).filter_by(project_id=w.ctx.id)
            .filter(PodChange.id != but.id,
                    PodChange.state.in_(("offered", "drafting", "signing", "signed"))).all())
    return [amount(r) for r in rows]


def out(ctx: Ctx, change: PodChange | None) -> dict | None:
    if change is None:
        return None
    cal, money = ctx.rules.calendar, ctx.sees_money
    due = changes.deadline(change.state, cal.local(parse(change.state_since)).date(), ctx.sla, cal)
    data = {
        "id": change.id, "number": change.number, "code": code(change), "title": change.title,
        "story_id": change.story_id, "story_ref": change.story_ref, "state": change.state,
        "state_since": iso(change.state_since), "due": iso(due),
        "late": due is not None and ctx.today > due,
        "schedule_effect": change.schedule_effect, "scope_in": change.scope_in,
        "scope_out": change.scope_out, "am_position": change.am_position,
        "decisions": change.decisions, "addendum": change.addendum,
        "versions": len(change.versions or []), "money": money,
    }
    if money:
        estimate = change.estimate or {}
        data |= {"estimate": estimate, "totals": changes.totals(estimate),
                 "client_lines": changes.client_lines(estimate), "amount_idr": amount(change)}
    return data


def overview(ctx: Ctx, db) -> dict:
    """Every CR of the project, and how much of the contract they change."""
    rows = (db.query(PodChange).filter_by(project_id=ctx.id)
            .order_by(PodChange.number.desc()).all())
    contract = db.query(Contract).filter_by(project_slug=ctx.slug).one_or_none()
    data: dict = {"changes": [out(ctx, r) for r in rows], "money": ctx.sees_money,
                  "terms": ctx.terms_shown, "lines": list(changes.LINES),
                  "buffer": changes.BUFFER}
    if ctx.sees_money:
        value = ctx.terms.get("value_idr")
        agreed = [amount(r) for r in rows if r.state in ("offered", "drafting", "signing",
                                                         "signed")]
        free = sum(amount(r) for r in rows if r.state == "free")
        data |= {"rates": ((contract.rate_card or {}).get("per_day") or {}) if contract else {},
                 "agreed_idr": sum(agreed), "free_idr": free,
                 "share": changes.share_of_contract(value, agreed),
                 "free_share": changes.share_of_contract(value, [free]),
                 "cap": changes.CAP, "free_warning": changes.FREE_WARNING}
    return data
