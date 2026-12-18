"""A project on the pod workflow (kemudi_flow): which column each Awak outcome
uses, and a person's commits on Awak's branch."""

import subprocess

import pytest

from kemudi_ai.awak import gitops
from kemudi_ai.awak.gitops import branch_for, ref_of
from kemudi_ai.awak.intake import StoryDraft, create_stories
from kemudi_ai.awak.stories import depends_line, format_description
from kemudi_ai.awak.taiga import TaigaError, board
from kemudi_ai.awak.worker import human_moved_after_block
from kemudi_ai.store import AwakJob, PodAsk, PodGate, now

from .awak_fakes import STATUSES, FakeAgent, FakeRunner, FakeTaiga, commit_file, git, real_runner
from .test_awak import DESC, host, job_of, make_worker, repo  # noqa: F401 (fixtures)

# kemudi_flow's stage -> status id; the names are what the board shows.
POD = {"intake": 11, "shaping": 12, "ready": 13, "building": 14, "review": 15,
       "client": 16, "live": 17, "reviewed": 18, "archived": 19}
NAMES = {11: "Intake", 12: "Shaping", 13: "Ready", 14: "Dikerjakan", 15: "Waiting for review",
         16: "Waiting for client", 17: "Live", 18: "Reviewed", 19: "Archived"}


class PodTaiga(FakeTaiga):
    kind = "internal"

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.pulls = {}
        self.fields = {}  # what a test changes on a card's bet fields

    def project(self, slug):
        slugs = {n.lower().replace(" ", "-"): i for i, n in NAMES.items()}
        return board(7, slug, slugs, dict(NAMES), {"stages": dict(POD), "kind": self.kind})

    def card(self, sid):
        st = self.stories_by_id[sid]
        return {"id": sid, "ref": st["ref"], "stage": self.column(sid), "lane": 1,
                "created": "2027-01-04T02:00:00Z", "log": [], "version": st["version"],
                "tags": sorted(self.tags(sid)), "pulls": self.pulls.get(sid, []),
                "fields": {"service_class": "Standard", "risk_tier": "2", "appetite": "M",
                           "data_class": "Internal", **self.fields.get(sid, {})}}

    def update_story(self, sid, **fields):
        comment = fields.get("comment")
        out = super().update_story(sid, **fields)
        if comment:
            self.said(sid, self.username, comment)
        return out

    def said(self, sid, user, text):
        self._log(sid, user, {})
        self.history_by_id[sid][-1]["comment"] = text

    def human_comment(self, sid, text):
        super().human_comment(sid, text)
        self.said(sid, "pm", text)

    def put(self, sid, ref, column, subject="Validasi NIK", desc=DESC, tags=("agent-ready",)):
        st = self.add(sid, ref, subject, desc, tags=tags)
        st["status"], st["assigned_to"] = POD[column], 42
        return st

    def column(self, sid):
        return next(k for k, v in POD.items() if v == self.stories_by_id[sid]["status"])

    def tags(self, sid):
        return {t[0] for t in self.stories_by_id[sid]["tags"]}

    def move(self, sid, column, user="pm"):
        st = self.stories_by_id[sid]
        self._log(sid, user, {"status": [st["status"], POD[column]]})
        st["status"], st["version"] = POD[column], st["version"] + 1


    def hand_over(self, sid, brief=""):
        """A person writes the brief, puts the card in Building and the tag on it."""
        if brief:
            self.human_comment(sid, brief)
        self.move(sid, "building")
        self.stories_by_id[sid]["tags"].append(["agent-ready", None])


class PodRunner(FakeRunner):
    """Commits with the real runner's operations."""

    def call(self, op, **payload):
        if op not in ("commit", "squash"):
            return super().call(op, **payload)
        self.calls.append(op)
        self.payloads.append((op, payload))
        mod = real_runner()
        mod.WORKSPACE = self.workspace
        return mod.OPS[op](payload)


HOST = "ai.kantor.example"


