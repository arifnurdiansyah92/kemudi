"""What counts as a client's decision.

A green tick looks the same with or without a document behind it, and an
invoice or an audit needs the document: so an approval exists once its proof
is attached and the signer is on the client's list. Kemudi can check that,
not what the file says; the person at the gate opens it.
"""

from dataclasses import dataclass
from datetime import datetime

KINDS = ("clarification", "g1", "uat", "cr_offer", "cr_interim", "addendum", "bast")
ANSWERS = ("approved", "approved_with_notes", "rejected", "postponed", "withdrawn")
METHODS = ("email", "signed_document", "e_signature", "minutes", "letter", "whatsapp")

_WRITTEN = {"email", "signed_document", "e_signature", "minutes"}
PROOF: dict[str, set[str]] = {
    "clarification": {"email", "minutes", "signed_document", "whatsapp"},
    "g1": _WRITTEN,
    "uat": _WRITTEN,
    "cr_offer": _WRITTEN | {"letter"},
    "cr_interim": _WRITTEN | {"letter"},
    # Both parties sign these; an email is not enough.
    "addendum": {"signed_document", "e_signature"},
    "bast": {"signed_document", "e_signature"},
}
# What a person on the client's list may sign.
MAY = ("g1", "uat", "cr", "bast")
_RIGHT = {"g1": "g1", "uat": "uat", "cr_offer": "cr", "cr_interim": "cr", "addendum": "cr",
          "bast": "bast"}


class AskError(ValueError):
    def __init__(self, code: str, text: str):
        super().__init__(text)
        self.code = code


@dataclass(frozen=True)
class Answer:
    answer: str
    answered_at: datetime
    signer: str = ""
    position: str = ""
    method: str = ""
    evidence: tuple = ()
    notes: str = ""
    passed: int | None = None
    failed: int | None = None
    undecided: int | None = None


def check_answer(kind: str, a: Answer, *, asked_at: datetime, now: datetime, internal: bool,
                 signatories: list[dict], our_names: set[str]) -> None:
    """Raises AskError when the answer is not one an auditor would accept."""
    if a.answer not in ANSWERS:
        raise AskError("answer", f"unknown answer {a.answer!r}")
    if a.answer == "withdrawn":
        if not a.notes.strip():
            raise AskError("notes", "say why the question is withdrawn")
        return
    if a.answered_at > now:
        raise AskError("future", "the answer is dated in the future")
    if a.answered_at.date() < asked_at.date():
        raise AskError("before_asked", "the answer is older than the question")
    if not a.signer.strip():
        raise AskError("signer", "who answered?")
    if a.method not in METHODS:
        raise AskError("method", "a spoken approval is not recorded as one: ask for it in "
                                 "writing, then record the reply")
    if a.method not in PROOF[kind]:
        raise AskError("proof", f"{a.method} is not enough for {kind}")
    if not a.evidence:
        raise AskError("evidence", "attach the proof")
    if not internal and kind != "clarification":
        name = a.signer.strip().lower()
        if name in our_names:
            raise AskError("our_side", "the client signs, not one of us")
        right = _RIGHT[kind]
        listed = [s for s in signatories if s["name"].strip().lower() == name]
        if not any(right in (s.get("may") or []) for s in listed):
            raise AskError("not_listed", f"{a.signer} is not on the client's list for this")
    if kind == "uat":
        if a.passed is None or a.failed is None:
            raise AskError("counts", "how many items passed and failed?")
        if min(a.passed, a.failed, a.undecided or 0) < 0 or a.passed + a.failed == 0:
            raise AskError("counts", "a UAT without a script does not count")
        if a.answer == "approved" and (a.failed or a.undecided):
            raise AskError("not_clean", "with failed or open items the answer is approved with "
                                        "notes, or rejected")
    if a.answer == "approved_with_notes" and not a.notes.strip():
        raise AskError("notes", "write the notes down")


def recorded_late(answered_at: datetime, now: datetime, cal) -> bool:
    """More than a working week between the client's answer and recording it."""
    return cal.days(answered_at, now) > 5
