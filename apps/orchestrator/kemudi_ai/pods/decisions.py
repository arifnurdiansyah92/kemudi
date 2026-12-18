"""The four gates, the checklist, the contract label and the early warning:
one function for each thing a person does.

Every decision goes to the card first, in one request (column, lane, fields
and a comment), and is kept here after that. If keeping it failed, the board
would say "gate not recorded" instead of losing a move.
"""

import logging
from datetime import date, datetime, timedelta
from typing import Any, Literal

from fastapi import HTTPException
from pydantic import BaseModel, Field

from ..cr_check import decide as decide_check
from ..store import CrCheck, PodAsk, PodCheck, PodGate, PodLabel, PodProgress
from . import asking, board, clock, gates, labels, words
from .clock import parse
from .gates import GATES, PASSES
from .work import Work, fail

log = logging.getLogger(__name__)

CIRCUIT_BREAKER = "circuit-breaker"
# Questions to the client that fall away with the direction they were about.
MOOT: dict[str, tuple[str, ...]] = {
    "reshape": ("g1", "uat"), "stop": ("clarification", "g1", "uat"),
    "reject": ("clarification", "g1", "uat")}

# What each gate may write into the bet card. The gates write the dates.
GATE_FIELDS: dict[str, set[str]] = {
    "g0": {"problem", "outcome", "outcome_from", "outcome_to", "outcome_source", "out_of_scope",
           "rabbit_holes", "appetite", "service_class", "risk_tier", "data_class", "ai_budget"},
    "g1": {"data_class", "risk_tier", "out_of_scope", "rabbit_holes", "ai_budget"},
    "g2": set(),
    "g3": set(),
}
# The bet as it stood, kept with every decision.
BET_FIELDS = ("appetite", "service_class", "risk_tier", "data_class", "outcome", "outcome_from",
              "outcome_to", "outcome_source", "contract_label", "clause", "ai_budget")
# What a new bet for the rest takes along from the one that was split.
SPLIT_FIELDS = ("problem", "outcome", "outcome_source", "service_class", "risk_tier",
                "contract_label", "clause", "requested_by", "source", "received")


class Result(BaseModel):
    """What G3 writes down."""

    result: str = Field("", max_length=2000)
    lesson: str = Field("", max_length=2000)  # the written change, or "tidak ada"
    failed: bool = False  # the release needed a fix or a rollback
    incidents: int | None = Field(None, ge=0, le=999)
    ai_spend: int | None = Field(None, ge=0)
    went_well: str = Field("", max_length=2000)
    went_badly: str = Field("", max_length=2000)


class Split(BaseModel):
    subject: str = Field(min_length=3, max_length=500)


class GateBody(BaseModel):
    gate: Literal["g0", "g1", "g2", "g3"]
    outcome: str = Field(max_length=12)
    decided_at: datetime | None = None
    notes: str = Field("", max_length=4000)
    open_reason: str = Field("", max_length=1000)
    fields: dict[str, Any] = Field(default_factory=dict)
    pod: int | None = None
    pull: bool = True  # G0: into Shaping now, or wait in Intake
    override: str = Field("", max_length=1000)  # why the pod goes over its limit
    released: bool = False  # G2: it is live already
    ask: asking.AskBody | None = None  # G1: what the client is asked to sign
    result: Result | None = None  # G3
    split: Split | None = None


class _Plan:
    """What a decision will do to the card, collected before anything is
    written."""

    def __init__(self, fields: dict):
        self.fields = fields
        self.move: dict[str, Any] = {}
        self.data: dict[str, Any] = {}
        self.lines: list[str] = []


