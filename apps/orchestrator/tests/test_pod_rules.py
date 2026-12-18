"""Gates, signals, labels, the client's answers and the CR estimate: the pure
rules, with the experts' examples."""

from types import SimpleNamespace as Row

import pytest

from kemudi_ai.pods import asks, board, changes, gates, labels
from kemudi_ai.pods.board import Records
from kemudi_ai.pods.settings import ClusterRules

from .test_pod_clock import card as history
from .test_pod_clock import d, t

RULES = ClusterRules(Row(calendar={"holidays": {}}, limits={}))


def card(*visits, fields=None, **kw):
    return {"id": 1, "ref": 127, "lane": 1, "tags": [], "pulls": [], "blocked_note": "",
            "fields": {"appetite": "M", "service_class": "Standard", **(fields or {})},
            **history(*visits), **kw}


def gate(name, outcome="pass", at="13 Jan 10:00", **data):
    return Row(gate=name, outcome=outcome, decided_at=t(at), data=data)


def ask(kind="uat", asked="15 Jan 10:00", answer=None, answered=None, **kw):
    return Row(**{"id": 5, "kind": kind, "asked_at": t(asked), "answer": answer, "sla_days": 3,
                  "answered_at": t(answered) if answered else None, "counts": {},
                  "reminded_at": None, **kw})


G01 = [gate("g0", at="11 Jan 10:00"), gate("g1", at="12 Jan 10:00")]


def signed(gates=G01, asks=(), **kw):
    """The records of a bet whose direction the client has signed."""
    yes = ask("g1", asked="7 Dec 10:00", answer="approved", answered="8 Dec 10:00")
    return Records(gates=list(gates), asks=[yes, *asks], **kw)


def codes(c, records, now, internal=False):
    return [s["code"] for s in board.signals(c, records, RULES, internal, t(now))]


# --- signals ----------------------------------------------------------------------


def test_past_half_asks_for_the_tests():
    c = card(("ready", "12 Jan 15:00"), ("building", "13 Jan 09:30"))
    counted = signed(progress=Row(passed=3, total=12, at=t("20 Jan 09:00")))
    s = board.signals(c, counted, RULES, False, t("20 Jan 10:00"))[0]
    assert (s["code"], s["level"], s["passed"], s["total"]) == ("past_half", "amber", 3, 12)
    view = board.view(c, counted, RULES, False, t("20 Jan 10:00"))
    assert (view["clock"]["used"], view["clock"]["last_day"]) == (6, d("26 Jan"))
    half = signed(progress=Row(passed=6, total=12, at=t("20 Jan 09:00")))
    assert codes(c, half, "20 Jan 10:00") == []
    assert codes(c, signed(), "20 Jan 10:00") == ["past_half"]
    assert codes(c, signed(), "19 Jan 10:00") == []


def test_a_spent_appetite_is_red_until_g0_decides():
    c = card(("ready", "8 Jan 10:00"), ("building", "11 Jan 09:40"), fields={"appetite": "S"})
    assert codes(c, signed(), "15 Jan 10:00") == ["past_half", "last_day"]
    assert codes(c, signed(), "15 Jan 17:30") == ["appetite_spent"]
    # The field says M now; G0 said S. The decision counts.
    moved = {**c, "fields": {**c["fields"], "appetite": "M"}}
    records = signed([gate("g0", at="11 Jan 08:00", appetite="S"), gate("g1")])
    assert codes(moved, records, "18 Jan 10:00") == ["appetite_spent"]
    # G2 passed on time: waiting for the release window is not overrunning.
    assert codes(c, signed([*G01, gate("g2", at="15 Jan 15:00")]), "19 Jan 10:00") == []
    # A split gives what is left a new appetite from that moment.
    split = Records(gates=[*G01, gate("g0", "split", at="18 Jan 09:45", appetite="S")])
    after = board.view(c, split, RULES, False, t("18 Jan 12:00"))
    assert after["clock"]["used"] == 1 and after["passed"] == ["g0", "g1"]


def test_the_clock_stands_still_with_the_client_on_the_last_day():
    """Five of five days used when the question went out: not red at 17:00,
    because the pod is waiting. It is once the pod works on another day."""
    c = card(("ready", "8 Jan 10:00"), ("building", "11 Jan 09:40"), ("client", "15 Jan 11:00"),
             fields={"appetite": "S"})
    r = signed(asks=[ask(asked="15 Jan 11:00")])
    assert "appetite_spent" not in codes(c, r, "15 Jan 17:30")
    assert board.view(c, r, RULES, False, t("18 Jan 10:00"))["clock"]["spent"] is False
    back = card(("ready", "8 Jan 10:00"), ("building", "11 Jan 09:40"),
                ("client", "15 Jan 11:00"), ("building", "18 Jan 10:00"),
                fields={"appetite": "S"})
    r.asks[-1].answer, r.asks[-1].answered_at = "rejected", t("18 Jan 09:30")
    assert codes(back, r, "18 Jan 11:00")[0] == "appetite_spent"


