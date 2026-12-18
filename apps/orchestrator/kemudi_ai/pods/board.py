"""One card as the board shows it: its clock, its next gate, and the one thing
somebody has to act on. Pure; `now` comes from the caller.

Amber: the pod acts today. Red: it goes to the Delivery Manager or the
account manager. A card without a signal needs nobody.
"""

from dataclasses import dataclass, field
from datetime import datetime, timedelta

from . import clock, gates
from .clock import Wait, parse
from .settings import SLA_DAYS, ClusterRules

CR_HOLD = "Menunggu CR-"  # Taiga's block note on a card that waits for its CR
SAFE_ZONE = "safe-zone"


@dataclass
class Records:
    """What this service keeps about one card, newest last."""

    gates: list = field(default_factory=list)  # PodGate
    checks: dict = field(default_factory=dict)  # {(gate, item): PodCheck}
    asks: list = field(default_factory=list)  # PodAsk
    label: object = None  # PodLabel
    progress: object = None  # PodProgress
    request: object = None  # PodRequest
    change: object = None  # PodChange


def kind(card: dict) -> str:
    """expedite | small | bet. Small work (safe zone, Intangible) has no
    gates, no appetite and no place in the numbers."""
    service = (card.get("fields") or {}).get("service_class")
    if card.get("lane") == "expedite" or service == "Expedite":
        return "expedite"
    if SAFE_ZONE in (card.get("tags") or []) or service == "Intangible":
        return "small"
    return "bet"


def waits(records: Records) -> list[Wait]:
    return [Wait(a.kind, parse(a.asked_at), parse(a.answered_at), a.answer)
            for a in records.asks if a.answer != "withdrawn"]


def open_ask(records: Records):
    """The question the client still has to answer."""
    return next((a for a in reversed(records.asks) if a.answer is None), None)


def restarted(records: Records) -> datetime | None:
    """When the bet last got another direction. What the client signed, tested
    or was asked before that was about something else."""
    return max((parse(g.decided_at) for g in records.gates
                if g.gate == "g0" and g.outcome == "reshape"), default=None)


def counts_from(kind: str, card: dict, records: Records) -> datetime | None:
    """From when an answer of this kind is about the bet as it is now: a
    reshape starts over, and a bet that was live and came back is accepted
    anew."""
    anew = restarted(records)
    if kind != "uat":
        return anew
    visits = clock.stays(card)
    live = next((s.enter for s in visits if s.stage == "live"), None)
    back = clock.sent_back(visits, live, "live") if live else None
    return max((x for x in (anew, back) if x is not None), default=None)


def signoff(records: Records) -> str | None:
    """The client's answer to G1, as `answer_state` says it."""
    return answer_state(records, "g1", restarted(records))


def tests(records: Records):
    """The last count of acceptance tests, unless it was another direction's."""
    p, anew = records.progress, restarted(records)
    return p if p is None or anew is None or parse(p.at) >= anew else None


def answer_state(records: Records, kind: str, after: datetime | None = None) -> str | None:
    """None (not asked) | open | approved | notes_open | rejected, from the
    newest question of that kind. "Approved with notes" counts once its notes
    are closed (`counts.open_notes`, kept by asking.py)."""
    rows = [a for a in records.asks if a.kind == kind and a.answer != "withdrawn"
            and (after is None or parse(a.asked_at) >= after)]
    if not rows:
        return None
    a = rows[-1]
    if a.answer is None:
        return "open"
    if a.answer == "approved":
        return "approved"
    if a.answer == "approved_with_notes":
        return "notes_open" if (a.counts or {}).get("open_notes") else "approved"
    return "rejected"


def passed(records: Records, card: dict | None = None) -> set[str]:
    """Gates with a pass on record that still holds: a reshaped bet starts
    over, and one sent back to the pod needs its G2 again."""
    visits = clock.stays(card) if card else []
    out: set[str] = set()
    for g in records.gates:
        if g.gate == "g0":
            if g.outcome == "split":  # what is finished keeps its G1
                out.add("g0")
            else:
                out = {"g0"} if g.outcome in gates.PASSES["g0"] else set()
        elif g.outcome not in gates.PASSES[g.gate]:
            out.discard(g.gate)
        elif g.gate == "g1" or clock.sent_back(visits, parse(g.decided_at)) is None:
            out.add(g.gate)
    return out


def size(card: dict, records: Records) -> str | None:
    """The appetite G0 decided; the field only while there is no decision."""
    for g in reversed(records.gates):
        if g.gate == "g0" and g.outcome in gates.PASSES["g0"] and (g.data or {}).get("appetite"):
            return g.data["appetite"]
    return (card.get("fields") or {}).get("appetite")


