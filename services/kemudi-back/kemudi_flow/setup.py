# -*- coding: utf-8 -*-
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.
"""Puts a project on the pod workflow in one step: columns, lanes, bet fields
and modules.

The preview runs the same code and rolls it back, so it cannot promise
something else than what happens. Columns are renamed in place: a card stays
in its column. Running it again only adds what is missing; a column the team
has renamed or coloured since keeps that. ``undo`` gives the columns and lanes
their names back, puts the cards of merged columns and the days cards were
finished back, and removes what setup added, as far as no card uses it.
"""

from django.apps import apps
from django.db import transaction
from django.db.models import Count
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from taiga.base import exceptions as exc
from taiga.projects.history.services import take_snapshot

from . import rules
from . import vocabulary as v
from .models import FieldMap, FlowProject, Lane, Pod, StageMap

_COLUMN = ("name", "color", "order", "is_closed", "is_archived", "wip_limit")


def _statuses(project):
    return list(project.us_statuses.order_by("order", "id"))


def _finished(project):
    """{card: the day it was finished}. Taiga empties that day when a card's
    column opens, and takes today when one closes."""
    return dict(project.user_stories.filter(is_closed=True).values_list("id", "finish_date"))


def _put_into(story, status, user):
    story.status, story.version = status, story.version + 1
    story.save()
    take_snapshot(story, user=user)


def _card_counts(project, field):
    return dict(project.user_stories.values_list(field).annotate(n=Count("id")).order_by())


def default_mapping(project):
    """{status id: stage or None} from the columns' slugs. Columns setup has
    mapped before keep their stage."""
    known = dict(StageMap.objects.filter(project=project).values_list("status_id", "stage"))
    return {s.id: known.get(s.id) or v.DEFAULT_STAGE.get(s.slug) for s in _statuses(project)}


def clean_mapping(project, mapping):
    """The caller's choices over the defaults. "" leaves a column out of the
    workflow (only one without cards)."""
    if mapping is not None and not isinstance(mapping, dict):
        raise exc.BadRequest({"mapping": "send an object of column ids"})
    out = default_mapping(project)
    for key, stage in (mapping or {}).items():
        try:
            status_id = int(key)
        except (TypeError, ValueError):
            raise exc.BadRequest({"mapping": "unknown column {!r}".format(key)})
        if status_id not in out:
            raise exc.BadRequest({"mapping": "column {} is not in this project".format(key)})
        if stage and stage not in v.STAGE:
            raise exc.BadRequest({"mapping": "unknown stage {!r}".format(stage)})
        out[status_id] = stage or None
    return out


def run(project, user, *, cluster, kind, account_manager=None, settings=None, pods=(),
        mapping=None, open_cards_pod=None, apply=False):
    """The plan (what changes), applied only with ``apply``."""
    with transaction.atomic():
        plan = _run(project, user, cluster, kind, account_manager, settings or {}, list(pods),
                    mapping, open_cards_pod)
        plan["applied"] = bool(apply and not plan["problems"])
        if not plan["applied"]:
            transaction.set_rollback(True)
    if not plan["applied"]:
        project.refresh_from_db()
    return plan