def test_building_without_the_clients_signature_is_red():
    c = card(("ready", "12 Jan 15:00"), ("building", "13 Jan 09:30"))
    for asks_, state in (([], "missing"), ([ask("g1", asked="12 Jan 10:00")], "open"),
                         ([ask("g1", answer="rejected", answered="13 Jan 10:00")], "rejected"),
                         ([ask("g1", answer="approved_with_notes", answered="13 Jan 10:00",
                               counts={"open_notes": True})], "notes_open")):
        s = board.signals(c, Records(gates=G01, asks=asks_), RULES, False, t("13 Jan 11:00"))[0]
        assert (s["code"], s["level"], s["state"]) == ("signoff_missing", "red", state)
    assert codes(c, signed(), "13 Jan 11:00") == []
    view = board.view(c, signed(), RULES, False, t("13 Jan 11:00"))
    assert view["signoff"] == "approved" and "signoff" not in view["gate"]["missing"]


def test_a_card_in_a_column_of_its_own_has_no_signals():
    """Made in a column that setup left out: the board still has to load."""
    c = {**card(("intake", "5 Jan 10:00")), "stage": None, "first_stage": None, "log": []}
    view = board.view(c, Records(), RULES, False, t("7 Jan 10:00"))
    assert (view["signals"], view["gate"], view["days_in_stage"]) == ([], None, 2)


def test_the_client_clock():
    """Asked Tue 15 Dec, SLA 3: remind Thu 17, tell the AM Fri 18, late Mon 21."""
    c = card(("ready", "8 Dec 10:00"), ("building", "9 Dec 09:40"), ("client", "15 Dec 14:00"))
    r = signed([gate("g0", at="7 Dec 10:00"), gate("g1", at="8 Dec 10:00")],
               [ask(asked="15 Dec 14:00")])
    assert codes(c, r, "16 Dec 10:00") == []
    assert codes(c, r, "17 Dec 09:00") == ["client_remind"]
    r.asks[-1].reminded_at = t("17 Dec 09:30")
    assert codes(c, r, "17 Dec 10:00") == []
    assert codes(c, r, "18 Dec 09:00") == ["client_due"]
    late = board.signals(c, r, RULES, False, t("21 Dec 09:00"))[0]
    assert (late["code"], late["level"], late["day"]) == ("client_late", "red", 4)
    assert board.view(c, r, RULES, False, t("16 Dec 10:00"))["clock"]["state"] == "paused"


def test_a_card_moved_past_a_gate_says_so():
    live = card(("ready", "8 Jan 10:00"), ("live", "20 Jan 10:00"))
    assert codes(live, Records(gates=G01), "20 Jan 11:00") == ["gate_unrecorded"]
    building = card(("intake", "8 Jan 10:00"), ("building", "11 Jan 09:40"))
    s = board.signals(building, Records(), RULES, False, t("11 Jan 10:00"))
    assert s[0]["code"] == "gate_unrecorded" and s[0]["gate"] == "g0"
    incident = {**building, "lane": "expedite"}
    assert codes(incident, Records(), "11 Jan 10:00") == ["incident"]
    small = {**building, "tags": ["safe-zone"]}
    assert codes(small, Records(), "11 Jan 10:00") == []


def test_blocked_goes_to_the_delivery_manager_after_a_working_day():
    c = card(("ready", "11 Jan 10:00"), ("building", "12 Jan 09:40"), blocked=True)
    c["log"].append({"at": t("13 Jan 14:00").isoformat(), "blocked": True})
    r = Records(gates=G01)
    s = board.signals(c, r, RULES, False, t("13 Jan 16:00"))[0]
    assert s["code"] == "blocked" and not s["escalate"]
    assert board.signals(c, r, RULES, False, t("14 Jan 15:00"))[0]["escalate"]
    # Waiting for a CR decision is not an impediment of the pod.
    held = {**c, "blocked_note": "Menunggu CR-003"}
    assert "blocked" not in codes(held, r, "14 Jan 15:00")