def _since_g0(card: dict, records: Records) -> dict:
    """A G0 decision on a bet that is already being built (reshaped, split)
    starts a new appetite then and there: its history before that is another
    bet's."""
    last = next((g for g in reversed(records.gates)
                 if g.gate == "g0" and g.outcome in ("reshape", "split")), None)
    if last is None:
        return card
    at = parse(last.decided_at)
    log = [e for e in card.get("log") or [] if parse(e["at"]) >= at]
    before = [s for s in clock.stays(card) if s.enter < at]
    if not before:
        return card
    return {**card, "created": at, "first_stage": before[-1].stage, "log": log}


def _g2_passes(card: dict, records: Records) -> list[datetime]:
    """When G2 stopped the clock. Not a pass of the direction before a reshape,
    nor one the bet had come back from when it was split: with its history cut
    there (`_since_g0`), such a pass would stop the new clock for good."""
    anew, visits = restarted(records), clock.stays(card)
    split = max((parse(g.decided_at) for g in records.gates
                 if g.gate == "g0" and g.outcome == "split"), default=None)
    out = []
    for g in records.gates:
        if g.gate != "g2" or g.outcome != "pass":
            continue
        at = parse(g.decided_at)
        back = clock.sent_back(visits, at)
        if (anew is None or at >= anew) and not (split and back and back <= split):
            out.append(at)
    return out


def appetite(card: dict, records: Records, rules: ClusterRules, now: datetime) -> clock.Clock:
    return clock.appetite(rules.calendar, _since_g0(card, records), size(card, records),
                          waits(records), _g2_passes(card, records), now)


def facts(card: dict, records: Records, internal: bool, work_allowed: bool = False,
          outcome: dict | None = None) -> gates.Facts:
    label = None
    if records.label is not None:
        label = {"label": records.label.label, "clause": records.label.clause,
                 "work_allowed": work_allowed}
    return gates.Facts(internal=internal, fields=card.get("fields") or {}, label=label,
                       checks=records.checks,
                       uat=answer_state(records, "uat", counts_from("uat", card, records)),
                       signoff=signoff(records), outcome=outcome or {})


# --- what needs somebody -----------------------------------------------------------

# Worst first; the board shows the first one, the sheet all of them.
SIGNALS = (
    "incident", "appetite_spent", "blocked", "signoff_missing", "client_late",
    "review_waiting", "gate_unrecorded", "client_due", "client_remind", "past_half",
    "last_day", "ask_unrecorded",
    "g3_due", "age", "label_missing")
RED = {"incident", "appetite_spent", "blocked", "signoff_missing", "client_late",
       "review_waiting"}
# Columns a bet only reaches with the direction signed by the client.
SIGNED = ("ready", "building", "review", "client")