def decide(w: Work, body: GateBody) -> PodGate:
    ctx, gate, outcome = w.ctx, body.gate, body.outcome
    role, outcomes = GATES[gate]
    if outcome not in outcomes:
        fail("outcome", f"{gate.upper()} answers {', '.join(outcomes)}")
    if w.kind != "bet":
        fail("not_a_bet", "an Expedite and small changes have no gates")
    # Only G0 names a pod (where the bet goes); the others belong to the card's.
    lane = (body.pod or w.lane) if gate == "g0" else w.lane
    may, owner = ctx.decider(role, lane)
    if not may:
        fail("role", f"{words.name('en', role)} decides {gate.upper()}", 403, roles=[role])
    _check_order(w, gate, outcome)
    at = w.after(body.decided_at, [parse(g.decided_at) for g in w.records.gates])
    if gate != "g0":
        w.counts(at, board.restarted(w.records))
    notes = body.notes.strip()
    unknown = set(body.fields) - GATE_FIELDS[gate]
    if unknown:
        fail("fields", f"{gate.upper()} does not set {', '.join(sorted(unknown))}")

    result = body.result or Result()
    found = gates.items(gate, w.facts(body.fields, result.model_dump()))
    still_open = _complete(found, outcome, gate, body.open_reason.strip(), notes)

    plan = _Plan(dict(body.fields))
    {"g0": _g0, "g1": _g1, "g2": _g2, "g3": _g3}[gate](w, body, plan, at, lane)
    ask_row = None
    if gate == "g1" and outcome == "pass":
        # Written down later, the client was still asked that day.
        ask_row, text = asking.prepare(w, body.ask or asking.AskBody(kind="g1"), "g1", at=at)
        plan.lines.append("\n" + text)
    if plan.move.get("stage") == w.stage:
        plan.move.pop("stage")
    if outcome in PASSES[gate] and "stage" not in plan.move and _past(w.stage, gate):
        plan.lines.append(words.line(w.lang, "late_record"))
    if body.override.strip():
        plan.move["kemudi_override"] = body.override.strip()
    gone = [a for a in w.records.asks if a.answer is None and a.kind in MOOT.get(outcome, ())]
    if gone:
        plan.lines.append(words.line(w.lang, "asks_gone", kinds=", ".join(
            words.name(w.lang, f"ask_{a.kind}") for a in gone)))
    if outcome == "split":
        _may_split(body)
        plan.move["tags_remove"] = [CIRCUIT_BREAKER]
    w.change(from_stage=w.stage, fields=plan.fields, **plan.move,
             comment=_comment(w, gate, outcome, owner, at, still_open, notes, plan.lines))
    if outcome == "split":
        _split(w, body, plan)

    row = PodGate(
        **w.keys(), project_slug=ctx.slug, story_ref=w.card["ref"], gate=gate, outcome=outcome,
        decided_at=at, recorded_at=ctx.now, recorded_by_id=ctx.user.id, recorded_by=w.who,
        on_behalf=owner,
        notes=notes, open_items=still_open,
        data={**{k: w.fields[k] for k in BET_FIELDS if w.fields.get(k)}, **plan.data,
              "pod": (ctx.pod(w.lane) or {}).get("name"),
              "checks": [{"item": i.key, "evidence": i.evidence, "by": i.by}
                         for i in found if i.kind == "tick" and i.ok]})
    w.db.add(row)
    if ask_row is not None:
        w.db.add(ask_row)
    for a in gone:
        a.answer, a.answered_at, a.notes = "withdrawn", ctx.now, notes
        a.recorded_by, a.recorded_at = w.who, ctx.now
    _clear_ticks(w, gate, outcome)
    w.db.commit()
    w.audit("pod_gate", {"gate": gate, "outcome": outcome, "on_behalf": owner,
                         "open": [i["key"] for i in still_open],
                         "override": body.override.strip()})
    w.reload()
    return row


