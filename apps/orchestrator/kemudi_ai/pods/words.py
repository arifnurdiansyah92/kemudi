"""What this package writes on cards and into messages, Indonesian and English.

A card is read by the whole team and may end up in an addendum, so its text
follows the project's language, not the reader's. The web app has its own
words for the same codes (src/i18n, namespace `pod`).
"""

from datetime import date, datetime

MONTHS = {
    "id": ("Jan", "Feb", "Mar", "Apr", "Mei", "Jun", "Jul", "Agu", "Sep", "Okt", "Nov", "Des"),
    "en": ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")}
DAYS = {
    "id": ("Senin", "Selasa", "Rabu", "Kamis", "Jumat", "Sabtu", "Minggu"),
    "en": ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")}

NAMES: dict[str, dict[str, str]] = {
    "id": {
        "g0": "G0 Bet", "g1": "G1 Direction lock", "g2": "G2 Go-live proof",
        "g3": "G3 Outcome review",
        "pass": "Lulus", "postpone": "Tunda satu minggu", "reject": "Tolak",
        "return": "Kembali dengan catatan", "reshape": "Susun ulang", "split": "Pecah",
        "stop": "Hentikan", "reached": "Tercapai", "partly": "Sebagian",
        "missed": "Tidak tercapai",
        "delivery_manager": "Delivery Manager", "pd_business": "PD Business",
        "pd_technical": "PD Technical", "tech_anchor": "Tech Anchor", "account_manager": "AM",
        "in_baseline": "Sesuai baseline", "cr_candidate": "Calon CR",
        "needs_clarification": "Perlu klarifikasi", "no_contract": "Tanpa kontrak",
        "problem": "Masalah", "outcome": "Metrik hasil dan targetnya",
        "outcome_from": "Angka awal metrik hasil", "label": "Label kontrak",
        "service_class": "Class of service", "risk_tier": "Risk tier", "appetite": "Appetite",
        "out_of_scope": "Di luar scope", "rabbit_holes": "Rabbit holes", "data_class": "Kelas data",
        "data_permission": "Izin tertulis klien untuk datanya", "spec": "Spec",
        "tests": "Acceptance test tulisan manusia", "design_note": "Catatan desain",
        "test_plan": "Rencana test", "anchor_read": "Dibaca Tech Anchor", "ci": "CI hijau",
        "review": "Review sesuai tier", "uat": "UAT ditandatangani",
        "rollback": "Rollback sudah dicoba di staging", "release_notes": "Catatan rilis",
        "agents_md": "AGENTS.md diperbarui", "result": "Hasil",
        "client_evidence": "Bukti dari klien", "lesson": "Satu perubahan tertulis",
        "incidents": "Insiden dan rework sejak rilis", "cost": "Biaya AI dan waktu",
        "signoff": "Sign-off G1 dari klien",
        "ask_clarification": "Klarifikasi", "ask_g1": "Sign-off G1", "ask_uat": "UAT",
        "ask_cr_offer": "Penawaran CR", "ask_cr_interim": "Persetujuan sementara CR",
        "ask_addendum": "Adendum", "ask_bast": "BAST",
        "approved": "Disetujui", "approved_with_notes": "Disetujui dengan catatan",
        "rejected": "Ditolak", "postponed": "Ditunda", "withdrawn": "Ditarik kembali",
        "cr_accept": "ditawarkan ke klien", "cr_negotiate": "hitung ulang",
        "cr_postpone": "ditunda", "cr_reject": "ditolak", "cr_free": "digratiskan",
        "email": "email", "signed_document": "dokumen bertanda tangan",
        "e_signature": "tanda tangan elektronik", "minutes": "notulen bertanda tangan",
        "letter": "surat resmi", "whatsapp": "WhatsApp"},
    "en": {
        "g0": "G0 Bet", "g1": "G1 Direction lock", "g2": "G2 Go-live proof",
        "g3": "G3 Outcome review",
        "pass": "Pass", "postpone": "Postponed one week", "reject": "Rejected",
        "return": "Returned with notes", "reshape": "Reshape", "split": "Split", "stop": "Stop",
        "reached": "Achieved", "partly": "Partly achieved", "missed": "Not achieved",
        "delivery_manager": "Delivery Manager", "pd_business": "PD Business",
        "pd_technical": "PD Technical", "tech_anchor": "Tech Anchor", "account_manager": "AM",
        "in_baseline": "In baseline", "cr_candidate": "CR candidate",
        "needs_clarification": "Needs clarification", "no_contract": "No contract",
        "problem": "Problem", "outcome": "Outcome metric and its target",
        "outcome_from": "Where the outcome metric is today", "label": "Contract label",
        "service_class": "Class of service", "risk_tier": "Risk tier", "appetite": "Appetite",
        "out_of_scope": "Out of scope", "rabbit_holes": "Rabbit holes", "data_class": "Data class",
        "data_permission": "The client's written permission for its data", "spec": "Spec",
        "tests": "Acceptance tests written by people", "design_note": "Design note",
        "test_plan": "Test plan", "anchor_read": "Read by the Tech Anchor", "ci": "CI green",
        "review": "Review for the tier", "uat": "UAT signed",
        "rollback": "Rollback tried on staging", "release_notes": "Release notes",
        "agents_md": "AGENTS.md updated", "result": "Result",
        "client_evidence": "Evidence from the client", "lesson": "One written change",
        "incidents": "Incidents and rework since the release", "cost": "AI spend and time",
        "signoff": "The client's G1 sign-off",
        "ask_clarification": "Clarification", "ask_g1": "G1 sign-off", "ask_uat": "UAT",
        "ask_cr_offer": "CR offer", "ask_cr_interim": "Interim CR approval",
        "ask_addendum": "Addendum", "ask_bast": "BAST",
        "approved": "Approved", "approved_with_notes": "Approved with notes",
        "rejected": "Rejected", "postponed": "Postponed", "withdrawn": "Withdrawn",
        "cr_accept": "goes to the client", "cr_negotiate": "estimate again",
        "cr_postpone": "postponed", "cr_reject": "rejected", "cr_free": "given away",
        "email": "email", "signed_document": "signed document",
        "e_signature": "electronic signature", "minutes": "signed minutes",
        "letter": "official letter", "whatsapp": "WhatsApp"},
}

_LINES: dict[str, dict[str, str]] = {
    "id": {
        "by": "Diputuskan {who}", "behalf": "Keputusan {owner}, dicatat {who}",
        "on": " pada {day}", "pod": "Pod: {pod}", "notes": "Catatan: {text}",
        "reason": "Alasan: {text}", "open": "Belum lengkap saat lulus: {items}",
        "bet": "Appetite {appetite}, {service_class}, Tier {risk_tier}",
        "waits": "Menunggu di Intake sampai pod punya tempat.",
        "due": "Batas jawaban {day} ({sla} hari kerja).",
        "asked": "**{kind}: ditanyakan ke klien.** {recipient}",
        "clock_stops": "Jam appetite berhenti selama kartu di Waiting for client.",
        "reminded": "**Pengingat {kind} terkirim.** Ditanyakan {asked}, batas jawaban {due}.",
        "escalated": "**{kind} lewat batas jawaban.** Diteruskan ke AM. Ditanyakan {asked}, "
                     "batas {due}.",
        "answered": "**{kind}: {answer}.** {signer}, {day}, lewat {method}.",
        "late": "Dicatat terlambat: lebih dari 5 hari kerja setelah dijawab.",
        "counts": "UAT: {passed} lulus, {failed} gagal, {undecided} butuh keputusan.",
        "evidence": "Bukti: {names}",
        "withdrawn": "**{kind} ditarik kembali.** {text}",
        "asks_gone": "Pertanyaan ke klien yang masih terbuka ditarik: {kinds}. Beri tahu klien.",
        "notes_closed": "**Catatan {kind} selesai.** {text}",
        "label": "**Label kontrak: {label}.** {clause}", "clause": "Rujukan: {clause}.",
        "cr_held": "{cr} dibuat. Kartu ditahan sampai ada keputusan tertulis.",
        "cr_gone": "{cr} tidak dilanjutkan karena labelnya berubah.",
        "cr_submitted": "**{cr}: estimasi siap diputuskan.** Diajukan {who}.",
        "cr_decided": "**{cr}: {outcome}.** Diputuskan {who}.",
        "cr_withdrawn": "**{cr} ditarik kembali** oleh {who}.",
        "cr_interim_ok": "{cr} boleh dikerjakan sampai {until} atas persetujuan tertulis "
                         "sementara dari klien. Setelah itu menunggu adendum.",
        "cr_signed": "**{cr} selesai.** Masuk baseline lewat {clause}; kartu siap untuk bet "
                     "review Senin.",
        "request": "Permintaan dari {who} lewat {source}, diterima {day}.",
        "related": "Muncul saat mengerjakan #{ref}.",
        "incident": "**Insiden dicatat.** Kabar pertama ke klien paling lambat {first}. Belum "
                    "pulih pada {two_hours}: beri tahu PMO dan penanggung jawab ISMS.",
        "released": "**Rilis.** {day}. G3 dijadwalkan {g3}.",
        "warn": "@{username} Peringatan dini: hari ke-{used} dari {total}, {tests}.",
        "warn_tests": "acceptance test lulus {passed} dari {total}",
        "warn_no_tests": "acceptance test belum dihitung",
        "split_new": "Pecahan dari #{ref}.", "split_old": "Sisa pekerjaan pindah ke #{ref}.",
        "result": "Hasil: {text}", "lesson": "Perubahan tertulis: {text}",
        "failed": "Rilis ini perlu perbaikan atau rollback.",
        "cost": "Biaya AI {cost}.", "override": "Batas WIP dilewati: {text}",
        "late_record": "Dicatat belakangan; kartu tetap di kolomnya.",
        "signed_ready": "Arah terkunci. Permintaan tambahan sekarang menjadi calon CR."},
    "en": {
        "by": "Decided by {who}", "behalf": "Decided by {owner}, recorded by {who}",
        "on": " on {day}", "pod": "Pod: {pod}", "notes": "Notes: {text}",
        "reason": "Reason: {text}", "open": "Still open when it passed: {items}",
        "bet": "Appetite {appetite}, {service_class}, Tier {risk_tier}",
        "waits": "Waits in Intake until the pod has room.",
        "due": "Answer due {day} ({sla} working days).",
        "asked": "**{kind}: asked the client.** {recipient}",
        "clock_stops": "The appetite clock stops while the card is in Waiting for client.",
        "reminded": "**Reminder for {kind} sent.** Asked {asked}, due {due}.",
        "escalated": "**{kind} is past its due date.** Passed on to the AM. Asked {asked}, "
                     "due {due}.",
        "answered": "**{kind}: {answer}.** {signer}, {day}, by {method}.",
        "late": "Recorded late: more than 5 working days after the answer.",
        "counts": "UAT: {passed} passed, {failed} failed, {undecided} undecided.",
        "evidence": "Evidence: {names}",
        "withdrawn": "**{kind} withdrawn.** {text}",
        "asks_gone": "Open questions to the client are withdrawn: {kinds}. Let the client know.",
        "notes_closed": "**Notes on {kind} closed.** {text}",
        "label": "**Contract label: {label}.** {clause}", "clause": "Reference: {clause}.",
        "cr_held": "{cr} created. The card is held until there is a written decision.",
        "cr_gone": "{cr} was dropped because the label changed.",
        "cr_submitted": "**{cr}: the estimate is ready to decide.** Submitted by {who}.",
        "cr_decided": "**{cr}: {outcome}.** Decided by {who}.",
        "cr_withdrawn": "**{cr} withdrawn** by {who}.",
        "cr_interim_ok": "Work on {cr} may go on until {until}, on the client's interim written "
                         "approval. After that it waits for the addendum.",
        "cr_signed": "**{cr} is done.** Part of the baseline through {clause}; the card is ready "
                     "for Monday's bet review.",
        "request": "Requested by {who} through {source}, received {day}.",
        "related": "Came up while working on #{ref}.",
        "incident": "**Incident recorded.** First message to the client by {first}. Not restored "
                    "by {two_hours}: tell the PMO and the ISMS owner.",
        "released": "**Released.** {day}. G3 is planned for {g3}.",
        "warn": "@{username} Early warning: day {used} of {total}, {tests}.",
        "warn_tests": "{passed} of {total} acceptance tests pass",
        "warn_no_tests": "acceptance tests not counted yet",
        "split_new": "Split from #{ref}.", "split_old": "The rest moved to #{ref}.",
        "result": "Result: {text}", "lesson": "Written change: {text}",
        "failed": "This release needed a fix or a rollback.",
        "cost": "AI spend {cost}.", "override": "WIP limit passed: {text}",
        "late_record": "Recorded afterwards; the card stays in its column.",
        "signed_ready": "Direction locked. Anything added from here is a CR candidate."},
}

# Drafts for the client, sent by a person (copy and paste).
MESSAGES: dict[str, dict[str, str]] = {
    "id": {
        "received": "Bapak/Ibu {recipient}, permintaan “{title}” sudah kami catat dengan nomor "
                    "TG-{ref}. Kami bahas pada penentuan prioritas Senin, {monday}, dan "
                    "mengabari Bapak/Ibu paling lambat Selasa siang.",
        "cr_noted": "Bapak/Ibu {recipient}, kami catat dulu permintaan “{title}”. Tim akan "
                    "menghitung dampaknya dan menyampaikan opsinya.",
        "clarification": "Bapak/Ibu {recipient}, kami membaca permintaan “{title}” sebagai "
                         "tambahan di luar {clause}. Mohon konfirmasi apakah maksudnya demikian. "
                         "Kami tunggu jawabannya paling lambat {due}.",
        "g1": "Bapak/Ibu {recipient}, mohon konfirmasi spec dan acceptance test terlampir untuk "
              "“{title}”. Setelah ini, tambahan permintaan kami catat sebagai change request "
              "(CR). Kami harapkan jawabannya paling lambat {due}, sesuai kesepakatan {sla} hari "
              "kerja.",
        "uat": "Bapak/Ibu {recipient}, “{title}” siap diuji (UAT). Skrip ujinya terlampir. UAT "
               "kami harapkan selesai dalam {sla} hari kerja sesuai kesepakatan kickoff, paling "
               "lambat {due}.",
        "remind": "Bapak/Ibu {recipient}, kami mengingatkan permintaan kami tanggal {asked} "
                  "tentang “{title}”. Mohon jawabannya paling lambat {due} agar jadwal tetap "
                  "terjaga.",
        "cr_offer": "Bapak/Ibu {recipient}, permintaan “{title}” di luar {clause}. Estimasi kami "
                    "{days} hari kerja dan Rp {total}, belum termasuk PPN. {effect}Mohon "
                    "keputusan tertulis Bapak/Ibu paling lambat {due}.",
        "live": "Bapak/Ibu {recipient}, rilis “{title}” selesai pukul {time}. Hasil pemeriksaan "
                "normal. Kontak bila ada kendala: …",
        "incident": "Kami menerima laporan Bapak/Ibu dan sudah mulai menangani. Pembaruan "
                    "berikutnya pukul {next}."},
    "en": {
        "received": "Dear {recipient}, we have recorded your request “{title}” as TG-{ref}. We "
                    "discuss it in Monday's prioritisation, {monday}, and will let you know by "
                    "Tuesday noon.",
        "cr_noted": "Dear {recipient}, we have noted “{title}”. The team will work out what it "
                    "takes and come back with options.",
        "clarification": "Dear {recipient}, we read “{title}” as an addition outside {clause}. "
                         "Please confirm whether that is what you mean. We look forward to your "
                         "answer by {due}.",
        "g1": "Dear {recipient}, please confirm the attached spec and acceptance tests for "
              "“{title}”. From here on, additions are recorded as change requests (CR). We look "
              "forward to your answer by {due}, within the agreed {sla} working days.",
        "uat": "Dear {recipient}, “{title}” is ready for acceptance testing (UAT). The test "
               "script is attached. As agreed at kickoff we expect the UAT to finish within "
               "{sla} working days, by {due}.",
        "remind": "Dear {recipient}, a reminder of our question of {asked} about “{title}”. "
                  "Please answer by {due} so that the schedule holds.",
        "cr_offer": "Dear {recipient}, “{title}” is outside {clause}. Our estimate is {days} "
                    "working days and Rp {total}, excluding VAT. {effect}Please send us your "
                    "written decision by {due}.",
        "live": "Dear {recipient}, “{title}” was released at {time}. Our checks are normal. "
                "Contact in case of trouble: …",
        "incident": "We received your report and have started working on it. Next update at "
                    "{next}."},
}


def name(lang: str, key: str) -> str:
    return NAMES.get(lang, NAMES["id"]).get(key, key)


def line(lang: str, key: str, **kw) -> str:
    return _LINES.get(lang, _LINES["id"])[key].format(**kw)


def day(lang: str, d: date | datetime, weekday: bool = False) -> str:
    """"18 Jan 2027", or "Senin, 18 Jan 2027"."""
    text = f"{d.day} {MONTHS.get(lang, MONTHS['id'])[d.month - 1]} {d.year}"
    return f"{DAYS.get(lang, DAYS['id'])[d.weekday()]}, {text}" if weekday else text


def rupiah(amount: int) -> str:
    return f"{int(amount):,}".replace(",", ".")


def join(*lines: str) -> str:
    return "\n".join(x.strip() for x in lines if x and x.strip())


def sentences(*parts: str) -> str:
    """Parts as one line, each ending with a full stop."""
    out = []
    for p in parts:
        p = (p or "").strip()
        if p:
            out.append(p if p[-1] in ".!?:*" else p + ".")
    return " ".join(out)


def message(lang: str, key: str, **kw) -> str:
    filled = {"recipient": "", "title": "", "clause": "", "effect": "", **kw}
    text = MESSAGES.get(lang, MESSAGES["id"])[key].format(**filled)
    return text.replace("Bapak/Ibu ,", "Bapak/Ibu,").replace("Dear ,", "Hello,")
