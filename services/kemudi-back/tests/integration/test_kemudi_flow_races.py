# -*- coding: utf-8 -*-
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.
"""Two people, or a person and the worker, at the same card at the same time.
Real transactions from two threads, so these run without the test's own."""

import threading
import time
from unittest import mock

import pytest
from django.db import connection, transaction
from django.test.client import Client
from django.urls import reverse

from kemudi_flow import git, moves, rules
from kemudi_flow.models import Pod
from taiga.base.utils import json
from taiga.events import middleware
from taiga.projects.history.models import HistoryEntry
from taiga.projects.userstories import services
from taiga.projects.userstories.models import UserStory

from .test_kemudi_flow import World, status, story

pytestmark = pytest.mark.django_db(transaction=True)
JSON = "application/json"


def client_for(user):
    client = Client(raise_request_exception=False)
    with mock.patch("django.contrib.auth.authenticate") as authenticate:
        user.backend = "django.contrib.auth.backends.ModelBackend"
        authenticate.return_value = user
        client.login()
    return client


def at_once(*calls):
    """The status codes of requests that start together."""
    out, barrier = {}, threading.Barrier(len(calls))

    def go(i, call):
        try:
            barrier.wait()
            out[i] = call().status_code
        finally:
            connection.close()

    threads = [threading.Thread(target=go, args=x) for x in enumerate(calls)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return [out[i] for i in range(len(calls))]


@pytest.fixture
def w():
    world = World()
    Pod.objects.update(limit_build=100, limit_shaping=100)
    return world


def flow(client, s, **data):
    return client.patch(reverse("kemudi-flow-cards-detail", kwargs={"pk": s.id}),
                        json.dumps(data), content_type=JSON)


def test_a_comment_does_not_undo_a_gate(w):
    """Taiga reads the card, waits for its turn and writes all of it back."""
    dev, dm = client_for(w.dev), client_for(w.dm)
    for _ in range(12):
        s = story(w.x, "Intake")
        body = json.dumps({"version": s.version, "comment": "halo", "subject": "Judul baru"})
        codes = at_once(
            lambda: flow(dm, s, stage="shaping", lane=w.a.id, tags_add=["g0"], comment="G0"),
            lambda: dev.patch(reverse("userstories-detail", kwargs={"pk": s.id}), body,
                              content_type=JSON))
        s = UserStory.objects.get(id=s.id)
        assert codes == [200, 200]
        assert (s.status.name, s.swimlane.name, s.tags) == ("Shaping", "Pod A", ["g0"])
        assert s.subject == "Judul baru"


def test_the_two_ways_to_change_a_card_wait_for_each_other(w):
    """In the same order, or the database ends one of them."""
    dev, dm = client_for(w.dev), client_for(w.dm)
    lane, columns = w.lane(w.x, w.a), [status(w.x, "Building"), status(w.x, "Ready")]
    s = story(w.x, "Ready", lane)

    def stock(i):
        return dev.patch(reverse("userstories-detail", kwargs={"pk": s.id}), json.dumps({
            "version": UserStory.objects.get(id=s.id).version, "status": columns[i % 2].id}),
            content_type=JSON)

    for i in range(20):
        codes = at_once(lambda: stock(i), lambda: flow(dm, s, fields={"clause": str(i)}))
        assert codes[1] == 200 and codes[0] in (200, 400)  # 400: Taiga's version check


def test_only_one_of_two_gets_the_last_place(w):
    Pod.objects.update(limit_build=1)
    dev, dm, lane = client_for(w.dev), client_for(w.dm), w.lane(w.x, w.a)
    for _ in range(5):
        UserStory.objects.filter(project=w.x).delete()
        one, two = story(w.x, "Ready", lane), story(w.x, "Ready", lane)
        assert sorted(at_once(lambda: flow(dev, one, stage="building"),
                              lambda: flow(dm, two, stage="building"))) == [200, 409]


def test_the_worker_looks_after_the_move_is_saved(w, settings, monkeypatch):
    """With Celery the history of a drag is written by another process, which
    found the card in its old column and recorded a move back."""
    settings.CELERY_ENABLED = True
    task, threads = services._async_tasks_after_kanban_order_change, []

    def worker(*args):
        def run():
            try:
                task(*args)
            finally:
                connection.close()

        threads.append(threading.Thread(target=run))
        threads[-1].start()

    # `delay` as Celery has it, below the wrapper that waits for the commit.
    hold = task.delay.__closure__
    send = next(c for c in hold if callable(c.cell_contents))
    monkeypatch.setattr(send, "cell_contents", worker)
    dev, lane = client_for(w.dev), w.lane(w.x, w.a)
    ready, building = status(w.x, "Ready"), status(w.x, "Building")
    for _ in range(8):
        s = story(w.x, "Ready", lane)
        res = dev.post(reverse("userstories-bulk-update-kanban-order"), json.dumps({
            "project_id": w.x.id, "status_id": building.id, "swimlane_id": lane.id,
            "bulk_userstories": [s.id]}), content_type=JSON)
        assert res.status_code == 200
        for t in threads:
            t.join()
        threads.clear()
        moves_ = [h.diff["status"] for h in HistoryEntry.objects.filter(
            key="userstories.userstory:{}".format(s.id)) if h.diff.get("status")]
        assert moves_ == [[ready.id, building.id]]


def test_a_pull_request_waits_for_a_gate(w):
    """The webhook reads the card after the gate that is being recorded."""
    s, entered = story(w.x, "Building", w.lane(w.x, w.a)), threading.Event()

    def hook():
        try:
            middleware._local.session_id = None  # a request has one
            entered.wait()
            with transaction.atomic():
                git.move(w.x, UserStory.objects.get(id=s.id), "review", w.dm, "PR")
        finally:
            connection.close()

    t = threading.Thread(target=hook)
    t.start()
    with transaction.atomic():
        rules.Flow(w.cluster, w.x).lock()
        entered.set()
        time.sleep(0.2)
        moves.change(w.x, s.id, w.dm, tags_add=["g1"], comment="G1")
    t.join()
    s = UserStory.objects.get(id=s.id)
    assert s.status.name == "Waiting for review" and s.tags == ["g1"]
