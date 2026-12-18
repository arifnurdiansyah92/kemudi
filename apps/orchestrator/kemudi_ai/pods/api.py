"""/pods/...: the pod workflow's decisions and numbers.

A project is named by its Taiga id, not its slug: a slug can be given out
again. Every route reads the project as the caller first (flow.project_ctx),
so somebody who cannot open it gets a 404.
"""

import re
from datetime import date, datetime, time
from typing import Any, Literal
from urllib.parse import quote
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, ValidationError, field_validator
from sqlalchemy.orm import Session

from ..auth import TaigaUser, current_user
from ..config import Settings, get_settings
from ..deps import actor, get_db
from ..store import (
    PodAsk,
    PodCluster,
    PodLabel,
    PodProject,
    PodSnapshot,
    PodTarget,
    PodTyped,
    record_decision,
)
from . import (
    annex,
    asking,
    asks,
    cluster,
    crs,
    decisions,
    evidence,
    gates,
    intake,
    notes,
    scorecard,
)
from . import settings as pod_settings
from .flow import Ctx, Flow, get_flow, project_ctx
from .records import ask_out, check_out, gate_out, iso, label_out, load, request_out
from .work import AHEAD, Work, fail, open_ask, open_card, rights, view

router = APIRouter(prefix="/pods", tags=["pods"])


def get_card(story_id: int, ctx: Ctx = Depends(project_ctx),
             db: Session = Depends(get_db)) -> Work:
    return open_card(ctx, db, story_id)


def _form(model: type[BaseModel], data: str):
    """A JSON field of a multipart form."""
    try:
        return model.model_validate_json(data)
    except ValidationError as e:
        raise HTTPException(422, e.errors(include_url=False, include_context=False)) from e


# --- the board ---------------------------------------------------------------------


@router.get("/projects/{project_id}/board")
def get_board(ctx: Ctx = Depends(project_ctx), db: Session = Depends(get_db)):
    """What the board adds to each card: clock, gate, label, signals."""
    cards = ctx.flow.cards(ctx.id)
    records = load(db, [ctx.id])
    return {"now": iso(ctx.now), "today": ctx.today.isoformat(), "load": cards["load"],
            "cards": {c["id"]: view(ctx, c, records[c["id"]]) for c in cards["cards"]}}


def _gates(w: Work) -> dict:
    """Every gate's checklist as it stands; the web shows the next one."""
    facts = w.facts()
    return {g: [{**i.out(), "at": iso(i.at), "anchor": gates.anchor_only(i.key, facts.fields)}
                for i in gates.items(g, facts)]
            for g in gates.ORDER}


def _detail(w: Work) -> dict:
    r, cal = w.records, w.ctx.rules.calendar
    labels = (w.db.query(PodLabel).filter_by(story_id=w.card["id"])
              .order_by(PodLabel.id.desc()).all())
    return {
        "card": w.card, "view": w.view(), "gates": _gates(w) if w.kind == "bet" else {},
        "outcomes": {g: outcomes for g, (_, outcomes) in gates.GATES.items()},
        # G1 asks for it once the form says "Client-confidential", which the
        # card does not know yet.
        "data_permission": {**(p := gates.permission(w.facts())).out(), "at": iso(p.at),
                            "anchor": False},
        "decisions": [gate_out(g) for g in reversed(r.gates)],
        "asks": [ask_out(a, cal) for a in reversed(r.asks)],
        "labels": [label_out(x) for x in labels], "request": request_out(r.request),
        "after_signoff": decisions.after_signoff(w), "change": crs.out(w.ctx, r.change),
        "rights": rights(w), "sla_days": w.ctx.sla, "internal": w.ctx.internal,
        "signatories": w.ctx.signatories,
    }


@router.get("/projects/{project_id}/cards/{story_id}")
def get_detail(w: Work = Depends(get_card)):
    return _detail(w)


# --- what people do with a card ---------------------------------------------------------


