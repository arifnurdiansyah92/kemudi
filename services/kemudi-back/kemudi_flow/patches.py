# -*- coding: utf-8 -*-
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.
"""Where the pod workflow reaches into Taiga, all in one place.

Each wrapper leaves projects that are not on the workflow exactly as they
were. tests/integration/test_kemudi_flow.py checks that the functions wrapped
here still exist with the same arguments, so an upstream release that changes
one fails a test instead of dropping a rule.
"""

import functools
import hashlib
import hmac

from django.apps import apps
from django.db import transaction

from taiga.base import exceptions as exc

_installed = False


def install():
    global _installed
    if _installed:
        return
    _installed = True
    _cards_api()
    _kanban_order()
    _bulk_create()
    _columns_and_lanes()
    _git_hooks()
    _routes()


def _place(story_id):
    UserStory = apps.get_model("userstories", "UserStory")
    return (UserStory.objects.filter(id=story_id)
            .values("status_id", "swimlane_id").first())


# What a gate, a drag or a pull request changes on a card, and the keys of a
# stock request that mean it.
_MOVED = {
    "status_id": ("status",), "swimlane_id": ("swimlane",),
    "kanban_order": ("kanban_order", "status", "swimlane"), "is_closed": ("status",),
    "finish_date": ("status",), "tags": ("tags",), "is_blocked": ("is_blocked",),
    "blocked_note": ("blocked_note", "is_blocked"),
    "assigned_to_id": ("assigned_to", "assigned_users"), "due_date": ("due_date",),
    "milestone_id": ("milestone",), "subject": ("subject",), "description": ("description",)}


def _keep_what_moved(obj, data, flow):
    """Taiga reads the card before it waits for its turn and writes the whole
    row back, so a comment saved while a gate was being recorded put the card
    back in its old column. What the request does not name stays as it is."""
    flow.lock()
    now = type(obj).objects.select_for_update().filter(id=obj.id).first()
    for field, names in _MOVED.items() if now is not None else ():
        if not any(n in data for n in names):
            setattr(obj, field, getattr(now, field))


def _cards_api():
    """POST and PATCH /userstories."""
    from taiga.projects.userstories.api import UserStoryViewSet

    from . import rules

    stock = UserStoryViewSet.pre_conditions_on_save

    @functools.wraps(stock)
    def pre_conditions_on_save(self, obj):
        stock(self, obj)
        data = self.request.DATA
        if not isinstance(data, dict):
            data = {}
        fp = rules.flow_project(obj.project_id)
        if fp is not None and obj.id:
            _keep_what_moved(obj, data, rules.Flow(fp.cluster, fp.project))
        note = rules.guard(
            obj.project_id, self.request.user, _place(obj.id) if obj.id else None,
            {"id": obj.id, "ref": obj.ref, "subject": obj.subject, "tags": obj.tags,
             "status_id": obj.status_id, "swimlane_id": obj.swimlane_id},
            reason=str(data.get("kemudi_override") or ""))
        if note:  # goes into the history with the move
            data["comment"] = "\n\n".join(filter(None, [data.get("comment"), note]))

    UserStoryViewSet.pre_conditions_on_save = pre_conditions_on_save


def _kanban_order():
    """POST /userstories/bulk_update_kanban_order: a drag on the stock board
    changes status and lane here, without a PATCH."""
    from taiga.projects.history.services import take_snapshot
    from taiga.projects.userstories import services

    from . import rules

    stock = services.update_userstories_kanban_order_in_bulk
    job = services._async_tasks_after_kanban_order_change
    send = job.delay

    def delay(*args, **kwargs):
        """The worker may be faster than our commit: it then finds the card
        where it was and writes a move that never happened."""
        transaction.on_commit(lambda: send(*args, **kwargs))

    job.delay = delay

    @functools.wraps(stock)
    def update_userstories_kanban_order_in_bulk(user, project, status, bulk_userstories,
                                                before_userstory=None, after_userstory=None,
                                                swimlane=None):
        def go():
            return stock(user=user, project=project, status=status,
                         bulk_userstories=bulk_userstories, before_userstory=before_userstory,
                         after_userstory=after_userstory, swimlane=swimlane)

        if rules.flow_project(project.id) is None:
            return go()
        target = {"status_id": status.id, "swimlane_id": swimlane.id if swimlane else None}
        with transaction.atomic():
            moved, notes = [], {}
            for story in project.user_stories.filter(id__in=bulk_userstories):
                here = {"status_id": story.status_id, "swimlane_id": story.swimlane_id}
                if here == target:
                    continue
                notes[story.id] = rules.guard(
                    project.id, user, here, {"id": story.id, "ref": story.ref,
                                             "subject": story.subject, "tags": story.tags,
                                             **target})
                # The next card of this drag must find the place taken.
                project.user_stories.filter(id=story.id).update(**target)
                moved.append(story.id)
            result = go()
            if moved:
                # Taiga leaves the history row to a worker, so the move gets the
                # worker's time, or none while it is down. Ages need the real one.
                services._async_tasks_after_kanban_order_change(moved, user.id)
            for story in project.user_stories.filter(id__in=[i for i, n in notes.items() if n]):
                take_snapshot(story, comment=notes[story.id], user=user)
        return result

    services.update_userstories_kanban_order_in_bulk = update_userstories_kanban_order_in_bulk


