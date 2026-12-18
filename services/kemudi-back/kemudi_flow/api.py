# -*- coding: utf-8 -*-
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.
"""/api/v1/kemudi-flow/...

projects/<project id>            GET what it maps to and my roles; PUT its
                                 people and settings; DELETE turns it off
projects/<project id>/setup      POST the plan; with "apply": true, does it
projects/<project id>/undo       POST
projects/<project id>/cards      GET every card: fields, history, pulls, load
cards, cards/<story id>          POST, GET and PATCH one card
clusters, clusters/<id>[/load]   the pods, their people and limits
"""

from django.apps import apps
from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from sprint_access import restrict_queryset

from taiga.base import exceptions as exc
from taiga.base import response
from taiga.base.api import viewsets
from taiga.base.decorators import detail_route
from taiga.permissions.services import is_project_admin, user_has_perm

from . import cards as card_reader
from . import moves, people, rules, setup, words
from . import vocabulary as v
from .models import Cluster, CommitSeen, FieldMap, FlowProject, Lane, Pod, PullRequest, StageMap


def _int(value, field, low=0, high=10 ** 9):
    try:
        n = int(value)
    except (TypeError, ValueError):
        raise exc.BadRequest({field: "enter a whole number"})
    if not low <= n <= high:
        raise exc.BadRequest({field: "between {} and {}".format(low, high)})
    return n


def _tags(value):
    if value is not None and not isinstance(value, list):
        raise exc.BadRequest({"tags": "send a list"})
    return [str(t).strip().lower() for t in value or [] if str(t).strip()]


def _lane_value(value):
    if value in (None, "", "none"):
        return None
    return value if value == "expedite" else _int(value, "lane", 1)


class _Base(viewsets.ViewSet):
    def _user(self):
        if not self.request.user.is_authenticated:
            raise exc.NotAuthenticated()
        return self.request.user

    def _data(self):
        data = self.request.DATA
        if not isinstance(data, dict):
            raise exc.BadRequest({"_error_message": "send a JSON object"})
        return data

    def _project(self, project_id, perm="view_us"):
        """The project, or 404: a project the caller cannot see does not exist
        for them."""
        Project = apps.get_model("projects", "Project")
        try:
            project = Project.objects.filter(id=int(project_id)).first()
        except (TypeError, ValueError):
            project = None
        if project is None or not user_has_perm(self._user(), perm, project):
            raise exc.NotFound()
        return project

    def _flow_project(self, project):
        fp = (FlowProject.objects.select_related("cluster", "project", "account_manager")
              .filter(project=project).first())
        if fp is None or not fp.enabled:
            raise exc.NotFound("the pod workflow is off for this project")
        return fp


def cluster_json(cluster, user):
    return {
        "id": cluster.id, "name": cluster.name, "enforce": cluster.enforce,
        "expedite_limit": cluster.expedite_limit,
        **{role: people.person(getattr(cluster, role)) for role in people.CLUSTER_ROLES},
        "pods": [{
            "id": p.id, "name": p.name, "limit_shaping": p.limit_shaping,
            "limit_build": p.limit_build,
            **{role: people.person(getattr(p, role)) for role in people.POD_ROLES},
        } for p in cluster.pods.select_related("pd_business", "pd_technical")],
        "may_edit": people.may_edit(user, cluster),
    }