def pod(tmp_path, repo, qa=("pass",), agent=None, gates=("g0", "g1"),  # noqa: F811
        gates_replies=None, signoff="approved"):
    """Cards 1 and 2 stand in Building with their gates passed and the
    direction signed; the model host is the company's own account."""
    runner = PodRunner(tmp_path / "ws", qa=list(qa), gates=gates_replies)
    w, taiga, sessions = make_worker(tmp_path, repo, agent or FakeAgent(), runner, PodTaiga())
    w.s.ai_base_url, w.s.llm_routes = f"https://{HOST}/v1", '{"%s": "company"}' % HOST
    with sessions() as db:
        for sid in (1, 2):
            for g in gates:
                db.add(PodGate(project_id=7, project_slug="kemudi", story_id=sid, story_ref=sid,
                               gate=g, outcome="pass", decided_at=now()))
            if "g1" in gates:
                db.add(PodAsk(project_id=7, project_slug="kemudi", story_id=sid, story_ref=sid,
                              kind="g1", asked_at=now(), answer=signoff, answered_at=now()))
        db.commit()
    return w, taiga, sessions


def person(host, branch, name, start="main"):  # noqa: F811
    """A person commits `name` on `branch` of the remote."""
    d = host.parent / f"pd-{name.replace('/', '-')}"
    subprocess.run(["git", "clone", "-q", str(host), str(d)], check=True)
    git(d, "config", "user.email", "pd@a")
    git(d, "config", "user.name", "PD")
    git(d, "checkout", "-q", "-B", branch, f"origin/{start}")
    (d / name).parent.mkdir(parents=True, exist_ok=True)
    commit_file(d, name, "x\n")
    git(d, "push", "-q", "origin", branch)


def files(host, branch):  # noqa: F811
    return subprocess.run(["git", "ls-tree", "-r", "--name-only", branch], cwd=host,
                          capture_output=True, text=True).stdout.split()


def test_stock_board_is_untouched():
    p = board(7, "x", dict(STATUSES), {})
    assert p.statuses == STATUSES and not p.pod


def test_the_stage_map_decides_not_the_column_names():
    p = board(7, "x", {}, dict(NAMES), {"stages": dict(POD)})
    assert p.pod and p.status("in-progress") == 14 and p.name("in-progress") == "Dikerjakan"
    assert p.status("done") == 15 and p.status("new") == 11
    gone = {i: n for i, n in NAMES.items() if i != 15}
    with pytest.raises(TaigaError, match="no column for: review"):
        board(7, "x", {}, gone, {"stages": dict(POD)})


def test_ready_is_never_pulled_and_building_starts(tmp_path, repo):  # noqa: F811
    w, taiga, sessions = pod(tmp_path, repo)
    taiga.put(1, 12, "ready")
    assert not w.tick() and taiga.column(1) == "ready"
    taiga.move(1, "building")
    assert w.tick()
    assert taiga.column(1) == "review" and taiga.tags(1) == {"awaiting-merge"}
    assert taiga.stories_by_id[1]["assigned_to"] == 42
    assert job_of(sessions).branch == "awak/12-validasi-nik"


def test_untagged_building_card_is_a_persons(tmp_path, repo):  # noqa: F811
    w, taiga, _ = pod(tmp_path, repo)
    taiga.put(1, 12, "building", tags=())
    assert not w.tick()


def test_a_person_merges_on_the_git_host(tmp_path, repo, host):  # noqa: F811
    """Even with a merge mode from before the project moved to the pod
    workflow: without a pull request there is no CI and no review."""
    w, taiga, sessions = pod(tmp_path, repo)
    taiga.put(1, 12, "building")
    w.tick()
    assert job_of(sessions).merge_mode == "manual"
    ask_merge(sessions)
    w.tick()
    job = job_of(sessions)
    assert job.merge_state == "failed" and "pull request" in job.merge_error
    assert files(host, "main") == ["README.md"] and taiga.column(1) == "review"


def ask_merge(sessions, mode="approve"):
    from kemudi_ai.store import AwakProject

    with sessions() as db:
        j = db.query(AwakJob).one()
        j.merge_mode, j.merge_state = mode, "requested"
        db.get(AwakProject, "kemudi").merge_mode = mode
        db.commit()


def test_gives_up_in_building_and_clearing_blocked_resumes(tmp_path, repo):  # noqa: F811
    w, taiga, _ = pod(tmp_path, repo, qa=["fail"] * 3 + ["pass"])
    taiga.put(1, 12, "building")
    w.tick()
    st = taiga.stories_by_id[1]
    assert st["is_blocked"] and taiga.column(1) == "building" and st["assigned_to"] == 42
    assert "lepas tanda Terblokir" in taiga.texts(1)[-1]
    taiga.human_comment(1, "pakai warna merah")
    st["is_blocked"] = False
    assert w.tick() and taiga.column(1) == "review"
    assert "needs-human" not in taiga.tags(1)