def _run(project, user, cluster, kind, account_manager, settings, pods, mapping, open_cards_pod):
    if kind not in (FlowProject.CLIENT, FlowProject.INTERNAL):
        raise exc.BadRequest({"kind": "choose client or internal"})
    plan = {"columns": [], "lanes": [], "fields": [], "modules": [], "problems": [],
            "cards_to_pod": 0, "reopened": 0, "closed": 0}
    rules.Flow(cluster).lock()  # nobody records a gate halfway
    fp = FlowProject.objects.select_for_update().filter(project=project).first()
    first_time = fp is None
    before = dict(fp.before) if fp else {}
    if not before:
        before = {
            "statuses": [{"id": s.id, **{f: getattr(s, f) for f in _COLUMN}}
                         for s in _statuses(project)],
            "lanes": list(project.swimlanes.values("id", "name", "order")),
            # Taiga empties the sprint totals at every save without a backlog.
            "modules": {"backlog": project.is_backlog_activated,
                        "kanban": project.is_kanban_activated,
                        "total_milestones": project.total_milestones,
                        "total_story_points": project.total_story_points},
            "default_us_status": project.default_us_status_id,
            "default_swimlane": project.default_swimlane_id,
            "created": {"statuses": [], "lanes": [], "fields": []},
            # Cards whose column opened: {id: the day they were finished}.
            "finished": {},
            # Columns merged into another: {id: {"into": id, "cards": [ids]}}.
            "merged": {},
            # Choices added to a field the team had: {id: [choices]}.
            "options": {},
        }

    # Awak's finished work that nobody merged yet: its Merge button looks for
    # it in Waiting for review, and "Done" would file it as Reviewed.
    unmerged = list(project.user_stories.filter(tags__contains=[v.AWAITING_MERGE_TAG])
                    .order_by("ref").values_list("ref", flat=True))
    if unmerged:
        plan["problems"].append({"code": "awaiting_merge", "cards": len(unmerged),
                                 "refs": unmerged[:20]})
    stages = _columns(project, user, clean_mapping(project, mapping), plan, before)
    _lanes(project, pods, stages, plan, before)
    _fields(project, plan, before)
    _modules(project, stages, plan)

    if first_time:
        fp = FlowProject(project=project)
    fp.cluster, fp.kind, fp.enabled = cluster, kind, True
    fp.account_manager = account_manager
    fp.settings = {**(fp.settings or {}), **settings}
    fp.before, fp.modified_date = before, timezone.now()
    fp.save()
    if open_cards_pod is not None:
        _open_cards(project, user, open_cards_pod, stages, plan)
    return plan


# --- columns ------------------------------------------------------------------


def _columns(project, user, mapping, plan, before):
    """Maps, renames, merges and creates. Returns {stage: status}."""
    cards, finished = _card_counts(project, "status_id"), _finished(project)
    known = dict(StageMap.objects.filter(project=project).values_list("status_id", "stage"))
    statuses = _statuses(project)
    by_stage, left_out = {}, []
    for s in statuses:
        stage = mapping.get(s.id)
        if stage is None:
            left_out.append(s)
            if cards.get(s.id):
                plan["problems"].append({"code": "unmapped", "status": s.id, "name": s.name,
                                         "cards": cards[s.id]})
        else:
            by_stage.setdefault(stage, []).append(s)

    chosen, merged = {}, []
    for stage, group in by_stage.items():
        name = v.STAGE[stage].name
        # The column that already has the name, else the fullest, else the first.
        group.sort(key=lambda s: (s.name != name, -cards.get(s.id, 0), s.order))
        chosen[stage] = group[0]
        merged += [(s, stage) for s in group[1:]]

    old_names = {s.id: s.name for s in statuses}
    # Names are unique per project: clear the way before giving out new ones.
    for s in statuses:
        type(s).objects.filter(id=s.id).update(name="{} · {}".format(s.name, s.id),
                                               slug="kemudi-{}".format(s.id))

    # Set up before, so it is the team's: name, colour, limit and place stay.
    theirs = {stage for stage, s in chosen.items() if known.get(s.id) == stage}
    names = {old_names[chosen[stage].id] for stage in theirs}

    def free(name):
        n, candidate = 2, name
        while candidate in names:
            n, candidate = n + 1, "{} ({})".format(name, n)
        names.add(candidate)
        return candidate

    out, before_it = {}, 0
    UserStoryStatus = apps.get_model("projects", "UserStoryStatus")
    for i, want in enumerate(v.STAGES):
        s = chosen.get(want.key)
        if want.key in theirs:
            action, old = "keep", old_names[s.id]
        else:
            if s is None:
                s = UserStoryStatus(project=project)
                action, old = "create", None
            else:
                old = old_names[s.id]
                same = (old == want.name and s.is_closed == want.is_closed
                        and s.is_archived == want.is_archived)
                action = "keep" if same else "rename"
            s.name, s.color = free(want.name), want.color
            s.order = before_it if theirs else (i + 1) * 10
            s.is_closed, s.is_archived = want.is_closed, want.is_archived
            # The pod's limit spans two columns and several projects, so the
            # board shows it per pod; a column limit of 1 and 1 would read as 2.
            s.wip_limit = None
        s.save()
        before_it = s.order
        if action == "create":
            before["created"]["statuses"].append(s.id)
        out[want.key] = s
        plan["columns"].append({"stage": want.key, "name": s.name, "action": action,
                                "was": old, "cards": cards.get(s.id, 0)})

    for s, stage in merged:
        moved = list(project.user_stories.filter(status_id=s.id))
        for story in moved:
            _put_into(story, out[stage], user)
        plan["columns"].append({"stage": stage, "name": out[stage].name, "action": "merge",
                                "was": old_names[s.id], "cards": len(moved)})
        before.setdefault("merged", {})[str(s.id)] = {"into": out[stage].id,
                                                      "cards": [m.id for m in moved]}
        s.delete()
    for j, s in enumerate(left_out):
        s.name, s.order = free(old_names[s.id]), 1000 + j
        s.save()
    closed = _finished(project)
    opened = {str(i): day.isoformat() if day else None
              for i, day in finished.items() if i not in closed}
    before["finished"] = {**opened, **(before.get("finished") or {})}
    plan["reopened"], plan["closed"] = len(opened), len(set(closed) - set(finished))

    StageMap.objects.filter(project=project).delete()
    StageMap.objects.bulk_create([StageMap(project=project, status_id=s.id, stage=stage)
                                  for stage, s in out.items()])
    return out


