"""The four gates: what each one asks, who decides, what blocks a pass.

Pure. Items are filled from the bet's fields, the contract label, the
client's answers, or a ticked line with its evidence. A blocking item stops
the pass; an open one passes with a written reason and stays open.
"""

from dataclasses import dataclass, field

# gate -> (who decides, the decisions it knows)
GATES: dict[str, tuple[str, tuple[str, ...]]] = {
    "g0": ("delivery_manager", ("pass", "postpone", "reject", "reshape", "split", "stop")),
    "g1": ("pd_business", ("pass", "return")),
    "g2": ("pd_technical", ("pass", "return")),
    "g3": ("delivery_manager", ("reached", "partly", "missed")),
}
ORDER = ("g0", "g1", "g2", "g3")
PASSES = {"g0": ("pass", "reshape", "split"), "g1": ("pass",), "g2": ("pass",),
          "g3": ("reached", "partly", "missed")}
# The gate in front of each stage: a card that stands there (or further) went
# through it, or nobody wrote it down.
GATE_BEFORE = {"shaping": "g0", "ready": "g1", "building": "g1", "review": "g1",
               "client": "g1", "live": "g2", "reviewed": "g3"}
# The gate behind each column: what a card there is heading for.
BEHIND = {"intake": "g0", "shaping": "g1", "ready": "g2", "building": "g2", "review": "g2",
          "client": "g2", "live": "g3"}

# Lines somebody ticks, in the order of the checklist.
TICKS: dict[str, tuple[tuple[str, bool], ...]] = {  # (item, blocks the pass)
    "g0": (),
    "g1": (("spec", True), ("tests", True), ("design_note", False), ("test_plan", False),
           ("anchor_read", True)),
    "g2": (("ci", True), ("review", True), ("rollback", True), ("release_notes", False),
           ("agents_md", False)),
    "g3": (("client_evidence", True), ("incidents", False), ("cost", False)),
}


def anchor_only(item: str, fields: dict) -> bool:
    """Lines only the Tech Anchor ticks: reading G1, and a Tier 3 review."""
    return item == "anchor_read" or (
        item == "review" and str(fields.get("risk_tier") or "") == "3")


# Evidence is a link or a sentence; a bare tick is not enough for these.
NEEDS_EVIDENCE = {"spec", "tests", "design_note", "test_plan", "ci", "review", "rollback",
                  "release_notes", "client_evidence", "data_permission"}


@dataclass(frozen=True)
class Item:
    key: str
    ok: bool
    blocking: bool
    # field | label | ask | tick: where to fix it
    kind: str
    why: str = ""  # a code for the reader: "missing", "rejected", "anchor"...
    evidence: str = ""
    by: str = ""
    at: object = None

    def out(self) -> dict:
        return dict(self.__dict__)


@dataclass(frozen=True)
class Facts:
    """What a gate looks at."""

    internal: bool = False
    fields: dict = field(default_factory=dict)
    # {"label", "clause", "work_allowed"}; None: no label yet
    label: dict | None = None
    checks: dict = field(default_factory=dict)  # {(gate, item): PodCheck-like}
    uat: str | None = None  # none | open | approved | notes_open | rejected
    signoff: str | None = None  # the same for the client's answer to G1
    outcome: dict = field(default_factory=dict)  # G3: {"result", "lesson"}


def _has(facts: Facts, *keys: str) -> bool:
    return all(str(facts.fields.get(k) or "").strip() for k in keys)


def label_problem(facts: Facts) -> str:
    """Why the contract label does not let a bet be pulled, or ""."""
    row = facts.label
    if row is None:
        return "" if facts.internal else "missing"
    if row["label"] == "needs_clarification":
        return "needs_clarification"
    if row["label"] == "cr_candidate" and not row.get("work_allowed"):
        return "cr_waiting"
    return ""


def items(gate: str, facts: Facts) -> list[Item]:
    out: list[Item] = []

    def need(key: str, ok: bool, blocking: bool = True, kind: str = "field", why: str = "missing"):
        out.append(Item(key, ok, blocking, kind, "" if ok else why))

    if gate == "g0":
        need("problem", _has(facts, "problem"))
        need("outcome", _has(facts, "outcome", "outcome_to"))
        need("outcome_from", _has(facts, "outcome_from"), blocking=False)
        why = label_problem(facts)
        need("label", not why, kind="label", why=why)
        need("service_class", _has(facts, "service_class"))
        need("risk_tier", _has(facts, "risk_tier"))
        need("appetite", _has(facts, "appetite"))
        for key in ("out_of_scope", "rabbit_holes"):
            need(key, _has(facts, key), blocking=False)
    elif gate == "g1":
        need("data_class", _has(facts, "data_class"))
        if facts.fields.get("data_class") == "Client-confidential":
            out.append(permission(facts))
    elif gate == "g2":
        # The card may have been dragged here before the client answered.
        need("signoff", facts.signoff == "approved", kind="ask", why=facts.signoff or "missing")
        need("uat", facts.uat == "approved", kind="ask", why=facts.uat or "missing")
    elif gate == "g3":
        need("result", bool(str(facts.outcome.get("result") or "").strip()), kind="result")
        need("lesson", bool(str(facts.outcome.get("lesson") or "").strip()), kind="result")
    out += [_tick(gate, key, blocking, facts) for key, blocking in TICKS[gate]]
    return out


def permission(facts: Facts) -> Item:
    """The client's written permission to use its data."""
    return _tick("g1", "data_permission", True, facts)


def _tick(gate: str, key: str, blocking: bool, facts: Facts) -> Item:
    row = facts.checks.get((gate, key))
    if row is None or not row.done:
        return Item(key, False, blocking, "tick", "missing")
    # Ticked while the card was a lower tier: at Tier 3 the Tech Anchor reviews.
    why = "anchor" if anchor_only(key, facts.fields) and not row.anchor else ""
    return Item(key, not why, blocking, "tick", why, row.evidence, row.by, row.at)


def blocking(found: list[Item]) -> list[Item]:
    return [i for i in found if i.blocking and not i.ok]


def open_items(found: list[Item]) -> list[Item]:
    return [i for i in found if not i.blocking and not i.ok]


def next_gate(stage: str | None, passed: set[str]) -> str | None:
    """The gate to work on: the first one missing up to the one behind this
    column. None when the card only has to be moved (G0 passed and waiting
    for room, G1 waiting for the client, G2 waiting for the release)."""
    last = BEHIND.get(stage or "")
    if last is None:
        return None
    return next((g for g in ORDER[:ORDER.index(last) + 1] if g not in passed), None)


def unrecorded(stage: str, passed: set[str]) -> str | None:
    """The first gate a card is past without a decision on record: moved by a
    commit, on the stock board, or before the workflow was turned on."""
    last = GATE_BEFORE.get(stage)
    if last is None:
        return None
    for gate in ORDER[:ORDER.index(last) + 1]:
        if gate not in passed:
            return gate
    return None
