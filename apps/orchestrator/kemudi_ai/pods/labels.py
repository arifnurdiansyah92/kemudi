"""The contract label a person gives a card, and what makes it valid.

A label without a clause is not a label. The AI check stays what it
was, a suggestion; saving a label also records the verdict on it.
"""

import re

LABELS = ("in_baseline", "cr_candidate", "needs_clarification", "no_contract")
# The same choices as Taiga's "Contract label" field, where they are mirrored.
FIELD_VALUE = {"in_baseline": "In baseline", "cr_candidate": "CR candidate",
               "needs_clarification": "Needs clarification", "no_contract": "No contract"}

_EMPTY = {"", "-", "--", "?", "n/a", "na", "tbd", "tba", "tidak ada", "belum ada", "none",
          "nihil", "kosong"}
# Kemudi's own numbering of baseline items and sections: nobody outside
# Kemudi can look "B7" up in the contract.
_OURS = re.compile(r"^[bs]\d+$", re.I)


class LabelError(ValueError):
    """`code` is for the web app, the text for everybody else."""

    def __init__(self, code: str, text: str):
        super().__init__(text)
        self.code = code


def clean_clause(clause: str) -> str:
    return " ".join((clause or "").split())[:300]


def check(label: str, clause: str, *, internal: bool, service_class: str = "") -> str:
    """The clean clause, or LabelError."""
    if label not in LABELS:
        raise LabelError("label", f"unknown label {label!r}")
    clause = clean_clause(clause)
    if label == "no_contract":
        if not internal and service_class != "Intangible":
            raise LabelError("no_contract", "only internal projects and Intangible work have "
                                            "no contract")
        return ""
    if clause.lower() in _EMPTY:
        raise LabelError("clause", "name the contract's clause; for a CR candidate the nearest "
                                   "one that does not cover the request")
    if _OURS.match(clause):
        raise LabelError("clause_ours", f"{clause} is Kemudi's own number; use the contract's, "
                                        "e.g. Pasal 4.2")
    return clause
