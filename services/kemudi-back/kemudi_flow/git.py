# -*- coding: utf-8 -*-
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.
"""What commits and pull requests do to a bet's card.

Taiga applies ``TG-123 #slug`` from every commit of every push. Git hosts
send a commit again for each branch it reaches, so merging a pull request
pulled its card back to Waiting for review; and one unknown number answered
400 and dropped the rest of the push. On a pod project a commit acts once,
moves a card only forward into Building or Waiting for review, and a bad
reference is skipped. Pull requests move a card between those two columns
and leave their times for the scorecard: by what the request is now, once
for each change, because deliveries repeat and arrive out of order. None of
this refuses or lifts a limit: it already happened, so the card gets a line
instead.
"""

import logging
import re
from datetime import datetime, timezone as tz

from django.apps import apps
from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from taiga.projects.history.services import take_snapshot
from taiga.projects.notifications.services import send_notifications

from . import rules, words
from . import vocabulary as v
from .models import CommitSeen, PullRequest, StageMap
from .moves import stamp_build_start, system_user

log = logging.getLogger("kemudi_flow")

# The columns a commit or a pull request may take a card out of. A card that
# is with the client, live or not even shaped yet stays where it is.
FROM = ("ready", "building", "review")
PR_LINES = 400

_SLUG = re.compile(r"tg-(\d+) +#([-\w]+)", re.I)
_REF = re.compile(r"\btg-(\d+)\b", re.I)
_BRANCH = re.compile(
    r"^(?:refs/heads/)?(?:awak|feat|feature|fix|hotfix|chore|docs|test|refactor)/"
    r"(?:us-|tg-)?(\d+)(?:[-_/]|$)", re.I)


# --- finding the card ---------------------------------------------------------


def find_item(project, ref):
    """(the thing #ref names, the story it belongs to). A sub-task's number
    stands for its bet."""
    UserStory = apps.get_model("userstories", "UserStory")
    story = UserStory.objects.filter(project=project, ref=ref).first()
    if story is not None:
        return story, story
    Task = apps.get_model("tasks", "Task")
    task = Task.objects.select_related("user_story").filter(project=project, ref=ref).first()
    if task is not None:
        return task, task.user_story
    for app, name in (("issues", "Issue"), ("epics", "Epic")):
        item = apps.get_model(app, name).objects.filter(project=project, ref=ref).first()
        if item is not None:
            return item, None
    return None, None


def branch_ref(branch):
    """The card number in ``feat/123-name`` or ``awak/123-name``."""
    m = _BRANCH.match(branch or "")
    return int(m.group(1)) if m else None


def story_of(project, title="", branch="", body=""):
    """The bet a pull request is about: TG-n in its title, else its branch
    name, else TG-n in its text."""
    for ref in (_first_ref(title), branch_ref(branch), _first_ref(body)):
        if ref is not None:
            story = find_item(project, ref)[1]
            if story is not None:
                return story
    return None


def _first_ref(text):
    m = _REF.search(text or "")
    return int(m.group(1)) if m else None


# --- moving it ------------------------------------------------------------------


def _note(item, user, comment):
    history = take_snapshot(item, comment=comment, user=user)
    if history is not None and user is not None:
        send_notifications(item, history=history)


def _hold(project, fp, story_id):
    """The card as it is, kept still until this transaction ends: a gate that
    is being recorded must not be written over. The cluster first, then the
    card, like every other way to change one."""
    if fp is not None:
        rules.Flow(fp.cluster, project).lock()
    UserStory = apps.get_model("userstories", "UserStory")
    return (UserStory.objects.select_for_update(of=("self",)).select_related("project")
            .filter(id=story_id, project=project).first())


def stage_now(project, story):
    row = StageMap.objects.filter(project=project, status_id=story.status_id).first()
    return row.stage if row else None


def move(project, story, stage, user, comment, back=False):
    """Moves the card when a commit or pull request may, and says why not
    otherwise. Only a pull request moves one `back`."""
    fp = rules.flow_project(project.id)
    row = StageMap.objects.filter(project=project, stage=stage).first()
    story = _hold(project, fp, story.id) or story
    now = stage_now(project, story)
    late = now in FROM and not back and v.ORDER[stage] < v.ORDER[now]
    if (fp is None or row is None or now not in FROM or late
            or stage not in ("building", "review")):
        lang = words.lang_of(fp)
        where = v.STAGE[now].name if now else words.say(lang, "its_column")
        _note(story, user, "{}\n\n{}".format(comment, words.say(lang, "stays", where=where)))
        return False
    if now == stage:
        _note(story, user, comment)
        return False
    story.status_id = row.status_id
    story.kanban_order = type(story).NEW_KANBAN_ORDER()
    story.version += 1
    story.save()
    if stage == "building":
        stamp_build_start(story)
    flow = rules.Flow(fp.cluster, project)
    over = rules.over_limit(flow, flow.card(story.id, story.ref, story.subject, project.id,
                                            story.status_id, story.swimlane_id, story.tags))
    _note(story, user, "\n\n".join(filter(None, [comment, over])))
    return True


