# -*- coding: utf-8 -*-
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.
"""Every card of a project with its bet fields and its status history, in a
few queries.

Taiga serves both one card at a time, so a board or a 90-day report would
cost a request per card. The history is read straight from the table: the
stock serializer writes a cache column on every row it reads.
"""

from collections import defaultdict

from django.apps import apps
from django.db import connection

from . import vocabulary as v
from .models import FieldMap, Lane, PullRequest, StageMap

_KEY = "userstories.userstory:"

# diff holds ids: {"status": [27, 28], "swimlane": [null, 5], "is_blocked":
# [false, true]}. `values` holds the names as they were then, which is how a
# row about a column deleted since is still understood. Create (2) and delete
# (3) rows carry the whole state in `snapshot`.
_SQL = """
SELECT h.key, h.type, h.created_at, h."user"->>'pk', h."user"->>'name',
       h.diff->'status', h.diff->'swimlane', h.diff->'is_blocked', h."values"->'status',
       CASE WHEN h.type <> 1 THEN h.snapshot->'status' END
  FROM history_historyentry h
 WHERE h.key = ANY(%s)
   AND (h.type <> 1 OR h.diff ?| ARRAY['status', 'swimlane', 'is_blocked'])
 ORDER BY h.key, h.created_at, h.id
"""


def _loads(value):
    """psycopg2 hands jsonb over as text when Django's decoder is off."""
    if isinstance(value, str):
        import json

        return json.loads(value)
    return value


class Mapping:
    """A project's columns, lanes and fields, by what they mean."""

    def __init__(self, project_id):
        self.stage_of = dict(StageMap.objects.filter(project_id=project_id)
                             .values_list("status_id", "stage"))
        self.lane_of = {lane.swimlane_id: lane.pod_id
                        for lane in Lane.objects.filter(project_id=project_id)}
        self.key_of = {str(a): k for a, k in FieldMap.objects.filter(project_id=project_id)
                       .values_list("attribute_id", "key")}
        self._by_name = {s.name.lower(): s.key for s in v.STAGES}

    def stage(self, status_id, names=None):
        """The stage of a status id; a column deleted since is found by the
        name the history kept."""
        if status_id is None:
            return None
        stage = self.stage_of.get(status_id)
        if stage is None and names:
            stage = self._by_name.get(str(names.get(str(status_id)) or "").lower())
        return stage

    def lane(self, swimlane_id):
        """pod id, "expedite", or None for no (or an unmapped) lane."""
        if swimlane_id not in self.lane_of:
            return None
        return self.lane_of[swimlane_id] or "expedite"

    def fields(self, values):
        return {self.key_of[k]: val for k, val in (values or {}).items()
                if k in self.key_of and val not in (None, "")}


def _logs(story_ids, mapping):
    logs, created = defaultdict(list), {}
    if not story_ids:
        return logs, created
    with connection.cursor() as cursor:
        cursor.execute(_SQL, [["{}{}".format(_KEY, i) for i in story_ids]])
        rows = cursor.fetchall()
    for key, kind, at, by, by_name, status, lane, blocked, names, state in rows:
        story_id = int(key[len(_KEY):])
        status, lane, blocked, names = map(_loads, (status, lane, blocked, names))
        if kind != 1:
            if kind == 2:
                created[story_id] = mapping.stage(_loads(state))
            continue
        entry = {"at": at, "by": int(by) if by else None, "by_name": by_name or ""}
        if status:
            entry["stage"] = [mapping.stage(status[0], names), mapping.stage(status[1], names)]
        if lane:
            entry["lane"] = [mapping.lane(lane[0]), mapping.lane(lane[1])]
        if blocked:
            entry["blocked"] = bool(blocked[1])
        logs[story_id].append(entry)
    return logs, created


def history(story_ids, project_id):
    """({story: its moves}, {story: the stage it was created in})."""
    return _logs(story_ids, Mapping(project_id))


def _pulls(project_id, story_ids):
    out = defaultdict(list)
    for p in PullRequest.objects.filter(project_id=project_id, story_id__in=story_ids):
        out[p.story_id].append(pull(p))
    return out


def pull(p):
    return {"provider": p.provider, "number": p.number, "title": p.title, "url": p.url,
            "branch": p.branch, "author": p.author, "author_is_bot": p.author_is_bot,
            "state": p.state, "draft": p.draft, "opened_at": p.opened_at,
            "ready_at": p.ready_at, "first_review_at": p.first_review_at,
            "first_reviewer": p.first_reviewer, "merged_at": p.merged_at,
            "merged_by": p.merged_by, "closed_at": p.closed_at, "additions": p.additions,
            "deletions": p.deletions, "changed_files": p.changed_files}


def read(project, queryset, archived=False):
    """The cards of ``queryset`` (already limited to what the caller may see)."""
    mapping = Mapping(project.id)
    if not archived:
        gone = [sid for sid, stage in mapping.stage_of.items() if stage == "archived"]
        queryset = queryset.exclude(status_id__in=gone)
    rows = list(queryset.order_by("id").values(
        "id", "ref", "subject", "status_id", "swimlane_id", "is_blocked", "blocked_note",
        "created_date", "due_date", "tags", "assigned_to_id", "owner_id", "version",
        "kanban_order"))
    ids = [r["id"] for r in rows]
    Values = apps.get_model("custom_attributes", "UserStoryCustomAttributesValues")
    values = dict(Values.objects.filter(user_story_id__in=ids)
                  .values_list("user_story_id", "attributes_values"))
    Task = apps.get_model("tasks", "Task")
    tasks = defaultdict(lambda: [0, 0])
    for story_id, closed in (Task.objects.filter(user_story_id__in=ids)
                             .values_list("user_story_id", "status__is_closed")):
        tasks[story_id][1] += 1
        tasks[story_id][0] += bool(closed)
    logs, created = _logs(ids, mapping)
    pulls = _pulls(project.id, ids)

    out = []
    for r in rows:
        log = logs.get(r["id"], [])
        stage = mapping.stage(r["status_id"])
        last = next((e["stage"][1] for e in reversed(log) if "stage" in e), None)
        first = next((e["stage"][0] for e in log if "stage" in e), None)
        out.append({
            "id": r["id"], "ref": r["ref"], "project": project.id, "subject": r["subject"],
            "status": r["status_id"], "stage": stage,
            "swimlane": r["swimlane_id"], "lane": mapping.lane(r["swimlane_id"]),
            "blocked": r["is_blocked"], "blocked_note": r["blocked_note"] or "",
            "created": r["created_date"], "due_date": r["due_date"],
            "tags": list(r["tags"] or []), "assigned_to": r["assigned_to_id"],
            "owner": r["owner_id"], "version": r["version"], "order": r["kanban_order"],
            "fields": mapping.fields(values.get(r["id"])),
            # The column the card was created in: what the first move left, else
            # what the create row says, else where it stands.
            "first_stage": first or created.get(r["id"]) or stage,
            # Taiga moved it without writing history (a column was deleted).
            "gap": last is not None and last != stage,
            "log": log, "tasks_done": tasks[r["id"]][0], "tasks": tasks[r["id"]][1],
            "pulls": pulls.get(r["id"], []),
        })
    return out