@pytest.mark.parametrize("column,tags,pulls,starts", [
    ("review", ("awaiting-merge",), [], False),
    ("review", ("awaiting-merge",), ["merged"], True),  # merged on the Git host
    ("building", ("merged", "awaiting-merge"), ["merged", "open"], False),
    ("review", (), [], False),           # built by a person, not merged yet
    ("review", ("merged",), [], True),
    ("client", (), [], True),
    ("live", (), [], True),
    ("building", (), ["closed"], False),
])
def test_dependency_is_done_when_its_code_is_merged(tmp_path, repo, column, tags, pulls, starts):  # noqa: F811
    w, taiga, _ = pod(tmp_path, repo)
    taiga.put(1, 11, column, tags=tags)
    taiga.pulls[1] = [{"state": s} for s in pulls]
    taiga.put(2, 12, "building", desc=format_description(depends_line([11]), ["a", "b"]))
    assert w.tick() is starts


def test_intake_never_readies_a_card():
    taiga = PodTaiga()
    (c,) = create_stories(taiga, "x", [StoryDraft(subject="Rekap", criteria=["a"])], {"web"})
    assert not c["ready"] and taiga.column(c["id"]) == "intake"
    assert "agent-ready" not in taiga.tags(c["id"])


def test_a_persons_first_commit_is_kept(tmp_path, repo, host):  # noqa: F811
    """The acceptance test is committed before the build, on a
    branch the Product Developer named."""
    person(host, "awak/12-nik", "tests/acceptance/test_nik.py")
    person(host, "awak/12-nik-gagal-1", "old.txt")  # a kept copy of failed work
    person(host, "awak/123-lain", "other.txt")  # another card
    w, taiga, sessions = pod(tmp_path, repo)
    taiga.put(1, 12, "building")
    w.tick()
    assert taiga.column(1) == "review" and job_of(sessions).branch == "awak/12-nik"
    assert files(host, "awak/12-nik") == ["README.md", "feature1.txt",
                                          "tests/acceptance/test_nik.py"]


def test_two_branches_for_one_card_ask_a_person(tmp_path, repo, host):  # noqa: F811
    person(host, "awak/12-nik", "a.txt")
    person(host, "awak/12-validasi", "b.txt")
    w, taiga, _ = pod(tmp_path, repo)
    taiga.put(1, 12, "building")
    w.tick()
    assert taiga.stories_by_id[1]["is_blocked"] and not w.agent.calls
    assert "`awak/12-nik`, `awak/12-validasi`" in taiga.texts(1)[-1]


def test_a_review_fix_is_kept_by_rework(tmp_path, repo, host):  # noqa: F811
    w, taiga, _ = pod(tmp_path, repo, qa=["pass", "pass"])
    taiga.put(1, 12, "building")
    w.tick()
    person(host, "awak/12-validasi-nik", "fix.txt", start="awak/12-validasi-nik")
    taiga.hand_over(1)
    w.tick()
    assert {"fix.txt", "feature1.txt", "feature2.txt"} <= set(files(host, "awak/12-validasi-nik"))


def test_a_review_fix_stops_kemudis_own_merge(tmp_path, repo, host):  # noqa: F811
    """The stock board, where Kemudi still merges."""
    w, taiga, sessions = make_worker(tmp_path, repo, FakeAgent(),
                                     FakeRunner(tmp_path / "ws", qa=["pass"]))
    taiga.add(1, 12, "Badge", DESC)
    w.tick()
    person(host, "awak/us-12", "fix.txt", start="awak/us-12")
    ask_merge(sessions)
    w.tick()
    assert "belum diperiksa" in job_of(sessions).merge_error


def test_branch_names():
    assert branch_for(123, "Validasi NIK di form registrasi") == \
        "awak/123-validasi-nik-di-form-registrasi"
    assert branch_for(7, "日本語") == "awak/7-story" and branch_for(12) == "awak/us-12"
    assert [ref_of(b) for b in ("awak/us-12", "awak/123-a-b", "awak/212-gagal")] == [12, 123, 212]
    for bad in ("main", "awak/123", "awak/123-", "awak/123-A", "awak/1-a/../b", "awak/1-a\n",
                "awak/us-1-x", "awak/kemudi-access-check"):
        with pytest.raises(gitops.GitError):
            ref_of(bad)