# --- commits --------------------------------------------------------------------


def _target(project, slug):
    """The stage a commit's #slug asks for: the project's column of that name,
    or the workflow's own slug when the column was renamed."""
    Status = apps.get_model("projects", "UserStoryStatus")
    status = Status.objects.filter(project=project, slug=slug).first()
    if status is not None:
        row = StageMap.objects.filter(status_id=status.id).first()
        if row is not None:
            return row.stage
    return v.COMMIT_SLUGS.get(slug)


def branch_of(payload):
    """(branch pushed to, the repo's default branch); None when the host does
    not say."""
    ref = payload.get("ref") or ""
    repo = payload.get("repository") or {}
    default = repo.get("default_branch") or (payload.get("project") or {}).get("default_branch")
    return (ref[len("refs/heads/"):] if ref.startswith("refs/heads/") else None), default


def _first_time(project, sha):
    if not sha:
        return True
    try:
        with transaction.atomic():
            CommitSeen.objects.create(project=project, sha=sha[:64])
        return True
    except IntegrityError:
        return False


def on_push(hook):
    """Replaces taiga.hooks BasePushEventHook.process_event on pod projects.
    ``hook`` is that object: its get_data(), texts and user lookup are used
    as they are."""
    if hook.ignore():
        return
    project = hook.project
    branch, default = branch_of(hook.payload)
    on_default = branch is not None and branch == default
    for commit in hook.get_data():
        try:
            with transaction.atomic():
                if _first_time(project, commit.get("commit_id")):
                    _commit(hook, project, commit, on_default)
        except Exception:
            # One bad commit must not lose the others of the push.
            log.exception("kemudi_flow: commit %s failed", commit.get("commit_id"))


def _commit(hook, project, commit, on_default):
    message = commit["commit_message"]
    user = hook.get_user(commit["user_id"], hook.platform_slug)
    asked = {}
    for m in _SLUG.finditer(message):
        asked.setdefault(int(m.group(1)), m.group(2).lower())
    for ref in dict.fromkeys(int(r) for r in _REF.findall(message)):
        item, story = find_item(project, ref)
        if item is None:
            continue
        mention = hook.generate_commit_reference_comment(
            type_name=item.__class__._meta.verbose_name, **commit)
        slug = asked.get(ref)
        # What reaches the default branch was moved on its own branch already;
        # a squash message only quotes the old line.
        if slug is None or on_default or story is None:
            _note(item, user, mention)
            continue
        stage = _target(project, slug)
        if stage is None:
            lang = words.lang_of(rules.flow_project(project.id))
            _note(item, user, "{}\n\n{}".format(mention, words.say(lang, "no_column", slug=slug)))
            continue
        if item is not story:
            _note(item, user, mention)
        move(project, story, stage, user, mention)


# --- pull and merge requests ------------------------------------------------------


def _when(value):
    """Git hosts send ISO 8601; GitLab also "2026-12-17 09:00:00 UTC"."""
    if not value:
        return None
    if isinstance(value, datetime):
        return value
    text = str(value).strip()
    d = parse_datetime(text.replace(" UTC", "+00:00").replace(" +", "+"))
    if d is None:
        return None
    return d if d.tzinfo else d.replace(tzinfo=tz.utc)


def _is_bot(user):
    name = str(user.get("login") or user.get("username") or "")
    return user.get("type") == "Bot" or name.endswith("[bot]") or name.endswith("-bot")


