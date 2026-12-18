# -*- coding: utf-8 -*-
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.
"""Clusters, pods and how a project's columns, lanes and fields map to them.

Status, swimlane, attribute and story ids are plain integers, not foreign
keys: a deleted column must still be readable in old history, and deleting
one in Taiga must never be refused by a table Taiga does not know.
"""

from django.conf import settings
from django.db import models
from django.utils import timezone

from taiga.base.db.models.fields import JSONField

from . import vocabulary as v


def _person():
    return models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, default=None,
                             on_delete=models.SET_NULL, related_name="+")


class Cluster(models.Model):
    """Three pods and the people they share. Its Expedite limit spans projects."""

    name = models.CharField(max_length=200, unique=True)
    owner = _person()  # who made it; may edit it, like its Delivery Manager
    delivery_manager = _person()
    tech_anchor = _person()
    apprentice = _person()
    expedite_limit = models.PositiveSmallIntegerField(default=1)
    # False: a full pod is reported but never refused.
    enforce = models.BooleanField(default=True)
    created_date = models.DateTimeField(default=timezone.now)
    modified_date = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["name"]


class Pod(models.Model):
    cluster = models.ForeignKey(Cluster, on_delete=models.CASCADE, related_name="pods")
    name = models.CharField(max_length=100)
    pd_business = _person()
    pd_technical = _person()
    limit_shaping = models.PositiveSmallIntegerField(default=1)
    limit_build = models.PositiveSmallIntegerField(default=1)
    order = models.IntegerField(default=0)

    class Meta:
        ordering = ["order", "id"]
        unique_together = (("cluster", "name"),)


class FlowProject(models.Model):
    """A project on the pod workflow."""

    CLIENT, INTERNAL = "client", "internal"

    project = models.OneToOneField("projects.Project", on_delete=models.CASCADE,
                                   related_name="kemudi_flow")
    cluster = models.ForeignKey(Cluster, on_delete=models.PROTECT, related_name="projects")
    enabled = models.BooleanField(default=True)
    kind = models.CharField(max_length=10, default=CLIENT)
    account_manager = _person()
    # client_name, sla_days, lang (what the cards are written in)
    settings = JSONField(default=dict)
    # What setup changed, so it can be undone: see setup.undo.
    before = JSONField(default=dict)
    created_date = models.DateTimeField(default=timezone.now)
    modified_date = models.DateTimeField(default=timezone.now)


class Lane(models.Model):
    """A swimlane that is a pod's lane, or (no pod) the Expedite lane."""

    swimlane_id = models.IntegerField(unique=True)
    project = models.ForeignKey("projects.Project", on_delete=models.CASCADE,
                                related_name="kemudi_lanes")
    pod = models.ForeignKey(Pod, null=True, blank=True, default=None, on_delete=models.CASCADE,
                            related_name="lanes")


class StageMap(models.Model):
    status_id = models.IntegerField(unique=True)
    project = models.ForeignKey("projects.Project", on_delete=models.CASCADE,
                                related_name="kemudi_stages")
    stage = models.CharField(max_length=20, choices=[(s.key, s.name) for s in v.STAGES])

    class Meta:
        unique_together = (("project", "stage"),)


class FieldMap(models.Model):
    attribute_id = models.IntegerField(unique=True)
    project = models.ForeignKey("projects.Project", on_delete=models.CASCADE,
                                related_name="kemudi_fields")
    key = models.CharField(max_length=40)

    class Meta:
        unique_together = (("project", "key"),)


class CommitSeen(models.Model):
    """Each commit acts once per project: hosts send it again for every branch
    it reaches, and a merge would pull the card back."""

    project = models.ForeignKey("projects.Project", on_delete=models.CASCADE, related_name="+")
    sha = models.CharField(max_length=64)
    at = models.DateTimeField(default=timezone.now)

    class Meta:
        unique_together = (("project", "sha"),)


class PullRequest(models.Model):
    """A pull or merge request as the Git host reported it: the times the
    scorecard needs, never the code."""

    project = models.ForeignKey("projects.Project", on_delete=models.CASCADE,
                                related_name="kemudi_pulls")
    provider = models.CharField(max_length=20)
    repo = models.CharField(max_length=300)
    number = models.IntegerField()
    story_id = models.IntegerField(null=True, default=None, db_index=True)
    title = models.CharField(max_length=500, default="")
    url = models.CharField(max_length=500, default="")
    branch = models.CharField(max_length=300, default="")
    base = models.CharField(max_length=300, default="")
    author = models.CharField(max_length=200, default="")
    author_key = models.CharField(max_length=200, default="")
    author_is_bot = models.BooleanField(default=False)
    state = models.CharField(max_length=10, default="open")  # open | merged | closed
    draft = models.BooleanField(default=False)
    # What its card was moved for last: ready, draft, merged or closed. A
    # delivery that comes again does not move the card again.
    acted = models.CharField(max_length=10, default="")
    opened_at = models.DateTimeField(null=True, default=None)
    ready_at = models.DateTimeField(null=True, default=None)
    first_review_at = models.DateTimeField(null=True, default=None)
    first_reviewer = models.CharField(max_length=200, default="")
    merged_at = models.DateTimeField(null=True, default=None)
    merged_by = models.CharField(max_length=200, default="")
    closed_at = models.DateTimeField(null=True, default=None)
    additions = models.IntegerField(null=True, default=None)
    deletions = models.IntegerField(null=True, default=None)
    changed_files = models.IntegerField(null=True, default=None)
    updated_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["id"]
        unique_together = (("project", "provider", "repo", "number"),)
