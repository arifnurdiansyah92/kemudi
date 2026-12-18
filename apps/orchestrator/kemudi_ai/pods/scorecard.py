"""The eight numbers of the scorecard, measured the same way every time.

About the flow of a cluster, never about a pod or a person. A number without
data is None, not 0: "no data yet" must not look like a good result. What a
person has to type (pulse, modules, requests found outside Kemudi) is typed;
everything else comes from the board, the pull requests and the records.
"""

import math
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from statistics import median

from . import board, clock
from .clock import parse
from .workdays import WorkCalendar

METRICS = ("lead_time", "review_wait", "failure_rate", "rework", "cr_documented",
           "client_latency", "bus_factor", "pulse")
UNIT = {"lead_time": "days", "review_wait": "hours", "failure_rate": "percent",
        "rework": "percent", "cr_documented": "percent", "client_latency": "days",
        "bus_factor": "percent", "pulse": "score"}
# Numbers only a person has. `modules`: value = modules with two or more
# contributors, of = all modules. `outside`: requests found outside Kemudi.
# `willing`: pods that want to go on (value) of the pods asked (of).
TYPED = ("pulse", "modules", "outside", "willing")
REVIEW_STOP_HOURS = 16
LATENCY_STOP_DAYS = 5
ENOUGH = 5  # below this a median is shown with its values


@dataclass
class Card:
    """One card with its records, and the calendar of its project."""

    card: dict
    records: board.Records
    client: bool  # a client project (latency, change requests)
    labels: list = field(default_factory=list)  # every PodLabel, oldest first

    @property
    def kind(self) -> str:
        return board.kind(self.card)


@dataclass(frozen=True)
class Period:
    start: date
    end: date

    def holds(self, d: date | None) -> bool:
        return d is not None and self.start <= d <= self.end


def percentile85(values: list[int]) -> dict:
    """The service level expectation: none below 6 finished bets, "all so
    far" up to 12, 85% from 13 on (a 12-item 85% would be its maximum)."""
    n, ordered = len(values), sorted(values)
    if n < 6:
        return {"n": n, "days": None, "all": False}
    k = min(n, math.ceil(0.85 * (n + 1)))
    return {"n": n, "days": ordered[k - 1], "all": k == n}


def _median(values: list[float]) -> float | None:
    return round(median(values), 1) if values else None


def _with_waiting(done: list[float], waiting: list[float]) -> list[float]:
    """What still waits counts with its age so far, but only once that is
    over the middle of the finished ones: a question asked this morning must
    not make the number look better."""
    middle = median(done) if done else 0
    return done + [w for w in waiting if w > middle]


def _percent(part: int, whole: int) -> float | None:
    return round(100 * part / whole, 1) if whole else None


def weeks(period: Period) -> list[tuple[date, date]]:
    """Monday to Friday, every week of the period that has begun."""
    monday = period.start - timedelta(days=period.start.weekday())
    out = []
    while monday <= period.end:
        out.append((monday, monday + timedelta(days=4)))
        monday += timedelta(days=7)
    return out


def compute(cards: Iterable[Card], typed: list, period: Period, cal: WorkCalendar,
            now: datetime) -> dict[str, dict]:
    """{metric: {"value", "n", ...}} for a period, plus "extra" numbers that
    are watched without a target."""
    cards = list(cards)
    end = min(now, cal.closes(period.end))
    bets = [c for c in cards if c.kind == "bet"]
    leads = {id(c): clock.lead(cal, c.card, board.waits(c.records)) for c in bets}

    lived = [(c, leads[id(c)]) for c in bets
             if leads[id(c)].live and period.holds(cal.today(leads[id(c)].live))]
    days = [x.days for _, x in lived if x.days is not None]
    out: dict[str, dict] = {"lead_time": {
        "value": _median(days), "n": len(days), "values": sorted(days),
        "stopped": sum(x.stopped for x in leads.values()),
        # Still running when the period ended, also when it went live after that.
        "open": sorted((cal.days(x.start, end) for x in leads.values()
                        if x.start and x.start <= end and not x.stopped
                        and (x.live is None or x.live > end)), reverse=True)}}
    out["review_wait"] = _review_wait(cards, period, cal, end)

    small = [c for c in cards if c.kind == "small"]
    released = [c for c, _ in lived] + [
        c for c in small if period.holds(_lived_on(c.card, cal))]
    failed = [c for c in released if _failed(c)]
    out["failure_rate"] = {"value": _percent(len(failed), len(released)), "n": len(released),
                           "failed": len(failed), "refs": [c.card["ref"] for c in failed]}

    accepted = [c for c in bets if period.holds(_uat_ended(c, cal))]
    again = [c for c in accepted if leads[id(c)].rework]
    out["rework"] = {"value": _percent(len(again), len(accepted)), "n": len(accepted),
                     "again": len(again), "refs": [c.card["ref"] for c in again]}
    out["cr_documented"] = _documented(cards, typed, period, cal)
    out["client_latency"] = _latency(bets, period, cal, end)

    modules = _typed(typed, "modules", period.end)
    out["bus_factor"] = {
        "value": _percent(int(modules.value), int(modules.of or 0)) if modules else None,
        "n": int(modules.of or 0) if modules else 0,
        "single": int((modules.of or 0) - modules.value) if modules else None,
        "on": modules.on if modules else None}
    rounds = [t for t in typed if t.metric == "pulse" and t.on <= period.end.isoformat()]
    rounds.sort(key=lambda t: (t.on, t.id))
    out["pulse"] = {"value": rounds[-1].value if rounds else None, "n": len(rounds),
                    "first": rounds[0].value if rounds else None,
                    "rounds": [{"on": t.on, "value": t.value} for t in rounds]}

    every = [x.days for x in leads.values() if x.days is not None]
    spend = [g.data["result"]["ai_spend"] for c in bets for g in c.records.gates
             if g.gate == "g3" and (g.data or {}).get("result", {}).get("ai_spend") is not None]
    out["extra"] = {
        "sle": percentile85(every),
        "throughput": [{"week": m.isoformat(),
                        "live": sum(1 for _, x in lived if m <= cal.today(x.live) <= f
                                    + timedelta(days=2))}
                       for m, f in weeks(period) if m <= cal.today(now)],
        "ai_spend": {"n": len(spend), "median": _median(spend), "total": sum(spend)},
        "where": [_where(c, x, cal, now) for c, x in lived],
    }
    return out


