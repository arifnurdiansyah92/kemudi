# -*- coding: utf-8 -*-
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.
"""The pod workflow (kemudi_flow): setup, limits, the bulk read, clusters.
Commits and pull requests are in test_kemudi_flow_git.py."""

import inspect
from datetime import datetime, timezone
from unittest import mock

import pytest
from django.urls import reverse

from kemudi_flow import rules, setup
from kemudi_flow import vocabulary as v
from kemudi_flow.models import Cluster, FieldMap, FlowProject, Lane, Pod, StageMap
from taiga.base.utils import json
from taiga.hooks.github.api import GitHubViewSet
from taiga.permissions.choices import MEMBERS_PERMISSIONS
from taiga.projects.history.services import take_snapshot
from taiga.projects.userstories.models import UserStory

from .. import factories as f

pytestmark = pytest.mark.django_db

STOCK = [("New", False, False), ("Ready", False, False), ("In progress", False, False),
         ("Ready for test", False, False), ("Done", True, False), ("Archived", True, True)]
MEMBER = [p[0] for p in MEMBERS_PERMISSIONS]
# Read while the tests are collected: test_hooks_github.py replaces it with a
# mock for good when it runs.
GITHUB_SIGNATURE = GitHubViewSet._validate_signature


def stock_project(owner=None, **kwargs):
    """A project with Taiga's own columns and no cards."""
    owner = owner or f.UserFactory()
    project = f.ProjectFactory(owner=owner, is_private=True, is_backlog_activated=True,
                               is_kanban_activated=False, anon_permissions=[],
                               public_permissions=[], **kwargs)
    project.us_statuses.all().delete()
    for i, (name, closed, archived) in enumerate(STOCK):
        f.UserStoryStatusFactory(project=project, name=name, order=i, is_closed=closed,
                                 is_archived=archived)
    project.memberships.all().delete()
    project.default_points = f.PointsFactory(project=project, value=None)
    project.save()
    member(project, owner, admin=True)
    return project


def member(project, user, admin=False, permissions=MEMBER):
    role = f.RoleFactory(project=project, permissions=list(permissions))
    return f.MembershipFactory(project=project, user=user, role=role, is_admin=admin)


def status(project, name):
    return project.us_statuses.get(name=name)


def story(project, stage="Intake", lane=None, **kwargs):
    s = f.UserStoryFactory(project=project, owner=project.owner, milestone=None, tags=[],
                           status=status(project, stage), due_date=None,
                           due_date_reason="", swimlane=lane, **kwargs)
    take_snapshot(s, user=project.owner)
    return UserStory.objects.get(id=s.id)


class World:
    """Two projects of one cluster with pods A and B, and people."""

    def __init__(self):
        self.dm = f.UserFactory(username="dm")
        self.dev = f.UserFactory(username="dev")
        self.cluster = Cluster.objects.create(name="Cluster 1", delivery_manager=self.dm)
        self.a = Pod.objects.create(cluster=self.cluster, name="Pod A", order=0)
        self.b = Pod.objects.create(cluster=self.cluster, name="Pod B", order=1)
        self.x, self.y = stock_project(), stock_project()
        for p in (self.x, self.y):
            member(p, self.dm)
            self.setup(p)
        member(self.x, self.dev)

    def setup(self, project, **kwargs):
        kwargs.setdefault("pods", [self.a, self.b])
        kwargs.setdefault("settings", {"lang": "en"})
        return setup.run(project, project.owner, cluster=self.cluster, kind="client",
                         apply=kwargs.pop("apply", True), **kwargs)

    def lane(self, project, pod):
        return project.swimlanes.get(id=Lane.objects.get(project=project, pod=pod).swimlane_id)

    def field(self, project, key):
        return str(FieldMap.objects.get(project=project, key=key).attribute_id)


@pytest.fixture
def w():
    return World()


def patch(client, user, s, **data):
    client.login(user)
    version = UserStory.objects.get(id=s.id).version
    return client.json.patch(reverse("userstories-detail", kwargs={"pk": s.id}),
                             json.dumps({"version": version, **data}))


def card(client, user, s, **data):
    client.login(user)
    return client.json.patch(reverse("kemudi-flow-cards-detail", kwargs={"pk": s.id}),
                             json.dumps(data))


# --- the wrappers still fit Taiga -------------------------------------------------


def test_the_wrapped_functions_keep_their_signatures():
    from taiga.hooks.event_hooks import BasePushEventHook
    from taiga.projects.userstories import services
    from taiga.projects.userstories.api import UserStoryViewSet

    def args(fn):
        return list(inspect.signature(inspect.unwrap(fn)).parameters)

    assert args(UserStoryViewSet.pre_conditions_on_save) == ["self", "obj"]
    assert args(services.update_userstories_kanban_order_in_bulk) == [
        "user", "project", "status", "bulk_userstories", "before_userstory", "after_userstory",
        "swimlane"]
    assert args(services._async_tasks_after_kanban_order_change) == ["userstories_ids", "user_id"]
    assert args(services.create_userstories_in_bulk) == ["bulk_data", "callback", "precall",
                                                         "additional_fields"]
    assert args(BasePushEventHook.process_event) == ["self"]
    assert args(GITHUB_SIGNATURE) == ["self", "project", "request"]


# --- setup --------------------------------------------------------------------------