def _bulk_create():
    """POST /userstories/bulk_create."""
    from taiga.projects.userstories import services

    from . import rules

    stock = services.create_userstories_in_bulk

    @functools.wraps(stock)
    def create_userstories_in_bulk(bulk_data, callback=None, precall=None, **additional_fields):
        project = additional_fields.get("project")
        if project is None or rules.flow_project(project.id) is None:
            return stock(bulk_data, callback=callback, precall=precall, **additional_fields)
        with transaction.atomic():  # every line counts, so check them once they are there
            made = stock(bulk_data, callback=callback, precall=precall, **additional_fields)
            for s in made:
                rules.guard(project.id, additional_fields.get("owner"), None, {
                    "id": s.id, "ref": s.ref, "subject": s.subject, "tags": s.tags,
                    "status_id": s.status_id, "swimlane_id": s.swimlane_id})
        return made

    services.create_userstories_in_bulk = create_userstories_in_bulk


def _columns_and_lanes():
    """Deleting a column or a pod's lane moves its cards without a trace in
    their history, so every age after it would be wrong."""
    from taiga.projects.api import SwimlaneViewSet, UserStoryStatusViewSet

    from .models import FlowProject, Lane, StageMap

    def refuse(viewset, owned, message):
        stock = viewset.destroy

        @functools.wraps(stock)
        def destroy(self, request, *args, **kwargs):
            if owned(kwargs.get("pk")):
                raise exc.BadRequest({"_error_message": message})
            return stock(self, request, *args, **kwargs)

        viewset.destroy = destroy

    on = FlowProject.objects.filter(enabled=True).values("project_id")
    refuse(UserStoryStatusViewSet,
           lambda pk: StageMap.objects.filter(status_id=pk, project_id__in=on.all()).exists(),
           "This column belongs to the pod workflow. Archive its cards instead.")
    refuse(SwimlaneViewSet,
           lambda pk: Lane.objects.filter(swimlane_id=pk, project_id__in=on.all()).exists(),
           "This lane belongs to a pod. Change the pods in the pod workflow settings.")


def _git_hooks():
    """Commits act once and only forward; pull requests move cards too."""
    from taiga.hooks.event_hooks import BaseEventHook, BasePushEventHook
    from taiga.hooks.github.api import GitHubViewSet
    from taiga.hooks.gitlab import event_hooks as gitlab_hooks
    from taiga.hooks.gitlab.api import GitLabViewSet

    from . import git, rules

    stock_push = BasePushEventHook.process_event

    @functools.wraps(stock_push)
    def process_event(self):
        if rules.flow_project(self.project.id) is None:
            return stock_push(self)
        return git.on_push(self)

    BasePushEventHook.process_event = process_event

    class GitHubPullRequest(BaseEventHook):
        def process_event(self):
            git.on_pull(self, "github", *git.github_pull(self.payload))

    class GitLabMergeRequest(BaseEventHook):
        def process_event(self):
            git.on_pull(self, "gitlab", *git.gitlab_pull(self.payload))

    class GitLabNote(gitlab_hooks.IssueCommentEventHook):
        def process_event(self):
            kind = (self.payload.get("object_attributes") or {}).get("noteable_type")
            if kind == "MergeRequest":
                return git.on_pull(self, "gitlab", *git.gitlab_pull(self.payload))
            return super().process_event()

    GitHubViewSet.event_hook_classes = {
        **GitHubViewSet.event_hook_classes,
        "pull_request": GitHubPullRequest, "pull_request_review": GitHubPullRequest}
    GitLabViewSet.event_hook_classes = {
        **GitLabViewSet.event_hook_classes, "merge_request": GitLabMergeRequest,
        "note": GitLabNote}

    stock_signature = GitHubViewSet._validate_signature

    @functools.wraps(stock_signature)
    def _validate_signature(self, project, request):
        """GitHub's SHA-256 signature when it sends one. Taiga only knows
        SHA-1, and takes a missing secret for an empty one, which anybody can
        sign with."""
        config = getattr(getattr(project, "modules_config", None), "config", None) or {}
        secret = (config.get("github") or {}).get("secret") or ""
        if not secret:
            return False
        sent = request.headers.get("x-hub-signature-256")
        if sent:
            mac = hmac.new(secret.encode("utf-8"), msg=request.body, digestmod=hashlib.sha256)
            return hmac.compare_digest("sha256=" + mac.hexdigest(), sent)
        return stock_signature(self, project, request)

    GitHubViewSet._validate_signature = _validate_signature


def _routes():
    """The way taiga.feedback adds its own: taiga.urls may be loaded by now."""
    from django.urls import include, path

    from taiga.base import routers
    from taiga.urls import urlpatterns

    from . import api

    router = routers.DefaultRouter(trailing_slash=False)
    router.register(r"clusters", api.ClustersViewSet, base_name="kemudi-flow-clusters")
    router.register(r"projects", api.ProjectsViewSet, base_name="kemudi-flow-projects")
    router.register(r"cards", api.CardsViewSet, base_name="kemudi-flow-cards")
    urlpatterns.append(path("api/v1/kemudi-flow/", include(router.urls)))