def test_only_the_tag_starts_another_run(tmp_path, repo):  # noqa: F811
    """kemudi_flow puts a card back in Building when its pull request is closed,
    or merged with sub-tasks open, and people write hand-over notes there."""
    w, taiga, _ = pod(tmp_path, repo, qa=["pass", "pass"])
    taiga.put(1, 12, "building")
    w.tick()
    taiga.move(1, "building", user="gitlab-3f")
    taiga.human_comment(1, "Serah terima: PR #48 ditutup, besok lanjut.")
    n = len(w.agent.calls)
    assert not w.tick() and len(w.agent.calls) == n
    taiga.hand_over(1, "Tugas 2: endpoint rekap, R3 saja")
    taiga.comments_by_id[1].append({"user": {"username": "gitlab-3f"},
                                    "comment": "mentioned in the GitLab commit"})
    assert w.tick()
    task = [t for p, t in w.agent.calls if p == "awak.code"][-1]
    assert "Tugas 2" in task and "GitLab commit" not in task


def test_the_webhook_user_is_not_a_person():
    h = [{"created_at": "1", "user": {"username": "awak"}, "values_diff": {"is_blocked": [0, True]}},
         {"created_at": "2", "user": {"username": "gitlab-3f"}, "values_diff": {"status": [1, 2]}}]
    assert human_moved_after_block(h, {"awak"}) == ""


def test_a_push_during_the_run_is_never_overwritten(tmp_path, repo, host):  # noqa: F811
    def code(d, n):
        commit_file(d, "feature.txt", "x")
        person(host, "awak/12-validasi-nik", "theirs.txt")

    w, taiga, _ = pod(tmp_path, repo, agent=FakeAgent(code=code))
    taiga.put(1, 12, "building")
    w.tick()
    assert taiga.stories_by_id[1]["is_blocked"] and "tidak menimpanya" in taiga.texts(1)[-1]
    assert files(host, "awak/12-validasi-nik") == ["README.md", "theirs.txt"]


def test_another_projects_awak_branch_is_not_taken_over(tmp_path, repo, host):  # noqa: F811
    d = host.parent / "other"
    subprocess.run(["git", "clone", "-q", str(host), str(d)], check=True)
    git(d, "config", "user.email", gitops.AWAK_EMAIL)
    git(d, "config", "user.name", "Awak")
    git(d, "checkout", "-q", "-b", "awak/12-validasi-nik")
    commit_file(d, "other.txt", "x")
    git(d, "push", "-q", "origin", "awak/12-validasi-nik")
    w, taiga, _ = pod(tmp_path, repo)
    taiga.put(1, 12, "building")
    w.tick()
    assert taiga.stories_by_id[1]["is_blocked"] and not w.agent.calls
    assert "other.txt" in files(host, "awak/12-validasi-nik")


def test_a_branch_deleted_on_the_host_can_be_pushed_again(tmp_path, repo, host):  # noqa: F811
    w, taiga, _ = pod(tmp_path, repo, qa=["pass", "pass"])
    taiga.put(1, 12, "building")
    w.tick()
    git(host, "branch", "-D", "awak/12-validasi-nik")
    taiga.hand_over(1)
    w.tick()
    assert taiga.column(1) == "review"
    assert "feature2.txt" in files(host, "awak/12-validasi-nik")


def test_setup_during_a_run_does_not_skip_the_review(tmp_path, repo):  # noqa: F811
    """kemudi_flow's setup renames Done to Reviewed in place. A card finished
    by a job that started before it still goes to Waiting for review."""
    class Switching(FakeTaiga):
        flow = None

        def project(self, slug):
            names = {3: "Building", 4: "Waiting for review", 5: "Reviewed", 1: "Intake",
                     2: "Ready"} if self.flow else {v: k for k, v in STATUSES.items()}
            return board(7, slug, dict(STATUSES), names, self.flow)

    taiga = Switching()

    def code(d, n):
        commit_file(d, "f.txt", "x")
        taiga.flow = {"stages": {"intake": 1, "ready": 2, "building": 3, "review": 4,
                                 "reviewed": 5}}

    w, taiga, _ = make_worker(tmp_path, repo, FakeAgent(code=code),
                              FakeRunner(tmp_path / "ws", qa=["pass"]), taiga)
    taiga.add(1, 12, "Badge", DESC)
    w.tick()
    assert taiga.stories_by_id[1]["status"] == 4  # not 5, Reviewed