def test_setup_keeps_every_card_in_its_column_and_finished_cards_finished():
    project = stock_project()
    cluster = Cluster.objects.create(name="C")
    pod = Pod.objects.create(cluster=cluster, name="Pod A")
    cards = [story(project, name) for name in ("New", "New", "Ready", "In progress", "Done")]
    done = UserStory.objects.get(id=cards[-1].id)
    done.is_closed, done.finish_date = True, datetime(2026, 11, 1, tzinfo=timezone.utc)
    done.save(update_fields=["is_closed", "finish_date"])
    columns = {c.id: c.status_id for c in cards}

    plan = setup.run(project, project.owner, cluster=cluster, kind="internal", pods=[pod],
                     apply=True)
    assert plan["applied"] and plan["problems"] == []
    assert [(c["name"], c["action"], c["was"]) for c in plan["columns"]] == [
        ("Intake", "rename", "New"), ("Shaping", "create", None), ("Ready", "keep", "Ready"),
        ("Building", "rename", "In progress"), ("Waiting for review", "rename", "Ready for test"),
        ("Waiting for client", "create", None), ("Live", "create", None),
        ("Reviewed", "rename", "Done"), ("Archived", "keep", "Archived")]
    project.refresh_from_db()
    names = list(project.us_statuses.order_by("order").values_list("name", "slug"))
    assert names[4] == ("Waiting for review", "waiting-for-review")
    assert [n for n, _ in names] == [s.name for s in v.STAGES]
    assert {s.id: s.status_id for s in project.user_stories.all()} == columns
    done.refresh_from_db()
    assert done.is_closed and done.finish_date == datetime(2026, 11, 1, tzinfo=timezone.utc)
    assert [s.name for s in project.swimlanes.order_by("order")] == ["Expedite", "Pod A"]
    assert project.user_stories.filter(swimlane=None).count() == 5  # not adopted by a lane
    assert project.default_swimlane is None and project.default_us_status.name == "Intake"
    assert project.is_kanban_activated and not project.is_backlog_activated
    appetite = project.userstorycustomattributes.get(name="Appetite")
    assert appetite.type == "dropdown" and appetite.extra == ["S", "M", "L"]
    shaping = project.swimlanes.get(name="Pod A").statuses.get(status__name="Shaping")
    assert shaping.wip_limit == 1

    again = setup.run(project, project.owner, cluster=cluster, kind="internal", pods=[pod],
                      apply=True)
    assert {c["action"] for c in again["columns"]} == {"keep"}
    assert {c["action"] for c in again["lanes"]} == {"keep"}
    assert {c["action"] for c in again["fields"]} == {"keep"}
    assert project.userstorycustomattributes.count() == len(v.FIELDS)


def test_the_preview_changes_nothing():
    project = stock_project()
    cluster = Cluster.objects.create(name="C")
    pod = Pod.objects.create(cluster=cluster, name="Pod A")
    story(project, "New")
    plan = setup.run(project, project.owner, cluster=cluster, kind="client", pods=[pod])
    assert not plan["applied"] and plan["columns"][0]["cards"] == 1
    project.refresh_from_db()
    assert [s.name for s in project.us_statuses.order_by("order")] == [n for n, _, _ in STOCK]
    assert not project.swimlanes.exists() and not FlowProject.objects.exists()
    assert project.is_backlog_activated and not StageMap.objects.exists()


def test_a_column_with_cards_needs_a_stage_and_two_may_share_one():
    project = stock_project()
    cluster = Cluster.objects.create(name="C")
    pod = Pod.objects.create(cluster=cluster, name="Pod A")
    f.UserStoryStatusFactory(project=project, name="Menunggu klien", order=9)
    odd = story(project, "Menunggu klien")
    plan = setup.run(project, project.owner, cluster=cluster, kind="client", pods=[pod],
                     apply=True)
    assert not plan["applied"]
    assert plan["problems"][0]["code"] == "unmapped" and plan["problems"][0]["cards"] == 1

    ready = story(project, "Ready")
    plan = setup.run(project, project.owner, cluster=cluster, kind="client", pods=[pod],
                     apply=True,
                     mapping={str(odd.status_id): "client", str(ready.status_id): "intake"})
    assert plan["applied"]
    odd, ready = (UserStory.objects.get(id=s.id) for s in (odd, ready))
    assert odd.status.name == "Waiting for client" and ready.status.name == "Intake"
    assert project.us_statuses.filter(name="Ready").count() == 1


def test_setup_never_changes_somebody_elses_field():
    project = stock_project()
    f.UserStoryCustomAttributeFactory(project=project, name="Appetite", type="text")
    f.UserStoryCustomAttributeFactory(project=project, name="Risk tier", type="dropdown",
                                      extra=["1", "2"])
    cluster = Cluster.objects.create(name="C")
    pod = Pod.objects.create(cluster=cluster, name="Pod A")
    setup.run(project, project.owner, cluster=cluster, kind="client", pods=[pod], apply=True)
    assert project.userstorycustomattributes.get(name="Appetite").type == "text"
    assert project.userstorycustomattributes.get(name="Appetite (bet)").extra == ["S", "M", "L"]
    assert project.userstorycustomattributes.get(name="Risk tier").extra == ["1", "2", "3"]


def test_undo_gives_the_old_columns_back(w):
    project = w.x
    kept = story(project, "Shaping", w.lane(project, w.a))
    fp = FlowProject.objects.get(project=project)
    left = setup.undo(fp, project.owner)
    project.refresh_from_db()
    names = [s.name for s in project.us_statuses.order_by("order")]
    assert set(n for n, _, _ in STOCK) <= set(names) and "Shaping" in names
    assert "Live" not in names
    assert {k["kind"] for k in left} >= {"column", "lane"}
    assert UserStory.objects.get(id=kept.id).status.name == "Shaping"
    assert project.is_backlog_activated
    assert not FlowProject.objects.filter(project=project).exists()


