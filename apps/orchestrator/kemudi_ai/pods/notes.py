"""Texts a person copies: the bet card and the spec for the repo, the G3 note,
and messages to the client. Filled in from the card; a person sends them."""

from datetime import timedelta

from . import board, changes, clock, words
from .clock import parse
from .cluster import next_review
from .work import Work, fail

_DATA_CLASS = {"Public": "public", "Internal": "internal", "Personal data": "personal",
               "Client-confidential": "client-confidential"}
_SIZE = {"S": "S (1 wk)", "M": "M (2 wks)", "L": "L (4 wks)"}


def _people(w: Work) -> str:
    pod = w.ctx.pod(w.lane)
    if pod is None:
        return ""
    names = [p["name"] for r in ("pd_business", "pd_technical") if (p := pod.get(r))]
    return f"{pod['name']}: {' + '.join(names)}" if names else pod["name"]


def _live(w: Work):
    return next((s.enter for s in clock.stays(w.card) if s.stage == "live"), None)


def bet_card(w: Work) -> str:
    """The bet card as a file, for docs/bet/<number>-<name>.md."""
    f = w.fields
    label = w.records.label
    contract = ""
    if label is not None:
        contract = words.name("en", label.label) + (f" ({label.clause})" if label.clause else "")
    outcome = f.get("outcome") or ""
    if f.get("outcome_from") or f.get("outcome_to"):
        outcome += f": from {f.get('outcome_from') or '?'} to {f.get('outcome_to') or '?'}"
    if f.get("outcome_source"):
        outcome += f", measured by {f['outcome_source']}"
    budget = f"IDR {words.rupiah(f['ai_budget'])}" if f.get("ai_budget") else ""
    live = _live(w)
    dates = (f"G1 {f.get('g1_date') or '-'} | live {w.iso_day(live) if live else '-'} | "
             f"G3 {f.get('g3_date') or '-'}")
    rows = [
        ("Bet", f"TG-{w.card['ref']} {w.card['subject']}"), ("Pod", _people(w)),
        ("Client", "internal product" if w.ctx.internal else w.ctx.client or w.ctx.name),
        ("Problem", f.get("problem")), ("Outcome", outcome),
        ("Appetite", _SIZE.get(board.size(w.card, w.records) or "", "")),
        ("AI budget", budget), ("Class", f.get("service_class")), ("Contract", contract),
        ("Risk tier", f.get("risk_tier")), ("Data class", _DATA_CLASS.get(f.get("data_class"))),
        ("Out of scope", f.get("out_of_scope")), ("Rabbit holes", f.get("rabbit_holes")),
        ("Dates", dates)]
    out = []
    for key, value in rows:
        text = str(value or "").strip()
        if "\n" in text:
            out.append(f"**{key}:**\n\n{text}\n")
        else:
            out.append(f"**{key}:** {text}".rstrip() + "\n")
    return "\n".join(out)


def spec(w: Work) -> str:
    """The one-page spec with what the bet card already says."""
    f, lang = w.fields, w.lang
    pod = w.ctx.pod(w.lane) or {}

    def person(role):
        return (pod.get(role) or {}).get("name") or "____"

    label = w.records.label
    contract = (f"{words.name(lang, label.label)} ({label.clause or '-'})" if label is not None
                else "____")
    signed = next((a for a in reversed(w.records.asks)
                   if a.kind == "g1" and a.answer == "approved"), None)
    sign = (f"{signed.signer}, {w.day(parse(signed.answered_at))}" if signed else "____")
    today = words.day(lang, w.ctx.today)
    metric = (f"awal {f.get('outcome_from') or '____'}, target {f.get('outcome_to') or '____'}, "
              f"diukur lewat {f.get('outcome_source') or '____'}")
    tests = w.records.checks.get(("g1", "tests"))
    return "\n".join([
        f"# SPEC TG-{w.card['ref']}: {w.card['subject']}", "",
        f"- Pemilik: PD Business {person('pd_business')} / PD Technical "
        f"{person('pd_technical')}. Tanggal: {today}",
        f"- Masalah (1 kalimat): {f.get('problem') or '____'}",
        f"- Metrik hasil: {f.get('outcome') or '____'} ({metric})",
        f"- Appetite / risk tier / kelas data: {board.size(w.card, w.records) or '_'} / Tier "
        f"{f.get('risk_tier') or '_'} / {f.get('data_class') or '____'}",
        f"- Label kontrak: {contract}", "", "## Istilah domain", "", "- ____ = ____", "",
        "## Aturan bisnis", "", "- R1 ____", "- R2 ____", "", "## Alur utama pengguna", "",
        "1. ____", "", "## Kasus batas dan error", "", "- ____", "", "## Di luar scope", "",
        f.get("out_of_scope") or "- ____", "", "## Batasan teknis", "",
        "- Pola yang ditiru: ____", "- Integrasi: ____", "- Dependensi baru: tidak", "",
        "## Acceptance test", "", f"{tests.evidence if tests else '____'} (R1 sampai Rn tercakup)",
        "", "## Pertanyaan terbuka", "", f.get("rabbit_holes") or "- ____", "", "## Rencana test",
        "", "- Otomatis: ____", "- UAT manual: ____", "", f"Sign-off klien (G1): {sign}", ""])


