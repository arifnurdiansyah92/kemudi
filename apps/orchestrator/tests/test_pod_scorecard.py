"""The eight metrics and the stop rules (pods/scorecard.py), with the flow
expert's examples."""

from datetime import date
from types import SimpleNamespace as Row

import pytest

from kemudi_ai.pods import scorecard as sc
from kemudi_ai.pods.board import Records
from kemudi_ai.pods.workdays import WorkCalendar

from .test_pod_clock import card as history
from .test_pod_clock import t

CAL = WorkCalendar()
PERIOD = sc.Period(date(2027, 1, 4), date(2027, 2, 12))


def bet(ref, *visits, asks=(), gates=(), pulls=(), labels=(), request=None, client=True, **kw):
    data = {"id": ref, "ref": ref, "subject": f"Bet {ref}", "lane": 1, "tags": [],
            "pulls": list(pulls), "fields": {"appetite": "M", "service_class": "Standard"},
            "project": 10, **history(*visits), **kw}
    return sc.Card(data, Records(asks=list(asks), gates=list(gates), request=request), client,
                   list(labels))


def ask(kind, asked, answered=None, answer="approved"):
    return Row(id=1, kind=kind, asked_at=t(asked), answered_at=t(answered) if answered else None,
               answer=answer if answered else None, counts={})


def compute(cards, now="12 Feb 17:00", typed=(), period=PERIOD):
    return sc.compute(cards, list(typed), period, CAL, t(now))


def live(ref, days, **kw):
    """A bet that took `days` working days from G1 to Live."""
    start = t("11 Jan 10:00")
    end = CAL.add(start.date(), days)
    return bet(ref, ("ready", "11 Jan 10:00"), ("building", "11 Jan 11:00"),
               ("client", "11 Jan 12:00"), ("live", f"{end.day} {end:%b} 14:00"), **kw)


def test_lead_time_is_a_median_and_says_what_it_leaves_out():
    stopped = bet(9, ("ready", "13 Jan 15:00"), ("building", "14 Jan 09:00"),
                  ("archived", "20 Jan 10:00"))
    running = bet(8, ("ready", "1 Feb 10:00"), ("building", "2 Feb 09:00"))
    got = compute([live(1, 6), live(2, 9), live(3, 12), stopped, running])["lead_time"]
    assert (got["value"], got["n"], got["values"]) == (9, 3, [6, 9, 12])
    assert got["stopped"] == 1 and got["open"] == [9]
    assert compute([running])["lead_time"]["value"] is None
    # Live after the period, seen at the review two weeks later: it was still
    # running when the period ended, and must not vanish from both numbers.
    after = bet(7, ("ready", "1 Feb 10:00"), ("building", "2 Feb 09:00"), ("live", "16 Feb 14:00"))
    got = compute([live(1, 6), after], now="25 Feb 10:00")["lead_time"]
    assert (got["n"], got["open"]) == (1, [9])
    small = live(4, 2)
    small.card["tags"] = ["safe-zone"]
    assert compute([small])["lead_time"]["n"] == 0


def pull(ready, seen=None, merged=None, **kw):
    return {"number": 1, "ready_at": t(ready).isoformat(), "state": "open", "draft": False,
            "first_review_at": t(seen).isoformat() if seen else None, "closed_at": None,
            "merged_at": t(merged).isoformat() if merged else None, **kw}