# --- lanes --------------------------------------------------------------------


def _lanes(project, pods, stages, plan, before):
    """The Expedite lane on top, then one lane per pod. Through the ORM: the
    API puts every card of the project into the first lane it creates."""
    Swimlane = apps.get_model("projects", "Swimlane")
    LaneStatus = apps.get_model("projects", "SwimlaneUserStoryStatus")
    existing = {s.id: s for s in project.swimlanes.all()}
    cards = _card_counts(project, "swimlane_id")
    mapped = {lane.pod_id: lane for lane in Lane.objects.filter(project=project)}
    by_name = {s.name.strip().lower(): s for s in existing.values()}

    def ensure(pod, name, order):
        lane = mapped.get(pod.id if pod else None)
        swim = existing.get(lane.swimlane_id) if lane else None
        action = "keep"
        if swim is None:
            swim = by_name.get(name.lower())
            if swim is None:
                swim = Swimlane.objects.create(project=project, name=name, order=order)
                before["created"]["lanes"].append(swim.id)
                action = "create"
            if lane is not None:
                lane.delete()
            Lane.objects.create(project=project, pod=pod, swimlane_id=swim.id)
        if swim.name != name or swim.order != order:
            swim.name, swim.order = name, order
            swim.save()
        if pod is not None:
            # For people on the stock Taiga board, which knows lane limits.
            LaneStatus.objects.filter(swimlane=swim, status=stages["shaping"]).update(
                wip_limit=pod.limit_shaping)
        plan["lanes"].append({"name": name, "pod": pod.id if pod else None, "action": action,
                              "cards": cards.get(swim.id, 0)})
        return swim.id

    used = {ensure(None, v.EXPEDITE_LANE, 0)}
    used |= {ensure(pod, pod.name, 10 + i) for i, pod in enumerate(pods)}

    theirs = {row["id"]: row["name"] for row in before.get("lanes") or []}
    wanted = {p.id for p in pods}
    for pod_id, lane in mapped.items():
        if pod_id is None or pod_id in wanted:
            continue
        # A pod taken off this project: its lane stays while it holds cards.
        if cards.get(lane.swimlane_id):
            plan["problems"].append({"code": "pod_has_cards", "pod": pod_id,
                                     "name": Pod.objects.get(id=pod_id).name,
                                     "cards": cards[lane.swimlane_id]})
        elif lane.swimlane_id in theirs:  # a lane the team had before: theirs again
            swim = existing.get(lane.swimlane_id)
            if swim is not None:
                swim.name = theirs[swim.id]
                swim.save()
            lane.delete()
        else:
            Swimlane.objects.filter(id=lane.swimlane_id).delete()
            lane.delete()
            plan["lanes"].append({"name": existing[lane.swimlane_id].name
                                  if lane.swimlane_id in existing else "", "pod": pod_id,
                                  "action": "remove", "cards": 0})
            used.add(lane.swimlane_id)
    for i, swim in enumerate(s for s in existing.values() if s.id not in used):
        Swimlane.objects.filter(id=swim.id).update(order=1000 + i)
        plan["lanes"].append({"name": swim.name, "pod": None, "action": "other",
                              "cards": cards.get(swim.id, 0)})
    # Otherwise Taiga puts new cards into the first lane: a request has no pod
    # until G0.
    type(project).objects.filter(id=project.id).update(default_swimlane=None)
    project.default_swimlane = None


