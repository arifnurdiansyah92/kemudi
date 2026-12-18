"""The pod routes end to end, against an in-memory kemudi-back: one bet from
the client's message to G3, and everything that must be refused on the way."""

import io
import json
import threading
import time

import httpx
import pytest
from docx import Document
from fastapi.testclient import TestClient

from kemudi_ai import auth as auth_module
from kemudi_ai.api import _sessions, app, get_sessions
from kemudi_ai.config import Settings, get_settings
from kemudi_ai.pods import flow as flow_module
from kemudi_ai.store import AuditEvent, CrCheck, PodGate, PodProject, make_session

from .pod_fakes import ADMIN, AM, ANCHOR, DEV, DM, OUTSIDER, PDB, PDT, FakeBack, Time, auth
from .test_pod_clock import t

P = "/pods/projects/10"


@pytest.fixture
def world(tmp_path, monkeypatch):
    clock = Time(t)
    back = FakeBack(clock)
    S = make_session("sqlite:///:memory:")
    settings = Settings(ai_db_url="sqlite:///:memory:", evidence_dir=str(tmp_path / "evidence"))
    monkeypatch.setattr(auth_module, "_transport", httpx.MockTransport(back))
    monkeypatch.setattr(flow_module, "now", clock)
    app.dependency_overrides[get_sessions] = lambda: S
    app.dependency_overrides[get_settings] = lambda: settings
    with TestClient(app) as c:
        c.back, c.clock, c.S, c.files = back, clock, S, tmp_path / "evidence"
        c.settings = settings
        yield c
    app.dependency_overrides.clear()
    _sessions.cache_clear()


def ok(r, status=200):
    assert r.status_code == status, r.text
    return r.json()


def refused(r, code, status=422):
    assert r.status_code == status, r.text
    assert r.json()["detail"]["code"] == code, r.text
    return r.json()["detail"]


SIGNERS = [{"name": "Bagas Wijaya", "position": "Kabid Data", "email": "bagas@example.id",
            "may": ["g1", "uat", "cr"]}]
REQUEST = {"subject": "Laporan bulanan bisa diunduh Excel",
           "quote": "Mas, laporan bulanannya bisa diunduh Excel?", "source": "WhatsApp",
           "received_on": "2027-01-11", "requested_by": "Laras", "position": "Staf Data"}
PHOTO = [("files", ("chat.png", b"\x89PNG chat", "image/png"))]
BET = {"problem": "Rekap dibuat manual 3 hari", "outcome": "Waktu rekap",
       "outcome_from": "3 hari", "outcome_to": "1 hari", "service_class": "Standard",
       "risk_tier": "2", "appetite": "M", "out_of_scope": "Grafik", "rabbit_holes": "Format lama"}


def contract(c, **body):
    return c.put(f"{P}/contract", headers=auth(DM), json={"signatories": SIGNERS, **body})


def request(c, who=PDB, files=PHOTO, **over):
    return c.post(f"{P}/requests", headers=auth(who), files=files or None,
                  data={"data": json.dumps({**REQUEST, **over})})


def label(c, sid, who=PDB, **body):
    return c.put(f"{P}/cards/{sid}/label", headers=auth(who),
                 json={"label": "in_baseline", "clause": "Pasal 4.2", **body})


def gate(c, sid, name, outcome="pass", who=DM, **body):
    return c.post(f"{P}/cards/{sid}/gate", headers=auth(who),
                  json={"gate": name, "outcome": outcome, **body})


def tick(c, sid, name, item, who=PDT, evidence="https://git.example/x", **body):
    return c.put(f"{P}/cards/{sid}/checks/{name}/{item}", headers=auth(who),
                 json={"evidence": evidence, **body})


def answer(c, ask_id, who=PDB, files=None, **body):
    data = {"answer": "approved", "signer": "Bagas Wijaya", "position": "Kabid Data",
            "method": "email", **body}
    return c.post(f"{P}/asks/{ask_id}/answer", headers=auth(who), data={"data": json.dumps(data)},
                  files=files or [("files", ("balasan.pdf", b"%PDF setuju", "application/pdf"))])


def detail(c, sid, who=DM):
    return ok(c.get(f"{P}/cards/{sid}", headers=auth(who)))


def stage(c, sid):
    return c.back.cards[sid]["stage"]


# --- the whole way -----------------------------------------------------------------------


def to_shaping(c, **fields):
    ok(contract(c))
    c.clock.at("11 Jan 09:00")
    sid = ok(request(c), 201)["card"]["id"]
    ok(label(c, sid))
    c.clock.at("11 Jan 09:45")
    ok(gate(c, sid, "g0", pod=1, fields={**BET, **fields}))
    return sid


def to_ready(c, **fields):
    sid = to_shaping(c, **fields)
    c.clock.at("13 Jan 10:00")
    for item in ("spec", "tests", "design_note", "test_plan"):
        ok(tick(c, sid, "g1", item))
    ok(tick(c, sid, "g1", "anchor_read", who=ANCHOR))
    d = ok(gate(c, sid, "g1", who=PDB, fields={"data_class": "Internal"},
                ask={"kind": "g1", "recipient": "Pak Bagas"}))
    c.clock.at("14 Jan 11:00")
    ok(answer(c, d["asks"][0]["id"]))
    return sid


def to_client(c, **fields):
    sid = to_ready(c, **fields)
    c.clock.at("14 Jan 15:00")
    c.back.patch(c.back.cards[sid], {"stage": "building"}, PDT)
    c.clock.at("19 Jan 11:00")
    ok(c.post(f"{P}/cards/{sid}/asks", headers=auth(PDB), json={
        "kind": "uat", "recipient": "Pak Bagas",
        "package": [{"label": "Skrip UAT", "url": "docs/uat/101-skrip.md"}]}))
    return sid


