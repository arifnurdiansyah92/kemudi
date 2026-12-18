# -*- coding: utf-8 -*-
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.
"""What commits and pull requests do to a bet's card (kemudi_flow/git.py)."""

import hashlib
import hmac

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse

from kemudi_flow import git
from kemudi_flow.models import CommitSeen, PullRequest
from taiga.base.utils import json
from taiga.hooks.github.api import GitHubViewSet
from taiga.hooks.gitlab.api import GitLabViewSet
from taiga.projects.userstories.models import UserStory

from .. import factories as f
from .test_kemudi_flow import GITHUB_SIGNATURE, World, status, stock_project, story

pytestmark = pytest.mark.django_db


@pytest.fixture
def w():
    return World()


def system_user(platform):
    User = get_user_model()
    return (User.objects.filter(is_system=True, username__startswith=platform).first()
            or f.UserFactory(is_system=True, username="{}-system".format(platform)))


@pytest.fixture(autouse=True)
def hosts():
    system_user("github")
    system_user("gitlab")


def now(s):
    return UserStory.objects.get(id=s.id).status.name


# --- commits --------------------------------------------------------------------------


def push(project, *messages, branch="feat/123-x", shas=None, default="main"):
    from taiga.hooks.github import event_hooks

    payload = {"ref": "refs/heads/" + branch, "repository": {"default_branch": default},
               "sender": {"id": None, "login": "budi", "html_url": "http://x"},
               "commits": [{"id": (shas or {}).get(i, "{}-{}-{}".format(project.id, branch, i)),
                            "url": "http://x", "message": m}
                           for i, m in enumerate(messages)]}
    event_hooks.PushEventHook(project, payload).process_event()


def test_commits_move_a_card_forward_once(w):
    bet = story(w.x, "Building", w.lane(w.x, w.a))
    line = "TG-{} #waiting-for-review Validasi NIK".format(bet.ref)
    push(w.x, line, shas={0: "abc"})  # G1
    assert now(bet) == "Waiting for review"
    UserStory.objects.filter(id=bet.id).update(status=status(w.x, "Building"))
    push(w.x, line, shas={0: "abc"}, branch="main")  # G2: the same commit reaches main
    assert now(bet) == "Building" and CommitSeen.objects.count() == 1
    push(w.x, "Merge (#48)\n\n* " + line, branch="main", shas={0: "squash"})  # G3
    assert now(bet) == "Building"


def test_one_bad_reference_does_not_drop_the_push(w):
    """G4, G5, G6."""
    one = story(w.x, "Building", w.lane(w.x, w.a))
    two = story(w.x, "Building", w.lane(w.x, w.b))
    task = f.TaskFactory(project=w.x, user_story=two, milestone=None,
                         status=f.TaskStatusFactory(project=w.x))
    push(w.x, "TG-{} #waiting-for-review a".format(one.ref), "TG-999999 #building b",
         "TG-{} #waiting-for-review c".format(task.ref))
    assert now(one) == now(two) == "Waiting for review"
    push(w.x, "TG-{} #live d".format(one.ref), "TG-{} #nope e".format(one.ref),
         branch="feat/9-y")
    assert now(one) == "Waiting for review"


def test_a_commit_never_pulls_a_card_back_from_the_client(w, client):
    bet = story(w.x, "Waiting for client", w.lane(w.x, w.a))
    early = story(w.x, "Shaping", w.lane(w.x, w.a))
    push(w.x, "TG-{} #waiting-for-review x".format(bet.ref),
         "TG-{} #building x".format(early.ref))
    assert now(bet) == "Waiting for client" and now(early) == "Shaping"
    client.login(w.dm)
    res = client.json.get("/api/v1/history/userstory/{}".format(bet.id))
    assert "stays in Waiting for client" in res.data[0]["comment"]


def test_a_commit_over_the_limit_moves_and_says_so(w, client):
    story(w.x, "Building", w.lane(w.x, w.a))
    second = story(w.x, "Ready", w.lane(w.x, w.a))
    push(w.x, "TG-{} #building mulai".format(second.ref))
    assert now(second) == "Building"
    client.login(w.dm)
    res = client.json.get("/api/v1/history/userstory/{}".format(second.id))
    assert "Over the limit: Pod A now has 2 bets" in res.data[0]["comment"]


def test_a_renamed_column_keeps_its_commit_slug(w):
    bet = story(w.x, "Building", w.lane(w.x, w.a))
    s = status(w.x, "Waiting for review")
    s.name = "Review"
    s.save()
    push(w.x, "TG-{} #waiting-for-review x".format(bet.ref))
    assert now(bet) == "Review"


