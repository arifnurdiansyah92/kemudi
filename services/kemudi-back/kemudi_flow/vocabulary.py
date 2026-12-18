# -*- coding: utf-8 -*-
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.
"""The words of the pod workflow: its stages, the bet card's fields and their
choices. Names are English on purpose: they are the columns and the commit
slugs (``TG-123 #waiting-for-review``). The web app translates the choices."""

from collections import namedtuple

Stage = namedtuple("Stage", "key name color is_closed is_archived")

STAGES = (
    Stage("intake", "Intake", "#70728F", False, False),
    Stage("shaping", "Shaping", "#7D6BB5", False, False),
    Stage("ready", "Ready", "#3C8DBC", False, False),
    Stage("building", "Building", "#1F5FA8", False, False),
    Stage("review", "Waiting for review", "#B7791F", False, False),
    Stage("client", "Waiting for client", "#A05A9C", False, False),
    Stage("live", "Live", "#2E8B74", False, False),
    Stage("reviewed", "Reviewed", "#5E9C76", True, False),
    Stage("archived", "Archived", "#A9AABC", True, True),
)
STAGE = {s.key: s for s in STAGES}
ORDER = {s.key: i for i, s in enumerate(STAGES)}

# Columns that share one limit: a bet in review still takes the pod's place.
GROUPS = {"shaping": ("shaping",), "building": ("building", "review"),
          "review": ("building", "review")}
GROUP_NAME = {"shaping": "Shaping", "building": "Building + Waiting for review"}
# Where an incident counts against the cluster's one Expedite. In Intake it can
# always be recorded.
EXPEDITE_ACTIVE = ("shaping", "ready", "building", "review", "client")

# What a commit may say to move a card, whatever the columns are called now.
COMMIT_SLUGS = {"building": "building", "waiting-for-review": "review"}

# The stage a stock Taiga (or common) column becomes when a project is set up.
DEFAULT_STAGE = {
    "new": "intake", "intake": "intake", "to-do": "intake", "todo": "intake",
    "shaping": "shaping", "ready": "ready",
    "in-progress": "building", "doing": "building", "building": "building",
    "ready-for-test": "review", "in-review": "review", "review": "review",
    "waiting-for-review": "review",
    "waiting-for-client": "client", "uat": "client",
    "live": "live",
    "done": "reviewed", "closed": "reviewed", "reviewed": "reviewed",
    "archived": "archived",
}

EXPEDITE_LANE = "Expedite"
SAFE_ZONE_TAG = "safe-zone"
# Awak's tags around the human merge (apps/orchestrator kemudi_ai/awak/merge.py).
AWAITING_MERGE_TAG = "awaiting-merge"
MERGED_TAG = "merged"

CLASS_EXPEDITE = "Expedite"
CLASS_INTANGIBLE = "Intangible"

Field = namedtuple("Field", "key name type options help")


def _f(key, name, type, help, options=None):
    return Field(key, name, type, options, help)


FIELDS = (
    _f("problem", "Problem", "multiline", "The problem, in the client's words. No solution yet."),
    _f("outcome", "Outcome metric", "text", "What changes for the client when this bet works."),
    _f("outcome_from", "Outcome: today", "text", "The number today, e.g. 3 days."),
    _f("outcome_to", "Outcome: target", "text", "The number to reach, e.g. 1 day."),
    _f("outcome_source", "Outcome: measured by", "text", "Where the number comes from."),
    _f("out_of_scope", "Out of scope", "multiline", "What this bet does not do."),
    _f("rabbit_holes", "Rabbit holes", "multiline", "Known unknowns that could eat the appetite."),
    _f("appetite", "Appetite", "dropdown", "S 1 week, M 2 weeks, L 4 weeks. Fixed at G0.",
       ["S", "M", "L"]),
    _f("service_class", "Class of service", "dropdown", "How the card is pulled.",
       [CLASS_EXPEDITE, "Fixed date", "Standard", CLASS_INTANGIBLE]),
    _f("risk_tier", "Risk tier", "dropdown",
       "1 copy, config, tests, docs. 2 a feature in a known pattern. "
       "3 auth, payment, personal data, infrastructure, client integration.", ["1", "2", "3"]),
    _f("data_class", "Data class", "dropdown", "Decides which AI tools may be used.",
       ["Public", "Internal", "Personal data", "Client-confidential"]),
    _f("ai_budget", "AI budget (IDR)", "number", "What the pod may spend on AI for this bet."),
    _f("contract_label", "Contract label", "dropdown", "Against the contract baseline.",
       ["In baseline", "CR candidate", "Needs clarification", "No contract"]),
    _f("clause", "Clause reference", "text", "The contract's own clause, e.g. Pasal 4.2."),
    _f("source", "Source", "dropdown", "Where the request came in.",
       ["WhatsApp", "Email", "Meeting", "Phone", "Other"]),
    _f("received", "Received date", "date", "When the client asked."),
    _f("requested_by", "Requested by", "text", "Who asked, with their position."),
    _f("g0_date", "G0 date", "date", "Bet accepted."),
    _f("g1_date", "G1 date", "date", "Direction locked."),
    _f("build_start", "Build start date", "date", "First day in Building."),
    _f("g2_date", "G2 date", "date", "Go-live proof passed."),
    _f("g3_date", "G3 date", "date", "Outcome review: planned, then held."),
)
FIELD = {f.key: f for f in FIELDS}