def test_a_bet_from_the_clients_message_to_g3(world):
    c = world
    sid = to_shaping(c)
    card = c.back.cards[sid]
    assert (card["stage"], card["lane"]) == ("shaping", 1)
    assert card["fields"]["contract_label"] == "In baseline"
    assert card["fields"]["clause"] == "Pasal 4.2" and card["fields"]["g0_date"] == "2027-01-11"
    assert card["description"] == "> Mas, laporan bulanannya bisa diunduh Excel?"
    assert len(c.back.attachments) == 1  # the chat is on the card
    log = c.back.comments[sid]
    assert "Permintaan dari Laras, Staf Data lewat WhatsApp, diterima 11 Jan 2027." in log[0]
    assert log[-1].startswith("**G0 Bet: Lulus.** Diputuskan Rani Putri pada 11 Jan 2027.")
    assert "Appetite M, Standard, Tier 2" in log[-1]

    # G1: the pod shows the spec, the tests and that the Tech Anchor read them.
    c.clock.at("13 Jan 10:00")
    missing = refused(gate(c, sid, "g1", who=PDB, fields={"data_class": "Internal"}), "missing")
    assert [i["key"] for i in missing["items"]] == ["spec", "tests", "anchor_read"]
    for item in ("spec", "tests"):
        ok(tick(c, sid, "g1", item))
    refused(tick(c, sid, "g1", "anchor_read", who=PDT), "role", 403)
    d = detail(c, sid)
    assert [i["key"] for g in d["gates"].values() for i in g if i["anchor"]] == ["anchor_read"]
    ok(tick(c, sid, "g1", "anchor_read", who=ANCHOR, evidence=""))
    body = {"fields": {"data_class": "Internal"}}
    left = refused(gate(c, sid, "g1", who=PDB, **body), "open_reason")
    assert [i["key"] for i in left["items"]] == ["design_note", "test_plan"]
    d = ok(gate(c, sid, "g1", who=PDB, open_reason="Pola yang sama dengan TG-90", **body))
    assert stage(c, sid) == "shaping"  # until the client has signed
    ask = d["asks"][0]
    assert (ask["kind"], ask["due"], ask["sla_days"]) == ("g1", "2027-01-18", 3)
    assert [p["url"] for p in ask["package"]] == ["https://git.example/x"] * 2
    assert d["view"]["gate"] is None and d["view"]["ask"]["kind"] == "g1"
    assert "Belum lengkap saat lulus: Catatan desain, Rencana test." in c.back.comments[sid][-1]
    assert "Alasan: Pola yang sama dengan TG-90." in c.back.comments[sid][-1]

    c.clock.at("14 Jan 11:00")
    ok(answer(c, ask["id"]))
    assert stage(c, sid) == "ready" and card["fields"]["g1_date"] == "2027-01-13"
    assert "**Sign-off G1: Disetujui.** Bagas Wijaya, Kabid Data" in c.back.comments[sid][-1]
    assert "Permintaan tambahan sekarang menjadi calon CR" in c.back.comments[sid][-1]
    proof = detail(c, sid)["asks"][0]["evidence"][0]
    kept = c.get(f"{P}/evidence/{proof['sha256']}", headers=auth(DM))
    assert kept.content == b"%PDF setuju"

    # Built, with the client for UAT, then live.
    c.clock.at("14 Jan 15:00")
    c.back.patch(card, {"stage": "building"}, PDT)
    c.clock.at("19 Jan 11:00")
    refused(c.post(f"{P}/cards/{sid}/asks", headers=auth(PDB), json={"kind": "uat"}), "package")
    ok(c.post(f"{P}/cards/{sid}/asks", headers=auth(PDB), json={
        "kind": "uat", "package": [{"label": "Skrip UAT", "url": "docs/uat/101.md"}]}))
    assert stage(c, sid) == "client"
    c.clock.at("21 Jan 12:00")
    clock = detail(c, sid)["view"]["clock"]
    assert (clock["used"], clock["total"], clock["state"]) == (4, 10, "paused")
    uat = detail(c, sid)["asks"][0]["id"]
    ok(answer(c, uat, passed=12, failed=0))
    for item in ("ci", "review", "rollback", "release_notes", "agents_md"):
        ok(tick(c, sid, "g2", item))
    refused(gate(c, sid, "g3", "reached"), "gate_order", 409)
    ok(gate(c, sid, "g2", who=PDT))
    assert stage(c, sid) == "client"  # it waits for the release window
    c.clock.at("22 Jan 14:30")
    ok(c.post(f"{P}/cards/{sid}/release", headers=auth(PDT), json={}))
    assert stage(c, sid) == "live" and card["fields"]["g3_date"] == "2027-02-08"

    c.clock.at("8 Feb 10:00")
    result = {"result": "Rekap selesai 1 hari", "lesson": ""}
    refused(gate(c, sid, "g3", "reached", result=result), "missing")
    ok(tick(c, sid, "g3", "client_evidence", who=PDB, evidence="Email Pak Bagas 5 Feb"))
    d = ok(gate(c, sid, "g3", "reached", open_reason="Biaya AI menyusul",
                result={**result, "lesson": "Skill export Excel", "ai_spend": 310000}))
    assert stage(c, sid) == "reviewed" and d["view"]["signals"] == []
    assert d["decisions"][0]["data"]["result"]["ai_spend"] == 310000
    assert "310" not in c.back.comments[sid][-1]  # money stays off the card

    with c.S() as db:
        gates = [(g.gate, g.outcome, g.recorded_by) for g in db.query(PodGate)]
        assert gates == [("g0", "pass", "Rani Putri"), ("g1", "pass", "Sari Ayu"),
                         ("g2", "pass", "Dimas Bayu"), ("g3", "reached", "Rani Putri")]
        actions = {a.action for a in db.query(AuditEvent).filter_by(project_slug="simpeg")}
        assert {"pod_request", "pod_label", "pod_gate", "pod_ask", "pod_answer",
                "pod_release", "pod_contract"} <= actions


# --- who may --------------------------------------------------------------------------------


def test_strangers_see_nothing(world):
    sid = world.back.add()["id"]
    for path in ("/board", f"/cards/{sid}", "/contract", "/changes"):
        assert world.get(P + path, headers=auth(OUTSIDER)).status_code == 404
    assert world.get("/pods/clusters/5/now", headers=auth(OUTSIDER)).status_code == 404
    assert world.get(f"/pods/projects/20/cards/{sid}", headers=auth(DM)).status_code == 404
    world.back.enabled[10] = False
    assert world.get(P + "/board", headers=auth(DM)).status_code == 404


def test_each_decision_has_one_owner(world):
    c = world
    sid = ok(request(c), 201)["card"]["id"]
    refused(label(c, sid, who=DEV), "role", 403)
    refused(label(c, sid, who=AM), "role", 403)
    ok(label(c, sid))
    refused(gate(c, sid, "g0", who=PDB, pod=1, fields=BET), "role", 403)
    # An admin writes it down for the Delivery Manager, and the card says so.
    ok(gate(c, sid, "g0", who=ADMIN, pod=1, fields=BET))
    assert "Keputusan Rani Putri, dicatat Project Admin" in c.back.comments[sid][-1]
    # After G0 only the Delivery Manager changes the label.
    refused(label(c, sid, clause="Pasal 5"), "role", 403)
    ok(label(c, sid, who=DM, clause="Pasal 5"))
    rights = detail(c, sid, who=DEV)["rights"]
    assert not any(rights[k] for k in ("label", "ask", "tick", "estimate", "decide_cr", "money"))
    assert rights["decide"]["g1"]["person"]["name"] == "Sari Ayu"


# --- requests and labels -------------------------------------------------------------------------


def test_a_request_needs_its_proof(world):
    c = world
    refused(request(c, files=None), "evidence")
    refused(request(c, quote=" "), "quote")
    refused(request(c, source="chat"), "source")
    refused(request(c, received_on="2027-01-12"), "future")
    refused(request(c, links=["javascript:alert(1)"]), "link")
    assert c.back.cards == {}
    d = ok(request(c, who=AM, files=None, links=["https://drive.example/notulen"]), 201)
    assert d["card"]["stage"] == "intake" and not d["queued"]


def test_a_request_written_while_the_service_was_away(world):
    """The board form then puts the client's words on the card itself."""
    c = world
    card = c.back.add("Cetak kartu pegawai", source="WhatsApp", received="2027-01-11",
                      requested_by="Laras, Staf Data")
    card["description"] = "Bisa cetak kartu pegawai?"
    r = detail(c, card["id"])["request"]
    assert (r["quote"], r["requested_by"], r["source"], r["received_on"]) == (
        "Bisa cetak kartu pegawai?", "Laras, Staf Data", "WhatsApp", "2027-01-11")
    ok(label(c, card["id"], label="cr_candidate"))
    assert detail(c, card["id"])["request"]["quote"] == "Bisa cetak kartu pegawai?"
    plain = c.back.add("Rapikan log")
    assert detail(c, plain["id"])["request"] is None


