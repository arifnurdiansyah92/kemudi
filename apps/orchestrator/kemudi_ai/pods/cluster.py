"""Everything of one cluster at once: what needs a decision today, the Monday
list, and what the client still has to answer. Read with the caller's token,
so a project they cannot open is not here (kemudi-back only counts it).
"""

from dataclasses import dataclass, field
from datetime import datetime

from fastapi import HTTPException
from sqlalchemy.orm import Session

from ..auth import TaigaUser
from ..store import PodCluster, PodProject
from . import board, clock, gates, words
from . import flow as flow_module
from . import settings as pod_settings
from .board import Records
from .clock import parse
from .flow import Ctx, Flow
from .records import ask_out, iso, load
from .work import view


@dataclass
class ProjectCards:
    ctx: Ctx
    cards: list[dict]
    records: dict[int, Records]

    def of(self, card: dict) -> Records:
        return self.records[card["id"]]


@dataclass
class Cluster:
    data: dict  # kemudi-flow's answer, with `projects` the caller may open
    row: PodCluster | None
    rules: pod_settings.ClusterRules
    user: TaigaUser
    flow: Flow
    now: datetime
    projects: list[ProjectCards] = field(default_factory=list)

    @property
    def id(self) -> int:
        return self.data["id"]

    @property
    def may_edit(self) -> bool:
        return bool(self.data.get("may_edit"))

    @property
    def today(self):
        return self.rules.calendar.today(self.now)


def find(db: Session, flow: Flow, user: TaigaUser, cluster_id: int) -> Cluster:
    data = next((c for c in flow.clusters() if c["id"] == cluster_id), None)
    if data is None:
        raise HTTPException(404, "no such cluster")
    row = db.get(PodCluster, cluster_id)
    return Cluster(data, row, pod_settings.ClusterRules(row), user, flow, flow_module.now())


def read(c: Cluster, db: Session, archived: bool = False) -> Cluster:
    """Loads the cards and records of every project the caller may open.
    `archived`: also filed cards, and projects nobody can change any more (the
    numbers of a period keep them)."""
    for p in c.data.get("projects") or []:
        if p.get("archived") and not archived:
            continue
        cfg = c.flow.project(p["id"])
        if not cfg.get("enabled") or not (cfg["me"].get("member") or c.user.is_superuser):
            continue
        ctx = Ctx(c.flow, c.user, cfg, c.rules, db.get(PodProject, p["id"]), c.now)
        cards = c.flow.cards(p["id"], archived)["cards"]
        c.projects.append(ProjectCards(ctx, cards, load(db, [p["id"]])))
    return c


# --- the Now page ---------------------------------------------------------------------

# Which signals somebody above the pod has to decide or push, and who.
TO_DECIDE = {
    "incident": "delivery_manager", "appetite_spent": "delivery_manager",
    "blocked": "delivery_manager", "signoff_missing": "pd_business",
    "client_late": "account_manager",
    "client_due": "account_manager", "review_waiting": "delivery_manager",
    "gate_unrecorded": None, "g3_due": "delivery_manager", "label_missing": "pd_business",
}


def _brief(p: ProjectCards, card: dict, seen: dict) -> dict:
    pod = p.ctx.pod(card.get("lane"))
    return {"project": {"id": p.ctx.id, "slug": p.ctx.slug, "name": p.ctx.name},
            "pod": {"id": pod["id"], "name": pod["name"]} if pod else None,
            "id": card["id"], "ref": card["ref"], "subject": card["subject"],
            "stage": card["stage"], "kind": seen["kind"], "clock": seen["clock"],
            "due_date": iso(card.get("due_date")), "fields": {
                k: v for k, v in (card.get("fields") or {}).items()
                if k in ("appetite", "service_class", "risk_tier", "g3_date")}}