class ClustersViewSet(_Base):
    def _cluster(self, pk, edit=False):
        user = self._user()
        cluster = people.visible_clusters(user).filter(id=_int(pk, "id")).first()
        if cluster is None:
            raise exc.NotFound()
        if edit and not people.may_edit(user, cluster):
            raise exc.PermissionDenied("the cluster's Delivery Manager changes this")
        return cluster

    def list(self, request, **kwargs):
        user = self._user()
        out = []
        for c in people.visible_clusters(user):
            projects = [{"id": fp.project_id, "slug": fp.project.slug, "name": fp.project.name,
                         "kind": fp.kind, "archived": fp.project.is_archived}
                        for fp in c.projects.select_related("project").filter(enabled=True)
                        if user_has_perm(user, "view_us", fp.project)]
            out.append({**cluster_json(c, user), "projects": projects})
        return response.Ok(out)

    def retrieve(self, request, pk=None, **kwargs):
        return response.Ok(cluster_json(self._cluster(pk), self._user()))

    def create(self, request, **kwargs):
        user = self._user()
        if not people.is_any_project_admin(user):
            raise exc.PermissionDenied("project admins create clusters")
        with transaction.atomic():
            cluster = Cluster(owner=user)
            self._save(cluster, self._data())
        return response.Created(cluster_json(cluster, user))

    def update(self, request, pk=None, **kwargs):
        cluster = self._cluster(pk, edit=True)
        with transaction.atomic():
            self._save(cluster, self._data())
        return response.Ok(cluster_json(Cluster.objects.get(id=cluster.id), self._user()))

    def destroy(self, request, pk=None, **kwargs):
        cluster = self._cluster(pk, edit=True)
        if cluster.projects.exists():
            raise exc.BadRequest({"_error_message": "turn the pod workflow off in its projects "
                                                    "first"})
        cluster.delete()
        return response.NoContent()

    def _save(self, cluster, data):
        if "name" in data or cluster.pk is None:
            name = " ".join(str(data.get("name") or "").split())[:200]
            if not name:
                raise exc.BadRequest({"name": "name the cluster"})
            if Cluster.objects.filter(name__iexact=name).exclude(id=cluster.pk).exists():
                raise exc.BadRequest({"name": "another cluster has this name"})
            cluster.name = name
        for role in people.CLUSTER_ROLES:
            if role in data:
                person = people.find(data[role], role)
                if (person.id if person else None) != getattr(cluster, role + "_id"):
                    if not people.may_name_people(self._user(), cluster):
                        raise exc.PermissionDenied("the Delivery Manager names the cluster's "
                                                   "people")
                    setattr(cluster, role, person)
        if "expedite_limit" in data:
            cluster.expedite_limit = _int(data["expedite_limit"], "expedite_limit", 1, 9)
        if "enforce" in data:
            cluster.enforce = bool(data["enforce"])
        cluster.modified_date = timezone.now()
        cluster.save()
        if "pods" in data:
            self._save_pods(cluster, data["pods"])

    def _save_pods(self, cluster, rows):
        if not isinstance(rows, list) or len(rows) > 20:
            raise exc.BadRequest({"pods": "send a list of at most 20 pods"})
        existing = {p.id: p for p in cluster.pods.all()}
        names, keep = set(), set()
        for i, row in enumerate(rows):
            name = " ".join(str((row or {}).get("name") or "").split())[:100]
            if not name:
                raise exc.BadRequest({"pods": "name every pod"})
            if name.lower() in names or name.lower() == v.EXPEDITE_LANE.lower():
                raise exc.BadRequest({"pods": "{!r} is used twice".format(name)})
            names.add(name.lower())
            pod = existing.get(row.get("id"))
            if row.get("id") and pod is None:
                raise exc.BadRequest({"pods": "pod {} is not in this cluster".format(row["id"])})
            row["_pod"], row["_name"] = pod, name
            if pod is not None:
                keep.add(pod.id)
        for pod in existing.values():
            if pod.id not in keep:
                self._remove_pod(pod)
        self._rename({row["_pod"]: row["_name"] for row in rows
                      if row["_pod"] is not None and row["_pod"].name != row["_name"]})
        for i, row in enumerate(rows):
            pod = row.pop("_pod") or Pod(cluster=cluster)
            pod.name, pod.order = row.pop("_name"), i
            for role in people.POD_ROLES:
                if role in row or pod.pk is None:
                    setattr(pod, role, people.find(row.get(role), role))
            for limit in ("limit_shaping", "limit_build"):
                if limit in row:
                    setattr(pod, limit, _int(row[limit], limit, 1, 9))
            pod.save()

    def _rename(self, names):
        """Gives pods and their lanes new names. Both are unique, and two pods
        may trade theirs: so first out of the way, then the new one."""
        Swimlane = apps.get_model("projects", "Swimlane")
        lanes = {swim: name for pod, name in names.items()
                 for swim in Swimlane.objects.select_related("project").filter(
                     id__in=pod.lanes.values_list("swimlane_id", flat=True))}
        for swim, name in lanes.items():
            if Swimlane.objects.filter(project=swim.project, name=name).exclude(
                    id__in=[s.id for s in lanes]).exists():
                raise exc.BadRequest({"pods": "{} already has a lane called {}".format(
                    swim.project.name, name)})
        for model, rows in ((Pod, names), (Swimlane, lanes)):
            for obj in rows:
                model.objects.filter(id=obj.id).update(name="{} · {}".format(obj.name, obj.id))
        for swim, name in lanes.items():
            swim.name = name
            swim.save()

    def _remove_pod(self, pod):
        UserStory = apps.get_model("userstories", "UserStory")
        lanes = list(pod.lanes.values_list("swimlane_id", flat=True))
        held = UserStory.objects.filter(swimlane_id__in=lanes).count()
        if held:
            raise exc.BadRequest({"pods": "{} still has {} card(s); move them to another pod "
                                          "first".format(pod.name, held)})
        apps.get_model("projects", "Swimlane").objects.filter(id__in=lanes).delete()
        pod.delete()

    @detail_route(methods=["GET"])
    def load(self, request, pk=None, **kwargs):
        """What stands in every pod's limited columns, over all projects."""
        cluster = self._cluster(pk)
        return response.Ok(rules.loads(rules.Flow(cluster), self._user()))