def test_an_incident_goes_straight_to_work_and_the_second_waits(world):
    c = world
    first = ok(request(c, files=None, quote="", source="", service_class="Expedite",
                       subject="Login gagal total"), 201)
    assert (first["card"]["stage"], first["card"]["lane"]) == ("building", "expedite")
    assert "Kabar pertama ke klien paling lambat 10:30" in c.back.comments[
        first["card"]["id"]][0]
    second = ok(request(c, files=None, service_class="Expedite", subject="Ekspor gagal"), 201)
    assert second["queued"] and second["card"]["stage"] == "intake"


def test_a_label_is_a_persons_and_needs_a_clause(world):
    c = world
    sid = ok(request(c), 201)["card"]["id"]
    for clause, code in (("", "clause"), ("tidak ada", "clause"), ("B7", "clause_ours")):
        refused(label(c, sid, clause=clause), code)
    refused(label(c, sid, label="no_contract"), "no_contract")
    with c.S() as db:
        db.add(CrCheck(project_slug="simpeg", ticket_kind="userstory", ticket_ref=sid,
                       subject="x", text="x", baseline_version_id=1, baseline_number=1,
                       label="in_baseline", reasoning="", clause="B2", cited=[], question="",
                       effort_days={}, price_idr=0, model="m", checked_by="pm (1)"))
        db.commit()
    ok(label(c, sid, label="cr_candidate", reason="Ekspor tidak disebut"))
    with c.S() as db:
        check = db.query(CrCheck).one()
        assert (check.label, check.verdict, check.corrected_label) == (
            "in_baseline", "disagree", "cr_candidate")


def test_scope_that_came_up_after_signoff_is_a_cr_unless_explained(world):
    c = world
    sid = to_ready(c)
    ref = c.back.cards[sid]["ref"]
    c.clock.at("20 Jan 10:00")
    new = ok(request(c, received_on="2027-01-20", related_ref=ref,
                     subject="Tambah kolom realisasi"), 201)["card"]["id"]
    assert detail(c, new)["after_signoff"]
    refused(label(c, new), "after_signoff")
    ok(label(c, new, reason="Test AT-3 gagal: kolom ada di spec"))
    before = ok(request(c, received_on="2027-01-13", related_ref=ref), 201)["card"]["id"]
    ok(label(c, before))


# --- gates ---------------------------------------------------------------------------------------


def test_g0_refuses_a_bet_that_is_not_ready(world):
    c = world
    sid = ok(request(c), 201)["card"]["id"]
    got = refused(gate(c, sid, "g0", pod=1, fields={**BET, "outcome_to": ""}), "missing")
    assert {i["key"]: i["why"] for i in got["items"]} == {"outcome": "missing",
                                                         "label": "missing"}
    ok(label(c, sid, label="needs_clarification"))
    got = refused(gate(c, sid, "g0", pod=1, fields=BET), "missing")
    assert got["items"] == [{"key": "label", "why": "needs_clarification"}]
    refused(gate(c, sid, "g0", "reject"), "notes")
    refused(gate(c, sid, "g0", "stop", notes="x"), "outcome")
    refused(gate(c, sid, "g1", who=PDB), "gate_order", 409)
    assert stage(c, sid) == "intake"
    d = ok(gate(c, sid, "g0", "postpone", notes="Belum ada metrik"))
    assert stage(c, sid) == "intake" and d["decisions"][0]["data"]["until"] == "2027-01-18"
    ok(gate(c, sid, "g0", "reject", notes="Tidak sepadan"))
    assert stage(c, sid) == "archived"


def test_a_full_pod_waits_or_the_delivery_manager_says_why(world):
    c = world
    to_shaping(c)
    sid = ok(request(c, subject="Notifikasi email"), 201)["card"]["id"]
    ok(label(c, sid))
    r = gate(c, sid, "g0", pod=1, fields=BET)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "wip"
    with c.S() as db:
        assert db.query(PodGate).filter_by(story_id=sid).count() == 0  # nothing half done
    d = ok(gate(c, sid, "g0", pod=1, fields=BET, pull=False))
    assert stage(c, sid) == "intake" and d["view"]["passed"] == ["g0"]
    assert "Menunggu di Intake sampai pod punya tempat" in c.back.comments[sid][-1]
    third = ok(request(c, subject="Cetak PDF"), 201)["card"]["id"]
    ok(label(c, third))
    ok(gate(c, third, "g0", pod=1, fields=BET, override="Demo tender Jumat"))
    assert stage(c, third) == "shaping"


def test_the_client_can_send_the_direction_back(world):
    c = world
    sid = to_shaping(c)
    for item in ("spec", "tests", "design_note", "test_plan"):
        ok(tick(c, sid, "g1", item))
    ok(tick(c, sid, "g1", "anchor_read", who=ANCHOR))
    d = ok(gate(c, sid, "g1", who=PDB, fields={"data_class": "Internal"}))
    ask = d["asks"][0]["id"]
    d = ok(answer(c, ask, answer="rejected", notes="Kolomnya keliru"))
    assert stage(c, sid) == "shaping" and d["view"]["passed"] == ["g0"]
    assert d["view"]["gate"]["gate"] == "g1"
    d = ok(gate(c, sid, "g1", who=PDB))
    d = ok(answer(c, d["asks"][0]["id"], answer="approved_with_notes", notes="Ganti judul"))
    assert stage(c, sid) == "shaping"
    ask = d["asks"][0]["id"]
    ok(c.post(f"{P}/asks/{ask}/notes-closed", headers=auth(PDB), json={"note": "Judul diganti"}))
    assert stage(c, sid) == "ready"


def test_what_is_not_an_approval(world):
    c = world
    sid = to_shaping(c)
    for item in ("spec", "tests"):
        ok(tick(c, sid, "g1", item))
    ok(tick(c, sid, "g1", "anchor_read", who=ANCHOR))
    ask = ok(gate(c, sid, "g1", who=PDB, open_reason="kecil",
                  fields={"data_class": "Internal"}))["asks"][0]["id"]
    refused(answer(c, ask, method="whatsapp"), "proof")
    refused(answer(c, ask, method=""), "method")
    refused(answer(c, ask, signer="Bu Laras"), "not_listed")
    refused(answer(c, ask, signer="Maya Sita"), "our_side")
    r = c.post(f"{P}/asks/{ask}/answer", headers=auth(PDB), data={"data": json.dumps(
        {"answer": "approved", "signer": "Bagas Wijaya", "method": "email"})})
    refused(r, "evidence")
    assert not c.files.exists() or not list((c.files / "10").glob("*setuju*"))
    assert stage(c, sid) == "shaping"


def test_a_failed_uat_goes_back_to_building(world):
    c = world
    sid = to_client(c)
    uat = detail(c, sid)["asks"][0]["id"]
    refused(answer(c, uat, passed=11, failed=1), "not_clean")
    c.clock.at("21 Jan 10:00")
    ok(answer(c, uat, answer="rejected", passed=11, failed=1, notes="Total salah"))
    assert stage(c, sid) == "building"
    assert detail(c, sid)["view"]["passed"] == ["g0", "g1"]