def _decisions(p: ProjectCards, card: dict, records: Records, seen: dict) -> list[dict]:
    """What to do about this card now, worst first."""
    out = []

    def add(code: str, role: str | None, level: str = "", **extra):
        person = p.ctx.person(role, card.get("lane")) if role else None
        out.append({"code": code, "role": role, "person": person, "level": level, **extra})

    for s in seen["signals"]:
        if s["code"] not in TO_DECIDE or (s["code"] == "blocked" and not s["escalate"]):
            continue
        role = TO_DECIDE[s["code"]]
        if s["code"] == "gate_unrecorded":
            role = gates.GATES[s["gate"]][0]
        rest = {k: v for k, v in s.items() if k not in ("code", "level")}
        add(s["code"], role, s["level"], **rest)
    gate = seen["gate"]
    if gate and gate["gate"] in ("g1", "g2") and not gate["missing"] and not any(
            d["code"] == "gate_unrecorded" for d in out):
        add("gate_ready", gates.GATES[gate["gate"]][0], gate=gate["gate"])
    if seen["kind"] == "bet" and "g2" in seen["passed"] and card["stage"] in (
            "building", "review", "client"):
        add("release", "pd_technical")
    if records.change is not None and records.change.state == "deciding":
        role = "delivery_manager"
        if not records.change.am_position and p.ctx.person("account_manager"):
            role = "account_manager"
        add("cr_decide", role, cr=records.change.number)
    return out


def _review(p: ProjectCards, card: dict, records: Records, seen: dict) -> dict | None:
    """A line of Monday's list: new bets, and those whose appetite is spent."""
    if seen["kind"] != "bet":
        return None
    spent = any(s["code"] == "appetite_spent" for s in seen["signals"])
    if card["stage"] != "intake" and not spent:
        return None
    cal, today = p.ctx.rules.calendar, p.ctx.today
    last = records.gates[-1] if records.gates else None
    until = (last.data or {}).get("until") if last and last.outcome == "postpone" else None
    waiting = "g0" in seen["passed"] and not spent  # passed, the pod had no room
    found = gates.items("g0", board.facts(card, records, p.ctx.internal))
    fields = card.get("fields") or {}
    latest = None
    if fields.get("service_class") == "Fixed date" and card.get("due_date"):
        days = clock.APPETITE_DAYS.get(fields.get("appetite") or "", 0) + p.ctx.sla
        latest = cal.add(parse(card["due_date"]).date(), -days)
    return {"spent": spent, "waiting": waiting, "until": until,
            "postponed": bool(until and until > today.isoformat()),
            "missing": [] if spent or waiting else [i.key for i in gates.blocking(found)],
            "label": seen["label"], "latest_start": iso(latest),
            "too_late": latest is not None and latest < today,
            "order": (0 if fields.get("service_class") == "Fixed date" else 1 if spent else 2,
                      iso(card.get("due_date")) or "9", card.get("order") or 0)}


def now_page(c: Cluster) -> dict:
    decisions, review, waiting, watch = [], [], [], []
    for p in c.projects:
        for card in p.cards:
            records = p.of(card)
            seen = view(p.ctx, card, records)
            brief = _brief(p, card, seen)
            todo = _decisions(p, card, records, seen)
            decisions += [{"card": brief, **d} for d in todo]
            codes = {d["code"] for d in todo}
            watch += [{"card": brief, **s} for s in seen["signals"] if s["code"] not in codes]
            line = _review(p, card, records, seen)
            if line is not None:
                review.append({"card": brief, **line})
            for a in records.asks:
                if a.answer is None:
                    row = ask_out(a, p.ctx.rules.calendar)
                    waiting.append({"card": brief, **row,
                                    "day": p.ctx.rules.calendar.days(parse(a.asked_at), c.now)})
    rank = {code: i for i, code in enumerate(
        (*board.SIGNALS, "cr_decide", "gate_ready", "release"))}
    decisions.sort(key=lambda d: (d["level"] != "red", rank[d["code"]], d["card"]["id"]))
    watch.sort(key=lambda d: (rank[d["code"]], d["card"]["id"]))
    review.sort(key=lambda r: (r["postponed"], r["order"]))
    waiting.sort(key=lambda a: a["due"])
    return {
        "cluster": {k: c.data[k] for k in ("id", "name", "delivery_manager", "tech_anchor",
                                           "pods", "may_edit")},
        "projects": [{"id": p.ctx.id, "slug": p.ctx.slug, "name": p.ctx.name,
                      "kind": p.ctx.cfg["kind"]} for p in c.projects],
        "today": c.today.isoformat(), "load": c.flow.load(c.id), "decisions": decisions,
        "watch": watch, "review": [{k: v for k, v in r.items() if k != "order"} for r in review],
        "waiting": waiting, "next_review": next_review(c).isoformat(),
    }


def next_review(c: Cluster):
    """The next Monday with a bet review: today until it is over (10:00)."""
    local = c.rules.calendar.local(c.now)
    d = local.date()
    if d.weekday() == 0 and local.hour < 10:
        return c.rules.calendar.next_workday(d)
    from .decisions import next_monday

    return c.rules.calendar.next_workday(next_monday(d))