def _typed(typed: list, metric: str, until: date):
    rows = [t for t in typed if t.metric == metric and t.on <= until.isoformat()]
    return max(rows, key=lambda t: (t.on, t.id)) if rows else None


def _lived_on(card: dict, cal: WorkCalendar) -> date | None:
    live = next((s.enter for s in clock.stays(card) if s.stage in ("live", "reviewed")), None)
    return cal.today(live) if live else None


def _failed(c: Card) -> bool:
    """Whether the release needed a fix or a rollback: what G3 says, and
    until then a card that came back from Live."""
    for g in reversed(c.records.gates):
        if g.gate == "g3":
            return bool((g.data or {}).get("result", {}).get("failed"))
    tick = c.records.checks.get(("g3", "failed"))
    if tick is not None:
        return bool(tick.done)
    visits = clock.stays(c.card)
    live = next((s.enter for s in visits if s.stage == "live"), None)
    return live is not None and clock.sent_back(visits, live, "live") is not None


def _uat_ended(c: Card, cal: WorkCalendar) -> date | None:
    """When the acceptance test ended: the client's answer, else the day the
    card left Waiting for client."""
    for a in c.records.asks:
        if a.kind == "uat" and a.answer in ("approved", "approved_with_notes", "rejected"):
            return cal.today(parse(a.answered_at))
    visit = next((s for s in clock.stays(c.card) if s.stage == "client" and s.leave), None)
    if visit is None or any(a.kind != "uat" for a in c.records.asks
                            if visit.enter <= parse(a.asked_at) <= visit.leave):
        return None
    return cal.today(visit.leave)


def _review_wait(cards: list[Card], period: Period, cal: WorkCalendar, end: datetime) -> dict:
    """Per pull request: working hours from ready to the first review by a
    person who did not write it. A week also counts what still waits on
    Friday, so a stuck review shows."""
    pulls = [p for c in cards for p in c.card.get("pulls") or [] if p.get("ready_at")]

    def waits(since: datetime, until: datetime) -> list[float]:
        done, waiting = [], []
        for p in pulls:
            ready, seen = parse(p["ready_at"]), parse(p.get("first_review_at"))
            over = parse(p.get("merged_at")) or parse(p.get("closed_at"))
            if ready > until or (seen is not None and seen < since):
                continue
            if seen is not None and seen <= until:
                done.append(cal.hours(ready, seen))
            elif over is None or over > until:
                waiting.append(cal.hours(ready, until))
            # merged or closed without a review: counted apart
        return _with_waiting(done, waiting)

    by_week = []
    for monday, friday in weeks(period):
        if monday > cal.today(end):
            break
        values = waits(cal.opens(monday), min(end, cal.closes(friday)))
        by_week.append({"week": monday.isoformat(), "hours": _median(values), "n": len(values)})
    values = waits(cal.opens(period.start), end)
    skipped = sum(1 for p in pulls if p.get("merged_at") and not p.get("first_review_at")
                  and period.holds(cal.today(parse(p["merged_at"]))))
    return {"value": _median(values), "n": len(values), "weeks": by_week, "unreviewed": skipped}


def _documented(cards: list[Card], typed: list, period: Period, cal: WorkCalendar) -> dict:
    """Requests outside the baseline that had a card, a label and a clause
    within one working day of being asked."""
    in_time = late = 0
    for c in cards:
        if not c.client or not any(x.label == "cr_candidate" for x in c.labels):
            continue
        first, request = c.labels[0], c.records.request
        asked = date.fromisoformat(request.received_on) if request and request.received_on else (
            cal.today(parse(c.card["created"])))
        if not period.holds(asked):
            continue
        if cal.days(cal.opens(asked), parse(first.at)) <= 1:
            in_time += 1
        else:
            late += 1
    outside = int(sum(t.value for t in typed if t.metric == "outside"
                      and period.start.isoformat() <= t.on <= period.end.isoformat()))
    whole = in_time + late + outside
    return {"value": _percent(in_time, whole), "n": whole, "late": late, "outside": outside}