def everything(project):
    """What a project holds, by name, for a comparison before and after."""
    project = type(project).objects.get(id=project.id)
    return {
        "project": (project.is_backlog_activated, project.is_kanban_activated,
                    project.total_milestones, project.total_story_points,
                    project.default_us_status.name, project.default_swimlane.name),
        "columns": [(s.name, s.color, s.order, s.is_closed, s.is_archived, s.wip_limit)
                    for s in project.us_statuses.order_by("order", "name")],
        "lanes": [(s.name, s.order) for s in project.swimlanes.order_by("order")],
        "fields": [(a.name, a.type, a.extra) for a in project.userstorycustomattributes.all()],
        "sprints": [(m.name, m.closed) for m in project.milestones.all()],
        "cards": {s.subject: (s.status.name, s.swimlane and s.swimlane.name, s.is_closed,
                              s.finish_date) for s in project.user_stories.all()}}


def test_undo_gives_everything_back():
    """Also what setup had to change: cards of merged columns, the days cards
    were finished, the team's own lane, choices and sprint totals."""
    project = stock_project(total_milestones=8, total_story_points=200)
    day = datetime(2026, 5, 1, tzinfo=timezone.utc)
    f.UserStoryStatusFactory(project=project, name="Doing", order=6, color="#111111")
    f.UserStoryStatusFactory(project=project, name="Live", order=7, is_closed=True)
    back, own = (f.SwimlaneFactory(project=project, name=n, order=i + 1)
                 for i, n in enumerate(("Backend", "pod a")))
    project.refresh_from_db()
    project.default_swimlane, project.default_us_status = back, status(project, "Doing")
    project.save()
    f.UserStoryCustomAttributeFactory(project=project, name="Source", type="dropdown",
                                      extra=["Ads", "Referral"])
    sprint = f.MilestoneFactory(project=project, owner=project.owner, closed=True, name="S1")
    for name in ("New", "In progress", "Doing", "Done", "Live"):
        story(project, name, back, subject=name)
    UserStory.objects.filter(project=project, subject__in=("Done", "Live")).update(
        is_closed=True, finish_date=day, milestone=sprint)
    before = everything(project)

    cluster = Cluster.objects.create(name="C")
    pod, other = (Pod.objects.create(cluster=cluster, name=n) for n in ("Pod A", "Pod B"))
    plan = setup.run(project, project.owner, cluster=cluster, kind="client", pods=[pod, other],
                     apply=True)
    assert plan["applied"] and (plan["reopened"], plan["closed"]) == (1, 0)
    assert UserStory.objects.get(subject="Doing", project=project).status.name == "Building"
    # The pod leaves the project: the lane was the team's, so it stays.
    setup.run(project, project.owner, cluster=cluster, kind="client", pods=[other], apply=True)
    assert project.swimlanes.filter(id=own.id, name="pod a").exists()
    fresh = type(project).objects.get(id=project.id)
    fresh.description = "changed"
    fresh.save()  # without a backlog Taiga empties the sprint totals here
    assert setup.undo(FlowProject.objects.get(project=project), project.owner) == []
    assert everything(project) == before


def test_undo_leaves_a_card_the_team_has_moved_since():
    project = stock_project()
    f.UserStoryStatusFactory(project=project, name="Doing", order=6)
    for i in range(2):
        story(project, "In progress")
    moved, stayed = story(project, "Doing"), story(project, "Doing")
    cluster = Cluster.objects.create(name="C")
    pod = Pod.objects.create(cluster=cluster, name="Pod A")
    setup.run(project, project.owner, cluster=cluster, kind="client", pods=[pod], apply=True)
    UserStory.objects.filter(id=moved.id).update(status=status(project, "Waiting for review"))
    setup.undo(FlowProject.objects.get(project=project), project.owner)
    assert UserStory.objects.get(id=moved.id).status.name == "Ready for test"
    assert UserStory.objects.get(id=stayed.id).status.name == "Doing"


def test_setting_up_again_keeps_the_teams_columns(w):
    s = status(w.x, "Building")
    s.name, s.color, s.wip_limit, s.order = "Bangun", "#FF0000", 4, 41
    s.save()
    plan = w.setup(w.x)
    s.refresh_from_db()
    assert (s.name, s.color, s.wip_limit, s.order) == ("Bangun", "#FF0000", 4, 41)
    assert {c["action"] for c in plan["columns"]} == {"keep"}


def test_a_column_left_out_may_have_a_stages_name():
    project = stock_project()
    cluster = Cluster.objects.create(name="C")
    pod = Pod.objects.create(cluster=cluster, name="Pod A")
    ready = status(project, "Ready")
    plan = setup.run(project, project.owner, cluster=cluster, kind="client", pods=[pod],
                     mapping={str(ready.id): ""}, apply=True)
    assert plan["applied"]
    ready.refresh_from_db()
    assert ready.name == "Ready (2)" and status(project, "Ready").id != ready.id


def test_setup_waits_for_awaks_unmerged_work():
    project = stock_project()
    cluster = Cluster.objects.create(name="C")
    pod = Pod.objects.create(cluster=cluster, name="Pod A")
    mine = story(project, "Done")
    UserStory.objects.filter(id=mine.id).update(tags=["awaiting-merge"])
    plan = setup.run(project, project.owner, cluster=cluster, kind="client", pods=[pod],
                     apply=True)
    assert not plan["applied"]
    assert plan["problems"] == [{"code": "awaiting_merge", "cards": 1, "refs": [mine.ref]}]
    UserStory.objects.filter(id=mine.id).update(tags=["merged"])
    assert setup.run(project, project.owner, cluster=cluster, kind="client", pods=[pod],
                     apply=True)["applied"]