def _check_order(w: Work, gate: str, outcome: str) -> None:
    """Gates are decided in order; the first one missing comes first."""
    passed = w.passed
    for earlier in gates.ORDER[:gates.ORDER.index(gate)]:
        if earlier not in passed:
            fail("gate_order", f"{earlier.upper()} is not recorded yet", 409, gate=earlier)
    if gate == "g0":
        waiting = w.stage in ("intake", None)
        again = outcome in ("reshape", "split", "stop")
        if again and waiting and "g0" not in passed:
            fail("outcome", "the bet has not started yet: pass, postpone or reject it")
        if outcome == "pass" and "g0" in passed:
            fail("already", "G0 passed already", 409)
        if outcome in ("postpone", "reject") and not waiting:
            fail("outcome", "the bet has started: reshape, split or stop it")
    elif gate in passed:
        fail("already", f"{gate.upper()} passed already", 409)
    if gate == "g3" and w.stage not in ("live", "reviewed"):
        fail("stage", "G3 looks at a bet that is live", 409)


def _complete(found: list[gates.Item], outcome: str, gate: str, reason: str,
              notes: str) -> list[dict]:
    """The items that are still open when it passes, each with the reason."""
    if outcome not in PASSES[gate]:
        if not notes:
            fail("notes", "write down the reason")
        return []
    if outcome == "split":
        return []
    missing = gates.blocking(found)
    if missing:
        fail("missing", "not complete yet: "
             + ", ".join(words.name("en", i.key) for i in missing),
             items=[{"key": i.key, "why": i.why} for i in missing])
    rest = gates.open_items(found)
    if rest and not reason:
        fail("open_reason", "say why it goes on without: "
             + ", ".join(words.name("en", i.key) for i in rest),
             items=[{"key": i.key, "why": i.why} for i in rest])
    return [{"key": i.key, "reason": reason} for i in rest]


def _past(stage: str | None, gate: str) -> bool:
    """Whether the card stands in or beyond the column this gate leads to."""
    target = {"g0": "shaping", "g1": "ready", "g2": "live", "g3": "reviewed"}[gate]
    return stage is not None and clock.RANK[stage] >= clock.RANK[target]


def _g0(w: Work, body: GateBody, plan: _Plan, at: datetime, lane: int | None) -> None:
    ctx, lang, outcome = w.ctx, w.lang, body.outcome
    if outcome in ("pass", "reshape") and lane is None:
        fail("pod", "choose a pod")
    if outcome in ("pass", "reshape", "split"):
        plan.fields["g0_date"] = w.iso_day(at)
        bet = {**w.fields, **plan.fields}
        plan.lines.append(words.line(
            lang, "bet", appetite=bet.get("appetite") or "-",
            service_class=bet.get("service_class") or "-",
            risk_tier=bet.get("risk_tier") or "-"))
    if outcome == "pass":
        plan.move["lane"] = lane
        pod = ctx.pod(lane)
        plan.lines.append(words.line(lang, "pod", pod=pod["name"] if pod else lane))
        if w.stage == "intake" and body.pull:
            plan.move["stage"] = "shaping"
        elif w.stage == "intake":
            plan.lines.append(words.line(lang, "waits"))
    elif outcome == "reshape":
        plan.move.update(stage="shaping", lane=lane, tags_remove=[CIRCUIT_BREAKER])
    elif outcome in ("reject", "stop"):
        plan.move["stage"] = "archived"
    elif outcome == "postpone":
        monday = next_monday(ctx.rules.calendar.local(at).date())
        plan.data["until"] = monday.isoformat()
        plan.lines.append("Bet review: " + words.day(lang, monday, weekday=True) + ".")


def next_monday(d: date) -> date:
    return d + timedelta(days=7 - d.weekday())


def _may_split(body: GateBody) -> None:
    if body.fields.get("appetite") not in clock.APPETITE_DAYS:
        fail("missing", "how much appetite does this part still get?",
             items=[{"key": "appetite", "why": "missing"}])
    if body.split is None:
        fail("split", "name the new bet for what is left")