# --- fields -------------------------------------------------------------------


def _fields(project, plan, before):
    Attribute = apps.get_model("custom_attributes", "UserStoryCustomAttribute")
    existing = {a.id: a for a in Attribute.objects.filter(project=project)}
    by_name = {a.name.strip().lower(): a for a in existing.values()}
    mapped = {f.key: f for f in FieldMap.objects.filter(project=project)}
    for i, want in enumerate(v.FIELDS):
        row = mapped.get(want.key)
        attr = existing.get(row.attribute_id) if row else None
        action = "keep"
        if attr is None:
            attr = by_name.get(want.name.lower())
            if attr is not None and attr.type != want.type:
                attr = by_name.get("{} (bet)".format(want.name).lower())
                name = "{} (bet)".format(want.name)  # never change someone's own field
            else:
                name = want.name
            if attr is None:
                attr = Attribute.objects.create(
                    project=project, name=name, description=want.help, type=want.type,
                    extra=want.options, order=(i + 1) * 10)
                before["created"]["fields"].append(attr.id)
                action = "create"
            if row is not None:
                row.delete()
            FieldMap.objects.create(project=project, attribute_id=attr.id, key=want.key)
        if want.options:
            missing = [o for o in want.options if o not in (attr.extra or [])]
            if missing:
                if attr.id not in before["created"]["fields"]:
                    added = before.setdefault("options", {})
                    added[str(attr.id)] = added.get(str(attr.id), []) + missing
                attr.extra = list(attr.extra or []) + missing
                attr.save()
                action = "create" if action == "create" else "extend"
        plan["fields"].append({"key": want.key, "name": attr.name, "action": action})


# --- modules and cards ----------------------------------------------------------


def _modules(project, stages, plan):
    """Kanban on; backlog and taskboard off (their sprints and points stay)."""
    if not project.is_kanban_activated:
        plan["modules"].append({"name": "kanban", "to": True})
    if project.is_backlog_activated:
        plan["modules"].append({"name": "backlog", "to": False})
    project.is_kanban_activated, project.is_backlog_activated = True, False
    project.default_us_status = stages["intake"]
    project.save(update_fields=["is_kanban_activated", "is_backlog_activated",
                                "default_us_status", "default_swimlane"])


def _open_cards(project, user, pod, stages, plan):
    """Cards already past G0 that have no lane go to one pod's lane."""
    lane = Lane.objects.filter(project=project, pod=pod).first()
    if lane is None:
        raise exc.BadRequest({"open_cards_pod": "that pod has no lane in this project"})
    active = [stages[k].id for k in v.EXPEDITE_ACTIVE]
    for story in project.user_stories.filter(status_id__in=active, swimlane=None):
        story.swimlane_id, story.version = lane.swimlane_id, story.version + 1
        story.save()
        take_snapshot(story, user=user)
        plan["cards_to_pod"] += 1


# --- turning it off -------------------------------------------------------------


def turn_off(fp):
    """The rules stop and the hidden modules come back. Columns, lanes and
    fields stay; turning it on again goes on where it was."""
    fp.enabled, fp.modified_date = False, timezone.now()
    fp.save(update_fields=["enabled", "modified_date"])
    modules = (fp.before or {}).get("modules") or {}
    project = fp.project
    project.is_backlog_activated = modules.get("backlog", project.is_backlog_activated)
    project.is_kanban_activated = modules.get("kanban", True) or not project.is_backlog_activated
    for total in ("total_milestones", "total_story_points"):
        if getattr(project, total) is None:
            setattr(project, total, modules.get(total))
    project.save(update_fields=["is_backlog_activated", "is_kanban_activated",
                                "total_milestones", "total_story_points"])