def test_the_first_day_in_building_is_written_down_once(w, client):
    bet = story(w.x, "Ready", w.lane(w.x, w.a))
    with mock.patch("kemudi_flow.moves.timezone.now",
                    return_value=datetime(2027, 1, 10, 18, 0, tzinfo=timezone.utc)):
        res = card(client, w.dev, bet, stage="building")
    assert res.data["fields"]["build_start"] == "2027-01-11"  # 01:00 in Jakarta
    assert card(client, w.dev, bet, stage="review").status_code == 200
    res = card(client, w.dev, bet, stage="building")
    assert res.data["fields"]["build_start"] == "2027-01-11"


def test_open_cards_can_go_to_one_pod():
    project = stock_project()
    cluster = Cluster.objects.create(name="C")
    pod = Pod.objects.create(cluster=cluster, name="Pod A")
    new, doing = story(project, "New"), story(project, "In progress")
    plan = setup.run(project, project.owner, cluster=cluster, kind="client", pods=[pod],
                     open_cards_pod=pod, apply=True)
    assert plan["cards_to_pod"] == 1
    assert UserStory.objects.get(id=new.id).swimlane is None
    assert UserStory.objects.get(id=doing.id).swimlane.name == "Pod A"


# --- limits -------------------------------------------------------------------------


def test_a_pod_cannot_start_a_second_bet_in_another_project(w, client):
    """W1: the other bet is in a project this user cannot open."""
    story(w.y, "Waiting for review", w.lane(w.y, w.a))
    mine = story(w.x, "Ready", w.lane(w.x, w.a))
    res = patch(client, w.dev, mine, status=status(w.x, "Building").id)
    assert res.status_code == 409, res.data
    assert res.data["code"] == "wip" and res.data["limit"] == 1 and res.data["count"] == 1
    assert res.data["cards"] == [] and res.data["hidden"] == 1 and not res.data["can_override"]
    assert UserStory.objects.get(id=mine.id).status.name == "Ready"
    res = patch(client, w.dm, mine, status=status(w.x, "Building").id)
    assert res.data["cards"][0]["project"] == w.y.name and res.data["can_override"]


def test_moves_inside_the_group_and_reorders_are_free(w, client):
    """W2, W3."""
    one = story(w.x, "Building", w.lane(w.x, w.a))
    two = story(w.x, "Building", w.lane(w.x, w.a))
    res = patch(client, w.dev, one, status=status(w.x, "Waiting for review").id)
    assert res.status_code == 200
    res = client.json.post(reverse("userstories-bulk-update-kanban-order"), json.dumps({
        "project_id": w.x.id, "status_id": status(w.x, "Building").id,
        "swimlane_id": w.lane(w.x, w.a).id, "bulk_userstories": [two.id]}))
    assert res.status_code == 200


def test_a_drag_on_the_stock_board_is_checked_and_leaves_its_time(w, client):
    story(w.x, "Building", w.lane(w.x, w.a))
    mine = story(w.x, "Ready", w.lane(w.x, w.a))
    client.login(w.dev)
    body = {"project_id": w.x.id, "status_id": status(w.x, "Building").id,
            "swimlane_id": w.lane(w.x, w.a).id, "bulk_userstories": [mine.id]}
    res = client.json.post(reverse("userstories-bulk-update-kanban-order"), json.dumps(body))
    assert res.status_code == 409 and res.data["code"] == "wip"
    body["swimlane_id"] = w.lane(w.x, w.b).id
    res = client.json.post(reverse("userstories-bulk-update-kanban-order"), json.dumps(body))
    assert res.status_code == 200
    res = client.json.get(reverse("kemudi-flow-cards-detail", kwargs={"pk": mine.id}))
    assert res.data["log"][-1]["stage"] == ["ready", "building"]
    assert res.data["log"][-1]["lane"] == [w.a.id, w.b.id]


def comments(client, s):
    res = client.json.get("/api/v1/history/userstory/{}".format(s.id))
    return [h["comment"] for h in res.data]


def test_what_comes_back_is_never_refused(w, client):
    """But it is written down, and a card that was never built does not come
    back: Waiting for client is no way around a full pod."""
    back = story(w.x, "Ready", w.lane(w.x, w.a))
    for name in ("Building", "Waiting for client"):
        assert patch(client, w.dev, back, status=status(w.x, name).id).status_code == 200
    story(w.x, "Building", w.lane(w.x, w.a))
    assert patch(client, w.dev, back, status=status(w.x, "Building").id).status_code == 200
    assert "Over the limit: Pod A now has 2 bets" in comments(client, back)[0]
    third = story(w.x, "Ready", w.lane(w.x, w.a))
    for name, code in (("Building", 409), ("Waiting for client", 200), ("Building", 409)):
        res = patch(client, w.dev, third, status=status(w.x, name).id)
        assert res.status_code == code
    assert res.data["count"] == 2


def drag(client, w, stage, lane, *cards):
    return client.json.post(reverse("userstories-bulk-update-kanban-order"), json.dumps({
        "project_id": w.x.id, "status_id": status(w.x, stage).id, "swimlane_id": lane.id,
        "bulk_userstories": [c.id for c in cards]}))