@router.post("/projects/{project_id}/cards/{story_id}/gate")
def post_gate(body: decisions.GateBody, w: Work = Depends(get_card)):
    decisions.decide(w, body)
    return _detail(w)


class ReleaseBody(BaseModel):
    at: datetime | None = None


@router.post("/projects/{project_id}/cards/{story_id}/release")
def post_release(body: ReleaseBody, w: Work = Depends(get_card)):
    decisions.release(w, body.at)
    return _detail(w)


@router.put("/projects/{project_id}/cards/{story_id}/checks/{gate}/{item}")
def put_check(gate: str, item: str, body: decisions.TickBody, w: Work = Depends(get_card)):
    return check_out(decisions.tick(w, gate, item, body))


@router.post("/projects/{project_id}/cards/{story_id}/progress")
def post_progress(body: decisions.ProgressBody, w: Work = Depends(get_card)):
    row = decisions.progress(w, body)
    return {"passed": row.passed, "total": row.total, "at": iso(row.at), "by": row.by}


class NoteBody(BaseModel):
    note: str = Field("", max_length=2000)


@router.post("/projects/{project_id}/cards/{story_id}/warn")
def post_warn(body: NoteBody, w: Work = Depends(get_card)):
    decisions.warn(w, body.note)
    return {"ok": True}


@router.put("/projects/{project_id}/cards/{story_id}/label")
def put_label(body: decisions.LabelBody, w: Work = Depends(get_card)):
    decisions.set_label(w, body)
    return _detail(w)


# --- the client -----------------------------------------------------------------------


@router.post("/projects/{project_id}/cards/{story_id}/asks")
def post_ask(body: asking.AskBody, w: Work = Depends(get_card)):
    asking.ask(w, body)
    return _detail(w)


def get_ask(ask_id: int, ctx: Ctx = Depends(project_ctx),
            db: Session = Depends(get_db)) -> tuple[Work, PodAsk]:
    return open_ask(ctx, db, ask_id)


class RemindBody(BaseModel):
    escalate: bool = False


@router.post("/projects/{project_id}/asks/{ask_id}/remind")
def post_remind(body: RemindBody, found: tuple[Work, PodAsk] = Depends(get_ask)):
    asking.remind(*found, escalate=body.escalate)
    return _detail(found[0])


@router.post("/projects/{project_id}/asks/{ask_id}/answer")
async def post_answer(data: str = Form(...), files: list[UploadFile] = File([]),
                      found: tuple[Work, PodAsk] = Depends(get_ask),
                      settings: Settings = Depends(get_settings)):
    from starlette.concurrency import run_in_threadpool

    body, kept = _form(asking.AnswerBody, data), await evidence.read(files)
    await run_in_threadpool(asking.answer, *found, body, kept, settings)
    return await run_in_threadpool(_detail, found[0])


@router.post("/projects/{project_id}/asks/{ask_id}/notes-closed")
def post_notes_closed(body: NoteBody, found: tuple[Work, PodAsk] = Depends(get_ask)):
    asking.close_notes(*found, body.note)
    return _detail(found[0])


@router.post("/projects/{project_id}/requests", status_code=201)
async def post_request(data: str = Form(...), files: list[UploadFile] = File([]),
                       ctx: Ctx = Depends(project_ctx), db: Session = Depends(get_db),
                       settings: Settings = Depends(get_settings)):
    from starlette.concurrency import run_in_threadpool

    body, kept = _form(intake.RequestBody, data), await evidence.read(files)
    return await run_in_threadpool(intake.create, ctx, db, body, kept, settings)


@router.get("/projects/{project_id}/evidence/{digest}")
def get_evidence(digest: str, name: str = "", ctx: Ctx = Depends(project_ctx),
                 settings: Settings = Depends(get_settings), db: Session = Depends(get_db)):
    """The kept copy of a file, also after somebody deleted the attachment."""
    path = evidence.stored(settings, ctx.id, digest)
    if path is None:
        raise HTTPException(404, "no such file")
    if not ctx.sees_money and _priced(db, ctx, digest):
        fail("role", "a signed offer holds the price", 403, roles=["delivery_manager"])
    return FileResponse(path, filename=evidence.clean_name(name or digest),
                        media_type="application/octet-stream",
                        headers={"X-Content-Type-Options": "nosniff"})