def signals(card: dict, records: Records, rules: ClusterRules, internal: bool,
            now: datetime, ticker: clock.Clock | None = None) -> list[dict]:
    cal, stage, what = rules.calendar, card.get("stage"), kind(card)
    if stage in (None, "reviewed", "archived"):
        return []
    found: dict[str, dict] = {}
    entered = clock.entered(card)
    ticker = ticker or appetite(card, records, rules, now)
    done = passed(records, card)
    ended = "g2" in done

    if what == "expedite" and stage != "live":
        started = parse(card["created"])
        found["incident"] = {"minutes": int((now - started).total_seconds() // 60)}
    if what == "bet" and ticker.spent and ticker.state != "ended":
        found["appetite_spent"] = {"used": ticker.used, "total": ticker.total}

    held = str(card.get("blocked_note") or "").startswith(CR_HOLD)
    since = clock.blocked_since(card)
    if since is not None and not held:
        found["blocked"] = {"hours": round(cal.hours(since, now), 1),
                            "days": cal.days(since, now),
                            # After a working day it is the Delivery Manager's.
                            "escalate": cal.hours(since, now) > rules.limits["blocked_hours"],
                            "note": card.get("blocked_note") or ""}

    ask = open_ask(records)
    if ask is not None:
        sla = ask.sla_days or SLA_DAYS
        asked = parse(ask.asked_at)
        due, today = cal.due(asked, sla), cal.today(now)
        info = {"ask": ask.id, "kind": ask.kind, "day": cal.days(asked, now), "sla": sla,
                "due": due}
        if today > due:
            found["client_late"] = info
        elif today == due:
            found["client_due"] = info
        elif today >= cal.add(due, -1) and sla > 1 and ask.reminded_at is None:
            found["client_remind"] = info
    elif stage == "client" and what == "bet" and answer_state(
            records, "uat", counts_from("uat", card, records)) is None:
        found["ask_unrecorded"] = {}

    waiting = _review_wait(card, stage, entered, cal, now)
    if waiting is not None and waiting[0] > rules.limits["review_hours"]:
        found["review_waiting"] = {"hours": round(waiting[0], 1), "pull": waiting[1]}

    if what == "bet":
        missing = gates.unrecorded(stage, done)
        if missing is not None:
            found["gate_unrecorded"] = {"gate": missing}
        signed = signoff(records)
        if stage in SIGNED and "g1" in done and signed != "approved":
            found["signoff_missing"] = {"state": signed or "missing"}
        if ticker.state in ("running", "paused") and not ended:
            if ticker.past_half and not ticker.spent:
                p = tests(records)
                if p is None or p.total == 0:
                    found["past_half"] = {"passed": None, "total": None}
                elif p.passed * 2 < p.total:
                    found["past_half"] = {"passed": p.passed, "total": p.total}
            if ticker.state == "running" and ticker.out()["on_last_day"]:
                found["last_day"] = {"total": ticker.total}
        if stage == "live":
            due = g3_due(card, rules)
            if cal.today(now) >= due:
                found["g3_due"] = {"due": due}

    limit = rules.limits.get(stage)
    if limit and what != "expedite" and not held:
        days = cal.days(entered, now)
        if stage == "shaping" and ask is not None:
            days = cal.days(entered, parse(ask.asked_at))  # the client's time, not the pod's
        if days > limit:
            found["age"] = {"days": days, "limit": limit, "stage": stage}
    if (stage == "intake" and what == "bet" and not internal and records.label is None
            and cal.days(parse(card["created"]), now) >= 1):
        found["label_missing"] = {}

    return [{"code": code, "level": "red" if code in RED else "amber", **found[code]}
            for code in SIGNALS if code in found]


def _review_wait(card: dict, stage: str, entered: datetime, cal, now: datetime):
    """(working hours, pull request number) of the longest wait for a first
    human review. Without pull request events the column's own age stands in."""
    pulls = [p for p in card.get("pulls") or [] if p["state"] == "open" and not p["draft"]
             and p.get("ready_at")]
    unseen = [p for p in pulls if not p.get("first_review_at")]
    if unseen:
        p = min(unseen, key=lambda p: parse(p["ready_at"]))
        return cal.hours(parse(p["ready_at"]), now), p["number"]
    if stage == "review" and not card.get("pulls"):
        return cal.hours(entered, now), None
    return None


def g3_due(card: dict, rules: ClusterRules):
    """Two weeks after the bet first went live, on a working day; the date in
    the field wins (somebody planned it)."""
    planned = (card.get("fields") or {}).get("g3_date")
    if planned:
        return parse(planned).date()
    live = next((s.enter for s in clock.stays(card) if s.stage == "live"), clock.entered(card))
    return rules.calendar.next_workday(rules.calendar.today(live) + timedelta(days=14))


def view(card: dict, records: Records, rules: ClusterRules, internal: bool, now: datetime,
         work_allowed: bool = False) -> dict:
    """The card's part of the board."""
    what, stage = kind(card), card.get("stage")
    ticker = appetite(card, records, rules, now)
    done = passed(records, card)
    ask, count = open_ask(records), tests(records)
    out = {
        "id": card["id"], "ref": card["ref"], "kind": what, "stage": stage,
        "lane": card.get("lane"),
        "clock": ticker.out() if what == "bet" else None,
        "signals": signals(card, records, rules, internal, now, ticker),
        "label": ({"label": records.label.label, "clause": records.label.clause}
                  if records.label is not None else None),
        "ask": ({"id": ask.id, "kind": ask.kind, "asked_at": parse(ask.asked_at),
                 "due": rules.calendar.due(parse(ask.asked_at), ask.sla_days or SLA_DAYS)}
                if ask is not None else None),
        "tests": ({"passed": count.passed, "total": count.total, "at": parse(count.at)}
                  if count is not None else None),
        "gate": None, "passed": sorted(done),
        # The client's answer to G1: None | open | approved | notes_open | rejected
        "signoff": signoff(records) if what == "bet" else None,
        "days_in_stage": rules.calendar.days(clock.entered(card), now),
        "change": ({"number": records.change.number, "state": records.change.state}
                   if records.change is not None else None),
    }
    target = gates.next_gate(stage, done)
    if what == "bet" and target:
        found = gates.items(target, facts(card, records, internal, work_allowed))
        out["gate"] = {"gate": target, "ready": sum(i.ok for i in found), "of": len(found),
                       "missing": [i.key for i in gates.blocking(found)]}
    return out