def test_tier_three_waits_for_the_tech_anchor(world):
    c = world
    sid = to_client(c, risk_tier="3")
    refused(tick(c, sid, "g2", "review", who=PDT), "role", 403)
    refused(tick(c, sid, "g2", "review", who=DM, evidence=""), "stand_in")
    ok(tick(c, sid, "g2", "review", who=ANCHOR))
    c.back.people["tech_anchor"] = None  # nobody holds it: an admin is not it
    refused(tick(c, sid, "g2", "review", who=PDT), "role", 403)


def test_the_circuit_breaker_needs_a_decision(world):
    c = world
    sid = to_ready(c, appetite="S")
    c.clock.at("14 Jan 15:00")
    c.back.patch(c.back.cards[sid], {"stage": "building"}, PDT)
    c.clock.at("21 Jan 09:30")
    view = detail(c, sid)["view"]
    assert view["signals"][0]["code"] == "appetite_spent" and view["clock"]["used"] == 6
    ok(c.post(f"{P}/cards/{sid}/warn", headers=auth(PDT), json={"note": "Integrasi SSO macet"}))
    assert c.back.comments[sid][-1].startswith("@rani Peringatan dini: hari ke-6 dari 5")
    refused(gate(c, sid, "g0", "pass", pod=1), "already", 409)
    refused(gate(c, sid, "g0", "split", fields={"appetite": "S"}), "split")
    # The board refuses (somebody moved the card): no second card is left behind.
    real, cards = c.back.patch, len(c.back.cards)
    c.back.patch = lambda *a: httpx.Response(409, json={"code": "moved"})
    refused(gate(c, sid, "g0", "split", fields={"appetite": "S"}, notes="Rekap dulu",
                 split={"subject": "Ekspor Excel untuk rekap"}), "moved", 409)
    c.back.patch = real
    assert len(c.back.cards) == cards
    d = ok(gate(c, sid, "g0", "split", fields={"appetite": "S"}, notes="Rekap dulu",
                split={"subject": "Ekspor Excel untuk rekap"}))
    new = c.back.cards[d["decisions"][0]["data"]["split_into"]]
    assert new["stage"] == "intake" and new["fields"]["problem"] == BET["problem"]
    assert detail(c, new["id"])["view"]["label"]["clause"] == "Pasal 4.2"
    assert d["view"]["signals"] == [] and d["view"]["passed"] == ["g0", "g1"]
    ok(gate(c, sid, "g0", "reshape", pod=1, fields={"appetite": "M"}, notes="Ulang dari spec",
            open_reason="x"))
    assert stage(c, sid) == "shaping"
    d = detail(c, sid)
    assert d["view"]["passed"] == ["g0"] and not any(i["ok"] for i in d["gates"]["g1"]
                                                     if i["kind"] == "tick")


def test_a_card_moved_outside_kemudi_is_flagged_and_caught_up(world):
    c = world
    sid = ok(request(c), 201)["card"]["id"]
    ok(label(c, sid))
    c.back.cards[sid]["lane"] = 1
    c.back.move(c.back.cards[sid], "building")
    board = ok(c.get(f"{P}/board", headers=auth(DEV)))
    assert board["cards"][str(sid)]["signals"][0] == {"code": "gate_unrecorded",
                                                      "level": "amber", "gate": "g0"}
    ok(gate(c, sid, "g0", pod=1, fields=BET))
    assert stage(c, sid) == "building"  # recorded afterwards; it does not go back
    assert "Dicatat belakangan" in c.back.comments[sid][-1]


# --- change requests --------------------------------------------------------------------------------

LINES = [{"key": "spec", "role": "pd", "days": 1.5, "rate": 1500000},
         {"key": "steering", "role": "pd", "days": 3, "rate": 1500000},
         {"key": "review", "role": "pd", "days": 1, "rate": 1500000},
         {"key": "review", "role": "anchor", "days": 0.5, "rate": 2000000},
         {"key": "integration", "role": "pd", "days": 1, "rate": 1500000},
         {"key": "uat", "role": "pd", "days": 1, "rate": 1500000},
         {"key": "hypercare", "role": "pd", "days": 1, "rate": 1500000}]


def test_a_change_request_is_held_until_the_client_signs(world):
    c = world
    ok(contract(c, terms={"type": "lumpsum", "buyer": "bumn", "value_idr": 1_000_000_000,
                          "our_name": "PT Contoh"}))
    sid = ok(request(c), 201)["card"]["id"]
    ok(label(c, sid, label="cr_candidate", reason="Ekspor tidak disebut",
             client_reason="Pasal 4.2 hanya menyebut laporan PDF"))
    card, url = c.back.cards[sid], f"{P}/cards/{sid}/change"
    assert (card["blocked"], card["blocked_note"]) == (True, "Menunggu CR-001")
    assert detail(c, sid)["view"]["signals"] == []  # waiting for a price is no impediment
    refused(gate(c, sid, "g0", pod=1, fields=BET), "missing")

    body = {"lines": LINES, "ai_idr": 400000, "scope_in": "Ekspor Excel",
            "schedule_effect": "Modul 3 mundur satu minggu", "submit": True}
    assert c.put(url + "/estimate", headers=auth(DEV), json=body).status_code == 403
    got = ok(c.put(url + "/estimate", headers=auth(PDT), json=body))
    assert got["state"] == "deciding" and got["totals"]["total_idr"] == 16_900_000
    assert not any("16" in x and "900" in x for x in c.back.comments[sid])
    hidden = detail(c, sid, who=DEV)["change"]
    assert "estimate" not in hidden and "amount_idr" not in hidden

    decision = {"outcome": "accept", "reason": "Sepadan"}
    refused(c.post(url + "/decision", headers=auth(DM), json=decision), "am_first", 409)
    ok(c.post(url + "/position", headers=auth(AM), json={"position": "agree"}))
    assert ok(c.post(url + "/decision", headers=auth(DM), json=decision))["state"] == "offered"
    text = ok(c.get(f"{P}/cards/{sid}/message/cr_offer", headers=auth(AM)))["text"]
    assert "9 hari kerja dan Rp 16.900.000" in text and "di luar Pasal 4.2" in text
    ask = ok(c.post(f"{P}/cards/{sid}/asks", headers=auth(AM),
                    json={"kind": "cr_offer"}))["asks"][0]
    ok(answer(c, ask["id"], who=AM))
    assert detail(c, sid)["change"]["state"] == "drafting" and card["blocked"]

    # The annex holds what was agreed, and nothing of how we got there.
    doc = Document(io.BytesIO(c.get(url + "/annex", headers=auth(PDB)).content))
    words = "\n".join([p.text for p in doc.paragraphs]
                      + [cell.text for tb in doc.tables for r in tb.rows for cell in r.cells])
    for wanted in ("CR-001", "Mas, laporan bulanannya bisa diunduh Excel?", "Pasal 4.2",
                   "Pasal 4.2 hanya menyebut laporan PDF", "16.900.000", "Dinas Contoh",
                   "chat.png", "balasan.pdf", "Bagas Wijaya"):
        assert wanted in words, wanted
    for secret in ("Ekspor tidak disebut", "Sepadan", "1.500.000", "1500000", "buffer", "sari",
                   "9 hari", "Agree", "agree"):
        assert secret not in words, secret
    assert c.get(url + "/annex", headers=auth(DEV)).status_code == 403

    # Interim approval lets the work start; the addendum closes it.
    ask = ok(c.post(f"{P}/cards/{sid}/asks", headers=auth(AM),
                    json={"kind": "cr_interim"}))["asks"][0]
    ok(answer(c, ask["id"], who=AM))
    assert not card["blocked"]
    ask = ok(c.post(f"{P}/cards/{sid}/asks", headers=auth(AM),
                    json={"kind": "addendum"}))["asks"][0]
    refused(answer(c, ask["id"], who=AM, number="3"), "proof")
    refused(answer(c, ask["id"], who=AM, method="signed_document"), "number")
    ok(answer(c, ask["id"], who=AM, method="signed_document", number="3"))
    d = detail(c, sid)
    assert d["change"]["state"] == "signed" and d["view"]["label"] == {
        "label": "in_baseline", "clause": "Adendum 3"}
    ok(gate(c, sid, "g0", pod=1, fields=BET))
    assert ok(c.get(f"{P}/changes", headers=auth(DM)))["share"] == 0.0169


