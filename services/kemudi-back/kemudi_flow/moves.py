# -*- coding: utf-8 -*-
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.
"""Creating and changing a card in one transaction: its column, its lane, its
bet fields, its tags and a comment, with one history row.

Taiga needs three calls for that, so a gate decision could move the card and
lose the fields. Custom fields are merged here, key by key: the stock
endpoint replaces the whole set, and two people filling in one bet card
overwrite each other.
"""

import math
from datetime import date
from zoneinfo import ZoneInfo

from django.apps import apps
from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import F
from django.utils import timezone

from taiga.base import exceptions as exc
from taiga.permissions.services import user_has_perm
from taiga.projects.history.services import take_snapshot
from taiga.projects.notifications import services as notifications
from taiga.projects.notifications.apps import (signal_assigned_to, signal_comment,
                                               signal_comment_mentions)

from . import rules, words
from . import vocabulary as v
from .models import FieldMap, Lane, StageMap

UNSET = object()


def refuse_closed(project):
    """What Taiga's own endpoints answer for a project nobody may change."""
    if project.blocked_code is not None:
        raise exc.Blocked()
    if project.is_archived:
        raise exc.PermissionDenied("this project is archived")


def clean_fields(values):
    """The bet fields of a request, checked against the vocabulary. An empty
    value clears the field."""
    if values is not None and not isinstance(values, dict):
        raise exc.BadRequest({"fields": "send an object"})
    out = {}
    for key, value in (values or {}).items():
        field = v.FIELD.get(key)
        if field is None:
            raise exc.BadRequest({"fields": "unknown field {!r}".format(key)})
        if value is None or (isinstance(value, str) and not value.strip()):
            out[key] = None
            continue
        if field.options is not None:
            value = str(value).strip()
            if value not in field.options:
                raise exc.BadRequest({key: "choose one of {}".format(", ".join(field.options))})
        elif field.type == "number":
            try:
                value = float(value)
            except (TypeError, ValueError):
                raise exc.BadRequest({key: "enter a number"})
            if not math.isfinite(value) or value < 0:
                raise exc.BadRequest({key: "enter a positive number"})
            value = int(value) if value.is_integer() else value
        elif field.type == "date":
            try:
                value = date.fromisoformat(str(value)[:10]).isoformat()
            except ValueError:
                raise exc.BadRequest({key: "enter a date (YYYY-MM-DD)"})
        else:
            value = str(value).strip()[:5000]
        out[key] = value
    return out


def _day(value, field):
    try:
        return date.fromisoformat(str(value)[:10]) if value else None
    except ValueError:
        raise exc.BadRequest({field: "enter a date (YYYY-MM-DD)"})


def _member(project, user_id):
    """The id of somebody on the project, or None."""
    if user_id in (None, ""):
        return None
    if not str(user_id).isdigit() or not project.memberships.filter(
            user_id=int(user_id)).exists():
        raise exc.BadRequest({"assigned_to": "not a member of this project"})
    return int(user_id)


def _status_for(project_id, stage):
    if stage not in v.STAGE:
        raise exc.BadRequest({"stage": "unknown stage {!r}".format(stage)})
    row = StageMap.objects.filter(project_id=project_id, stage=stage).first()
    if row is None:
        raise exc.BadRequest({"stage": "this project has no column for {}".format(
            v.STAGE[stage].name)})
    return row.status_id


def _lane_for(project_id, lane):
    """A pod id, "expedite" or None (no lane) -> the project's swimlane id."""
    if lane is None:
        return None
    if lane == "expedite":
        row = Lane.objects.filter(project_id=project_id, pod=None).first()
    else:
        try:
            row = Lane.objects.filter(project_id=project_id, pod_id=int(lane)).first()
        except (TypeError, ValueError):
            row = None
    if row is None:
        raise exc.BadRequest({"lane": "this project has no lane for that pod"})
    return row.swimlane_id


def _merge_fields(story, values):
    """Writes the given fields into the story's custom values, leaving every
    other one alone. Returns the fields as they were."""
    Values = apps.get_model("custom_attributes", "UserStoryCustomAttributesValues")
    row, _ = Values.objects.select_for_update().get_or_create(user_story=story)
    ids = dict(FieldMap.objects.filter(project_id=story.project_id)
               .values_list("key", "attribute_id"))
    old = {k: (row.attributes_values or {}).get(str(i)) for k, i in ids.items()}
    if values:
        merged = dict(row.attributes_values or {})
        for key, value in values.items():
            if key not in ids:
                raise exc.BadRequest({key: "this project has no such field; run the pod "
                                           "workflow setup again"})
            if value is None:
                merged.pop(str(ids[key]), None)
            else:
                merged[str(ids[key])] = value
        if merged != row.attributes_values:
            Values.objects.filter(pk=row.pk).update(attributes_values=merged,
                                                    version=F("version") + 1)
            # The story caches its values row: the snapshot must see the new one.
            row.refresh_from_db()
            story.custom_attributes_values = row
    return old


def today():
    """The team's date: Taiga itself runs on UTC."""
    zone = getattr(settings, "KEMUDI_FLOW_TIMEZONE", "Asia/Jakarta")
    return timezone.now().astimezone(ZoneInfo(zone)).date()


def stamp_build_start(story):
    """The first day in Building goes into the bet card."""
    if FieldMap.objects.filter(project_id=story.project_id, key="build_start").exists():
        if not _merge_fields(story, {}).get("build_start"):
            _merge_fields(story, {"build_start": today().isoformat()})