def _split(w: Work, body: GateBody, plan: _Plan) -> None:
    """The finished part stays on this card with what appetite it needs to
    get out; the rest is a new bet that starts at G0. Made after this card
    took its change: refused there, a second try must not leave two."""
    ctx, ref = w.ctx, w.card["ref"]
    note = words.line(w.lang, "split_new", ref=ref)
    new = ctx.flow.create(
        project=ctx.id, subject=body.split.subject, stage="intake", description=note,
        fields={k: w.fields[k] for k in SPLIT_FIELDS if w.fields.get(k)}, comment=note)
    plan.data["split_into"] = new["ref"]
    try:
        w.change(comment=words.line(w.lang, "split_old", ref=new["ref"]))
    except HTTPException as e:  # both cards are right; only the pointer is missing
        log.warning("split of card %s: no comment with the new card: %s", ref, e.detail)
    old = w.records.label
    if old is not None:
        w.db.add(PodLabel(project_id=ctx.id, project_slug=ctx.slug, story_id=new["id"],
                          story_ref=new["ref"], label=old.label, clause=old.clause, reason=note,
                          client_reason=old.client_reason, by_id=ctx.user.id, by=w.who,
                          role="delivery_manager", at=ctx.now))


def _g1(w: Work, body: GateBody, plan: _Plan, at: datetime, lane: int | None) -> None:
    """The card stays in Shaping until the client has signed (asking.py)."""
    if body.outcome == "pass":
        plan.fields["g1_date"] = w.iso_day(at)


def _g2(w: Work, body: GateBody, plan: _Plan, at: datetime, lane: int | None) -> None:
    if body.outcome == "return":
        if w.stage in ("review", "client"):
            plan.move["stage"] = "building"
        return
    plan.fields["g2_date"] = w.iso_day(at)
    if body.released:
        review = g3_day(w, at)
        plan.data["released"] = True
        plan.fields["g3_date"] = review.isoformat()
        plan.move["stage"] = "live"
        plan.lines.append(words.line(w.lang, "released", day=w.day(at),
                                     g3=words.day(w.lang, review)))


def _g3(w: Work, body: GateBody, plan: _Plan, at: datetime, lane: int | None) -> None:
    result = body.result or Result()
    plan.fields["g3_date"] = w.iso_day(at)
    plan.move["stage"] = "reviewed"
    plan.data["result"] = result.model_dump()
    plan.lines += [words.line(w.lang, "result", text=result.result.strip()),
                   words.line(w.lang, "lesson", text=result.lesson.strip())]
    if result.failed:
        plan.lines.append(words.line(w.lang, "failed"))


def g3_day(w: Work, live: datetime) -> date:
    """Two weeks after the release, on a working day."""
    cal = w.ctx.rules.calendar
    return cal.next_workday(cal.today(live) + timedelta(days=14))


def _comment(w: Work, gate: str, outcome: str, owner: str, at: datetime,
             still_open: list[dict], notes: str, lines: list[str]) -> str:
    lang = w.lang
    by = (words.line(lang, "behalf", owner=owner, who=w.who) if owner
          else words.line(lang, "by", who=w.who)) + words.line(lang, "on", day=w.day(at))
    out = [f"**{words.name(lang, gate)}: {words.name(lang, outcome)}.** {by}.", *lines]
    if still_open:
        names = ", ".join(words.name(lang, i["key"]) for i in still_open)
        out.append(words.sentences(words.line(lang, "open", items=names),
                                   words.line(lang, "reason", text=still_open[0]["reason"])))
    if notes:
        out.append(words.line(lang, "notes", text=notes))
    return "\n".join(out)


def _clear_ticks(w: Work, gate: str, outcome: str) -> None:
    """What has to be shown again after a bet was sent back."""
    gone: set[tuple[str, str]] = set()
    if outcome == "reshape":
        gone = {k for k in w.records.checks if k[0] in ("g1", "g2")}
    elif gate == "g1" and outcome == "return":
        gone = {("g1", "anchor_read")}
    elif gate == "g2" and outcome == "return":
        gone = {("g2", "ci"), ("g2", "review")}
    for key in gone & set(w.records.checks):
        w.db.delete(w.records.checks[key])