def test_several_cards_at_once_count_one_by_one(w, client):
    lane = w.lane(w.x, w.a)
    two = [story(w.x, "Ready", lane) for _ in range(2)]
    client.login(w.dev)
    assert drag(client, w, "Building", lane, *two).status_code == 409
    expedites = [story(w.x, "Intake", w.lane(w.x, None)) for _ in range(2)]
    assert drag(client, w, "Building", w.lane(w.x, None), *expedites).status_code == 409
    body = {"project_id": w.x.id, "swimlane_id": lane.id,
            "status_id": status(w.x, "Building").id}
    for lines, code in (("a\nb", 409), ("a", 200)):
        res = client.json.post(reverse("userstories-bulk-create"),
                               json.dumps({**body, "bulk_stories": lines}))
        assert res.status_code == code
    assert w.x.user_stories.filter(status__name="Building").count() == 1


def test_a_reported_limit_is_written_on_a_dragged_card(w, client):
    Cluster.objects.filter(id=w.cluster.id).update(enforce=False)
    lane = w.lane(w.x, w.a)
    story(w.x, "Building", lane)
    second = story(w.x, "Ready", lane)
    client.login(w.dev)
    assert drag(client, w, "Building", lane, second).status_code == 200
    assert "Over the limit" in comments(client, second)[0]


def test_small_work_has_its_own_allowance(w, client):
    story(w.x, "Building", w.lane(w.x, w.a))
    copy = story(w.x, "Ready", w.lane(w.x, w.a))
    UserStory.objects.filter(id=copy.id).update(tags=["safe-zone"])
    assert patch(client, w.dev, copy, status=status(w.x, "Building").id).status_code == 200
    skills = story(w.x, "Ready", w.lane(w.x, w.a))
    skills.custom_attributes_values.attributes_values = {
        w.field(w.x, "service_class"): "Intangible"}
    skills.custom_attributes_values.save()
    assert patch(client, w.dev, skills, status=status(w.x, "Building").id).status_code == 200
    bet = story(w.x, "Ready", w.lane(w.x, w.b))
    assert patch(client, w.dev, bet, status=status(w.x, "Building").id).status_code == 200


def test_only_the_delivery_manager_passes_a_limit_and_says_why(w, client):
    story(w.x, "Shaping", w.lane(w.x, w.a))
    mine = story(w.x, "Intake")
    move = {"status": status(w.x, "Shaping").id, "swimlane": w.lane(w.x, w.a).id}
    res = patch(client, w.dev, mine, kemudi_override="urgent", **move)
    assert res.status_code == 409
    res = patch(client, w.dm, mine, kemudi_override="Tender demo on Friday", **move)
    assert res.status_code == 200, res.data
    res = client.json.get("/api/v1/history/userstory/{}".format(mine.id))
    assert "Limit passed on purpose" in res.data[0]["comment"]
    assert "Tender demo on Friday" in res.data[0]["comment"]


def test_warn_only_reports_but_lets_the_move_through(w, client):
    Cluster.objects.update(enforce=False)
    story(w.x, "Building", w.lane(w.x, w.a))
    mine = story(w.x, "Ready", w.lane(w.x, w.a))
    assert patch(client, w.dev, mine, status=status(w.x, "Building").id).status_code == 200
    res = client.json.get("/api/v1/history/userstory/{}".format(mine.id))
    assert "Over the limit" in res.data[0]["comment"]


def test_a_card_needs_a_pod_before_it_is_shaped(w, client):
    mine = story(w.x, "Intake")
    res = patch(client, w.dm, mine, status=status(w.x, "Shaping").id, kemudi_override="x")
    assert res.status_code == 409 and res.data["code"] == "lane"


def test_one_expedite_per_cluster(w, client):
    """W5: recording an incident is never refused, working on two is."""
    story(w.y, "Building", w.lane(w.y, None))
    client.login(w.dev)
    res = client.json.post(reverse("kemudi-flow-cards-list"), json.dumps({
        "project": w.x.id, "subject": "Login SSO gagal", "lane": "expedite",
        "fields": {"service_class": "Expedite"}}))
    assert res.status_code == 201, res.data
    second = UserStory.objects.get(id=res.data["id"])
    res = patch(client, w.dev, second, status=status(w.x, "Building").id)
    assert res.status_code == 409 and res.data["code"] == "expedite"
    # In a pod's lane the class alone makes it an Expedite.
    res = card(client, w.dev, second, stage="building", lane=w.a.id)
    assert res.status_code == 409 and res.data["code"] == "expedite"


def test_an_expedite_passes_a_full_pod(w, client):
    story(w.x, "Building", w.lane(w.x, w.a))
    incident = story(w.x, "Intake", w.lane(w.x, None))
    assert patch(client, w.dev, incident, status=status(w.x, "Building").id).status_code == 200


def test_bulk_create_cannot_fill_building(w, client):
    story(w.x, "Building", w.lane(w.x, w.a))
    client.login(w.dev)
    body = {"project_id": w.x.id, "bulk_stories": "one", "swimlane_id": w.lane(w.x, w.a).id}
    res = client.json.post(reverse("userstories-bulk-create"),
                           json.dumps({**body, "status_id": status(w.x, "Building").id}))
    assert res.status_code == 409
    res = client.json.post(reverse("userstories-bulk-create"),
                           json.dumps({**body, "status_id": status(w.x, "Intake").id}))
    assert res.status_code == 200