def test_stock_projects_keep_taigas_commit_behaviour():
    project = stock_project()
    s = story(project, "Done")
    push(project, "TG-{} #new x".format(s.ref), branch="main")
    assert now(s) == "New"
    deliver(project, pr("opened", ref=s.ref))
    assert now(s) == "New" and not PullRequest.objects.exists()


def test_branch_names():
    """B1."""
    assert git.branch_ref("awak/us-123") == 123
    assert git.branch_ref("awak/123-nama-pendek") == 123
    assert git.branch_ref("refs/heads/feat/7-x") == 7
    assert git.branch_ref("feat/nik-123") is None and git.branch_ref("main") is None


# --- pull requests ----------------------------------------------------------------------


def pr(action, *, number=48, draft=False, merged=False, base="main", at="2027-01-12T03:00:00Z",
       title="TG-{} Endpoint rekap", ref=1, review=None, **extra):
    body = {"number": number, "title": title.format(ref), "html_url": "http://x/48", "body": "",
            "draft": draft, "merged": merged, "head": {"ref": "feat/{}-x".format(ref)},
            "base": {"ref": base}, "user": {"login": "dimas", "id": 5},
            "created_at": "2027-01-11T02:00:00Z", "updated_at": at,
            "merged_at": at if merged else None, "closed_at": at if action == "closed" else None,
            "merged_by": {"login": "nadia"} if merged else None,
            "additions": 120, "deletions": 30, "changed_files": 5, **extra}
    out = {"action": action, "pull_request": body,
           "repository": {"full_name": "vendor/simpeg", "default_branch": "main"}}
    if review:
        out["review"] = review
    return out


def deliver(project, payload):
    event = "pull_request_review" if "review" in payload else "pull_request"
    GitHubViewSet.event_hook_classes[event](project, payload).process_event()


def test_a_pull_request_moves_its_card_and_leaves_its_times(w):
    """P1 and the moves of a normal request."""
    bet = story(w.x, "Building", w.lane(w.x, w.a))
    deliver(w.x, pr("opened", draft=True, ref=bet.ref, at="2027-01-11T02:00:00Z"))
    assert now(bet) == "Building"
    deliver(w.x, pr("ready_for_review", ref=bet.ref, at="2027-01-12T03:00:00Z"))
    assert now(bet) == "Waiting for review"
    bot = {"user": {"login": "reviewer[bot]", "id": 9, "type": "Bot"},
           "submitted_at": "2027-01-12T03:02:00Z"}
    human = {"user": {"login": "nadia", "id": 7}, "submitted_at": "2027-01-13T03:00:00Z"}
    own = {"user": {"login": "dimas", "id": 5}, "submitted_at": "2027-01-12T04:00:00Z"}
    for review in (bot, own, human):
        deliver(w.x, pr("submitted", ref=bet.ref, review=review))
    row = PullRequest.objects.get()
    assert row.story_id == bet.id and row.ready_at.isoformat() == "2027-01-12T03:00:00+00:00"
    assert row.first_review_at.isoformat() == "2027-01-13T03:00:00+00:00"
    assert row.first_reviewer == "nadia" and (row.additions, row.deletions) == (120, 30)
    for _ in range(2):  # hosts deliver again
        deliver(w.x, pr("closed", merged=True, ref=bet.ref, at="2027-01-13T05:00:00Z"))
    row.refresh_from_db()
    assert row.state == "merged" and row.merged_by == "nadia"
    assert now(bet) == "Waiting for review"  # the pod sends it to the client


def test_merging_one_of_several_goes_back_to_building(w):
    bet = story(w.x, "Building", w.lane(w.x, w.a))
    f.TaskFactory(project=w.x, user_story=bet, milestone=None,
                  status=f.TaskStatusFactory(project=w.x, is_closed=False))
    deliver(w.x, pr("opened", ref=bet.ref))
    deliver(w.x, pr("closed", merged=True, ref=bet.ref))
    assert now(bet) == "Building"


def test_awaks_waiting_tag_ends_with_the_last_merge(w):
    bet = story(w.x, "Waiting for review", w.lane(w.x, w.a))
    type(bet).objects.filter(id=bet.id).update(tags=["pajak", "awaiting-merge"])
    for number in (48, 49):
        deliver(w.x, pr("opened", ref=bet.ref, number=number))
    deliver(w.x, pr("closed", merged=True, ref=bet.ref, number=48))
    bet.refresh_from_db()
    assert bet.tags == ["pajak", "awaiting-merge"]
    deliver(w.x, pr("closed", merged=True, ref=bet.ref, number=49))
    bet.refresh_from_db()
    assert bet.tags == ["pajak", "merged"] and now(bet) == "Waiting for review"