# --- the release -------------------------------------------------------------------


def release(w: Work, given: datetime | None) -> None:
    """The day the bet went live, after G2 passed."""
    if not w.ctx.may("pd_technical", "delivery_manager"):
        fail("role", "PD Technical releases", 403, roles=["pd_technical"])
    if w.stage in ("live", "reviewed", "archived"):
        fail("released", "this card is live already", 409, stage=w.stage)
    if w.kind == "bet" and "g2" not in w.passed:
        fail("gate_order", "G2 is not recorded yet", 409, gate="g2")
    at = w.when(given)
    if w.kind == "bet":
        review = g3_day(w, at)
        w.change(from_stage=w.stage, stage="live", fields={"g3_date": review.isoformat()},
                 comment=words.line(w.lang, "released", day=w.day(at),
                                    g3=words.day(w.lang, review)))
    else:
        w.change(from_stage=w.stage, stage="live")
    w.audit("pod_release", {"at": at.isoformat()})


# --- the checklist --------------------------------------------------------------------


class TickBody(BaseModel):
    done: bool = True
    evidence: str = Field("", max_length=2000)


def tick(w: Work, gate: str, item: str, body: TickBody) -> PodCheck:
    ctx = w.ctx
    known = {key for key, _ in gates.TICKS.get(gate, ())}
    if gate == "g1":
        known.add("data_permission")
    if item not in known:
        fail("item", f"{gate} has no item {item!r}")
    pod = ("pd_business", "pd_technical", "tech_anchor", "delivery_manager")
    if not ctx.may(*pod):
        fail("role", "the pod fills in the checklist", 403, roles=list(pod))
    evidence = " ".join(body.evidence.split())
    if body.done and gates.anchor_only(item, w.fields) and not ctx.may("tech_anchor"):
        # Without the Tech Anchor the Delivery Manager names a stand-in.
        if not ctx.has("delivery_manager"):
            fail("role", "the Tech Anchor does this", 403, roles=["tech_anchor"])
        if not evidence:
            fail("stand_in", "name who stood in for the Tech Anchor")
    if body.done and item in gates.NEEDS_EVIDENCE and not evidence:
        fail("evidence", "add a link or a line that shows it")
    row = w.records.checks.get((gate, item))
    if row is None:
        row = PodCheck(**w.keys(), gate=gate, item=item)
        w.db.add(row)
    row.done, row.evidence = body.done, evidence
    row.anchor = body.done and (gates.anchor_only(item, w.fields) or ctx.may("tech_anchor"))
    row.by_id, row.by, row.at = ctx.user.id, w.who, ctx.now
    w.db.commit()
    w.records.checks[(gate, item)] = row
    return row


class ProgressBody(BaseModel):
    passed: int = Field(ge=0, le=9999)
    total: int = Field(ge=1, le=9999)


def progress(w: Work, body: ProgressBody) -> PodProgress:
    if not w.ctx.may("pd_technical", "pd_business", "delivery_manager"):
        fail("role", "the pod counts its tests", 403, roles=["pd_technical"])
    if body.passed > body.total:
        fail("count", "more tests pass than there are")
    row = PodProgress(**w.keys(), passed=body.passed, total=body.total, by=w.who, at=w.ctx.now)
    w.db.add(row)
    w.db.commit()
    w.records.progress = row
    return row