def g3_note(w: Work) -> str:
    """The G3 note with the numbers Kemudi has."""
    f, ids = w.fields, w.lang != "en"
    cal, records = w.ctx.rules.calendar, w.records
    ticker = board.appetite(w.card, records, w.ctx.rules, w.ctx.now)
    live = _live(w)
    pod = w.ctx.pod(w.lane) or {}
    dm = (w.ctx.cluster.get("delivery_manager") or {}).get("name") or "____"
    names = " / ".join((pod.get(r) or {}).get("name") or "____"
                       for r in ("pd_business", "pd_technical"))
    waited = sum(cal.days(parse(a.asked_at), parse(a.answered_at) or w.ctx.now)
                 for a in records.asks if a.kind in ("g1", "uat") and a.answer != "withdrawn")
    back = clock.lead(cal, w.card, board.waits(records)).rework
    budget = words.rupiah(f["ai_budget"]) if f.get("ai_budget") else "____"
    new_scope = _new_scope(w)
    if not ids:
        return "\n".join([
            f"# G3 TG-{w.card['ref']}: {w.card['subject']}", "",
            f"- Live: {w.day(live) if live else '____'}. Review: {words.day('en', w.ctx.today)}",
            f"- Present: {names} / {dm}",
            f"- Outcome: {f.get('outcome') or '____'}, from {f.get('outcome_from') or '____'}, "
            f"target {f.get('outcome_to') or '____'}, result ____ (achieved / partly / not)",
            "- Evidence: data from ____, client's comment ____",
            f"- Time: appetite {ticker.total or '__'} days, used {ticker.used} days, waited for "
            f"the client {waited} days", f"- AI spend: Rp ____ (budget Rp {budget})",
            f"- Quality: incidents ___, rework {'yes' if back else 'no'}, new CRs {new_scope}",
            "- Went well: ____", "- Did not: ____",
            "- Updated: AGENTS.md ____, skills library ____, template ____",
            "- Decision: close (Reviewed) / follow-up bet in Intake / fix",
            "- Next steps: ____ (owner, due)", ""])
    return "\n".join([
        f"# G3 TG-{w.card['ref']}: {w.card['subject']}", "",
        f"- Live: {w.day(live) if live else '____'}. Review: {words.day('id', w.ctx.today)}",
        f"- Peserta: {names} / {dm}",
        f"- Metrik hasil: {f.get('outcome') or '____'}, awal {f.get('outcome_from') or '____'}, "
        f"target {f.get('outcome_to') or '____'}, hasil ____ (tercapai / sebagian / tidak)",
        "- Bukti: data dari ____, komentar klien ____",
        f"- Waktu: appetite {ticker.total or '__'} hari, terpakai {ticker.used} hari, waktu tunggu "
        f"klien {waited} hari", f"- Biaya AI: Rp ____ (anggaran Rp {budget})",
        f"- Kualitas: insiden ___, rework {'ya' if back else 'tidak'}, CR muncul {new_scope}",
        "- Yang berjalan baik: ____", "- Yang tidak berjalan: ____",
        "- Pembaruan: AGENTS.md ____, skills library ____, template ____",
        "- Keputusan: tutup (Reviewed) / bet lanjutan di Intake / perbaikan",
        "- Tindak lanjut: ____ (pemilik, tenggat)", ""])


def _new_scope(w: Work) -> int:
    """How many requests came up while this bet ran and became a CR."""
    from ..store import PodChange, PodRequest

    ids = [r.story_id for r in w.db.query(PodRequest)
           .filter_by(project_id=w.ctx.id, related_ref=w.card["ref"])]
    return w.db.query(PodChange).filter(PodChange.story_id.in_(ids)).count() if ids else 0


TEXTS = {"bet": bet_card, "spec": spec, "g3": g3_note}


def text(w: Work, kind: str) -> str:
    if kind not in TEXTS:
        fail("text", f"no such text: {kind}", 404)
    return TEXTS[kind](w)


# --- messages to the client ----------------------------------------------------------


def message(w: Work, kind: str, cluster=None) -> str:
    """A draft for PD Business or the AM to send (words.MESSAGES)."""
    ctx, lang, cal, records = w.ctx, w.lang, w.ctx.rules.calendar, w.records
    if kind not in words.MESSAGES["id"]:
        fail("text", f"no such message: {kind}", 404)
    request = records.request
    ask = next((a for a in reversed(records.asks) if a.answer is None), None)
    asked = parse(ask.asked_at) if ask else ctx.now
    sla = ask.sla_days if ask else ctx.sla
    due = cal.due(asked, sla)
    clause = records.label.clause if records.label and records.label.clause else (
        "baseline kontrak" if lang != "en" else "the contract baseline")
    values = {
        "recipient": (ask.recipient if ask and ask.recipient else
                      request.requested_by if request else ""),
        "title": w.card["subject"], "ref": w.card["ref"], "clause": clause, "sla": sla,
        "due": words.day(lang, due, weekday=True), "asked": words.day(lang, cal.local(asked)),
        "time": cal.local(ctx.now).strftime("%H.%M"),
        "next": (cal.local(ctx.now) + timedelta(hours=1)).strftime("%H.%M"),
        "monday": words.day(lang, next_review(cluster)) if cluster is not None else "",
    }
    if kind == "cr_offer":
        change = records.change
        if change is None or not ctx.sees_money:
            fail("no_change", "this card has no change request you can read", 404)
        version = (change.versions or [{"estimate": change.estimate,
                                        "totals": changes.totals(change.estimate or {}),
                                        "schedule_effect": change.schedule_effect}])[-1]
        effect = (version.get("schedule_effect") or "").strip()
        values |= {"days": f"{version['totals']['days']:g}".replace(".", ","),
                   "total": words.rupiah(version["totals"]["total_idr"]),
                   "effect": words.sentences(effect) + " " if effect else ""}
    return words.message(lang, kind, **values)