def config_json(fp, user):
    project = fp.project
    stages = dict(StageMap.objects.filter(project=project).values_list("stage", "status_id"))
    live = {s.id: s.name for s in project.us_statuses.all()}
    lanes = list(Lane.objects.filter(project=project).order_by("id"))
    swimlanes = set(project.swimlanes.values_list("id", flat=True))
    flow = rules.Flow(fp.cluster, project)
    last = PullRequest.objects.filter(project=project).aggregate(at=Max("updated_at"))["at"]
    return {
        "enabled": True, "project": {"id": project.id, "slug": project.slug,
                                     "name": project.name},
        "kind": fp.kind, "account_manager": people.person(fp.account_manager),
        "settings": {**(fp.settings or {}), "lang": words.lang_of(fp)},
        "cluster": cluster_json(fp.cluster, user),
        "stages": stages, "lanes": [{"swimlane": ln.swimlane_id, "pod": ln.pod_id}
                                    for ln in lanes if ln.swimlane_id in swimlanes],
        "fields": dict(FieldMap.objects.filter(project=project)
                       .values_list("key", "attribute_id")),
        "me": {"id": user.id, "name": user.get_full_name(), **people.roles(user, fp),
               "may_override": flow.may_override(user)},
        "health": {
            "missing_columns": [v.STAGE[k].name for k, sid in stages.items() if sid not in live],
            "renamed_columns": [{"name": v.STAGE[k].name, "now": live[sid]}
                                for k, sid in stages.items()
                                if sid in live and live[sid] != v.STAGE[k].name],
            "missing_lanes": [ln.pod_id for ln in lanes if ln.swimlane_id not in swimlanes],
            "last_commit_at": CommitSeen.objects.filter(project=project)
            .aggregate(at=Max("at"))["at"],
            "last_pull_at": last,
        },
    }