def test_review_wait_counts_what_still_waits():
    pulls = [pull("18 Jan 09:00", "18 Jan 12:00"), pull("18 Jan 09:00", "18 Jan 14:00"),
             pull("18 Jan 09:00", "18 Jan 15:00"),
             pull("20 Jan 09:00"), pull("19 Jan 15:00")]  # 24 h and 26 h on Friday at five
    c = bet(1, ("ready", "15 Jan 10:00"), ("building", "15 Jan 11:00"), pulls=pulls)
    got = compute([c], now="22 Jan 17:00")["review_wait"]
    assert (got["value"], got["n"]) == (6, 5)
    week = next(w for w in got["weeks"] if w["week"] == "2027-01-18")
    assert (week["hours"], week["n"]) == (6, 5)
    # One asked this morning does not make it look better.
    c.card["pulls"] = [*pulls[:3], pull("22 Jan 16:00")]
    assert compute([c], now="22 Jan 17:00")["review_wait"]["value"] == 5
    c.card["pulls"] = [pull("18 Jan 09:00", merged="18 Jan 10:00")]
    got = compute([c], now="22 Jan 17:00")["review_wait"]
    assert (got["value"], got["unreviewed"]) == (None, 1)


def g3(failed):
    return Row(gate="g3", outcome="reached", decided_at=t("10 Feb 10:00"),
               data={"result": {"failed": failed, "ai_spend": 300000}})


def test_failed_releases_and_rework():
    back = bet(6, ("ready", "11 Jan 10:00"), ("building", "12 Jan 10:00"),
               ("client", "14 Jan 10:00"), ("live", "18 Jan 10:00"), ("building", "20 Jan 10:00"),
               ("live", "22 Jan 10:00"))
    cards = [*(live(i, 5 + i) for i in range(1, 6)), back]
    got = compute(cards)
    assert (got["failure_rate"]["value"], got["failure_rate"]["failed"]) == (16.7, 1)
    assert got["failure_rate"]["refs"] == [6]
    assert (got["rework"]["value"], got["rework"]["n"], got["rework"]["again"]) == (16.7, 6, 1)
    back.records.gates.append(g3(failed=False))  # G3 knows better than the board
    assert compute(cards)["failure_rate"]["failed"] == 0


def test_documented_change_requests():
    def made(ref, received, labelled):
        label = Row(label="cr_candidate", clause="Pasal 4.2", at=t(labelled))
        return bet(ref, ("intake", labelled), labels=[label],
                   request=Row(received_on=received, related_ref=None))

    cards = [made(1, "2027-01-18", "19 Jan 10:00"), made(2, "2027-01-22", "25 Jan 16:00"),
             made(3, "2027-01-18", "21 Jan 10:00")]
    typed = [Row(id=1, metric="outside", on="2027-01-29", value=1, of=None)]
    got = compute(cards, typed=typed)["cr_documented"]
    assert (got["value"], got["n"], got["late"], got["outside"]) == (50, 4, 1, 1)


def test_the_clients_latency():
    cards = [bet(1, ("shaping", "12 Jan 10:00"), asks=[
                ask("g1", "14 Jan 10:00", "18 Jan 10:00"), ask("uat", "20 Jan 10:00", "21 Jan 10:00"),
                ask("clarification", "12 Jan 10:00", "29 Jan 10:00")]),
             bet(2, ("shaping", "12 Jan 10:00"), asks=[ask("g1", "14 Jan 10:00")])]
    got = compute(cards, now="22 Jan 10:00")["client_latency"]
    assert (got["value"], got["values"], got["over"]) == (2, [1, 2, 6], 1)
    cards[1].client = False  # an internal product has no client to wait for
    assert compute(cards, now="22 Jan 10:00")["client_latency"]["values"] == [1, 2]


def test_typed_numbers():
    typed = [Row(id=i, metric=m, on=on, value=v, of=of) for i, (m, on, v, of) in enumerate([
        ("pulse", "2027-01-08", 4.2, None), ("pulse", "2027-01-19", 3.6, None),
        ("modules", "2027-01-19", 3, 4)])]
    got = compute([], typed=typed)
    assert (got["pulse"]["value"], got["pulse"]["first"], got["pulse"]["n"]) == (3.6, 4.2, 2)
    assert (got["bus_factor"]["value"], got["bus_factor"]["single"]) == (75, 1)