def _tell(story, user, history, comment):
    """The notifications Taiga's own endpoint sends."""
    if history is None:
        return
    notifications.analize_object_for_watchers(story, comment, user)
    if comment:
        mentions = notifications.get_mentions(story.get_project(), comment) or []
        if mentions:
            signal_comment_mentions.send(sender=type(story), user=user, obj=story,
                                         mentions=mentions)
        told = {user.id, *(u.id for u in mentions)}
        signal_comment.send(sender=type(story), user=user, obj=story, watchers=[
            u.id for u in story.get_watchers() if u.id not in told])
    notifications.send_notifications(story, history=history)


def _join(*parts):
    return "\n\n".join(p.strip() for p in parts if p and p.strip())


@transaction.atomic
def change(project, story_id, user, *, stage=UNSET, lane=UNSET, fields=None, tags_add=(),
           tags_remove=(), comment="", reason="", from_stage=UNSET, blocked=UNSET,
           blocked_note=UNSET, assigned_to=UNSET, due_date=UNSET):
    """Changes a card and returns it. Raises rules.FlowConflict when a limit
    refuses the move, or when the card has left ``from_stage`` meanwhile."""
    fp = rules.flow_project(project.id)
    if fp is None:
        raise exc.BadRequest({"project": "the pod workflow is off for this project"})
    # The cluster, then the card: the order every way to change one uses.
    flow = rules.Flow(fp.cluster, project)
    flow.lock()
    UserStory = apps.get_model("userstories", "UserStory")
    story = (UserStory.objects.select_for_update(of=("self",)).select_related("project")
             .filter(id=story_id, project=project).first())
    if story is None:
        raise exc.NotFound()
    if not user_has_perm(user, "modify_us", project):
        raise exc.PermissionDenied()
    refuse_closed(project)
    values = clean_fields(fields)
    old = _merge_fields(story, values)
    before = flow.card(story.id, story.ref, story.subject, project.id, story.status_id,
                       story.swimlane_id, story.tags,
                       service_class=old.get("service_class") or "")
    if from_stage is not UNSET and before.stage != from_stage:
        raise rules.FlowConflict("moved", words.say(
            flow.lang, "moved", ref=story.ref, where=v.STAGE[before.stage].name
            if before.stage else words.say(flow.lang, "another_column")), stage=before.stage)

    place = (story.status_id, story.swimlane_id)
    if stage is not UNSET:
        story.status_id = _status_for(project.id, stage)
    if lane is not UNSET:
        story.swimlane_id = _lane_for(project.id, lane)
    tags = list(story.tags or [])
    tags = [t for t in tags if t not in set(tags_remove)]
    tags += [t for t in tags_add if t not in tags]
    story.tags = tags
    after = flow.card(story.id, story.ref, story.subject, project.id, story.status_id,
                      story.swimlane_id, tags,
                      service_class=values.get("service_class", old.get("service_class")) or "")
    note = rules.check(flow, before, after, user, reason) if after != before else ""
    if after.stage == "building" and before.stage != "building" and "build_start" not in values:
        stamp_build_start(story)

    if (story.status_id, story.swimlane_id) != place:
        story.kanban_order = UserStory.NEW_KANBAN_ORDER()
    if blocked is not UNSET:
        story.is_blocked = bool(blocked)
        if not story.is_blocked:
            story.blocked_note = ""
    if blocked_note is not UNSET and story.is_blocked:
        story.blocked_note = str(blocked_note or "")
    newly_assigned = False
    if assigned_to is not UNSET and assigned_to != story.assigned_to_id:
        story.assigned_to_id = _member(project, assigned_to)
        newly_assigned = story.assigned_to_id not in (None, user.id)
    if due_date is not UNSET:
        story.due_date = _day(due_date, "due_date")

    story.version = F("version") + 1
    story.save()
    story = UserStory.objects.select_related("project").get(id=story.id)
    comment = _join(comment, note)
    history = take_snapshot(story, comment=comment, user=user)
    if newly_assigned:
        signal_assigned_to.send(sender=type(story), user=user, obj=story)
    _tell(story, user, history, comment)
    return story


@transaction.atomic
def create(project, user, *, subject, description="", stage="intake", lane=None, fields=None,
           tags=(), assigned_to=None, due_date=None, comment="", reason=""):
    """A new card with its bet fields."""
    fp = rules.flow_project(project.id)
    if fp is None:
        raise exc.BadRequest({"project": "the pod workflow is off for this project"})
    if not user_has_perm(user, "add_us", project):
        raise exc.PermissionDenied()
    refuse_closed(project)
    subject = " ".join(str(subject or "").split())[:500]
    if not subject:
        raise exc.BadRequest({"subject": "enter a title"})

    flow = rules.Flow(fp.cluster, project)
    flow.lock()
    values = {k: val for k, val in clean_fields(fields).items() if val is not None}
    status_id, swimlane_id = _status_for(project.id, stage), _lane_for(project.id, lane)
    card = flow.card(None, None, subject, project.id, status_id, swimlane_id, tags,
                     service_class=values.get("service_class") or "")
    note = rules.check(flow, None, card, user, reason)

    UserStory = apps.get_model("userstories", "UserStory")
    story = UserStory(project=project, owner=user, subject=subject,
                      description=str(description or ""), status_id=status_id,
                      swimlane_id=swimlane_id, tags=list(tags),
                      assigned_to_id=_member(project, assigned_to),
                      due_date=_day(due_date, "due_date"))
    story.save()
    story = UserStory.objects.select_related("project").get(id=story.id)
    _merge_fields(story, values)
    history = take_snapshot(story, user=user)
    _tell(story, user, history, "")
    comment = _join(comment, note)
    if comment:
        _tell(story, user, take_snapshot(story, comment=comment, user=user), comment)
    return story


def system_user(platform):
    """Taiga's own user for a Git host (``github-...``), for moves and
    comments nobody signed in made."""
    return (get_user_model().objects.filter(is_system=True, username__startswith=platform)
            .order_by("id").first())
