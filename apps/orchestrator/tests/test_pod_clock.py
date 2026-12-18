"""Working days, the appetite clock and lead time, with the flow expert's own
examples (docs/superpowers/specs/2026-12-17-pod-workflow-design.md)."""

from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest

from kemudi_ai.pods.clock import Wait, appetite, blocked_since, lead, moves
from kemudi_ai.pods.holidays import HOLIDAYS
from kemudi_ai.pods.workdays import WorkCalendar

WIB = ZoneInfo("Asia/Jakarta")
CAL = WorkCalendar()


def t(text: str) -> datetime:
    """ "14 Jan 15:00" in WIB; December is 2026, the rest 2027."""
    day, month, clock = text.split()
    year = 2026 if month in ("Dec", "Nov") else 2027
    return datetime.strptime(f"{day} {month} {year} {clock}", "%d %b %Y %H:%M").replace(tzinfo=WIB)


def d(text: str) -> date:
    return t(text + " 00:00").date()


def card(*visits, blocked=False, **kw):
    """card(("building", "11 Jan 09:40"), ...): the first one is where and
    when the card was made."""
    (first, created), *rest = visits
    log, prev = [], first
    for stage, at in rest:
        log.append({"at": t(at).isoformat(), "stage": [prev, stage]})
        prev = stage
    return {"created": t(created).isoformat(), "first_stage": first, "stage": prev, "log": log,
            "blocked": blocked, **kw}


# --- the calendar ------------------------------------------------------------------


@pytest.mark.parametrize("asked,n,holidays,due", [
    ("15 Dec 14:00", 3, [], "18 Dec"),
    ("15 Jan 17:30", 3, [], "21 Jan"),          # after hours: day 0 is Monday
    ("15 Jan 10:00", 3, ["2027-01-18"], "21 Jan"),
    ("4 Mar 10:00", 3, HOLIDAYS, "17 Mar"),     # Nyepi and Lebaran in between
])
def test_client_sla(asked, n, holidays, due):
    assert WorkCalendar(holidays).due(t(asked), n) == d(due)


def test_days_between():
    assert CAL.days(t("15 Dec 14:00"), t("18 Dec 16:30")) == 3
    assert CAL.days(t("13 Jan 10:00"), t("21 Jan 12:00")) == 6
    assert CAL.days(t("15 Dec 10:00"), t("21 Dec 09:00")) == 4
    assert CAL.days(t("15 Jan 10:00"), t("17 Jan 10:00")) == 0  # a Sunday ends on Friday
    # 10:30 UTC on Friday is 17:30 WIB: day 0 is Monday the 18th.
    assert CAL.day0(datetime.fromisoformat("2027-01-15T10:30:00+00:00")) == date(2027, 1, 18)


def test_hours_between():
    assert CAL.hours(t("14 Jan 15:00"), t("15 Jan 11:00")) == 4
    assert CAL.hours(t("15 Jan 16:30"), t("18 Jan 09:30")) == 1
    assert CAL.hours(t("16 Jan 10:00"), t("17 Jan 10:00")) == 0


# --- the appetite ---------------------------------------------------------------------


def clock(c, size, now, waits=(), g2=(), cal=CAL):
    return appetite(cal, c, size, list(waits), [t(x) for x in g2], t(now))


@pytest.mark.parametrize("size,midpoint,last", [
    ("S", "13 Jan", "15 Jan"), ("M", "18 Jan", "22 Jan"), ("L", "25 Jan", "5 Feb")])
def test_midpoint_and_last_day(size, midpoint, last):
    c = card(("ready", "8 Jan 10:00"), ("building", "11 Jan 09:40"))
    assert clock(c, size, "11 Jan 10:00").last_day == d(last)
    day = d(midpoint)
    before = CAL.add(day, -1)
    assert not clock(c, size, f"{before.day} {before:%b} 16:00").past_half
    assert clock(c, size, f"{midpoint} 09:01").past_half


def test_the_breaker_closes_at_five_on_the_last_day():
    c = card(("ready", "8 Jan 10:00"), ("building", "11 Jan 09:40"))
    friday = clock(c, "S", "15 Jan 10:00")
    assert friday.out()["on_last_day"] and not friday.spent
    assert clock(c, "S", "15 Jan 17:00").spent
    monday = clock(c, "S", "18 Jan 09:30")
    assert (monday.used, monday.total, monday.spent) == (6, 5, True)  # "Day 6 of 5"


def test_waiting_for_the_client_stops_the_clock():
    c = card(("ready", "13 Jan 10:00"), ("building", "14 Jan 15:00"), ("client", "19 Jan 11:00"))
    thursday = clock(c, "M", "21 Jan 12:00")
    assert (thursday.used, thursday.state, thursday.last_day) == (4, "paused", None)
    back = card(("ready", "13 Jan 10:00"), ("building", "14 Jan 15:00"),
                ("client", "19 Jan 11:00"), ("building", "22 Jan 10:00"))
    assert clock(back, "M", "22 Jan 10:30").last_day == d("29 Jan")
    late = card(("ready", "13 Jan 10:00"), ("building", "14 Jan 15:00"),
                ("client", "19 Jan 11:00"), ("building", "22 Jan 18:30"))
    assert clock(late, "M", "22 Jan 18:31").last_day == d("1 Feb")