def test_a_bug_in_the_check_does_not_stop_the_board(w, client):
    mine = story(w.x, "Ready", w.lane(w.x, w.a))
    with mock.patch.object(rules, "check", side_effect=RuntimeError("boom")):
        res = patch(client, w.dev, mine, status=status(w.x, "Building").id)
    assert res.status_code == 200


def test_nobody_changes_an_archived_project_and_it_holds_no_place(w, client):
    Project = type(w.x)
    mine = story(w.x, "Ready", w.lane(w.x, w.a))
    theirs = story(w.y, "Building", w.lane(w.y, w.a))
    assert card(client, w.dev, mine, stage="building").status_code == 409
    Project.objects.filter(id=w.y.id).update(archived_code="archived-by-user")
    assert card(client, w.dev, mine, stage="building").status_code == 200
    assert card(client, w.dm, theirs, stage="review").status_code == 403
    res = client.json.post(reverse("kemudi-flow-cards-list"),
                           json.dumps({"project": w.y.id, "subject": "x"}))
    assert res.status_code == 403
    Cluster.objects.filter(id=w.cluster.id).update(owner=w.y.owner)
    client.login(w.y.owner)
    body = json.dumps({"cluster": w.cluster.id, "pods": [w.a.id, w.b.id], "apply": True})
    url = "/api/v1/kemudi-flow/projects/{}/setup".format(w.y.id)
    assert client.json.post(url, body).status_code == 403
    Project.objects.filter(id=w.y.id).update(archived_code=None, blocked_code="blocked-by-staff")
    assert client.json.post(url, body).status_code == 451
    rows = client.json.get(reverse("kemudi-flow-clusters-list")).data[0]["projects"]
    assert {p["id"]: p["archived"] for p in rows}[w.y.id] is False


def test_a_role_that_sees_some_sprints_sees_no_other_card(w, client):
    """Names in the load and in a refusal, like the card itself: not there."""
    secret, open_ = (f.MilestoneFactory(project=w.x, owner=w.x.owner) for _ in range(2))
    hidden = story(w.x, "Building", w.lane(w.x, w.a), subject="Rahasia")
    UserStory.objects.filter(id=hidden.id).update(milestone=secret)
    guest = f.UserFactory()
    role = member(w.x, guest).role
    role.permissions = role.permissions + ["sprint:{}".format(open_.id)]
    role.save()
    mine = story(w.x, "Ready", w.lane(w.x, w.a))
    res = card(client, guest, mine, stage="building")
    assert res.status_code == 409 and (res.data["cards"], res.data["hidden"]) == ([], 1)
    res = client.json.get(reverse("kemudi-flow-projects-cards", kwargs={"pk": w.x.id}))
    assert res.data["load"]["pods"][0]["build"] == {"count": 1, "cards": [], "hidden": 1,
                                                    "limit": 1}


def test_watchers_hear_of_a_comment(w, client):
    from taiga.projects.notifications.models import WebNotification

    watcher = f.UserFactory(username="watcher")
    member(w.x, watcher)
    s = story(w.x, "Intake")
    s.add_watcher(watcher)
    card(client, w.dev, s, comment="**G0 Bet: Pass.**")
    assert WebNotification.objects.filter(user=watcher).count() == 1
    assert not WebNotification.objects.filter(user=w.dev).exists()


def test_nonsense_is_refused_with_a_reason(w, client):
    s = story(w.x, "Intake")
    for body, key in (({"due_date": "besok"}, "due_date"), ({"assigned_to": "abc"}, "assigned_to"),
                      ({"fields": ["x"]}, "fields"), ({"fields": {"ai_budget": "nan"}}, "ai_budget"),
                      ({"tags_add": 5}, "tags")):
        res = card(client, w.dev, s, **body)
        assert res.status_code == 400 and key in res.data, body
    Cluster.objects.filter(id=w.cluster.id).update(owner=w.x.owner)
    client.login(w.x.owner)
    url = "/api/v1/kemudi-flow/projects/{}/setup".format(w.x.id)
    for body in ({"pods": 5}, {"pods": [w.a.id], "mapping": ["x"]}):
        res = client.json.post(url, json.dumps({"cluster": w.cluster.id, **body}))
        assert res.status_code == 400


def test_pods_can_trade_names(w, client):
    client.login(w.dm)
    url = "/api/v1/kemudi-flow/clusters/{}".format(w.cluster.id)

    def names(a, b):
        return client.json.put(url, json.dumps({"pods": [{"id": w.a.id, "name": a},
                                                         {"id": w.b.id, "name": b}]}))

    assert names("Pod B", "Pod A").status_code == 200
    assert w.lane(w.x, w.a).name == "Pod B" and w.lane(w.y, w.b).name == "Pod A"
    f.SwimlaneFactory(project=w.x, name="Platform")
    res = names("Platform", "Pod A")
    assert res.status_code == 400 and w.x.name in str(res.data["pods"])
    assert w.lane(w.x, w.a).name == "Pod B"


def test_other_projects_are_left_alone(client):
    project = stock_project()
    lane = f.SwimlaneFactory(project=project)
    story(project, "In progress", lane)
    mine = story(project, "Ready", lane)
    assert patch(client, project.owner, mine,
                 status=status(project, "In progress").id).status_code == 200
    url = reverse("userstory-statuses-detail", kwargs={"pk": status(project, "Done").id})
    res = client.delete("{}?moveTo={}".format(url, status(project, "New").id))
    assert res.status_code == 204