# --- the daily hand-over -------------------------------------------------


def handover(c: Cluster, pod_id: int, lang: str) -> dict:
    """{"text", "story_id", "project_id"}: what Kemudi knows of the pod's day;
    the pod writes the rest. It goes on the bet being built."""
    pod = next((p for p in c.data["pods"] if p["id"] == pod_id), None)
    if pod is None:
        raise HTTPException(404, "no such pod")
    cal, ids = c.rules.calendar, lang != "en"
    none = "-"
    done, running, pulls, client, decided, blocked = [], [], [], [], [], []
    target = None
    wip = {"shaping": 0, "build": 0}
    for p in c.projects:
        for card in p.cards:
            if card.get("lane") != pod_id:
                continue
            records, tg = p.of(card), f"TG-{card['ref']}"
            seen = view(p.ctx, card, records)
            for at, _, to in clock.moves(card):
                if cal.today(at) == c.today:
                    done.append(f"{tg} ({_column(to)})")
            if card["stage"] in ("building", "review"):
                wip["build"] += seen["kind"] == "bet"
                ticker = seen["clock"] or {}
                day = (f"{'hari ke-' if ids else 'day '}{ticker['used']}"
                       f"{' dari ' if ids else ' of '}{ticker['total']}"
                       if ticker.get("total") else "")
                running.append(f"{tg} {card['subject']}: {_column(card['stage'])}"
                               + (f", {day}" if day else ""))
                target = target or (p.ctx.id, card["id"])
            wip["shaping"] += card["stage"] == "shaping" and seen["kind"] == "bet"
            for pr in card.get("pulls") or []:
                if pr["state"] == "open" and not pr["draft"] and not pr.get("first_review_at"):
                    hours = round(cal.hours(parse(pr["ready_at"]), c.now)) if pr.get(
                        "ready_at") else 0
                    pulls.append(f"#{pr['number']} ({hours} {'jam' if ids else 'h'})")
            for a in records.asks:
                if a.answer is None:
                    due = cal.due(parse(a.asked_at), a.sla_days)
                    client.append(f"{tg} {words.name(lang, 'ask_' + a.kind)}, "
                                  f"{'sejak' if ids else 'since'} "
                                  f"{words.day(lang, cal.local(parse(a.asked_at)))}, SLA "
                                  f"{words.day(lang, due)}")
            decided += [f"{tg} {g.gate.upper()} {words.name(lang, g.outcome)}"
                        for g in records.gates if cal.today(parse(g.recorded_at)) == c.today]
            if card["blocked"]:
                blocked.append(f"{tg} {card['blocked_note']}".strip())
            target = target or (p.ctx.id, card["id"])
    label = (("Selesai hari ini", "Sedang berjalan", "PR menunggu review", "Menunggu klien",
              "Keputusan hari ini", "Hambatan", "Jebakan baru", "Besok pertama", "WIP pod")
             if ids else
             ("Done today", "In progress", "PRs waiting for review", "Waiting for the client",
              "Decisions today", "Blocked", "New pitfalls", "First thing tomorrow", "Pod WIP"))
    body = [", ".join(dict.fromkeys(done)) or none, "; ".join(running) or none,
            ", ".join(pulls) or none, "; ".join(client) or none, ", ".join(decided) or none,
            "; ".join(blocked) or none, "", "PD Business …, PD Technical …",
            f"Shaping {wip['shaping']}/{pod['limit_shaping']}, Building+Review "
            f"{wip['build']}/{pod['limit_build']}"]
    title = "SERAH TERIMA" if ids else "HAND-OVER"
    lines = [f"**{title} {pod['name']}, {words.day(lang, cal.local(c.now))}**"]
    lines += [f"- {k}: {v}" for k, v in zip(label, body, strict=True)]
    return {"text": "\n".join(lines), "project_id": target[0] if target else None,
            "story_id": target[1] if target else None}


_COLUMNS = {"intake": "Intake", "shaping": "Shaping", "ready": "Ready", "building": "Building",
            "review": "Waiting for review", "client": "Waiting for client", "live": "Live",
            "reviewed": "Reviewed", "archived": "Archived"}


def _column(stage: str | None) -> str:
    return _COLUMNS.get(stage or "", "?")
