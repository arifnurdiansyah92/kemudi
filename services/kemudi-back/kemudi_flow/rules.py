# -*- coding: utf-8 -*-
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.
"""May this card enter that column?

Only the decision to start work is refused: a pod that is already shaping or
building a bet cannot pull another one, and a cluster has one Expedite. What
already happened is never refused (a commit, a pull request, the client
sending a card back): the board must stay true. Counts cover every project of
the cluster, also those the caller cannot open; those are only a number.
"""

import logging
from dataclasses import dataclass
from types import SimpleNamespace

from django.apps import apps
from django.db import connection, transaction

from sprint_access import restrictions_for

from taiga.base import exceptions as exc
from taiga.base import status as http
from taiga.permissions.services import is_project_admin, user_has_perm

from . import cards as card_reader
from . import vocabulary as v
from . import words
from .models import FieldMap, FlowProject, Lane, StageMap

log = logging.getLogger("kemudi_flow")

# First key of the advisory lock; the second is the cluster's id.
_LOCK = 0x6B66  # "kf"


class FlowConflict(exc.APIException):
    """409: the move would break a limit. ``code`` is what the web app reads;
    the English sentence is for clients that only show a message."""

    status_code = http.HTTP_409_CONFLICT

    def __init__(self, code, message, **data):
        self.detail = {"code": code, "_error_message": message,
                       "_error_type": "kemudi_flow.rules.FlowConflict", **data}


@dataclass(frozen=True)
class Card:
    """What the rules need to know about a card."""

    id: int = None
    ref: int = None
    subject: str = ""
    project_id: int = None
    stage: str = None
    pod_id: int = None
    expedite_lane: bool = False
    service_class: str = ""
    tags: tuple = ()
    milestone_id: int = None

    @property
    def expedite(self):
        return self.expedite_lane or self.service_class == v.CLASS_EXPEDITE

    @property
    def small(self):
        """Safe-zone changes and Intangible work have their own allowance:
        they never take the pod's place."""
        return v.SAFE_ZONE_TAG in self.tags or self.service_class == v.CLASS_INTANGIBLE


def flow_project(project_id):
    """The project's FlowProject when the workflow is on, else None."""
    return (FlowProject.objects.select_related("cluster", "project")
            .filter(project_id=project_id, enabled=True).first())


class Flow:
    """The mapping of a cluster's projects, read once per request. ``project``
    is the one the caller is working in, if any. A project that is archived or
    blocked holds nobody's place: nobody can move its cards any more."""

    def __init__(self, cluster, project=None):
        self.cluster, self.project = cluster, project
        projects = list(FlowProject.objects.filter(
            cluster=self.cluster, enabled=True, project__archived_code=None,
            project__blocked_code=None))
        self.lang = words.lang_of(next((fp for fp in projects if project is not None
                                        and fp.project_id == project.id), None))
        ids = [fp.project_id for fp in projects]
        self.project_ids = ids
        self.stage_of = dict(StageMap.objects.filter(project_id__in=ids)
                             .values_list("status_id", "stage"))
        self.lanes = {lane.swimlane_id: lane for lane in
                      Lane.objects.filter(project_id__in=ids)}
        self.pods = {p.id: p for p in self.cluster.pods.all()}
        self.class_field = {f.project_id: str(f.attribute_id) for f in
                            FieldMap.objects.filter(project_id__in=ids, key="service_class")}

    # --- reading cards -------------------------------------------------------
    def card(self, story_id=None, ref=None, subject="", project_id=None, status_id=None,
             swimlane_id=None, tags=(), milestone_id=None, service_class=None):
        lane = self.lanes.get(swimlane_id)
        if service_class is None:
            service_class = self._classes([story_id]).get(story_id, "") if story_id else ""
        return Card(id=story_id, ref=ref, subject=subject, project_id=project_id,
                    stage=self.stage_of.get(status_id),
                    pod_id=lane.pod_id if lane else None,
                    expedite_lane=bool(lane and lane.pod_id is None),
                    service_class=service_class or "", tags=tuple(tags or ()),
                    milestone_id=milestone_id)

    def _classes(self, story_ids):
        """{story id: class of service}, from the mapped custom field."""
        Values = apps.get_model("custom_attributes", "UserStoryCustomAttributesValues")
        out = {}
        rows = (Values.objects.filter(user_story_id__in=[i for i in story_ids if i])
                .values_list("user_story_id", "user_story__project_id", "attributes_values"))
        for story_id, project_id, values in rows:
            key = self.class_field.get(project_id)
            out[story_id] = (values or {}).get(key) or "" if key else ""
        return out

    def cards_in(self, stages, exclude=None):
        """Every card of the cluster in these stages."""
        UserStory = apps.get_model("userstories", "UserStory")
        statuses = [sid for sid, stage in self.stage_of.items() if stage in stages]
        rows = list(UserStory.objects.filter(status_id__in=statuses).exclude(id=exclude)
                    .order_by("id")
                    .values_list("id", "ref", "subject", "project_id", "status_id",
                                 "swimlane_id", "tags", "milestone_id"))
        classes = self._classes([r[0] for r in rows])
        return [self.card(*r, service_class=classes.get(r[0], "")) for r in rows]

    def lock(self):
        """Two people pulling at once must not both see an empty place."""
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_xact_lock(%s, %s)", [_LOCK, self.cluster.id])

    # --- who -------------------------------------------------------------------
    def may_override(self, user):
        """Only the Delivery Manager takes a pod over its limit (a superuser,
        or a project admin while the cluster has no Delivery Manager)."""
        if user is None or not user.is_authenticated:
            return False
        if user.is_superuser or user.id == self.cluster.delivery_manager_id:
            return True
        return (self.cluster.delivery_manager_id is None and self.project is not None
                and is_project_admin(user, self.project))