def _priced(db: Session, ctx: Ctx, digest: str) -> bool:
    """Whether a kept file came with an answer about a change request."""
    rows = db.query(PodAsk.evidence).filter(PodAsk.project_id == ctx.id,
                                            PodAsk.kind.in_(asking.CR_KINDS))
    return any(e.get("sha256") == digest for (kept,) in rows for e in kept or [])


# --- texts to copy ------------------------------------------------------------------------


@router.get("/projects/{project_id}/cards/{story_id}/text/{kind}")
def get_text(kind: str, w: Work = Depends(get_card)):
    return {"text": notes.text(w, kind)}


@router.get("/projects/{project_id}/cards/{story_id}/message/{kind}")
def get_message(kind: str, w: Work = Depends(get_card), db: Session = Depends(get_db)):
    ctx = w.ctx
    here = cluster.Cluster({**ctx.cluster, "projects": []}, None, ctx.rules, ctx.user, ctx.flow,
                           ctx.now)
    return {"text": notes.message(w, kind, here)}


# --- change requests ------------------------------------------------------------------------


@router.get("/projects/{project_id}/changes")
def get_changes(ctx: Ctx = Depends(project_ctx), db: Session = Depends(get_db)):
    return crs.overview(ctx, db)


@router.put("/projects/{project_id}/cards/{story_id}/change/estimate")
def put_estimate(body: crs.EstimateBody, w: Work = Depends(get_card)):
    return crs.out(w.ctx, crs.save_estimate(w, body))


@router.post("/projects/{project_id}/cards/{story_id}/change/position")
def post_position(body: crs.PositionBody, w: Work = Depends(get_card)):
    return crs.out(w.ctx, crs.set_position(w, body))


@router.post("/projects/{project_id}/cards/{story_id}/change/decision")
def post_decision(body: crs.DecisionBody, w: Work = Depends(get_card)):
    return crs.out(w.ctx, crs.decide(w, body))


@router.post("/projects/{project_id}/cards/{story_id}/change/reopen")
def post_reopen(w: Work = Depends(get_card)):
    return crs.out(w.ctx, crs.reopen(w))


@router.post("/projects/{project_id}/cards/{story_id}/change/withdraw")
def post_withdraw(body: NoteBody, w: Work = Depends(get_card)):
    return crs.out(w.ctx, crs.withdraw(w, body.note))


DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


