# -*- coding: utf-8 -*-
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.
"""Who is who in a cluster, and who may change it.

Rights in the pod workflow follow the pod, not Taiga's admin flag: making a
PD Business project admin would also hand them members, deletion and Awak.
"""

from django.apps import apps
from django.contrib.auth import get_user_model
from django.db.models import Q

from taiga.base import exceptions as exc
from taiga.permissions.services import is_project_admin

from .models import Cluster, FlowProject, Pod

CLUSTER_ROLES = ("delivery_manager", "tech_anchor", "apprentice")
POD_ROLES = ("pd_business", "pd_technical")


def person(user):
    if user is None:
        return None
    return {"id": user.id, "username": user.username, "name": user.get_full_name()}


def find(user_id, field):
    """An active user by id, or None for no one."""
    if user_id in (None, "", 0):
        return None
    User = get_user_model()
    try:
        user = User.objects.filter(id=int(user_id), is_active=True, is_system=False).first()
    except (TypeError, ValueError):
        user = None
    if user is None:
        raise exc.BadRequest({field: "unknown user {!r}".format(user_id)})
    return user


def roles(user, fp):
    """The user's roles in this project: {"pd_business": [pod ids], ...}."""
    out = {"admin": is_project_admin(user, fp.project), "pods": []}
    cluster = fp.cluster
    for role in CLUSTER_ROLES:
        out[role] = getattr(cluster, role + "_id") == user.id
    out["account_manager"] = fp.account_manager_id == user.id
    pods = Pod.objects.filter(cluster=cluster, lanes__project=fp.project).distinct()
    for role in POD_ROLES:
        out[role] = [p.id for p in pods if getattr(p, role + "_id") == user.id]
    out["pods"] = sorted(set(out["pd_business"] + out["pd_technical"]))
    # A public project can be read by anybody; its decisions are the team's.
    out["member"] = (out["admin"] or user.is_superuser or bool(out["pods"])
                     or any(out[r] for r in CLUSTER_ROLES) or out["account_manager"]
                     or fp.project.memberships.filter(user=user).exists())
    return out


def may_edit(user, cluster):
    if user.is_superuser or user.id in (cluster.owner_id, cluster.delivery_manager_id):
        return True
    projects = [fp.project for fp in cluster.projects.select_related("project")]
    return bool(projects) and all(is_project_admin(user, p) for p in projects)


def may_name_people(user, cluster):
    """Tier 3 waits for the Tech Anchor and a full pod for the Delivery
    Manager, so a project admin cannot make themselves either."""
    if cluster.pk is None or user.is_superuser:
        return True
    boss = cluster.delivery_manager_id or cluster.owner_id
    return boss is None or user.id in (boss, cluster.owner_id)


def visible_clusters(user):
    qs = Cluster.objects.all()
    if user.is_superuser:
        return qs
    Membership = apps.get_model("projects", "Membership")
    mine = Membership.objects.filter(user=user).values_list("project_id", flat=True)
    return qs.filter(
        Q(owner=user) | Q(delivery_manager=user) | Q(tech_anchor=user) | Q(apprentice=user)
        | Q(pods__pd_business=user) | Q(pods__pd_technical=user)
        | Q(id__in=FlowProject.objects.filter(project_id__in=mine).values("cluster_id"))
        | Q(projects__account_manager=user)).distinct()


def is_any_project_admin(user):
    Membership = apps.get_model("projects", "Membership")
    return user.is_superuser or Membership.objects.filter(user=user, is_admin=True).exists()