class ProjectsViewSet(_Base):
    def retrieve(self, request, pk=None, **kwargs):
        project = self._project(pk)
        fp = (FlowProject.objects.select_related("cluster", "project", "account_manager")
              .filter(project=project).first())
        if fp is None or not fp.enabled:
            return response.Ok({"enabled": False, "was_enabled": fp is not None,
                                "project": {"id": project.id, "slug": project.slug,
                                            "name": project.name},
                                "may_set_up": is_project_admin(request.user, project)})
        return response.Ok(config_json(fp, request.user))

    def update(self, request, pk=None, **kwargs):
        project = self._admin_project(pk, change=True)
        fp = self._flow_project(project)
        data = self._data()
        if "kind" in data:
            if data["kind"] not in (FlowProject.CLIENT, FlowProject.INTERNAL):
                raise exc.BadRequest({"kind": "choose client or internal"})
            fp.kind = data["kind"]
        if "account_manager" in data:
            fp.account_manager = people.find(data["account_manager"], "account_manager")
        if "settings" in data:
            fp.settings = {**(fp.settings or {}), **self._settings(data["settings"])}
        fp.modified_date = timezone.now()
        fp.save()
        return response.Ok(config_json(fp, request.user))

    def destroy(self, request, pk=None, **kwargs):
        setup.turn_off(self._flow_project(self._admin_project(pk)))
        return response.NoContent()

    def _admin_project(self, pk, change=False):
        project = self._project(pk)
        if not is_project_admin(self._user(), project):
            raise exc.PermissionDenied("project admins set up the pod workflow")
        if change:
            moves.refuse_closed(project)
        return project

    @staticmethod
    def _settings(raw):
        if not isinstance(raw, dict):
            raise exc.BadRequest({"settings": "send an object"})
        out = {}
        if "client_name" in raw:
            out["client_name"] = str(raw["client_name"] or "").strip()[:200]
        if "sla_days" in raw:
            out["sla_days"] = _int(raw["sla_days"], "sla_days", 1, 30)
        if "lang" in raw:
            if raw["lang"] not in words.LANGS:
                raise exc.BadRequest({"lang": "choose {}".format(" or ".join(words.LANGS))})
            out["lang"] = raw["lang"]
        return out

    @detail_route(methods=["POST"])
    def setup(self, request, pk=None, **kwargs):
        project = self._admin_project(pk, change=True)
        data = self._data()
        cluster = (people.visible_clusters(request.user)
                   .filter(id=_int(data.get("cluster"), "cluster")).first())
        if cluster is None:
            raise exc.BadRequest({"cluster": "unknown cluster"})
        if not people.may_edit(request.user, cluster):
            raise exc.PermissionDenied("the cluster's Delivery Manager adds projects to it")
        pods = {p.id: p for p in cluster.pods.all()}
        wanted = data.get("pods") or []
        if not isinstance(wanted, list):
            raise exc.BadRequest({"pods": "send a list"})
        chosen = [pods.get(i) for i in dict.fromkeys(wanted)]
        if not chosen or None in chosen:
            raise exc.BadRequest({"pods": "choose at least one pod of the cluster"})
        open_cards = data.get("open_cards_pod")
        if open_cards and pods.get(open_cards) not in chosen:
            raise exc.BadRequest({"open_cards_pod": "choose one of the project's pods"})
        plan = setup.run(
            project, request.user, cluster=cluster, kind=data.get("kind") or FlowProject.CLIENT,
            account_manager=people.find(data.get("account_manager"), "account_manager"),
            settings=self._settings(data.get("settings") or {}), pods=chosen,
            mapping=data.get("mapping"),
            open_cards_pod=pods.get(open_cards) if open_cards else None,
            apply=bool(data.get("apply")))
        return response.Ok(plan)

    @detail_route(methods=["POST"])
    def undo(self, request, pk=None, **kwargs):
        project = self._admin_project(pk, change=True)
        fp = FlowProject.objects.select_related("project").filter(project=project).first()
        if fp is None:
            raise exc.NotFound("the pod workflow was never set up for this project")
        return response.Ok({"kept": setup.undo(fp, request.user)})

    @detail_route(methods=["GET"])
    def cards(self, request, pk=None, **kwargs):
        project = self._project(pk)
        fp = self._flow_project(project)
        UserStory = apps.get_model("userstories", "UserStory")
        stories = restrict_queryset(request, UserStory.objects.filter(project=project))
        return response.Ok({
            "cards": card_reader.read(project, stories,
                                      archived=request.QUERY_PARAMS.get("archived") == "1"),
            "load": rules.loads(rules.Flow(fp.cluster, project), request.user),
        })


class CardsViewSet(_Base):
    def _story(self, pk):
        UserStory = apps.get_model("userstories", "UserStory")
        stories = restrict_queryset(self.request, UserStory.objects.filter(id=_int(pk, "id")))
        story = stories.select_related("project").first()
        if story is None or not user_has_perm(self._user(), "view_us", story.project):
            raise exc.NotFound()
        return story

    def _out(self, story):
        UserStory = apps.get_model("userstories", "UserStory")
        return card_reader.read(story.project, UserStory.objects.filter(id=story.id),
                                archived=True)[0]

    def retrieve(self, request, pk=None, **kwargs):
        story = self._story(pk)
        self._flow_project(story.project)
        return response.Ok(self._out(story))

    def create(self, request, **kwargs):
        data = self._data()
        project = self._project(data.get("project"))
        story = moves.create(
            project, request.user, subject=data.get("subject"),
            description=data.get("description") or "", stage=data.get("stage") or "intake",
            lane=_lane_value(data.get("lane")), fields=data.get("fields"),
            tags=_tags(data.get("tags")),
            assigned_to=data.get("assigned_to"), due_date=data.get("due_date"),
            comment=str(data.get("comment") or ""),
            reason=str(data.get("kemudi_override") or ""))
        return response.Created(self._out(story))

    def partial_update(self, request, pk=None, **kwargs):
        story = self._story(pk)
        data = self._data()
        options = {k: data[k] for k in ("stage", "from_stage", "blocked", "blocked_note",
                                        "assigned_to", "due_date") if k in data}
        if "lane" in data:
            options["lane"] = _lane_value(data["lane"])
        for k in ("tags_add", "tags_remove"):
            if k in data:
                options[k] = _tags(data[k])
        story = moves.change(story.project, story.id, request.user, fields=data.get("fields"),
                             comment=str(data.get("comment") or ""),
                             reason=str(data.get("kemudi_override") or ""), **options)
        return response.Ok(self._out(story))