@router.get("/projects/{project_id}/cards/{story_id}/change/annex")
def get_annex(w: Work = Depends(get_card)):
    ctx = w.ctx
    if not ctx.sees_money:
        fail("role", "the annex holds the price", 403, roles=["delivery_manager"])
    if w.records.change is None:
        fail("no_change", "this card has no change request", 404)
    body = annex.build(w, w.records.change)
    name = f"{ctx.slug}-{crs.code(w.records.change)}.docx"
    w.audit("pod_cr_annex", {"cr": crs.code(w.records.change)})
    return Response(body, media_type=DOCX, headers={
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"})


# --- the contract side of a project ----------------------------------------------------------


class Signatory(BaseModel):
    name: str = Field(min_length=2, max_length=200)
    position: str = Field("", max_length=200)
    email: str = Field("", max_length=200)
    may: list[Literal["g1", "uat", "cr", "bast"]] = Field(default_factory=list)


class Terms(BaseModel):
    type: Literal["lumpsum", "man_month", "mixed", ""] = ""
    buyer: Literal["government", "bumn", "private", ""] = ""
    value_idr: int | None = Field(None, ge=0)
    our_name: str = Field("", max_length=200)  # our company, as in the contract


class Permission(BaseModel):
    allowed: bool = False
    signer: str = Field("", max_length=200)
    date: str = Field("", max_length=10)
    evidence: str = Field("", max_length=1000)


class ContractBody(BaseModel):
    signatories: list[Signatory] | None = Field(None, max_length=30)
    terms: Terms | None = None
    ai_permission: Permission | None = None


def _contract_out(ctx: Ctx) -> dict:
    return {"signatories": ctx.signatories, "terms": ctx.terms_shown,
            "ai_permission": (ctx.row.ai_permission if ctx.row else None) or {"allowed": False},
            "ai_allowed": ctx.ai_allowed, "rights_for": list(asks.MAY),
            "may_edit": ctx.may("delivery_manager") or ctx.is_admin,
            "updated_by": ctx.row.updated_by if ctx.row else "",
            "updated_at": iso(ctx.row.updated_at) if ctx.row else None}


@router.get("/projects/{project_id}/contract")
def get_contract(ctx: Ctx = Depends(project_ctx)):
    return _contract_out(ctx)


@router.put("/projects/{project_id}/contract")
def put_contract(body: ContractBody, ctx: Ctx = Depends(project_ctx),
                 db: Session = Depends(get_db)):
    if not (ctx.may("delivery_manager") or ctx.is_admin):
        fail("role", "the Delivery Manager sets this", 403, roles=["delivery_manager"])
    row = ctx.row
    if row is None:
        row = PodProject(project_id=ctx.id, slug=ctx.slug, ai_permission={}, signatories=[],
                         terms={})
        db.add(row)
    changed = {}
    if body.signatories is not None:
        names = [s.name.strip().lower() for s in body.signatories]
        if len(set(names)) != len(names):
            fail("twice", "the same name is on the list twice")
        ours = ctx.our_names() & set(names)
        if ours and not ctx.internal:
            fail("our_side", f"{', '.join(sorted(ours))} is one of us, not the client")
        row.signatories = [{**s.model_dump(), "name": " ".join(s.name.split())}
                           for s in body.signatories]
        changed["signatories"] = len(names)
    if body.terms is not None:
        row.terms = body.terms.model_dump()
        changed["terms"] = row.terms
    if body.ai_permission is not None:
        given = body.ai_permission
        if given.allowed and not (given.signer.strip() and given.date and given.evidence.strip()):
            fail("ai_permission", "who gave the permission, when, and where is it?")
        row.ai_permission = {**given.model_dump(), "by": ctx.user.full_name or ctx.user.username,
                             "at": iso(ctx.now)}
        changed["ai_permission"] = given.model_dump()
    row.slug, row.updated_at = ctx.slug, ctx.now
    row.updated_by = ctx.user.full_name or ctx.user.username
    db.commit()
    record_decision(db, actor(ctx.user), "pod_contract", ctx.slug, changed)
    ctx.row = row
    return _contract_out(ctx)


# --- a cluster ------------------------------------------------------------------------------


def get_cluster(cluster_id: int, flow: Flow = Depends(get_flow),
                user: TaigaUser = Depends(current_user),
                db: Session = Depends(get_db)) -> cluster.Cluster:
    return cluster.find(db, flow, user, cluster_id)


def _editor(c: cluster.Cluster) -> None:
    if not c.may_edit:
        fail("role", "the cluster's Delivery Manager sets this", 403, roles=["delivery_manager"])


@router.get("/clusters/{cluster_id}/now")
def get_now(c: cluster.Cluster = Depends(get_cluster), db: Session = Depends(get_db)):
    return cluster.now_page(cluster.read(c, db))


@router.get("/clusters/{cluster_id}/handover/{pod_id}")
def get_handover(pod_id: int, lang: Literal["id", "en"] = "id",
                 c: cluster.Cluster = Depends(get_cluster), db: Session = Depends(get_db)):
    return cluster.handover(cluster.read(c, db), pod_id, lang)


class CalendarBody(BaseModel):
    tz: str = "Asia/Jakarta"
    start: str = "09:00"
    end: str = "17:00"
    holidays: dict[str, str] = Field(default_factory=dict, max_length=400)

    @field_validator("tz")
    @classmethod
    def _tz(cls, v: str) -> str:
        try:
            ZoneInfo(v)
        except Exception as e:
            raise ValueError("unknown time zone") from e
        return v

    @field_validator("start", "end")
    @classmethod
    def _hour(cls, v: str) -> str:
        return time.fromisoformat(v).strftime("%H:%M")

    @field_validator("holidays")
    @classmethod
    def _days(cls, v: dict[str, str]) -> dict[str, str]:
        return {date.fromisoformat(d).isoformat(): str(n).strip()[:200]
                for d, n in sorted(v.items())}


class PeriodBody(BaseModel):
    """The pilot, or whatever the scorecard is about."""

    start: date
    end: date


class ClusterBody(BaseModel):
    calendar: CalendarBody | None = None
    limits: dict[str, int] | None = None
    period: PeriodBody | None = None


def _settings_out(c: cluster.Cluster) -> dict:
    return {"calendar": pod_settings.calendar_data(c.row), "limits": c.rules.limits,
            "default_limits": pod_settings.LIMITS, "period": _period(c),
            "may_edit": c.may_edit, "updated_by": c.row.updated_by if c.row else "",
            "updated_at": iso(c.row.updated_at) if c.row else None}


def _period(c: cluster.Cluster) -> dict | None:
    return (c.row.period if c.row else None) or None


@router.get("/clusters/{cluster_id}/settings")
def get_cluster_settings(c: cluster.Cluster = Depends(get_cluster)):
    return _settings_out(c)


@router.put("/clusters/{cluster_id}/settings")
def put_cluster_settings(body: ClusterBody, c: cluster.Cluster = Depends(get_cluster),
                         db: Session = Depends(get_db)):
    _editor(c)
    row = c.row or PodCluster(cluster_id=c.id, calendar={}, limits={}, period={})
    if body.calendar is not None:
        if body.calendar.start >= body.calendar.end:
            fail("hours", "the day ends before it starts")
        row.calendar = body.calendar.model_dump()
    if body.limits is not None:
        unknown = set(body.limits) - set(pod_settings.LIMITS)
        if unknown or any(not 1 <= v <= 400 for v in body.limits.values()):
            fail("limits", "limits are between 1 and 400")
        row.limits = body.limits
    if body.period is not None:
        if body.period.start > body.period.end:
            fail("period", "the period ends before it starts")
        row.period = {"start": body.period.start.isoformat(), "end": body.period.end.isoformat()}
    row.updated_by, row.updated_at = c.user.full_name or c.user.username, c.now
    db.add(row)
    db.commit()
    record_decision(db, actor(c.user), "pod_cluster", str(c.id),
                    body.model_dump(mode="json", exclude_none=True, exclude={"calendar"}))
    c.row, c.rules = row, pod_settings.ClusterRules(row)
    return _settings_out(c)


# --- the scorecard -----------------------------------------------------------------------------


def _targets(db: Session, cluster_id: int) -> tuple[dict[str, PodTarget], list[PodTarget]]:
    rows = db.query(PodTarget).filter_by(cluster_id=cluster_id).order_by(PodTarget.id).all()
    return {r.metric: r for r in rows}, rows


def _scorecard(c: cluster.Cluster, db: Session, start: date | None, end: date | None) -> dict:
    cluster.read(c, db, archived=True)
    stated = _period(c)
    period = scorecard.Period(
        start or (date.fromisoformat(stated["start"]) if stated else c.today.replace(day=1)),
        min(c.today, end or (date.fromisoformat(stated["end"]) if stated else c.today)))
    if period.start > period.end:
        period = scorecard.Period(period.start, period.start)
    labels: dict[int, list] = {}
    ids = [p.ctx.id for p in c.projects]
    for row in db.query(PodLabel).filter(PodLabel.project_id.in_(ids)).order_by(PodLabel.id):
        labels.setdefault(row.story_id, []).append(row)
    cards = [scorecard.Card(card, p.of(card), not p.ctx.internal, labels.get(card["id"], []))
             for p in c.projects for card in p.cards]
    typed = db.query(PodTyped).filter_by(cluster_id=c.id).order_by(PodTyped.id).all()
    numbers = scorecard.compute(cards, typed, period, c.rules.calendar, c.now)
    targets, history = _targets(db, c.id)
    week = None
    if stated:
        week = max(0, (c.today - date.fromisoformat(stated["start"])).days // 7 + 1)
    rows = {}
    for metric in scorecard.METRICS:
        row = targets.get(metric)
        baseline = row.baseline if row else None
        target = (row.target if row and row.target is not None
                  else scorecard.default_target(metric, baseline))
        rows[metric] = {**numbers[metric], "unit": scorecard.UNIT[metric], "baseline": baseline,
                        "target": target, "target_is_default": row is None or row.target is None,
                        **scorecard.judge(metric, numbers[metric], baseline, target, week)}
    willing = scorecard._typed(typed, "willing", period.end)
    return {
        "cluster": {"id": c.id, "name": c.data["name"]},
        "period": {"start": period.start.isoformat(), "end": period.end.isoformat(),
                   "week": week, "stated": stated},
        "metrics": rows, "extra": numbers["extra"],
        "rule": scorecard.rule(rows, (int(willing.value), int(willing.of or 0))
                               if willing else None),
        "typed": [{"id": t.id, "metric": t.metric, "on": t.on, "value": t.value, "of": t.of,
                   "note": t.note, "by": t.by, "at": iso(t.at)} for t in reversed(typed)],
        "targets": [{"metric": t.metric, "baseline": t.baseline, "target": t.target,
                     "note": t.note, "by": t.by, "at": iso(t.at)} for t in reversed(history)],
        "projects": [p.ctx.name for p in c.projects], "project_ids": ids,
        "may_edit": c.may_edit,
    }


@router.get("/clusters/{cluster_id}/scorecard")
def get_scorecard(start: date | None = None, end: date | None = None,
                  c: cluster.Cluster = Depends(get_cluster), db: Session = Depends(get_db)):
    return _scorecard(c, db, start, end)


class TargetBody(BaseModel):
    baseline: float | None = Field(None, ge=0)
    target: float | None = Field(None, ge=0)
    note: str = Field("", max_length=1000)


@router.put("/clusters/{cluster_id}/targets/{metric}")
def put_target(metric: str, body: TargetBody, c: cluster.Cluster = Depends(get_cluster),
               db: Session = Depends(get_db)):
    """Targets do not change in the middle of a pilot without a
    note, so the second change onwards needs one."""
    _editor(c)
    if metric not in scorecard.METRICS:
        fail("metric", f"unknown metric {metric!r}", 404)
    before = _targets(db, c.id)[0].get(metric)
    if before is not None and not body.note.strip():
        fail("notes", "say why the number changes")
    db.add(PodTarget(cluster_id=c.id, metric=metric, baseline=body.baseline, target=body.target,
                     note=body.note.strip(), by=c.user.full_name or c.user.username, at=c.now))
    db.commit()
    record_decision(db, actor(c.user), "pod_target", str(c.id),
                    {"metric": metric, **body.model_dump()})
    return {"ok": True}


class TypedBody(BaseModel):
    metric: Literal["pulse", "modules", "outside", "willing"]
    on: date
    value: float = Field(ge=0, le=10000)
    of: float | None = Field(None, ge=0, le=10000)
    note: str = Field("", max_length=1000)


@router.post("/clusters/{cluster_id}/typed", status_code=201)
def post_typed(body: TypedBody, c: cluster.Cluster = Depends(get_cluster),
               db: Session = Depends(get_db)):
    _editor(c)
    if body.metric == "pulse" and not 1 <= body.value <= 5:
        fail("pulse", "the pulse is an average from 1 to 5")
    if body.metric in ("modules", "willing") and (body.of is None or body.value > body.of):
        fail("of", "out of how many?")
    if body.on > c.rules.calendar.today(c.now + AHEAD):
        fail("future", "that date is in the future")
    on = min(body.on, c.today).isoformat()
    row = PodTyped(cluster_id=c.id, metric=body.metric, on=on, value=body.value,
                   of=body.of, note=body.note.strip(), by=c.user.full_name or c.user.username,
                   at=c.now)
    db.add(row)
    db.commit()
    record_decision(db, actor(c.user), "pod_typed", str(c.id), body.model_dump(mode="json"))
    return {"id": row.id}


class SnapshotBody(BaseModel):
    label: str = Field(min_length=2, max_length=200)


def _snapshot_out(s: PodSnapshot, data: bool = False) -> dict[str, Any]:
    out = {"id": s.id, "label": s.label, "by": s.by, "at": iso(s.at)}
    return {**out, "data": s.data} if data else out


def _opens(c: cluster.Cluster, rows: list[PodSnapshot]) -> dict[int, bool]:
    """{snapshot: whether the reader may open every project it was made from}:
    it names their cards. The cluster's Delivery Manager made it."""
    known: dict[int, bool] = {}

    def member(project_id: int) -> bool:
        if project_id not in known:
            try:
                known[project_id] = bool((c.flow.project(project_id).get("me") or {})
                                         .get("member"))
            except HTTPException:
                known[project_id] = False
        return known[project_id]

    return {s.id: c.may_edit or c.user.is_superuser or (
        "project_ids" in (s.data or {}) and all(map(member, s.data["project_ids"])))
        for s in rows}


@router.get("/clusters/{cluster_id}/snapshots")
def get_snapshots(c: cluster.Cluster = Depends(get_cluster), db: Session = Depends(get_db)):
    rows = (db.query(PodSnapshot).filter_by(cluster_id=c.id).order_by(PodSnapshot.id.desc())
            .all())
    opens = _opens(c, rows)
    return {"snapshots": [{**_snapshot_out(s), "may_open": opens[s.id]} for s in rows]}


@router.post("/clusters/{cluster_id}/snapshots", status_code=201)
def post_snapshot(body: SnapshotBody, c: cluster.Cluster = Depends(get_cluster),
                  db: Session = Depends(get_db)):
    """The scorecard as it is now, kept for a review."""
    _editor(c)
    row = PodSnapshot(cluster_id=c.id, label=body.label.strip(), at=c.now,
                      data=_scorecard(c, db, None, None),
                      by=c.user.full_name or c.user.username)
    db.add(row)
    db.commit()
    record_decision(db, actor(c.user), "pod_snapshot", str(c.id), {"label": row.label})
    return _snapshot_out(row, data=True)


@router.get("/clusters/{cluster_id}/snapshots/{snapshot_id}")
def get_snapshot(snapshot_id: int, c: cluster.Cluster = Depends(get_cluster),
                 db: Session = Depends(get_db)):
    row = db.get(PodSnapshot, snapshot_id)
    if row is None or row.cluster_id != c.id:
        raise HTTPException(404, "no such snapshot")
    if not _opens(c, [row])[row.id]:
        fail("snapshot_projects", "it has cards of a project you cannot open", 403)
    return _snapshot_out(row, data=True)


# --- the holiday list, for the settings page -----------------------------------------------------


@router.get("/holidays")
def get_holidays(_: TaigaUser = Depends(current_user)):
    """The public holidays this version ships with."""
    from .holidays import HOLIDAYS

    years = sorted({re.match(r"\d{4}", d).group() for d in HOLIDAYS})
    return {"holidays": HOLIDAYS, "years": years}