def github_pull(payload):
    """(event, the request as this app keeps it) from a GitHub pull_request or
    pull_request_review delivery. `state` is what the host says it is now,
    whatever the delivery is about."""
    pr = payload.get("pull_request") or {}
    repo = payload.get("repository") or {}
    author = pr.get("user") or {}
    data = {
        "repo": repo.get("full_name") or "", "number": pr.get("number"),
        "title": pr.get("title") or "", "url": pr.get("html_url") or "",
        "body": pr.get("body") or "",
        "branch": (pr.get("head") or {}).get("ref") or "",
        "base": (pr.get("base") or {}).get("ref") or "",
        "default": repo.get("default_branch"),
        "author": author.get("login") or "", "author_key": str(author.get("id") or ""),
        "author_is_bot": _is_bot(author), "draft": bool(pr.get("draft")),
        "state": "merged" if pr.get("merged") or pr.get("merged_at") else pr.get("state"),
        "opened_at": _when(pr.get("created_at")), "merged_at": _when(pr.get("merged_at")),
        "closed_at": _when(pr.get("closed_at")), "updated_at": _when(pr.get("updated_at")),
        "merged_by": (pr.get("merged_by") or {}).get("login") or "",
        "additions": pr.get("additions"), "deletions": pr.get("deletions"),
        "changed_files": pr.get("changed_files"),
    }
    action = payload.get("action")
    review = payload.get("review")
    if review is not None:
        who = review.get("user") or {}
        data.update(reviewer=who.get("login") or "", reviewer_key=str(who.get("id") or ""),
                    reviewer_is_bot=_is_bot(who), reviewed_at=_when(review.get("submitted_at")))
        return ("review" if action == "submitted" else None), data
    if action == "closed":
        return ("merged" if pr.get("merged") else "closed"), data
    return {"opened": "opened", "reopened": "opened", "ready_for_review": "ready",
            "converted_to_draft": "draft", "synchronize": "updated",
            "edited": "updated"}.get(action), data


def gitlab_pull(payload):
    """The same from a GitLab merge request event, or a comment on one."""
    note = payload.get("object_kind") == "note"
    mr = payload.get("merge_request") if note else payload.get("object_attributes")
    mr = mr or {}
    project = payload.get("project") or {}
    who = payload.get("user") or {}
    author_key = str(mr.get("author_id") or "")
    is_author = author_key and author_key == str(who.get("id") or "")
    data = {
        "repo": project.get("path_with_namespace") or "", "number": mr.get("iid"),
        "title": mr.get("title") or "", "url": mr.get("url") or "",
        "body": mr.get("description") or "", "branch": mr.get("source_branch") or "",
        "base": mr.get("target_branch") or "", "default": project.get("default_branch"),
        "author": (who.get("username") or "") if is_author else "", "author_key": author_key,
        "author_is_bot": is_author and _is_bot(who),
        "draft": bool(mr.get("draft", mr.get("work_in_progress"))),
        "state": {"opened": "open", "locked": "open"}.get(mr.get("state"), mr.get("state")),
        "opened_at": _when(mr.get("created_at")), "merged_at": _when(mr.get("merged_at")),
        "closed_at": None, "updated_at": _when(mr.get("updated_at")), "merged_by": "",
        "additions": mr.get("added_lines"), "deletions": mr.get("deleted_lines"),
        "changed_files": mr.get("file_count"),
    }
    reviewer = {"reviewer": who.get("username") or "", "reviewer_key": str(who.get("id") or ""),
                "reviewer_is_bot": _is_bot(who), "reviewed_at": data["updated_at"]}
    if note:
        attrs = payload.get("object_attributes") or {}
        data.update(reviewer, reviewed_at=_when(attrs.get("created_at")))
        return (None if attrs.get("system") else "review"), data
    action = mr.get("action")
    if action == "merge":
        data["merged_by"] = who.get("username") or ""
        data["merged_at"] = data["merged_at"] or data["updated_at"]
        return "merged", data
    if action == "close":
        data["closed_at"] = data["updated_at"]
        return "closed", data
    if action in ("approved", "approval"):
        data.update(reviewer)
        return "review", data
    changes = payload.get("changes") or {}
    draft = changes.get("draft") or changes.get("work_in_progress")
    if action == "update" and draft:
        return ("draft" if draft.get("current") else "ready"), data
    return {"open": "opened", "reopen": "opened", "update": "updated"}.get(action), data


_ONCE = ("opened_at", "merged_at", "merged_by")
_LATEST = ("title", "url", "branch", "base", "additions", "deletions", "changed_files")
# The deliveries that say a request changed state, and the state they mean
# when the host does not spell it out.
_STATE = {"opened": "open", "ready": "open", "draft": "open", "closed": "closed",
          "merged": "merged"}