def test_a_mapped_column_or_lane_cannot_be_deleted(w, client):
    client.login(w.x.owner)
    url = reverse("userstory-statuses-detail", kwargs={"pk": status(w.x, "Building").id})
    res = client.delete("{}?moveTo={}".format(url, status(w.x, "Ready").id))
    assert res.status_code == 400 and "pod workflow" in res.data["_error_message"]
    url = reverse("swimlanes-detail", kwargs={"pk": w.lane(w.x, w.a).id})
    res = client.delete("{}?moveTo={}".format(url, w.lane(w.x, w.b).id))
    assert res.status_code == 400


# --- one card, in one step -----------------------------------------------------------


def test_fields_are_merged_not_replaced(w, client):
    mine = story(w.x, "Intake")
    res = card(client, w.dev, mine, fields={"problem": "Rekap terlambat"})
    assert res.status_code == 200, res.data
    res = card(client, w.dm, mine, fields={"appetite": "M", "risk_tier": 2})
    assert res.data["fields"] == {"problem": "Rekap terlambat", "appetite": "M", "risk_tier": "2"}
    res = card(client, w.dm, mine, fields={"appetite": None})
    assert res.data["fields"] == {"problem": "Rekap terlambat", "risk_tier": "2"}
    assert card(client, w.dm, mine, fields={"appetite": "XL"}).status_code == 400
    assert card(client, w.dm, mine, fields={"received": "kemarin"}).status_code == 400
    assert card(client, w.dm, mine, fields={"nope": 1}).status_code == 400


def test_a_gate_moves_the_card_with_its_fields_and_one_history_row(w, client):
    mine = story(w.x, "Intake")
    res = card(client, w.dm, mine, stage="shaping", lane=w.a.id, from_stage="intake",
               fields={"appetite": "M", "g0_date": "2027-01-11"}, comment="G0: lulus")
    assert res.status_code == 200, res.data
    assert (res.data["stage"], res.data["lane"]) == ("shaping", w.a.id)
    assert res.data["first_stage"] == "intake" and not res.data["gap"]
    res = client.json.get("/api/v1/history/userstory/{}".format(mine.id))
    assert len(res.data) == 1 and res.data[0]["comment"] == "G0: lulus"
    assert {"status", "swimlane", "custom_attributes"} <= set(res.data[0]["values_diff"])


def test_a_refused_move_saves_nothing(w, client):
    story(w.x, "Shaping", w.lane(w.x, w.a))
    mine = story(w.x, "Intake")
    res = card(client, w.dm, mine, stage="shaping", lane=w.a.id, fields={"appetite": "M"})
    assert res.status_code == 409
    res = client.json.get(reverse("kemudi-flow-cards-detail", kwargs={"pk": mine.id}))
    assert res.data["fields"] == {} and res.data["stage"] == "intake"


def test_a_card_that_moved_meanwhile_is_not_moved_again(w, client):
    mine = story(w.x, "Building", w.lane(w.x, w.a))
    res = card(client, w.dm, mine, stage="shaping", lane=w.a.id, from_stage="intake")
    assert res.status_code == 409 and res.data["code"] == "moved"
    assert res.data["stage"] == "building"


def test_who_may_read_and_write(w, client):
    stranger = f.UserFactory()
    viewer = f.UserFactory()
    member(w.x, viewer, permissions=["view_project", "view_us"])
    mine = story(w.x, "Intake")
    url = reverse("kemudi-flow-projects-cards", kwargs={"pk": w.x.id})
    assert client.get(url).status_code == 401
    client.login(stranger)
    assert client.get(url).status_code == 404
    assert card(client, stranger, mine, comment="hi").status_code == 404
    client.login(viewer)
    assert client.get(url).status_code == 200
    assert card(client, viewer, mine, fields={"appetite": "S"}).status_code == 403
    assert client.json.post(reverse("kemudi-flow-projects-setup", kwargs={"pk": w.x.id}),
                            json.dumps({})).status_code == 403


# --- the bulk read -------------------------------------------------------------------


def test_the_history_is_read_for_every_card_at_once(w, client, django_assert_max_num_queries):
    """H1, and no query per card."""
    lane = w.lane(w.x, w.a)
    for _ in range(6):
        s = story(w.x, "Intake")
        for name in ("Shaping", "Ready"):
            UserStory.objects.filter(id=s.id).update(status=status(w.x, name), swimlane=lane)
            take_snapshot(UserStory.objects.get(id=s.id), user=w.dm)
    client.login(w.dm)
    with django_assert_max_num_queries(60):
        res = client.json.get(reverse("kemudi-flow-projects-cards", kwargs={"pk": w.x.id}))
    assert len(res.data["cards"]) == 6
    first = res.data["cards"][0]
    assert first["first_stage"] == "intake" and first["stage"] == "ready" and not first["gap"]
    assert [e["stage"] for e in first["log"]] == [["intake", "shaping"], ["shaping", "ready"]]
    assert first["log"][0]["lane"] == [None, w.a.id] and first["log"][0]["by"] == w.dm.id
    pod_a = next(p for p in res.data["load"]["pods"] if p["pod"] == w.a.id)
    assert pod_a["ready"]["count"] == 6 and pod_a["shaping"] == {
        "count": 0, "cards": [], "hidden": 0, "limit": 1}


def test_a_column_taiga_changed_without_history_is_a_gap(w, client):
    """H2: the cards of a deleted column move without a history row."""
    mine = story(w.x, "Intake")
    UserStory.objects.filter(id=mine.id).update(status=status(w.x, "Ready"))
    take_snapshot(UserStory.objects.get(id=mine.id), user=w.dm)
    UserStory.objects.filter(id=mine.id).update(status=status(w.x, "Building"))
    client.login(w.dm)
    res = client.json.get(reverse("kemudi-flow-cards-detail", kwargs={"pk": mine.id}))
    assert res.data["gap"] and res.data["stage"] == "building"