def test_closing_without_a_merge_goes_back_to_building(w):
    bet = story(w.x, "Building", w.lane(w.x, w.a))
    deliver(w.x, pr("opened", ref=bet.ref))
    deliver(w.x, pr("opened", ref=bet.ref, number=49))
    deliver(w.x, pr("closed", ref=bet.ref))
    assert now(bet) == "Waiting for review"  # the other one is still open
    deliver(w.x, pr("closed", ref=bet.ref, number=49))
    assert now(bet) == "Building"


def test_a_merge_heard_before_its_review(w):
    """P2."""
    bet = story(w.x, "Waiting for review", w.lane(w.x, w.a))
    deliver(w.x, pr("closed", merged=True, ref=bet.ref, at="2027-01-13T05:00:00Z"))
    deliver(w.x, pr("submitted", ref=bet.ref, at="2027-01-13T04:00:00Z", review={
        "user": {"login": "nadia", "id": 7}, "submitted_at": "2027-01-13T04:00:00Z"}))
    row = PullRequest.objects.get()
    assert row.state == "merged" and row.first_review_at.hour == 4


def test_pull_requests_leave_cards_elsewhere_alone(w):
    bet = story(w.x, "Waiting for client", w.lane(w.x, w.a))
    deliver(w.x, pr("opened", ref=bet.ref))
    deliver(w.x, pr("closed", ref=bet.ref))
    assert now(bet) == "Waiting for client"
    other = story(w.x, "Building", w.lane(w.x, w.b))
    deliver(w.x, pr("opened", ref=other.ref, number=49, base="release"))
    assert now(other) == "Building"


def test_a_large_pull_request_is_called_out(w, client):
    bet = story(w.x, "Building", w.lane(w.x, w.a))
    deliver(w.x, pr("opened", ref=bet.ref, additions=900, deletions=20))
    client.login(w.dm)
    res = client.json.get("/api/v1/history/userstory/{}".format(bet.id))
    assert "920 lines, over the 400-line limit" in res.data[0]["comment"]


def test_gitlab_merge_requests(w):
    bet = story(w.x, "Building", w.lane(w.x, w.a))
    attrs = {"iid": 7, "title": "Rekap", "source_branch": "awak/{}-rekap".format(bet.ref),
             "target_branch": "main", "url": "http://x/7", "author_id": 5, "draft": False,
             "created_at": "2027-01-12 03:00:00 UTC", "updated_at": "2027-01-12 03:00:00 UTC",
             "action": "open"}
    base = {"object_kind": "merge_request", "user": {"id": 5, "username": "dimas"},
            "project": {"path_with_namespace": "vendor/simpeg", "default_branch": "main"}}
    hooks = GitLabViewSet.event_hook_classes
    hooks["merge_request"](w.x, {**base, "object_attributes": attrs}).process_event()
    assert now(bet) == "Waiting for review"
    note = {**base, "object_kind": "note", "user": {"id": 7, "username": "nadia"},
            "object_attributes": {"noteable_type": "MergeRequest", "note": "Tambah test",
                                  "created_at": "2027-01-12 06:00:00 UTC"},
            "merge_request": attrs}
    hooks["note"](w.x, note).process_event()
    row = PullRequest.objects.get()
    assert row.author == "dimas" and row.first_reviewer == "nadia"
    assert row.first_review_at.hour == 6 and row.ready_at.hour == 3
    merge = {**attrs, "action": "merge", "state": "merged",
             "updated_at": "2027-01-12 08:00:00 UTC"}
    hooks["merge_request"](w.x, {**base, "user": {"id": 7, "username": "nadia"},
                                 "object_attributes": merge}).process_event()
    row.refresh_from_db()
    assert row.state == "merged" and row.merged_by == "nadia" and row.merged_at.hour == 8


def test_a_rebase_does_not_pull_a_card_out_of_review(w):
    """The same commit has a new number after a force-push."""
    bet = story(w.x, "Ready", w.lane(w.x, w.a))
    line = "TG-{} #building mulai".format(bet.ref)
    push(w.x, line, shas={0: "aaa"})
    deliver(w.x, pr("opened", ref=bet.ref))
    push(w.x, line, shas={0: "bbb"})
    assert now(bet) == "Waiting for review"