@pytest.mark.parametrize("values,days,everyone", [
    ([1, 2, 3, 4, 5], None, False), ([1, 2, 3, 4, 5, 6], 6, True),
    (list(range(1, 13)), 12, True), (list(range(1, 14)), 12, False)])
def test_the_service_level(values, days, everyone):
    got = sc.percentile85(values)
    assert (got["days"], got["all"], got["n"]) == (days, everyone, len(values))


def test_where_the_days_went():
    c = bet(1, ("ready", "18 Jan 09:00"), ("building", "19 Jan 09:00"), ("review", "21 Jan 09:00"),
            ("client", "22 Jan 13:00"), ("live", "26 Jan 13:00"))
    row = compute([c])["extra"]["where"][0]
    assert (row["build"], row["review"], row["client"]) == (3, 1.5, 2)


# --- targets and signals ----------------------------------------------------------------


def judge(metric, now, baseline=None, target=None, week=None):
    return sc.judge(metric, now, baseline, target, week)["status"]


def test_the_proposed_targets():
    assert sc.default_target("lead_time", 20) == 14
    assert sc.default_target("lead_time", None) is None
    assert sc.default_target("review_wait", None) == 8
    assert sc.default_target("pulse", 4.1) == 4.1


def test_stop_signals():
    lead = {"value": 20, "n": 5}
    assert judge("lead_time", lead, 20, 14, week=5) == "off"
    assert judge("lead_time", lead, 20, 14, week=6) == "stop"
    assert judge("lead_time", {"value": 20, "n": 4}, 20, 14, week=6) == "off"
    assert judge("lead_time", {"value": 13, "n": 6}, 20, 14, week=6) == "ok"
    weeks = [{"hours": h} for h in (4, 17, None, 18)]
    assert judge("review_wait", {"value": 12, "weeks": weeks}, None, 8) == "stop"
    assert judge("review_wait", {"value": 12, "weeks": weeks[:2]}, None, 8) == "off"
    # 1 of 6 failed against 15%: one bad release is not a trend.
    assert judge("failure_rate", {"value": 16.7, "failed": 1}, 15, 15) == "off"
    assert judge("failure_rate", {"value": 33.3, "failed": 2}, 15, 15) == "stop"
    assert judge("rework", {"value": 19, "again": 2}, 15, 15) == "off"
    assert judge("rework", {"value": 20, "again": 2}, 15, 15) == "stop"
    assert judge("cr_documented", {"value": 75, "n": 4}, None, 100) == "off"
    assert judge("cr_documented", {"value": 75, "n": 5}, None, 100) == "stop"
    assert judge("client_latency", {"value": 2, "over": 2}, None, 3) == "stop"
    assert judge("bus_factor", {"value": 100, "single": 0}, None, 100) == "ok"
    assert judge("pulse", {"value": 3.7, "n": 3, "first": 4.2}, 4.2, 4.2) == "stop"
    assert judge("pulse", {"value": 3.8, "n": 3, "first": 4.2}, 4.2, 4.2) == "off"
    assert judge("lead_time", {"value": None, "n": 0}, 20, 14, week=6) == "none"
    assert judge("rework", {"value": 10, "again": 1}) == "open"


def rows(**status):
    out = {m: {"status": "ok"} for m in sc.METRICS}
    out["lead_time"] = {"status": "ok", "value": 14, "baseline": 20}
    for metric, value in status.items():
        out[metric]["status"] = value
    return out


def test_the_agreed_rule():
    assert sc.rule(rows(), (2, 3))["says"] == "go"
    got = sc.rule(rows(), (1, 3))
    assert got["says"] == "adjust" and got["conditions"]["two_pods"] is False
    assert sc.rule(rows(rework="stop"), (3, 3))["says"] == "adjust"
    assert sc.rule(rows(rework="stop", pulse="stop"), (3, 3))["says"] == "stop"
    assert sc.rule(rows(failure_rate="stop"), (3, 3))["says"] == "stop"
    assert sc.rule(rows(), None)["says"] == "unknown"