def _latency(bets: list[Card], period: Period, cal: WorkCalendar, end: datetime) -> dict:
    """Working days from asking for a sign-off to the answer."""
    closed, waiting = [], []
    for c in bets:
        if not c.client:
            continue
        for a in c.records.asks:
            if a.kind not in ("g1", "uat") or a.answer == "withdrawn" or parse(a.asked_at) > end:
                continue
            answered = parse(a.answered_at)
            if answered is not None and answered <= end:
                if period.holds(cal.today(answered)):
                    closed.append(cal.days(parse(a.asked_at), answered))
            elif c.card["stage"] != "archived":
                waiting.append(cal.days(parse(a.asked_at), end))
    values = _with_waiting(closed, waiting)
    return {"value": _median(values), "n": len(values), "open": len(waiting),
            "over": sum(v > LATENCY_STOP_DAYS for v in values), "values": sorted(values)}


def _where(c: Card, lead: clock.Lead, cal: WorkCalendar, now: datetime) -> dict:
    """Working days a finished bet spent being built, reviewed and with the
    client, between G1 and Live."""
    hours = {"build": 0.0, "review": 0.0, "client": 0.0}
    for s in clock.stays(c.card):
        if lead.start is None or lead.live is None:
            break
        a, b = max(s.enter, lead.start), min(s.until(now), lead.live)
        key = {"review": "review", "client": "client"}.get(s.stage, "build")
        if a < b:
            hours[key] += cal.hours(a, b)
    day = (datetime.combine(date.min, cal.end) - datetime.combine(date.min, cal.start)
           ).total_seconds() / 3600
    return {"ref": c.card["ref"], "subject": c.card["subject"], "days": lead.days,
            "appetite": board.size(c.card, c.records), "project": c.card.get("project"),
            **{k: round(v / day, 1) for k, v in hours.items()}}


# --- targets and signals --------------------------------------------------------------


def default_target(metric: str, baseline: float | None) -> float | None:
    """The proposed targets, until somebody locks others."""
    fixed = {"review_wait": 8.0, "cr_documented": 100.0, "client_latency": 3.0,
             "bus_factor": 100.0}
    if metric in fixed:
        return fixed[metric]
    if baseline is None:
        return None
    return round(baseline * 0.7, 1) if metric == "lead_time" else baseline


def judge(metric: str, now: dict, baseline: float | None, target: float | None,
          week: int | None) -> dict:
    """{"status": none | ok | off | stop, "why": code}. `stop` is the
    document's stop signal; `off` only misses the target."""
    value = now.get("value")
    if value is None:
        return {"status": "none", "why": ""}
    stop, why = False, ""
    if metric == "lead_time" and baseline is not None:
        stop = (week or 0) >= 6 and now["n"] >= 5 and value >= baseline
        why = "not_better_in_week_6"
    elif metric == "review_wait":
        last = [w["hours"] for w in now["weeks"] if w["hours"] is not None][-2:]
        stop = len(last) == 2 and all(h > REVIEW_STOP_HOURS for h in last)
        why = "two_weeks_over_2_days"
    elif metric == "failure_rate" and baseline is not None:
        stop, why = now["failed"] >= 2 and value > baseline, "over_baseline"
    elif metric == "rework" and baseline is not None:
        stop, why = now["again"] >= 2 and value >= baseline + 5, "five_points_over"
    elif metric == "cr_documented":
        stop, why = now["n"] >= 5 and value < 80, "under_80"
    elif metric == "client_latency":
        stop, why = now["over"] >= 2, "two_over_5_days"
    elif metric == "bus_factor":
        stop, why = bool(now["single"]), "single_contributor"
    elif metric == "pulse":
        stop = now["n"] >= 2 and now["first"] - value >= 0.5
        why = "down_half_a_point"
    if stop:
        return {"status": "stop", "why": why}
    if target is None:
        return {"status": "ok" if metric == "pulse" else "open", "why": "no_target"}
    up = metric in ("cr_documented", "bus_factor", "pulse")
    good = value >= target if up else value <= target
    return {"status": "ok" if good else "off", "why": ""}


def rule(rows: dict[str, dict], willing: tuple[int, int] | None) -> dict:
    """What the agreed rule says with these numbers: an aid for the
    people who decide, with the conditions that are not met."""
    stops = [m for m, r in rows.items() if r["status"] == "stop"]
    lead = rows["lead_time"]
    better = (None if lead["value"] is None or lead["baseline"] is None
              else lead["value"] < lead["baseline"])
    enough = None if willing is None else willing[0] >= 2
    conditions = {"lead_better": better, "no_stop": not stops, "two_pods": enough}
    if len(stops) >= 2 or "failure_rate" in stops:
        says = "stop"
    elif all(conditions.values()):
        says = "go"
    elif any(v is None for v in conditions.values()) and not stops:
        says = "unknown"
    else:
        says = "adjust"
    return {"says": says, "stops": stops, "conditions": conditions}