def test_government_work_never_starts_early(world):
    c = world
    ok(contract(c, terms={"buyer": "government", "value_idr": 100_000_000}))
    sid = ok(request(c), 201)["card"]["id"]
    ok(label(c, sid, label="cr_candidate"))
    url = f"{P}/cards/{sid}/change"
    ok(c.put(url + "/estimate", headers=auth(PDB), json={
        "lines": LINES, "scope_in": "x", "schedule_effect": "y", "submit": True}))
    c.clock.at("14 Jan 10:00")  # the account manager said nothing for over two days
    got = refused(c.post(url + "/decision", headers=auth(DM),
                         json={"outcome": "accept", "reason": "ok"}), "pmo")
    assert round(got["share"], 3) == 0.165
    done = ok(c.post(url + "/decision", headers=auth(DM),
                     json={"outcome": "accept", "reason": "ok", "pmo_ref": "PMO-12"}))
    assert done["am_position"]["position"] == "silent"
    refused(c.post(f"{P}/cards/{sid}/asks", headers=auth(AM), json={"kind": "cr_interim"}),
            "government")


def test_a_label_taken_back_drops_the_cr(world):
    c = world
    sid = ok(request(c), 201)["card"]["id"]
    ok(label(c, sid, label="cr_candidate"))
    ok(label(c, sid))
    d = detail(c, sid)
    assert d["change"]["state"] == "withdrawn" and not c.back.cards[sid]["blocked"]
    ok(label(c, sid, label="cr_candidate"))
    assert detail(c, sid)["change"]["code"] == "CR-002"


# --- permission for AI --------------------------------------------------------------------------------


def test_ai_reads_a_clients_documents_only_with_permission(world):
    c = world
    for method, path, kw in (
            ("post", "/projects/simpeg/cr-check", {"json": {"kind": "userstory", "ref": 1}}),
            ("post", "/projects/simpeg/intake/draft", {"data": {"text": "Laporan"}})):
        refused(getattr(c, method)(path, headers=auth(ADMIN), **kw), "ai_permission", 409)
    refused(c.put(f"{P}/contract", headers=auth(DM), json={"ai_permission": {"allowed": True}}),
            "ai_permission")
    ok(c.put(f"{P}/contract", headers=auth(DM), json={"ai_permission": {
        "allowed": True, "signer": "Bagas Wijaya", "date": "2027-01-08",
        "evidence": "Surat 12/2027"}}))
    def check(slug):
        return c.post(f"/projects/{slug}/cr-check", headers=auth(ADMIN),
                      json={"kind": "userstory", "ref": 1})

    # Permission is not enough: the model host must be cleared for such data.
    c.settings.ai_base_url = "https://ai.kantor.example/v1"
    for slug in ("simpeg", "intra"):
        refused(check(slug), "ai_route", 409)
    c.settings.llm_routes = '{"ai.kantor.example": "company"}'
    assert refused(check("simpeg"), "ai_route", 409)["needs"] == ["gateway", "onprem"]
    assert "baseline" in check("intra").json()["detail"]  # our own code: past both
    c.settings.llm_routes = '{"ai.kantor.example": "gateway"}'
    assert "baseline" in check("simpeg").json()["detail"]


# --- the cluster's pages ----------------------------------------------------------------------------------


def test_the_now_page_lists_what_to_decide(world):
    c = world
    sid = to_ready(c, appetite="S")
    card = c.back.cards[sid]
    c.clock.at("14 Jan 15:00")
    c.back.patch(card, {"stage": "building"}, PDT)
    c.clock.at("20 Jan 10:00")
    late = ok(request(c, received_on="2027-01-20", subject="Cetak PDF",
                      service_class="Fixed date", due_date="2027-02-26"), 201)["card"]
    c.clock.at("21 Jan 09:30")
    page = ok(c.get("/pods/clusters/5/now", headers=auth(DM)))
    first = page["decisions"][0]
    assert (first["code"], first["level"], first["person"]["username"]) == (
        "appetite_spent", "red", "rani")
    assert first["card"]["ref"] == card["ref"] and first["card"]["pod"]["name"] == "Pod A"
    lines = [(r["card"]["ref"], r["spent"], r["missing"]) for r in page["review"]]
    assert lines[0][0] == late["ref"] and "label" in lines[0][2]
    assert lines[1] == (card["ref"], True, [])
    assert page["next_review"] == "2027-01-25" and page["load"]["pods"][0]["pod"] == 1
    note = ok(c.get("/pods/clusters/5/handover/1", headers=auth(PDT)))
    assert "hari ke-6 dari 5" in note["text"] and "Building+Review 1/1" in note["text"]
    assert note["story_id"] == sid


def test_the_clusters_calendar_moves_every_due_date(world):
    c = world
    url = "/pods/clusters/5/settings"
    assert c.put(url, headers=auth(PDB), json={"limits": {"ready": 3}}).status_code == 403
    got = ok(c.get(url, headers=auth(DEV)))
    assert "2027-03-10" in got["calendar"]["holidays"] and got["limits"]["shaping"] == 5
    ok(c.put(url, headers=auth(DM), json={
        "calendar": {"holidays": {"2027-01-14": "Cuti bersama kantor"}},
        "limits": {"ready": 3}, "period": {"start": "2027-01-04", "end": "2027-02-12"}}))
    sid = to_shaping(c)
    for item in ("spec", "tests", "design_note", "test_plan"):
        ok(tick(c, sid, "g1", item))
    ok(tick(c, sid, "g1", "anchor_read", who=ANCHOR))
    c.clock.at("13 Jan 10:00")
    d = ok(gate(c, sid, "g1", who=PDB, fields={"data_class": "Internal"}))
    assert d["asks"][0]["due"] == "2027-01-19"  # the 14th does not count
    bad = {"calendar": {"holidays": {"14 Januari": "x"}}}
    assert c.put(url, headers=auth(DM), json=bad).status_code == 422


