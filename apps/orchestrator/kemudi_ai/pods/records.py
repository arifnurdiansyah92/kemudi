"""Reading and showing what this service keeps about cards."""

from collections import defaultdict
from datetime import UTC, date, datetime

from sqlalchemy.orm import Session

from ..store import (
    PodAsk,
    PodChange,
    PodCheck,
    PodGate,
    PodLabel,
    PodProgress,
    PodRequest,
)
from .board import Records
from .clock import parse


def load(db: Session, project_ids: list[int], story_id: int | None = None) -> dict[int, Records]:
    """{story id: Records}, one query per table, in the order things were
    written down: gates follow each other in that order whatever date somebody
    typed, and the last question of a kind is the one that counts."""
    out: dict[int, Records] = defaultdict(Records)

    def rows(model):
        q = db.query(model).filter(model.project_id.in_(project_ids))
        if story_id is not None:
            q = q.filter(model.story_id == story_id)
        return q.order_by(model.id)

    for g in rows(PodGate):
        out[g.story_id].gates.append(g)
    for c in rows(PodCheck):
        out[c.story_id].checks[(c.gate, c.item)] = c
    for a in rows(PodAsk):
        out[a.story_id].asks.append(a)
    for row in rows(PodLabel):
        out[row.story_id].label = row
    for p in rows(PodProgress):
        out[p.story_id].progress = p
    for r in rows(PodRequest):
        out[r.story_id].request = r
    for c in rows(PodChange):
        out[c.story_id].change = c
    return out


def iso(value) -> str | None:
    """SQLite hands naive UTC back; the web gets the offset."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return (value if value.tzinfo else value.replace(tzinfo=UTC)).isoformat()
    return value.isoformat() if isinstance(value, date) else str(value)


def gate_out(g: PodGate) -> dict:
    return {"id": g.id, "gate": g.gate, "outcome": g.outcome, "decided_at": iso(g.decided_at),
            "recorded_at": iso(g.recorded_at), "recorded_by": g.recorded_by,
            "on_behalf": g.on_behalf, "notes": g.notes, "open_items": g.open_items,
            "data": g.data}


def ask_out(a: PodAsk, cal) -> dict:
    asked = parse(a.asked_at)
    return {
        "id": a.id, "story_id": a.story_id, "story_ref": a.story_ref, "kind": a.kind,
        "question": a.question, "package": a.package, "change_id": a.change_id,
        "asked_at": iso(a.asked_at), "asked_by": a.asked_by, "recipient": a.recipient,
        "channel": a.channel, "sla_days": a.sla_days, "due": iso(cal.due(asked, a.sla_days)),
        "remind_on": iso(cal.add(cal.due(asked, a.sla_days), -1)) if a.sla_days > 1 else None,
        "reminded_at": iso(a.reminded_at), "escalated_at": iso(a.escalated_at),
        "answer": a.answer, "answered_at": iso(a.answered_at), "signer": a.signer,
        "position": a.position, "method": a.method, "evidence": a.evidence, "notes": a.notes,
        "counts": a.counts, "recorded_by": a.recorded_by, "recorded_at": iso(a.recorded_at),
        "days": cal.days(asked, parse(a.answered_at)) if a.answered_at else None,
    }


def label_out(row: PodLabel | None) -> dict | None:
    if row is None:
        return None
    return {"id": row.id, "label": row.label, "clause": row.clause, "reason": row.reason,
            "client_reason": row.client_reason, "by": row.by, "role": row.role,
            "check_id": row.check_id, "at": iso(row.at)}


def request_out(r: PodRequest | None) -> dict | None:
    if r is None:
        return None
    return {"quote": r.quote, "source": r.source, "received_on": r.received_on,
            "requested_by": r.requested_by, "position": r.position,
            "related_ref": r.related_ref, "evidence": r.evidence, "by": r.by, "at": iso(r.at)}


def check_out(c: PodCheck) -> dict:
    return {"gate": c.gate, "item": c.item, "done": c.done, "evidence": c.evidence, "by": c.by,
            "at": iso(c.at)}