def record(project, provider, event, data):
    """Stores what the host says the request is now; returns (it, what its
    card has to move for: "ready", "merged", "closed" or None). Deliveries
    repeat and arrive out of order: the times are set once, from the host's
    own clock, and an older delivery does not take back a newer one."""
    pr, _ = PullRequest.objects.select_for_update().get_or_create(
        project=project, provider=provider, repo=data["repo"], number=data["number"])
    at = data.get("updated_at") or timezone.now()
    newer = pr.updated_at is None or pr.opened_at is None or at >= pr.updated_at
    for f in _LATEST:
        if data.get(f) not in (None, "") and newer:
            setattr(pr, f, str(data[f])[:500] if isinstance(data[f], str) else data[f])
    for f in _ONCE:
        if data.get(f) and not getattr(pr, f):
            setattr(pr, f, data[f])
    if data.get("author") and not pr.author:
        pr.author, pr.author_is_bot = data["author"], bool(data["author_is_bot"])
    pr.author_key = pr.author_key or data.get("author_key") or ""
    state = data.get("state") or _STATE.get(event)
    if state == "merged":
        pr.state, pr.draft = "merged", False
        pr.merged_at = pr.merged_at or at
    elif newer and pr.state != "merged":
        pr.state, pr.draft = state or pr.state, bool(data["draft"])
        if state:
            pr.closed_at = (data.get("closed_at") or at) if state == "closed" else None
    if pr.ready_at is None and not pr.draft and event != "draft":
        # A request opened as a draft is ready when its draft mark goes.
        pr.ready_at = at if event == "ready" else pr.opened_at
    if event == "review" and _counts_as_review(pr, data):
        seen = data.get("reviewed_at") or at
        if pr.first_review_at is None or seen < pr.first_review_at:
            pr.first_review_at, pr.first_reviewer = seen, data["reviewer"]
    card = pr.story_id
    # Somebody puts the right number in the title later: then that is its card.
    if card is None or (newer and _first_ref(data["title"]) is not None):
        story = story_of(project, data["title"], data["branch"], data["body"])
        pr.story_id = story.id if story else card
    if card is not None and pr.story_id != card:
        pr.acted = ""
    pr.updated_at = max(filter(None, [pr.updated_at if not newer else None, at]))
    act = None
    # Not for an edit of a request from before the webhook, unless it now
    # names another card.
    if event in _STATE or card not in (None, pr.story_id):
        means = pr.state if pr.state != "open" else "draft" if pr.draft else "ready"
        if means != pr.acted:
            act, pr.acted = means if means != "draft" else None, means
    pr.save()
    return pr, act


def _counts_as_review(pr, data):
    """A person other than the author: the first pass by a bot says nothing
    about how long the pod waited for a human."""
    if data.get("reviewer_is_bot") or not data.get("reviewer"):
        return False
    key = data.get("reviewer_key")
    return not (key and key == pr.author_key) and data["reviewer"] != pr.author


@transaction.atomic
def on_pull(hook, provider, event, data):
    if event is None or not data.get("number"):
        return None
    project = hook.project
    fp = rules.flow_project(project.id)
    if fp is None:
        return None
    pr, act = record(project, provider, event, data)
    if act is None or pr.story_id is None:
        return pr
    story = _hold(project, fp, pr.story_id)
    if story is None:
        return pr
    user, lang = system_user(provider), words.lang_of(fp)
    link = "[{}{} {}]({})".format("!" if provider == "gitlab" else "#", pr.number,
                                  pr.title.replace("[", "(").replace("]", ")"), pr.url)
    to_default = data.get("default") is None or pr.base == data["default"]
    same_card = PullRequest.objects.filter(project=project, story_id=story.id).exclude(id=pr.id)
    others = same_card.filter(state="open", draft=False).exists()
    left = story.tasks.filter(status__is_closed=False).count()
    if act == "ready":
        if not to_default:
            return pr
        size = (pr.additions or 0) + (pr.deletions or 0)
        text = words.say(lang, "pr_ready", link=link)
        if size > PR_LINES:
            text += words.say(lang, "pr_large", size=size, limit=PR_LINES)
        _move_or_note(project, story, "review", user, text)
    elif act == "merged" and to_default:
        text = (words.say(lang, "pr_merged_by", link=link, who=pr.merged_by) if pr.merged_by
                else words.say(lang, "pr_merged", link=link))
        if not others:
            _settle(story)
        if not others and left:
            _move_or_note(project, story, "building", user,
                          text + words.say(lang, "tasks_left", n=left))
        else:
            _note(story, user, text)
    elif act == "closed":
        text = words.say(lang, "pr_closed", link=link)
        # A draft nobody needs, or one left over after the real one was
        # merged, is no reason to build again.
        done = same_card.filter(state="merged", base=pr.base).exists() and not left
        if to_default and not others and not done and stage_now(project, story) == "review":
            _move_or_note(project, story, "building", user, text)
        else:
            _note(story, user, text)
    return pr


def _settle(story):
    """Awak's card waited for this merge: its tag says so until then."""
    if v.AWAITING_MERGE_TAG in (story.tags or []):
        story.tags = [t for t in story.tags
                      if t not in (v.AWAITING_MERGE_TAG, v.MERGED_TAG)] + [v.MERGED_TAG]
        story.version += 1
        story.save()


def _move_or_note(project, story, stage, user, text):
    """A pull request moves a card only between Ready, Building and Waiting
    for review; elsewhere the line is enough."""
    if stage_now(project, story) in FROM:
        move(project, story, stage, user, text, back=True)
    else:
        _note(story, user, text)