def test_the_scorecard_says_no_data_before_it_says_zero(world):
    c = world
    page = ok(c.get("/pods/clusters/5/scorecard", headers=auth(DEV)))
    assert all(m["value"] is None and m["status"] == "none" for m in page["metrics"].values())
    assert page["rule"]["says"] == "unknown"


def test_targets_are_locked_and_typed_numbers_keep_their_history(world):
    c = world
    url = "/pods/clusters/5"
    ok(c.put(url + "/targets/lead_time", headers=auth(DM), json={"baseline": 20}))
    refused(c.put(url + "/targets/lead_time", headers=auth(DM), json={"baseline": 30}), "notes")
    ok(c.put(url + "/targets/lead_time", headers=auth(DM),
             json={"baseline": 18, "note": "Salah hitung hari libur"}))
    assert c.post(url + "/typed", headers=auth(PDT), json={
        "metric": "pulse", "on": "2027-01-08", "value": 4}).status_code == 403
    refused(c.post(url + "/typed", headers=auth(DM), json={
        "metric": "pulse", "on": "2027-01-08", "value": 7}), "pulse")
    ok(c.post(url + "/typed", headers=auth(DM), json={
        "metric": "pulse", "on": "2027-01-08", "value": 4.1}), 201)
    ok(c.post(url + "/typed", headers=auth(DM), json={
        "metric": "modules", "on": "2027-01-08", "value": 3, "of": 4}), 201)
    page = ok(c.get(url + "/scorecard", headers=auth(DEV)))
    lead = page["metrics"]["lead_time"]
    assert (lead["baseline"], lead["target"], lead["target_is_default"]) == (18, 12.6, True)
    assert page["metrics"]["bus_factor"]["status"] == "stop"
    assert page["metrics"]["pulse"]["status"] == "ok"
    assert [x["note"] for x in page["targets"]] == ["Salah hitung hari libur", ""]
    snap = ok(c.post(url + "/snapshots", headers=auth(DM), json={"label": "Mid-pilot check"}),
              201)
    ok(c.put(url + "/targets/lead_time", headers=auth(DM), json={"baseline": 9, "note": "x"}))
    kept = ok(c.get(f"{url}/snapshots/{snap['id']}", headers=auth(DEV)))
    assert kept["data"]["metrics"]["lead_time"]["baseline"] == 18


def test_the_contract_side_is_the_delivery_managers(world):
    c = world
    assert c.put(f"{P}/contract", headers=auth(PDB), json={}).status_code == 403
    refused(contract(c, signatories=[{"name": "Maya Sita", "may": ["g1"]}]), "our_side")
    refused(contract(c, signatories=[SIGNERS[0], SIGNERS[0]]), "twice")
    ok(contract(c, terms={"value_idr": 5}))
    assert "value_idr" not in ok(c.get(f"{P}/contract", headers=auth(DEV)))["terms"]
    assert ok(c.get(f"{P}/contract", headers=auth(AM)))["terms"]["value_idr"] == 5


def test_the_texts_people_copy(world):
    c = world
    sid = to_ready(c)
    bet = ok(c.get(f"{P}/cards/{sid}/text/bet", headers=auth(PDB)))["text"]
    assert "**Appetite:** M (2 wks)" in bet and "In baseline (Pasal 4.2)" in bet
    assert "Pod A: Sari Ayu + Dimas Bayu" in bet and "from 3 hari to 1 hari" in bet
    spec = ok(c.get(f"{P}/cards/{sid}/text/spec", headers=auth(PDB)))["text"]
    assert "Sign-off klien (G1): Bagas Wijaya, 14 Jan 2027" in spec
    g3 = ok(c.get(f"{P}/cards/{sid}/text/g3", headers=auth(DM)))["text"]
    assert "waktu tunggu klien 1 hari" in g3
    text = ok(c.get(f"{P}/cards/{sid}/message/received", headers=auth(PDB)))["text"]
    assert "Senin, 18 Jan 2027" in text and "TG-" in text
    assert c.get(f"{P}/cards/{sid}/text/nope", headers=auth(PDB)).status_code == 404


def test_naming_another_pod_does_not_make_you_the_decider(world):
    c = world
    sid = to_shaping(c)
    real, budi = c.back.cluster, {"id": DEV, "username": "budi", "name": "Budi Luhur"}

    def cluster(uid):
        out = real(uid)
        out["pods"].append({"id": 2, "name": "Pod B", "pd_business": budi, "pd_technical": budi,
                            "limit_shaping": 1, "limit_build": 1})
        return out

    c.back.cluster = cluster
    refused(gate(c, sid, "g1", who=DEV, pod=2, fields={"data_class": "Internal"}), "role", 403)


# --- what counts as the client's word ----------------------------------------------------------------


def to_g1(c, **body):
    """G1 recorded, the client asked, nobody has answered."""
    sid = to_shaping(c)
    for item in ("spec", "tests", "design_note", "test_plan"):
        ok(tick(c, sid, "g1", item))
    ok(tick(c, sid, "g1", "anchor_read", who=ANCHOR))
    d = ok(gate(c, sid, "g1", who=PDB, fields={"data_class": "Internal"}, **body))
    return sid, d["asks"][0]["id"]


def ticks_g2(c, sid):
    for item in ("ci", "review", "rollback", "release_notes", "agents_md"):
        ok(tick(c, sid, "g2", item))


def test_nothing_goes_live_without_the_signature_under_g1(world):
    """Somebody dragged the card past the column where it waited for it."""
    c = world
    sid, ask = to_g1(c)
    c.back.patch(c.back.cards[sid], {"stage": "building"}, PDT)
    view = detail(c, sid)["view"]
    assert view["signals"][0] == {"code": "signoff_missing", "level": "red", "state": "open"}
    page = ok(c.get("/pods/clusters/5/now", headers=auth(DM)))
    first = page["decisions"][0]
    assert (first["code"], first["person"]["username"]) == ("signoff_missing", "sari")
    ok(c.post(f"{P}/cards/{sid}/asks", headers=auth(PDB), json={
        "kind": "uat", "package": [{"label": "", "url": "docs/uat/1.md"}]}))
    uat = next(a["id"] for a in detail(c, sid)["asks"] if a["kind"] == "uat")
    ok(answer(c, uat, passed=3, failed=0))
    ticks_g2(c, sid)
    got = refused(gate(c, sid, "g2", who=PDT), "missing")
    assert got["items"] == [{"key": "signoff", "why": "open"}]
    ok(answer(c, ask))
    ok(gate(c, sid, "g2", who=PDT))