def place_holders(flow, card, group):
    """The bets that hold the pod's places in a group of columns."""
    return [c for c in flow.cards_in(v.GROUPS[group], exclude=card.id)
            if c.pod_id == card.pod_id and not c.expedite and not c.small]


def returned(before, after):
    """Whether the card goes to an earlier column of the same pod."""
    return (before is not None and before.pod_id == after.pod_id and after.stage is not None
            and before.stage is not None and v.ORDER[before.stage] > v.ORDER[after.stage])


def has_been(card, group):
    """Whether the card stood in these columns before, by its history."""
    logs, created = card_reader.history([card.id], card.project_id)
    seen = {created.get(card.id)}
    for entry in logs.get(card.id, []):
        seen.update(entry.get("stage", ()))
    return bool(seen & set(group))


def problem(flow, before, after):
    """(code, limit, the cards in the way) when the move breaks a rule, or
    None. ``before`` is None for a new card."""
    if after.stage is None or after.small:
        return None
    if after.expedite:
        was_active = (before is not None and before.expedite
                      and before.stage in v.EXPEDITE_ACTIVE)
        if after.stage not in v.EXPEDITE_ACTIVE or was_active:
            return None
        others = [c for c in flow.cards_in(v.EXPEDITE_ACTIVE, exclude=after.id) if c.expedite]
        limit = flow.cluster.expedite_limit
        return ("expedite", limit, others) if len(others) >= limit else None

    group = v.GROUPS.get(after.stage)
    if group is None:
        return None
    new_pod = before is None or before.pod_id != after.pod_id
    stayed = before is not None and before.stage in group and not new_pod
    if stayed:
        return None
    if after.pod_id is None:
        return ("lane", 0, [])
    pod = flow.pods.get(after.pod_id)
    key = "shaping" if after.stage == "shaping" else "building"
    limit = getattr(pod, "limit_shaping" if key == "shaping" else "limit_build", 1)
    others = place_holders(flow, after, after.stage)
    if len(others) < limit:
        return None
    if returned(before, after) and has_been(after, group):
        return None  # the client sent it back: it happened, so it is shown, not refused
    return "wip", limit, others


def _visible(flow, user, cards):
    """(cards the user may see, how many they may not): the same limits as
    the cards themselves, also a role that only sees some sprints."""
    Project = apps.get_model("projects", "Project")
    projects = {p.id: p for p in Project.objects.filter(id__in={c.project_id for c in cards})}
    mine = {i for i, p in projects.items() if user_has_perm(user, "view_us", p)}
    sprints = restrictions_for(SimpleNamespace(user=user))

    def seen(c):
        only = sprints.get(c.project_id)
        return c.project_id in mine and (only is None or c.milestone_id is None
                                         or c.milestone_id in only)

    shown = [{"id": c.id, "ref": c.ref, "subject": c.subject, "stage": c.stage,
              "project": projects[c.project_id].name, "slug": projects[c.project_id].slug}
             for c in cards if seen(c)]
    return shown, len(cards) - len(shown)


def _group(card):
    return v.GROUP_NAME["shaping" if card.stage == "shaping" else "building"]