def warn(w: Work, note: str) -> None:
    """Tells the Delivery Manager, on the card."""
    dm = w.ctx.person("delivery_manager")
    if dm is None:
        fail("no_dm", "the cluster has no Delivery Manager")
    ticker = board.appetite(w.card, w.records, w.ctx.rules, w.ctx.now)
    p = w.records.progress
    tests = (words.line(w.lang, "warn_tests", passed=p.passed, total=p.total) if p is not None
             else words.line(w.lang, "warn_no_tests"))
    w.change(comment=words.join(
        words.line(w.lang, "warn", username=dm["username"], used=ticker.used,
                   total=ticker.total or "-", tests=tests), note.strip()))
    w.audit("pod_warn", {"used": ticker.used, "total": ticker.total})


# --- the contract label ---------------------------------------------------------------


class LabelBody(BaseModel):
    label: str = Field(max_length=25)
    clause: str = Field("", max_length=300)
    reason: str = Field("", max_length=2000)  # for us
    client_reason: str = Field("", max_length=2000)  # may go into the annex


def set_label(w: Work, body: LabelBody) -> PodLabel:
    """A person's label. After G0 only the Delivery Manager changes it
    (they settle it when PD Business and AM read a clause
    differently)."""
    from . import crs  # crs builds on this module

    ctx, lang = w.ctx, w.lang
    roles = ("delivery_manager",) if "g0" in w.passed else ("pd_business", "delivery_manager")
    if not ctx.may(*roles):
        fail("role", "PD Business labels a request; after G0 the Delivery Manager does", 403,
             roles=list(roles))
    try:
        clause = labels.check(body.label, body.clause, internal=ctx.internal,
                              service_class=w.fields.get("service_class") or "")
    except labels.LabelError as e:
        fail(e.code, str(e))
    reason = body.reason.strip()
    if body.label == "in_baseline" and not reason and after_signoff(w):
        fail("after_signoff", "this came up after the client signed off its bet, so it counts as "
                              "a CR candidate: name the acceptance test that fails, or the "
                              "clause that covers it")
    change, card_changes, note = crs.follow_label(w, body.label)
    w.change(
        fields={"contract_label": labels.FIELD_VALUE[body.label], "clause": clause or None},
        comment=words.sentences(
            words.line(lang, "label", label=words.name(lang, body.label),
                       clause=words.line(lang, "clause", clause=clause) if clause else ""),
            words.line(lang, "reason", text=reason) if reason else "", note),
        **card_changes)
    check = (w.db.query(CrCheck)
             .filter_by(project_slug=ctx.slug, ticket_kind="userstory", ticket_ref=w.card["ref"])
             .order_by(CrCheck.id.desc()).first())
    row = PodLabel(**w.keys(), project_slug=ctx.slug, story_ref=w.card["ref"], label=body.label,
                   clause=clause, reason=reason, client_reason=body.client_reason.strip(),
                   check_id=check.id if check else None, by_id=ctx.user.id, by=w.who,
                   role="delivery_manager" if ctx.has("delivery_manager") else
                   "pd_business" if ctx.has("pd_business") else "admin", at=ctx.now)
    w.db.add(row)
    if change is not None:
        w.db.add(change)
    if check is not None and body.label != "no_contract":
        # The label is also the verdict on what the AI suggested.
        agree = check.label == body.label
        decide_check(check, "agree" if agree else "disagree", None if agree else body.label,
                     reason, f"{ctx.user.username} ({ctx.user.id})")
    w.db.commit()
    w.audit("pod_label", {"label": body.label, "clause": clause, "reason": reason})
    w.reload()
    return row


def after_signoff(w: Work) -> bool:
    """Whether the request came up in a bet whose direction the client had
    signed by the day it arrived."""
    request = w.records.request
    if request is None or request.related_ref is None:
        return False
    signed = (w.db.query(PodAsk)
              .filter_by(project_id=w.ctx.id, story_ref=request.related_ref, kind="g1")
              .filter(PodAsk.answer.in_(("approved", "approved_with_notes"))).all())
    days = [w.iso_day(parse(a.answered_at)) for a in signed]
    return bool(days) and min(days) <= (request.received_on or w.iso_day(w.ctx.now))