def test_review_wait_is_per_pull_request():
    pull = {"number": 48, "state": "open", "draft": False, "first_review_at": None,
            "ready_at": t("14 Jan 15:00").isoformat()}
    c = card(("ready", "12 Jan 10:00"), ("building", "13 Jan 09:40"), ("review", "14 Jan 15:00"),
             pulls=[pull])
    r = signed()
    assert codes(c, r, "15 Jan 14:00") == []
    s = board.signals(c, r, RULES, False, t("15 Jan 16:00"))[0]
    assert (s["code"], s["pull"], s["hours"]) == ("review_waiting", 48, 9.0)
    seen = {**c, "pulls": [{**pull, "first_review_at": t("15 Jan 11:00").isoformat()}]}
    assert codes(seen, r, "15 Jan 16:00") == []
    assert codes({**c, "pulls": []}, r, "15 Jan 16:00") == ["review_waiting"]


def test_old_cards_and_missing_labels():
    c = card(("intake", "5 Jan 10:00"), ("shaping", "6 Jan 10:00"))
    r = Records(gates=[gate("g0", at="6 Jan 10:00")])
    assert codes(c, r, "13 Jan 10:00") == []
    s = board.signals(c, r, RULES, False, t("14 Jan 10:00"))[0]
    assert (s["code"], s["days"], s["limit"]) == ("age", 6, 5)
    r.asks = [ask("g1", asked="12 Jan 10:00", sla_days=5)]  # since then it is the client's time
    assert codes(c, r, "14 Jan 10:00") == []
    new = card(("intake", "11 Jan 10:00"))
    assert codes(new, Records(), "11 Jan 15:00") == []
    assert codes(new, Records(), "12 Jan 10:00") == ["label_missing"]
    assert codes(new, Records(), "12 Jan 10:00", internal=True) == []


# --- gates ----------------------------------------------------------------------------


def missing(name, **kw):
    return [i.key for i in gates.blocking(gates.items(name, gates.Facts(**kw)))]


FIELDS = {"problem": "Rekap terlambat", "outcome": "Waktu rekap", "outcome_to": "1 hari",
          "service_class": "Standard", "risk_tier": "2", "appetite": "M"}


def test_g0_needs_a_problem_an_outcome_and_a_label():
    ok = {"label": "in_baseline", "clause": "Pasal 4.2"}
    assert missing("g0", fields=FIELDS, label=ok) == []
    assert missing("g0", fields=FIELDS) == ["label"]
    assert missing("g0", fields=FIELDS, internal=True) == []
    assert missing("g0", fields={**FIELDS, "outcome_to": " "}, label=ok) == ["outcome"]
    unclear = {"label": "needs_clarification", "clause": "Pasal 4.2"}
    assert missing("g0", fields=FIELDS, label=unclear) == ["label"]
    cr = {"label": "cr_candidate", "clause": "Pasal 4.2"}
    assert missing("g0", fields=FIELDS, label=cr) == ["label"]
    assert missing("g0", fields=FIELDS, label={**cr, "work_allowed": True}) == []
    open_ = [i.key for i in gates.open_items(gates.items("g0", gates.Facts(fields=FIELDS)))]
    assert open_ == ["outcome_from", "out_of_scope", "rabbit_holes"]


def test_g1_and_g2_need_their_evidence():
    tick = Row(done=True, evidence="docs/spec/123.md", by="dm", at=None, anchor=False)
    read = Row(done=True, evidence="", by="anchor", at=None, anchor=True)
    done = {("g1", "spec"): tick, ("g1", "tests"): tick, ("g1", "anchor_read"): read}
    assert missing("g1", checks=done) == ["data_class"]
    secret = {"data_class": "Client-confidential"}
    assert missing("g1", checks=done, fields=secret) == ["data_permission"]
    done2 = {("g2", k): tick for k in ("ci", "review", "rollback")}
    assert missing("g2", checks=done2) == ["signoff", "uat"]
    assert missing("g2", checks=done2, uat="notes_open", signoff="approved") == ["uat"]
    assert missing("g2", checks=done2, uat="approved", signoff="approved") == []
    # Reviewed as Tier 2, then the tier went up: only the Tech Anchor's counts.
    sure = {"checks": done2, "uat": "approved", "signoff": "approved"}
    assert missing("g2", **sure, fields={"risk_tier": "3"}) == ["review"]
    sure["checks"] = {**done2, ("g2", "review"): read}
    assert missing("g2", **sure, fields={"risk_tier": "3"}) == []
    assert missing("g3", outcome={"result": "1 hari"},
                   checks={("g3", "client_evidence"): tick}) == ["lesson"]


