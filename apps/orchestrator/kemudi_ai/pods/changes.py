"""A change request from the label to the signed addendum: its states, who
moves it, its estimate, and when work may start.

Effort is counted for people around the agent, never from the agent's own
time, and the classifier's guess is not used: people estimate, and the
G3 reviews show how far off they were.
"""

from datetime import date, timedelta

STATES = ("recorded", "estimating", "deciding", "offered", "drafting", "signing", "signed",
          "postponed", "rejected", "free", "withdrawn")
CLOSED = ("signed", "rejected", "free", "withdrawn")
# Working days a state may take before it is late; "sla": the client's.
DEADLINE: dict[str, int | str] = {"recorded": 1, "estimating": 2, "deciding": 2,
                                  "offered": "sla", "drafting": 2, "signing": "sla"}
OUTCOMES = ("accept", "negotiate", "postpone", "reject", "free")
AM_POSITIONS = ("agree", "object", "silent")

# The human work of a change, steering the agent included: it is a third of PD
# Technical's week and nobody's line in the documents.
LINES = ("spec", "steering", "review", "integration", "uat", "hypercare")
# On the human subtotal only. First guesses: recalibrate from the G3 reviews.
BUFFER = {1: 10, 2: 20, 3: 30}
STEP = 0.25
INTERIM_DAYS = 10
FREE_WARNING = 0.05  # of the contract's value, given away in total
CAP = 0.10  # net change to the contract's value before the PMO is asked


class ChangeError(ValueError):
    def __init__(self, code: str, text: str):
        super().__init__(text)
        self.code = code


def clean_estimate(raw: dict, *, tier: int, man_month: bool = False) -> dict:
    """{"lines": [{"key", "role", "days", "rate"}], "ai_idr", "buffer_pct",
    "note"}, checked. The rates are copied in: a later rate card does not
    change an offer."""
    lines = []
    for row in raw.get("lines") or []:
        key = row.get("key")
        if key not in LINES:
            raise ChangeError("line", f"unknown line {key!r}")
        try:
            days, rate = float(row.get("days") or 0), int(row.get("rate") or 0)
        except (TypeError, ValueError) as e:
            raise ChangeError("number", "days and rates are numbers") from e
        if days < 0 or rate < 0 or abs(days / STEP - round(days / STEP)) > 1e-9:
            raise ChangeError("step", "count in quarters of a day")
        if days:
            lines.append({"key": key, "role": str(row.get("role") or "")[:60], "days": days,
                          "rate": rate})
    ai = raw.get("ai_idr") or 0
    try:
        ai = int(ai)
    except (TypeError, ValueError) as e:
        raise ChangeError("number", "the AI cost is an amount in Rupiah") from e
    if ai < 0:
        raise ChangeError("number", "the AI cost is an amount in Rupiah")
    pct = raw.get("buffer_pct")
    pct = (0 if man_month else BUFFER[tier]) if pct is None else int(pct)
    if not 0 <= pct <= 100:
        raise ChangeError("buffer", "the buffer is a percentage")
    note = str(raw.get("note") or "").strip()[:2000]
    present = {line["key"] for line in lines}
    if lines and not {"review", "uat"} <= present and not note:
        raise ChangeError("zero", "no review or UAT: say why in the note")
    return {"lines": lines, "ai_idr": ai, "buffer_pct": pct, "note": note}


def totals(estimate: dict) -> dict:
    lines = estimate.get("lines") or []
    human = sum(round(x["days"] * x["rate"]) for x in lines)
    buffer = round(human * (estimate.get("buffer_pct") or 0) / 100)
    ai = estimate.get("ai_idr") or 0
    return {"days": sum(x["days"] for x in lines), "human_idr": human, "buffer_idr": buffer,
            "ai_idr": ai, "total_idr": human + buffer + ai}


def client_lines(estimate: dict) -> list[dict]:
    """What the client sees: one amount per line with the buffer spread into
    the human lines (as its own line procurement strikes it out), and the AI
    cost on its own. The rounding rest goes to the largest line."""
    t = totals(estimate)
    per: dict[str, int] = {}
    for x in estimate.get("lines") or []:
        per[x["key"]] = per.get(x["key"], 0) + round(x["days"] * x["rate"])
    factor = 1 + (estimate.get("buffer_pct") or 0) / 100
    out = {k: round(v * factor) for k, v in per.items()}
    if out:
        biggest = max(out, key=lambda k: out[k])
        out[biggest] += t["human_idr"] + t["buffer_idr"] - sum(out.values())
    rows = [{"key": k, "amount_idr": out[k]} for k in LINES if k in out]
    if t["ai_idr"]:
        rows.append({"key": "ai", "amount_idr": t["ai_idr"]})
    return rows


def work_allowed(state: str, interim_on: date | None, buyer: str, today: date, cal) -> bool:
    """Work on a CR starts with the signed addendum, with the client's interim
    approval in writing (10 working days, never for government: work ahead of
    an addendum is an audit finding), or when it was given away and the
    client was told."""
    if state in ("signed", "free"):
        return True
    if interim_on is None or buyer == "government" or state in CLOSED:
        return False
    return today <= cal.add(interim_on, INTERIM_DAYS)


def share_of_contract(value_idr: int | None, amounts: list[int]) -> float | None:
    """The net of signed and open change requests against the contract."""
    return sum(amounts) / value_idr if value_idr else None


def deadline(state: str, since: date, sla: int, cal) -> date | None:
    n = DEADLINE.get(state)
    if n is None:
        return None
    return cal.add(since, sla if n == "sla" else int(n))


def next_day(d: date) -> date:
    return d + timedelta(days=1)