@transaction.atomic
def undo(fp, user):
    """Names, colours and limits as before setup, cards back in the column
    setup took away and finished on the day they were; added columns, lanes
    and fields go when nothing uses them. Returns what had to stay."""
    project, before = fp.project, fp.before or {}
    created = before.get("created") or {}
    kept = []
    rules.Flow(fp.cluster).lock()
    turn_off(fp)
    finished = _finished(project)
    cards = _card_counts(project, "status_id")
    old = {s["id"]: s for s in before.get("statuses") or []}
    for s in _statuses(project):
        if s.id in created.get("statuses", []):
            if cards.get(s.id):
                kept.append({"kind": "column", "name": s.name, "cards": cards[s.id]})
            else:
                s.delete()
    names = {o["name"] for o in old.values()}
    left = _statuses(project)
    for s in left:  # names are unique: clear the way, as in _columns
        type(s).objects.filter(id=s.id).update(slug="kemudi-{}".format(s.id),
                                               name="{} \u00b7 {}".format(s.name, s.id))
    for s in left:
        was = old.pop(s.id, None)
        if was is None and s.name in names:
            s.name = "{} (pod)".format(s.name)
        for f in _COLUMN if was else ():
            setattr(s, f, was[f])
        s.save()
    UserStoryStatus = apps.get_model("projects", "UserStoryStatus")
    again = {}  # columns setup merged into another: back, under a new id
    for was in old.values():
        again[was["id"]] = UserStoryStatus.objects.create(
            project=project, **{f: was[f] for f in _COLUMN})
    for status_id, row in (before.get("merged") or {}).items():
        home = again.get(int(status_id))
        # A card that has moved on since stays where the team put it.
        for story in project.user_stories.filter(id__in=row["cards"], status_id=row["into"]
                                                 ) if home else ():
            _put_into(story, home, user)
    # The columns that closed again took today: the day before setup comes back.
    for story_id, day in (before.get("finished") or {}).items():
        if day and int(story_id) not in finished:
            project.user_stories.filter(id=int(story_id), is_closed=True).update(
                finish_date=parse_datetime(day))
    lanes = _card_counts(project, "swimlane_id")
    for swim in project.swimlanes.filter(id__in=created.get("lanes", [])):
        if lanes.get(swim.id):
            kept.append({"kind": "lane", "name": swim.name, "cards": lanes[swim.id]})
        else:
            swim.delete()
    for was in before.get("lanes") or []:
        if not project.swimlanes.filter(name=was["name"]).exclude(id=was["id"]).exists():
            project.swimlanes.filter(id=was["id"]).update(name=was["name"], order=was["order"])
    Attribute = apps.get_model("custom_attributes", "UserStoryCustomAttribute")
    Values = apps.get_model("custom_attributes", "UserStoryCustomAttributesValues")
    for attr in Attribute.objects.filter(project=project, id__in=created.get("fields", [])):
        used = Values.objects.filter(user_story__project=project,
                                     attributes_values__has_key=str(attr.id)).count()
        if used:
            kept.append({"kind": "field", "name": attr.name, "cards": used})
        else:
            attr.delete()
    for attr_id, added in (before.get("options") or {}).items():
        attr = Attribute.objects.filter(project=project, id=int(attr_id)).first()
        if attr is not None:
            used = {o for o in added if Values.objects.filter(
                user_story__project=project, attributes_values__contains={attr_id: o}).exists()}
            attr.extra = [o for o in attr.extra or [] if o not in added or o in used]
            attr.save()
    ids = set(project.us_statuses.values_list("id", flat=True))
    default = before.get("default_us_status")
    if default in again:
        default = again[default].id
    project.default_us_status_id = default if default in ids else None
    swimlanes = set(project.swimlanes.values_list("id", flat=True))
    swim = before.get("default_swimlane")
    project.default_swimlane_id = swim if swim in swimlanes else None
    project.save(update_fields=["default_us_status", "default_swimlane"])
    StageMap.objects.filter(project=project).delete()
    Lane.objects.filter(project=project).delete()
    FieldMap.objects.filter(project=project).delete()
    fp.delete()
    return kept