def test_a_bet_sent_back_starts_over_from_there():
    r = Records(gates=[*G01, gate("g2"), gate("g0", "reshape")])
    assert board.passed(r) == {"g0"}
    assert board.passed(Records(gates=[*G01, gate("g1", "return")])) == {"g0"}
    r = signed([*G01, gate("g2", at="20 Jan 10:00")],
               [ask(asked="18 Jan 10:00", answer="approved", answered="19 Jan 10:00")])
    live = [("ready", "12 Jan 10:00"), ("building", "13 Jan 09:40"), ("client", "18 Jan 10:00"),
            ("live", "20 Jan 14:00")]
    assert board.passed(r, card(*live)) == {"g0", "g1", "g2"}
    reopened = card(*live, ("building", "25 Jan 10:00"))
    assert board.passed(r, reopened) == {"g0", "g1"}
    assert board.facts(reopened, r, False).uat is None  # accepted anew, too
    assert board.facts(card(*live), r, False).uat == "approved"


def test_a_new_direction_needs_its_own_answers_and_has_its_own_clock():
    """Reshaped after G2: what the client signed and tested was another bet,
    and that G2 does not stop the new appetite."""
    c = card(("ready", "8 Jan 10:00"), ("building", "11 Jan 09:40"), ("client", "14 Jan 10:00"),
             ("shaping", "18 Jan 10:00"), ("ready", "19 Jan 10:00"),
             ("building", "20 Jan 09:00"), fields={"appetite": "S"})
    again = [gate("g0", "reshape", at="18 Jan 10:00", appetite="S"), gate("g1", at="18 Jan 15:00")]
    r = signed([*G01, gate("g2", at="15 Jan 15:00"), *again],
               [ask(asked="14 Jan 10:00", answer="approved", answered="15 Jan 14:00")],
               progress=Row(passed=12, total=12, at=t("14 Jan 09:00")))
    facts = board.facts(c, r, False)
    assert (facts.signoff, facts.uat) == (None, None)
    assert board.appetite(c, r, RULES, t("21 Jan 10:00")).used == 2
    assert codes(c, r, "28 Jan 10:00")[:2] == ["appetite_spent", "signoff_missing"]
    assert board.view(c, r, RULES, False, t("21 Jan 10:00"))["tests"] is None
    r.asks.append(ask("g1", asked="18 Jan 15:00", answer="approved", answered="19 Jan 09:00"))
    assert board.facts(c, r, False).signoff == "approved"


def test_a_split_after_rework_starts_a_clock_that_runs():
    c = card(("ready", "8 Jan 10:00"), ("building", "11 Jan 09:40"), ("client", "14 Jan 10:00"),
             ("building", "18 Jan 10:00"), fields={"appetite": "S"})
    split = gate("g0", "split", at="19 Jan 10:00", appetite="S")
    back = signed([*G01, gate("g2", at="15 Jan 15:00"), split])
    assert board.appetite(c, back, RULES, t("21 Jan 10:00")).used == 3
    # Split while G2 still holds: what is finished waits for its release.
    waits = card(("ready", "8 Jan 10:00"), ("building", "11 Jan 09:40"),
                 ("client", "14 Jan 10:00"), fields={"appetite": "S"})
    assert board.appetite(waits, back, RULES, t("21 Jan 10:00")).used == 0


@pytest.mark.parametrize("stage,passed,gate", [
    ("intake", "", "g0"), ("intake", "g0", None), ("shaping", "g0", "g1"),
    ("shaping", "g0 g1", None), ("building", "", "g0"), ("building", "g0", "g1"),
    ("client", "g0 g1", "g2"), ("client", "g0 g1 g2", None), ("live", "g0 g1 g2", "g3"),
    ("reviewed", "g0", None)])
def test_the_next_gate(stage, passed, gate):
    assert gates.next_gate(stage, set(passed.split())) == gate


# --- labels ------------------------------------------------------------------------------


@pytest.mark.parametrize("clause", ["", " - ", "tidak ada", "TBD"])
def test_a_label_needs_a_clause(clause):
    with pytest.raises(labels.LabelError) as e:
        labels.check("in_baseline", clause, internal=False)
    assert e.value.code == "clause"


def test_labels():
    assert labels.check("cr_candidate", " Pasal  4.2 ", internal=False) == "Pasal 4.2"
    assert labels.check("in_baseline", "Ruang Lingkup, modul 3", internal=False)
    with pytest.raises(labels.LabelError) as e:
        labels.check("in_baseline", "B7", internal=False)
    assert e.value.code == "clause_ours"
    assert labels.check("no_contract", "", internal=True) == ""
    assert labels.check("no_contract", "", internal=False, service_class="Intangible") == ""
    with pytest.raises(labels.LabelError):
        labels.check("no_contract", "", internal=False, service_class="Standard")


# --- the client's answers -------------------------------------------------------------------