def test_holidays_do_not_use_the_appetite():
    c = card(("ready", "3 Feb 10:00"), ("building", "4 Feb 09:30"))
    cal = WorkCalendar(["2027-02-08"])
    assert clock(c, "S", "4 Feb 10:00", cal=cal).last_day == d("11 Feb")
    # The real calendar has collective leave on Friday the 5th instead.
    assert clock(c, "S", "4 Feb 10:00", cal=WorkCalendar(HOLIDAYS)).last_day == d("11 Feb")
    assert clock(c, "S", "4 Feb 10:00").last_day == d("10 Feb")


def test_the_answer_counts_not_the_column():
    """Approved on Thursday with the card left where it was: the clock went on,
    and G2 ended it, so the release window cannot trip the breaker."""
    c = card(("ready", "15 Jan 10:00"), ("building", "18 Jan 09:10"),
             ("client", "26 Jan 10:00"), ("live", "2 Feb 14:00"))
    waits = [Wait("uat", t("26 Jan 10:00"), t("28 Jan 14:00"), "approved")]
    done = clock(c, "M", "3 Feb 10:00", waits, g2=["29 Jan 11:00"])
    assert (done.used, done.state, done.spent) == (9, "ended", False)
    waiting = card(("ready", "15 Jan 10:00"), ("building", "18 Jan 09:10"),
                   ("client", "26 Jan 10:00"))
    assert clock(waiting, "M", "28 Jan 15:00", waits).state == "running"
    assert clock(waiting, "M", "1 Feb 15:00", waits, g2=["29 Jan 11:00"]).state == "ended"


def test_a_question_in_building_does_not_stop_the_clock():
    c = card(("ready", "8 Jan 10:00"), ("building", "11 Jan 09:40"))
    waits = [Wait("clarification", t("12 Jan 10:00"))]
    assert clock(c, "M", "14 Jan 10:00", waits).used == 4


def test_shaping_again_starts_a_new_appetite():
    c = card(("ready", "8 Jan 10:00"), ("building", "11 Jan 09:40"), ("shaping", "18 Jan 10:00"),
             ("ready", "20 Jan 10:00"), ("building", "21 Jan 09:30"))
    assert clock(c, "S", "21 Jan 12:00").used == 1
    assert clock(card(("intake", "8 Jan 10:00")), "S", "21 Jan 12:00").state == "idle"


def test_ready_is_no_way_to_stop_the_clock():
    c = card(("ready", "8 Jan 10:00"), ("building", "11 Jan 09:40"), ("ready", "12 Jan 10:00"))
    got = clock(c, "M", "14 Jan 10:00")
    assert (got.used, got.state) == (4, "running")


def test_no_size_no_total():
    got = clock(card(("building", "11 Jan 09:40")), None, "12 Jan 10:00")
    assert (got.used, got.total, got.last_day, got.spent, got.past_half) == (
        2, None, None, False, False)


# --- lead time ------------------------------------------------------------------------------


def test_lead_time_is_g1_to_the_first_live():
    c = card(("intake", "11 Jan 10:00"), ("ready", "13 Jan 15:00"), ("building", "14 Jan 09:00"),
             ("client", "27 Jan 09:00"), ("live", "29 Jan 14:00"))
    got = lead(CAL, c)
    assert (got.days, got.rework, got.stopped, got.skipped) == (12, False, False, ())
    again = card(("ready", "13 Jan 15:00"), ("client", "27 Jan 09:00"), ("live", "29 Jan 14:00"),
                 ("building", "2 Feb 09:00"), ("live", "5 Feb 10:00"), ("reviewed", "12 Feb 10:00"),
                 ("archived", "25 Feb 10:00"))
    got = lead(CAL, again)
    assert (got.days, got.rework, got.stopped) == (12, True, False)


def test_going_back_to_g0_keeps_the_first_start():
    c = card(("ready", "8 Jan 14:00"), ("intake", "18 Jan 10:00"), ("ready", "19 Jan 10:00"),
             ("live", "25 Jan 15:00"))
    got = lead(CAL, c)
    assert got.days == 11 and got.skipped == ("client",)


def test_a_stopped_bet_has_no_lead_time():
    got = lead(CAL, card(("ready", "13 Jan 15:00"), ("building", "14 Jan 09:00"),
                         ("archived", "20 Jan 10:00")))
    assert got.days is None and got.stopped


def test_a_slipped_drag_never_happened():
    c = card(("ready", "13 Jan 15:00"), ("review", "14 Jan 09:00"), ("live", "15 Jan 10:00"),
             ("review", "15 Jan 10:04"))
    assert len(moves(c)) == 1 and lead(CAL, c).live is None and not lead(CAL, c).rework


def test_only_uat_sends_a_bet_back_as_rework():
    c = card(("ready", "13 Jan 15:00"), ("building", "14 Jan 09:00"), ("client", "18 Jan 10:00"),
             ("building", "20 Jan 10:00"))
    ask = Wait("clarification", t("18 Jan 10:00"), t("20 Jan 09:00"), "approved")
    uat = Wait("uat", t("18 Jan 10:00"), t("20 Jan 09:00"), "rejected")
    assert not lead(CAL, c, [ask]).rework
    assert lead(CAL, c, [uat]).rework and lead(CAL, c, []).rework


def test_blocked_since():
    c = card(("building", "14 Jan 09:00"), blocked=True)
    c["log"] = [{"at": t("15 Jan 10:00").isoformat(), "blocked": True},
                {"at": t("15 Jan 11:00").isoformat(), "blocked": False},
                {"at": t("18 Jan 10:00").isoformat(), "blocked": True}]
    assert blocked_since(c) == t("18 Jan 10:00")
    assert blocked_since({**c, "blocked": False}) is None
    assert CAL.hours(blocked_since(c), t("19 Jan 10:00")) == 8