def test_the_config_says_who_i_am(w, client):
    Pod.objects.filter(id=w.a.id).update(pd_business=w.dev)
    client.login(w.dev)
    res = client.json.get(reverse("kemudi-flow-projects-detail", kwargs={"pk": w.x.id}))
    me = res.data["me"]
    assert me["pd_business"] == [w.a.id] and me["pods"] == [w.a.id]
    assert not me["admin"] and not me["delivery_manager"] and not me["may_override"]
    assert res.data["stages"]["review"] == status(w.x, "Waiting for review").id
    assert res.data["cluster"]["delivery_manager"]["username"] == "dm"
    w.x.us_statuses.filter(name="Building").update(name="Bangun")
    res = client.json.get(reverse("kemudi-flow-projects-detail", kwargs={"pk": w.x.id}))
    assert res.data["health"]["renamed_columns"] == [{"name": "Building", "now": "Bangun"}]


def test_cards_are_written_in_the_projects_language(w, client):
    client.login(w.x.owner)
    url = reverse("kemudi-flow-projects-detail", kwargs={"pk": w.x.id})
    assert client.json.put(url, json.dumps({"settings": {"lang": "fr"}})).status_code == 400
    res = client.json.put(url, json.dumps({"settings": {"lang": "id"}}))
    assert res.data["settings"]["lang"] == "id"
    held = story(w.x, "Building", w.lane(w.x, w.a))
    mine = story(w.x, "Ready", w.lane(w.x, w.a))
    move = {"status": status(w.x, "Building").id}
    res = patch(client, w.dm, mine, **move)
    assert "sudah punya 1 di Building + Waiting for review (batas 1): #{}".format(
        held.ref) in res.data["_error_message"]
    assert patch(client, w.dm, mine, kemudi_override="Demo tender", **move).status_code == 200
    res = client.json.get("/api/v1/history/userstory/{}".format(mine.id))
    assert "Batas dilewati dengan sengaja" in res.data[0]["comment"]
    assert "Alasan: Demo tender" in res.data[0]["comment"]


def test_a_public_project_has_readers_who_are_not_on_the_team(w, client):
    stranger = f.UserFactory()
    w.x.is_private = False
    w.x.public_permissions = w.x.anon_permissions = ["view_project", "view_us"]
    w.x.save()
    url = reverse("kemudi-flow-projects-detail", kwargs={"pk": w.x.id})
    client.login(stranger)
    assert client.json.get(url).data["me"]["member"] is False
    client.login(w.dev)
    assert client.json.get(url).data["me"]["member"] is True


# --- clusters ------------------------------------------------------------------------


def test_clusters_belong_to_their_delivery_manager(client):
    project = stock_project()
    admin, dm, stranger = project.owner, f.UserFactory(), f.UserFactory()
    client.login(admin)
    res = client.json.post(reverse("kemudi-flow-clusters-list"), json.dumps({
        "name": "Cluster 1", "delivery_manager": dm.id,
        "pods": [{"name": "Pod A", "pd_business": admin.id}, {"name": "Pod B"}]}))
    assert res.status_code == 201, res.data
    cid, pods = res.data["id"], res.data["pods"]
    assert [p["name"] for p in pods] == ["Pod A", "Pod B"]
    assert pods[0]["pd_business"]["id"] == admin.id
    res = client.json.post(reverse("kemudi-flow-projects-setup", kwargs={"pk": project.id}),
                           json.dumps({"cluster": cid, "pods": [pods[0]["id"]],
                                       "kind": "internal", "apply": True}))
    assert res.status_code == 200 and res.data["applied"], res.data
    url = reverse("kemudi-flow-clusters-detail", kwargs={"pk": cid})
    client.login(stranger)
    assert client.json.get(url).status_code == 404
    assert client.json.post(reverse("kemudi-flow-clusters-list"),
                            json.dumps({"name": "Mine"})).status_code == 403
    client.login(dm)
    body = {"pods": [{"id": pods[0]["id"], "name": "Pod Alfa", "limit_shaping": 2}]}
    res = client.json.put(url, json.dumps(body))
    assert res.status_code == 200, res.data
    assert [p["name"] for p in res.data["pods"]] == ["Pod Alfa"]
    assert project.swimlanes.filter(name="Pod Alfa").exists()
    story(project, "Intake", project.swimlanes.get(name="Pod Alfa"))
    res = client.json.put(url, json.dumps({"pods": [{"name": "Pod C"}]}))
    assert res.status_code == 400 and "still has 1 card" in res.data["pods"]


def test_an_admin_cannot_make_themselves_tech_anchor(w, client):
    boss = f.UserFactory()
    for p in (w.x, w.y):  # admin of every project, so they may edit the cluster
        member(p, boss, admin=True)
    url = reverse("kemudi-flow-clusters-detail", kwargs={"pk": w.cluster.id})
    client.login(boss)
    assert client.json.put(url, json.dumps({"expedite_limit": 2})).status_code == 200
    for role in ("tech_anchor", "delivery_manager"):
        assert client.json.put(url, json.dumps({role: boss.id})).status_code == 403
    # Sending the people back unchanged is fine: the form does.
    assert client.json.put(url, json.dumps({"delivery_manager": w.dm.id})).status_code == 200
    client.login(w.dm)
    assert client.json.put(url, json.dumps({"tech_anchor": boss.id})).status_code == 200