LIST = [{"name": "Bagas Wijaya", "may": ["g1", "uat"]}]


def answer(kind="g1", *, internal=False, **kw):
    a = asks.Answer(**{"answer": "approved", "answered_at": t("18 Jan 10:00"),
                       "signer": "Bagas Wijaya", "method": "email",
                       "evidence": ({"name": "mail.pdf"},), **kw})
    asks.check_answer(kind, a, asked_at=t("14 Jan 10:00"), now=t("18 Jan 12:00"),
                      internal=internal, signatories=LIST, our_names={"sari ayu"})


def refused(kind="g1", **kw):
    with pytest.raises(asks.AskError) as e:
        answer(kind, **kw)
    return e.value.code


def test_what_counts_as_a_signature():
    answer()
    assert refused(method="") == "method"  # spoken
    assert refused(method="whatsapp") == "proof"
    answer("clarification", method="whatsapp", signer="Bu Laras")
    assert refused(signer="Bu Laras") == "not_listed"
    assert refused(signer="Sari Ayu") == "our_side"
    assert refused("cr_offer") == "not_listed"  # listed, but not for money
    assert refused(evidence=()) == "evidence"
    assert refused(answered_at=t("19 Jan 10:00")) == "future"
    assert refused(answered_at=t("13 Jan 10:00")) == "before_asked"
    assert refused("bast") == "proof"
    answer(internal=True, signer="Sari Ayu")  # an internal product's sponsor


def test_a_uat_is_as_good_as_its_counts():
    answer("uat", passed=12, failed=0)
    assert refused("uat") == "counts"
    assert refused("uat", passed=0, failed=0) == "counts"
    assert refused("uat", passed=12, failed=1) == "not_clean"
    assert refused("uat", passed=12, failed=1, answer="approved_with_notes") == "notes"
    answer("uat", passed=12, failed=1, answer="approved_with_notes", notes="#131 salah kolom")


# --- change requests --------------------------------------------------------------------------

PD, ANCHOR = 1_500_000, 2_000_000
SHEET = {"lines": [
    {"key": "spec", "role": "pd", "days": 1.5, "rate": PD},
    {"key": "steering", "role": "pd", "days": 3, "rate": PD},
    {"key": "review", "role": "pd", "days": 1, "rate": PD},
    {"key": "review", "role": "anchor", "days": 0.5, "rate": ANCHOR},
    {"key": "integration", "role": "pd", "days": 1, "rate": PD},
    {"key": "uat", "role": "pd", "days": 1, "rate": PD},
    {"key": "hypercare", "role": "pd", "days": 1, "rate": PD}], "ai_idr": 400_000}


def test_the_estimate_sheet():
    e = changes.clean_estimate(SHEET, tier=2)
    assert changes.totals(e) == {"days": 9, "human_idr": 13_750_000, "buffer_idr": 2_750_000,
                                 "ai_idr": 400_000, "total_idr": 16_900_000}
    lines = changes.client_lines(e)
    assert [(x["key"], x["amount_idr"]) for x in lines] == [
        ("spec", 2_700_000), ("steering", 5_400_000), ("review", 3_000_000),
        ("integration", 1_800_000), ("uat", 1_800_000), ("hypercare", 1_800_000),
        ("ai", 400_000)]
    assert sum(x["amount_idr"] for x in lines) == 16_900_000
    assert changes.clean_estimate(SHEET, tier=2, man_month=True)["buffer_pct"] == 0


def test_the_estimate_refuses_wishful_thinking():
    with pytest.raises(changes.ChangeError) as e:
        changes.clean_estimate({"lines": [SHEET["lines"][0]]}, tier=1)
    assert e.value.code == "zero"
    with pytest.raises(changes.ChangeError) as e:
        changes.clean_estimate({"lines": [{"key": "spec", "days": 1.1, "rate": PD}]}, tier=1)
    assert e.value.code == "step"


def test_when_work_on_a_change_request_may_start():
    def allowed(state, interim=None, buyer="bumn", today="20 Jan"):
        return changes.work_allowed(state, d(interim) if interim else None, buyer, d(today),
                                    RULES.calendar)

    assert allowed("signed") and allowed("free")
    assert not allowed("offered") and not allowed("rejected", "18 Jan")
    assert allowed("drafting", "18 Jan") and allowed("drafting", "18 Jan", today="1 Feb")
    assert not allowed("drafting", "18 Jan", today="2 Feb")
    assert not allowed("drafting", "18 Jan", buyer="government")
    assert round(changes.share_of_contract(1_000_000_000, [85_000_000, 16_900_000]), 4) == 0.1019