def test_a_reshape_takes_back_what_the_client_was_asked_and_signed(world):
    c = world
    sid, ask = to_g1(c)
    c.clock.at("12 Jan 15:00")
    ok(gate(c, sid, "g0", "reshape", pod=1, fields={"appetite": "S"}, notes="arah lain",
            open_reason="x"))
    assert "ditarik: Sign-off G1. Beri tahu klien." in c.back.comments[sid][-1]
    refused(answer(c, ask), "answered", 409)  # an answer to the old direction
    # The same day, with a date but no time: still after the reshape.
    d = ok(gate(c, sid, "g1", "return", who=PDB, notes="spec belum ada"))
    for item in ("spec", "tests", "design_note", "test_plan"):
        ok(tick(c, sid, "g1", item))
    ok(tick(c, sid, "g1", "anchor_read", who=ANCHOR))
    refused(gate(c, sid, "g1", who=PDB, decided_at="2027-01-11T12:00:00"), "before_restart")
    c.clock.at("13 Jan 09:00")
    d = ok(gate(c, sid, "g1", who=PDB, decided_at="2027-01-12T12:00:00"))
    assert d["view"]["signoff"] == "open" and d["asks"][0]["asked_at"][:10] == "2027-01-12"
    d = ok(answer(c, d["asks"][0]["id"]))
    assert d["view"]["signoff"] == "approved" and stage(c, sid) == "ready"


def test_an_old_acceptance_test_is_not_the_new_bets(world):
    c = world
    sid = to_client(c)
    c.clock.at("20 Jan 10:00")
    ok(answer(c, detail(c, sid)["asks"][0]["id"], passed=12, failed=0))
    c.clock.at("21 Jan 10:00")
    ok(gate(c, sid, "g0", "reshape", pod=1, fields={"appetite": "M"}, notes="arah baru",
            open_reason="x"))
    for item in ("spec", "tests", "design_note", "test_plan"):
        ok(tick(c, sid, "g1", item))
    ok(tick(c, sid, "g1", "anchor_read", who=ANCHOR))
    d = ok(gate(c, sid, "g1", who=PDB))
    ok(answer(c, d["asks"][0]["id"]))
    c.back.patch(c.back.cards[sid], {"stage": "building"}, PDT)
    ticks_g2(c, sid)
    got = refused(gate(c, sid, "g2", who=PDT), "missing")
    assert got["items"] == [{"key": "uat", "why": "missing"}]


def test_a_gate_written_down_later_dates_the_question_too(world):
    """G1 met on Wednesday and was signed on Friday; Kemudi hears on Monday."""
    c = world
    sid = to_shaping(c)
    c.clock.at("18 Jan 10:00")
    for item in ("spec", "tests", "design_note", "test_plan"):
        ok(tick(c, sid, "g1", item))
    ok(tick(c, sid, "g1", "anchor_read", who=ANCHOR))
    d = ok(gate(c, sid, "g1", who=PDB, fields={"data_class": "Internal"},
                decided_at="2027-01-13T12:00:00", ask={"kind": "g1", "recipient": "Pak Bagas"}))
    ask = d["asks"][0]
    assert (ask["asked_at"][:10], ask["due"]) == ("2027-01-13", "2027-01-18")
    ok(answer(c, ask["id"], answered_at="2027-01-15T12:00:00"))


def test_two_people_answer_at_once_and_one_is_told(world):
    """Two requests at the same time wait for each other: the second reads
    what the first one wrote."""
    c = world
    sid, ask = to_g1(c)
    real, second = c.back.patch, {}

    def other():
        second["r"] = answer(c, ask, who=DM, answer="rejected", notes="kolom salah")

    def patch(card, data, uid):
        c.back.patch = real
        t2 = threading.Thread(target=other)
        t2.start()
        second["thread"] = t2
        time.sleep(0.3)  # it arrives while this one talks to the board
        return real(card, data, uid)

    c.back.patch = patch
    ok(answer(c, ask))
    second["thread"].join(20)
    refused(second["r"], "answered", 409)
    d = detail(c, sid)
    assert d["asks"][0]["answer"] == "approved" and d["view"]["passed"] == ["g0", "g1"]


def test_a_higher_tier_needs_its_own_review(world):
    c = world
    sid = to_client(c)
    ok(answer(c, detail(c, sid)["asks"][0]["id"], passed=3, failed=0))
    ticks_g2(c, sid)
    c.back.cards[sid]["fields"]["risk_tier"] = "3"
    got = refused(gate(c, sid, "g2", who=PDT), "missing")
    assert got["items"] == [{"key": "review", "why": "anchor"}]
    ok(tick(c, sid, "g2", "review", who=ANCHOR))
    ok(gate(c, sid, "g2", who=PDT))


def test_a_finished_bet_is_not_released_again(world):
    c = world
    sid = to_client(c)
    ok(answer(c, detail(c, sid)["asks"][0]["id"], passed=3, failed=0))
    ticks_g2(c, sid)
    ok(gate(c, sid, "g2", who=PDT, released=True))
    planned = c.back.cards[sid]["fields"]["g3_date"]
    refused(c.post(f"{P}/cards/{sid}/release", headers=auth(PDT), json={}), "released", 409)
    assert c.back.cards[sid]["fields"]["g3_date"] == planned


# --- a step that fails halfway -------------------------------------------------------------------------


def test_a_refused_attachment_does_not_lose_the_request(world):
    c = world
    real = type(c.back).__call__

    def call(self, req):
        if req.url.path.endswith("/userstories/attachments"):
            return httpx.Response(400, json={"_error_message": "file type not allowed"})
        return real(self, req)

    c.back.__class__ = type("Refusing", (type(c.back),), {"__call__": call})
    sid = ok(request(c), 201)["card"]["id"]
    assert len(c.back.cards) == 1
    kept = detail(c, sid)["request"]["evidence"][0]
    assert kept["attachment"] is None
    assert c.get(f"{P}/evidence/{kept['sha256']}", headers=auth(PDB)).content == PHOTO[0][1][1]


def test_a_board_made_by_hand_still_loads(world):
    """A card in a column that setup left out."""
    card = world.back.add("Titipan")
    card.update(stage=None, first_stage=None)
    board = ok(world.get(f"{P}/board", headers=auth(DM)))
    assert board["cards"][str(card["id"])]["stage"] is None
    assert detail(world, card["id"])["view"]["signals"] == []


def test_past_midnight_in_jayapura_is_not_the_future(world):
    world.clock.at("13 Jan 22:40")
    sid = ok(request(world, received_on="2027-01-14"), 201)["card"]["id"]
    assert detail(world, sid)["request"]["received_on"] == "2027-01-13"
    refused(request(world, received_on="2027-01-15"), "future")


# --- money, and what belongs to another project ----------------------------------------------------------


def offered(c):
    """A CR whose offer is with the client: (card, its change url, the question)."""
    ok(contract(c, terms={"type": "lumpsum", "buyer": "bumn", "value_idr": 1_000_000_000}))
    sid = ok(request(c), 201)["card"]["id"]
    ok(label(c, sid, label="cr_candidate", client_reason="di luar"))
    url = f"{P}/cards/{sid}/change"
    ok(c.put(url + "/estimate", headers=auth(PDT), json={
        "lines": LINES, "scope_in": "x", "schedule_effect": "y", "submit": True}))
    ok(c.post(url + "/position", headers=auth(AM), json={"position": "agree"}))
    ok(c.post(url + "/decision", headers=auth(DM), json={"outcome": "accept", "reason": "ok"}))
    ask = ok(c.post(f"{P}/cards/{sid}/asks", headers=auth(AM), json={"kind": "cr_offer"}))
    return sid, url, ask["asks"][0]["id"]