def test_an_abandoned_draft_moves_nothing(w, client):
    bet = story(w.x, "Ready", w.lane(w.x, w.a))
    deliver(w.x, pr("opened", draft=True, ref=bet.ref))
    deliver(w.x, pr("closed", draft=True, ref=bet.ref))
    assert now(bet) == "Ready"
    client.login(w.dm)
    res = client.json.get(reverse("kemudi-flow-cards-detail", kwargs={"pk": bet.id}))
    assert "build_start" not in res.data["fields"]


def test_what_is_left_over_after_the_merge_moves_nothing(w):
    bet = story(w.x, "Building", w.lane(w.x, w.a))
    deliver(w.x, pr("opened", ref=bet.ref, number=48))
    deliver(w.x, pr("opened", ref=bet.ref, number=49, draft=True))
    deliver(w.x, pr("opened", ref=bet.ref, number=50, base="release"))
    deliver(w.x, pr("closed", merged=True, ref=bet.ref, number=48))
    deliver(w.x, pr("closed", ref=bet.ref, number=49, draft=True))
    deliver(w.x, pr("closed", ref=bet.ref, number=50, base="release"))
    assert now(bet) == "Waiting for review"


def test_an_old_delivery_takes_nothing_back(w):
    """Hosts deliver again on request, hours later."""
    bet = story(w.x, "Building", w.lane(w.x, w.a))
    opened = pr("opened", ref=bet.ref, at="2027-01-11T02:00:00Z")
    deliver(w.x, opened)
    deliver(w.x, pr("closed", ref=bet.ref, at="2027-01-12T02:00:00Z"))
    deliver(w.x, opened)
    row = PullRequest.objects.get()
    assert row.state == "closed" and row.closed_at.day == 12 and now(bet) == "Building"
    deliver(w.x, pr("reopened", ref=bet.ref, at="2027-01-13T02:00:00Z"))
    row.refresh_from_db()
    assert row.state == "open" and row.closed_at is None and now(bet) == "Waiting for review"


def test_a_request_from_before_the_webhook_is_what_the_host_says(w):
    """Its title is edited; it was merged long ago and holds nothing up."""
    bet = story(w.x, "Building", w.lane(w.x, w.a))
    UserStory.objects.filter(id=bet.id).update(tags=["awaiting-merge"])
    deliver(w.x, pr("edited", ref=bet.ref, number=40, merged=True, state="closed",
                    merged_at="2026-12-01T00:00:00Z"))
    assert PullRequest.objects.get().state == "merged" and now(bet) == "Building"
    deliver(w.x, pr("synchronize", ref=bet.ref, number=41, draft=True, state="open"))
    assert PullRequest.objects.get(number=41).ready_at is None
    deliver(w.x, pr("opened", ref=bet.ref, number=48))
    deliver(w.x, pr("closed", merged=True, ref=bet.ref, number=48))
    bet.refresh_from_db()
    assert bet.tags == ["merged"]


def test_the_right_card_in_the_title_later(w):
    wrong = story(w.x, "Building", w.lane(w.x, w.a))
    right = story(w.x, "Building", w.lane(w.x, w.b))
    deliver(w.x, pr("opened", ref=wrong.ref))
    deliver(w.x, pr("edited", ref=right.ref, at="2027-01-13T02:00:00Z"))
    assert PullRequest.objects.get().story_id == right.id and now(right) == "Waiting for review"


# --- signatures ---------------------------------------------------------------------------


def test_github_signatures(w, client, monkeypatch):
    monkeypatch.setattr(GitHubViewSet, "_validate_signature", GITHUB_SIGNATURE)
    f.ProjectModulesConfigFactory(project=w.x, config={"github": {"secret": "s3cret"}})
    url = "{}?project={}".format(reverse("github-hook-list"), w.x.id)
    body = json.dumps({"zen": "x"})

    def send(signature):
        return client.post(url, body, content_type="application/json",
                           HTTP_X_GITHUB_EVENT="ping", HTTP_X_HUB_SIGNATURE_256=signature)

    good = hmac.new(b"s3cret", body.encode(), hashlib.sha256).hexdigest()
    assert send("sha256=" + good).status_code == 204
    assert send("sha256=" + "0" * 64).status_code == 400
    # Taiga took a missing secret for an empty one, which anybody can sign with.
    f.ProjectModulesConfigFactory(project=w.y, config={"github": {}})
    url = "{}?project={}".format(reverse("github-hook-list"), w.y.id)
    empty = hmac.new(b"", body.encode(), hashlib.sha1).hexdigest()
    res = client.post(url, body, content_type="application/json", HTTP_X_GITHUB_EVENT="ping",
                      HTTP_X_HUB_SIGNATURE="sha1=" + empty)
    assert res.status_code == 400