def sentence(flow, code, limit, after, shown, hidden):
    if code == "lane":
        return words.say(flow.lang, "lane")
    names = ["#{} ({})".format(c["ref"], c["project"]) for c in shown]
    if hidden:
        names.append(words.say(flow.lang, "hidden", n=hidden))
    pod = flow.pods.get(after.pod_id)
    return words.say(flow.lang, code, count=len(shown) + hidden, limit=limit,
                     names=", ".join(names), group=_group(after),
                     pod=pod.name if pod else words.say(flow.lang, "the_pod"))


def check(flow, before, after, user, reason=""):
    """Raises FlowConflict when the move is refused. Returns a line for the
    card's history when a limit is passed on purpose (override) or is only
    reported (``enforce`` off), else ""."""
    found = problem(flow, before, after)
    if found is None:
        return over_limit(flow, after) if returned(before, after) else ""
    code, limit, cards = found
    shown, hidden = _visible(flow, user, cards)
    text = sentence(flow, code, limit, after, shown, hidden)
    can = flow.may_override(user) and code != "lane"
    if reason and can:
        return words.say(flow.lang, "override", text=text, reason=reason.strip())
    if not flow.cluster.enforce and code != "lane":
        return words.say(flow.lang, "over", text=text)
    raise FlowConflict(code, text, limit=limit, count=len(cards), cards=shown, hidden=hidden,
                       pod=after.pod_id, can_override=can)


def over_limit(flow, card):
    """A line for a card that was moved by something nobody can refuse (a
    commit, a pull request) and now stands over a limit, or ""."""
    found = problem(flow, None, card)
    if found is None or found[0] == "lane":
        return ""
    code, limit, cards = found
    if code == "expedite":
        return words.say(flow.lang, "now_over_expedite", count=len(cards) + 1, limit=limit)
    pod = flow.pods.get(card.pod_id)
    return words.say(flow.lang, "now_over", count=len(cards) + 1, limit=limit,
                     group=_group(card), pod=pod.name if pod else words.say(flow.lang, "the_pod"))


def guard(project_id, user, before_row, after_row, reason=""):
    """``check`` for one story, as the places where Taiga moves cards call it.

    ``*_row``: dict(status_id, swimlane_id) (before None: a new card), plus
    the story's id and tags in ``after_row``. An unexpected error lets the
    move through: the board must not stop because of a bug in here. The
    savepoint keeps a failed query from aborting the caller's transaction."""
    fp = flow_project(project_id)
    if fp is None:
        return ""
    if before_row is not None and (before_row["status_id"] == after_row["status_id"]
                                   and before_row["swimlane_id"] == after_row["swimlane_id"]):
        return ""
    try:
        with transaction.atomic():
            flow = Flow(fp.cluster, fp.project)
            flow.lock()
            after = flow.card(after_row.get("id"), after_row.get("ref"),
                              after_row.get("subject", ""), project_id, after_row["status_id"],
                              after_row["swimlane_id"], after_row.get("tags"),
                              after_row.get("service_class"))
            before = None
            if before_row is not None:
                before = flow.card(after.id, after.ref, after.subject, project_id,
                                   before_row["status_id"], before_row["swimlane_id"],
                                   after.tags, before_row.get("service_class",
                                                              after.service_class))
            return check(flow, before, after, user, reason)
    except FlowConflict:
        raise
    except Exception:
        log.exception("kemudi_flow: the limit check failed; the move is allowed")
        return ""


def loads(flow, user):
    """Per pod and for the cluster: what stands in the limited columns, in
    every project. Cards the user may not see are only counted."""
    cards = flow.cards_in(v.EXPEDITE_ACTIVE)
    pods = []
    for pod in flow.pods.values():
        mine = [c for c in cards if c.pod_id == pod.id and not c.expedite]
        bets = [c for c in mine if not c.small]

        def part(rows):
            shown, hidden = _visible(flow, user, rows)
            return {"count": len(rows), "cards": shown, "hidden": hidden}

        pods.append({
            "pod": pod.id,
            "shaping": {**part([c for c in bets if c.stage == "shaping"]),
                        "limit": pod.limit_shaping},
            "build": {**part([c for c in bets if c.stage in v.GROUPS["building"]]),
                      "limit": pod.limit_build},
            "ready": part([c for c in bets if c.stage == "ready"]),
            "client": part([c for c in bets if c.stage == "client"]),
            "small": part([c for c in mine if c.small]),
        })
    shown, hidden = _visible(flow, user, [c for c in cards if c.expedite])
    return {"pods": pods,
            "expedite": {"count": len(shown) + hidden, "cards": shown, "hidden": hidden,
                         "limit": flow.cluster.expedite_limit}}