def test_the_price_stays_with_those_who_may_see_it(world):
    c = world
    sid, _, ask = offered(c)
    attached = len(c.back.attachments)
    ok(answer(c, ask, who=AM, files=[("files", ("penawaran.pdf", b"%PDF Rp 16.900.000",
                                                "application/pdf"))]))
    assert len(c.back.attachments) == attached  # every member opens those
    proof = detail(c, sid, who=DEV)["asks"][0]["evidence"][0]
    refused(c.get(f"{P}/evidence/{proof['sha256']}", headers=auth(DEV)), "role", 403)
    assert c.get(f"{P}/evidence/{proof['sha256']}", headers=auth(PDB)).status_code == 200
    assert "value_idr" not in ok(c.get(f"{P}/changes", headers=auth(DEV)))["terms"]
    assert ok(c.get(f"{P}/changes", headers=auth(AM)))["terms"]["value_idr"] == 1_000_000_000


def test_an_offer_the_client_rejects_does_not_hold_the_card(world):
    c = world
    sid, _, ask = offered(c)
    d = ok(answer(c, ask, who=AM, answer="rejected", notes="terlalu mahal"))
    assert d["change"]["state"] == "rejected" and stage(c, sid) == "archived"
    assert not c.back.cards[sid]["blocked"]


def test_the_addendum_is_recorded_whole_or_not_at_all(world):
    c = world
    sid, _, ask = offered(c)
    ok(answer(c, ask, who=AM))

    def send():
        return ok(c.post(f"{P}/cards/{sid}/asks", headers=auth(AM),
                         json={"kind": "addendum"}))["asks"][0]["id"]

    d = ok(answer(c, send(), who=AM, answer="withdrawn", notes="berkas salah"))
    assert d["change"]["state"] == "drafting"  # it can be sent again
    ask, real = send(), c.back.patch
    c.back.patch = lambda *a: httpx.Response(503, json={})
    assert answer(c, ask, who=AM, method="signed_document", number="3").status_code == 502
    c.back.patch = real
    d = detail(c, sid)
    assert (d["asks"][0]["answer"], d["change"]["state"]) == (None, "signing")
    d = ok(answer(c, ask, who=AM, method="signed_document", number="3"))
    assert d["change"]["state"] == "signed" and not c.back.cards[sid]["blocked"]
    assert d["view"]["label"]["clause"] == "Adendum 3"
    assert "**CR-001 selesai.**" in c.back.comments[sid][-1]


def test_a_withdrawn_cr_does_not_hold_the_card(world):
    c = world
    sid, url, ask = offered(c)
    refused(c.post(url + "/withdraw", headers=auth(AM), json={"note": "x"}), "role", 403)
    d = ok(c.post(url + "/withdraw", headers=auth(DM), json={"note": "Klien batal"}))
    assert d["state"] == "withdrawn" and not c.back.cards[sid]["blocked"]
    assert detail(c, sid)["view"]["ask"] is None
    ok(label(c, sid))  # and the label can be corrected


def test_the_permission_line_is_there_before_the_class_is_saved(world):
    c = world
    sid, _ = to_g1(c)
    assert "data_permission" not in [i["key"] for i in detail(c, sid)["gates"]["g1"]]
    line = detail(c, sid)["data_permission"]
    assert (line["ok"], line["why"]) == (False, "missing")
    ok(tick(c, sid, "g1", "data_permission", who=PDB))
    assert detail(c, sid)["data_permission"]["ok"]


def test_an_archived_project_leaves_the_now_page_not_the_numbers(world):
    c = world
    c.clock.at("5 Jan 10:00")
    c.back.add("Lama")
    c.clock.at("12 Jan 10:00")
    page = ok(c.get("/pods/clusters/5/now", headers=auth(DM)))
    assert [d["code"] for d in page["decisions"]] == ["label_missing"]
    real = c.back.cluster

    def cluster(uid):
        out = real(uid)
        out["projects"][0]["archived"] = True
        return out

    c.back.cluster = cluster
    page = ok(c.get("/pods/clusters/5/now", headers=auth(DM)))
    assert page["decisions"] == [] and [p["id"] for p in page["projects"]] == [20]
    assert ok(c.get("/pods/clusters/5/scorecard", headers=auth(DM)))["project_ids"] == [10, 20]


def test_new_numbers_give_the_account_manager_their_time_again(world):
    c = world
    sid = ok(request(c), 201)["card"]["id"]
    ok(label(c, sid, label="cr_candidate"))
    url = f"{P}/cards/{sid}/change"
    body = {"lines": LINES, "scope_in": "x", "schedule_effect": "y", "submit": True}
    ok(c.put(url + "/estimate", headers=auth(PDT), json=body))
    ok(c.post(url + "/position", headers=auth(AM), json={"position": "object", "note": "mahal"}))
    c.clock.at("14 Jan 10:00")
    ok(c.put(url + "/estimate", headers=auth(PDT), json=body))
    refused(c.post(url + "/decision", headers=auth(DM), json={"outcome": "accept", "reason": "ok"}),
            "am_first", 409)


def test_a_snapshot_is_for_those_who_may_open_its_projects(world):
    c = world
    url = "/pods/clusters/5/snapshots"
    snap = ok(c.post(url, headers=auth(DM), json={"label": "Mid-pilot"}), 201)["id"]
    ok(c.get(f"{url}/{snap}", headers=auth(DEV)))
    real = c.back.flow

    def flow(request, parts, uid):  # DEV is a member of the other project only
        if uid == DEV and parts[:2] == ["projects", "10"]:
            return httpx.Response(404, json={"_error_message": "not found"})
        r = real(request, parts, uid)
        if uid == DEV and parts == ["clusters"]:
            data = json.loads(r.content)
            data[0]["projects"] = [p for p in data[0]["projects"] if p["id"] != 10]
            return httpx.Response(200, json=data)
        return r

    c.back.flow = flow
    refused(c.get(f"{url}/{snap}", headers=auth(DEV)), "snapshot_projects", 403)
    assert [s["may_open"] for s in ok(c.get(url, headers=auth(DEV)))["snapshots"]] == [False]
    ok(c.get(f"{url}/{snap}", headers=auth(DM)))


def test_a_permission_does_not_follow_the_slug(world):
    """A deleted project's name was given to a new one."""
    c = world
    c.settings.ai_base_url = "https://ai.kantor.example/v1"
    c.settings.llm_routes = '{"ai.kantor.example": "gateway"}'
    with c.S() as db:
        db.add(PodProject(project_id=3, slug="simpeg", ai_permission={"allowed": True},
                          signatories=[], terms={}))
        db.commit()
    refused(c.post("/projects/simpeg/cr-check", headers=auth(ADMIN),
                   json={"kind": "userstory", "ref": 1}), "ai_permission", 409)


def test_a_deleted_contract_leaves_no_file(world):
    c, doc, buf = world, Document(), io.BytesIO()
    doc.add_paragraph("Pasal 1")
    doc.add_paragraph("Rahasia")
    doc.save(buf)
    url = "/projects/intra/contract"
    ok(c.post(url, headers=auth(ADMIN), files={"file": ("k.docx", buf.getvalue())},
              data={"lang": "id"}))
    assert [p for p in c.files.rglob("*") if p.is_file()]
    assert ok(c.delete(url, headers=auth(ADMIN)))["deleted"]["files"] == 1
    assert not [p for p in c.files.rglob("*") if p.is_file()]
