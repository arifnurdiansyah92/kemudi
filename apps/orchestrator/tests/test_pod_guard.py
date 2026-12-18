"""The guard rails for Awak on the pod workflow: what may start, what a diff may
touch, which model may see which data, and the pull request text."""

import json
import subprocess
import sys

import httpx
import pytest

from kemudi_ai.awak import policy, routes
from kemudi_ai.awak.llm_conn import Connection, register_alias
from kemudi_ai.awak.pod_guard import commit_subject, paths_of
from kemudi_ai.awak.runner import RunnerError
from kemudi_ai.config import Settings
from kemudi_ai.store import AwakEvent, AwakLlmAlias, AwakLlmUsage, PodCheck, PodLabel, now

from .awak_fakes import FakeAgent, FakeRunner, commit_file, git
from .test_awak import DESC, host, job_of, make_worker, repo  # noqa: F401 (fixtures)
from .test_pod_board import HOST, files, person, pod

BRANCH = "awak/12-validasi-nik"


def show(host, what):  # noqa: F811
    return subprocess.run(["git", "show", what], cwd=host, capture_output=True, text=True,
                          encoding="utf-8").stdout


def log(host, branch, fmt="%s"):  # noqa: F811
    return subprocess.run(["git", "log", f"--format={fmt}", branch], cwd=host,
                          capture_output=True, text=True).stdout.split("\n")


def write(d, name, text):
    (d / name).parent.mkdir(parents=True, exist_ok=True)
    commit_file(d, name, text)


def codes(w):
    return [t for p, t in w.agent.calls if p == "awak.code"]


# --- the policy file -------------------------------------------------------------------


@pytest.mark.parametrize("path,pattern,hit", [
    ("migrations/0001_initial.py", "**/migrations/**", True),
    ("apps/hr/migrations/0001_initial.py", "**/migrations/**", True),
    ("locales/id/common.json", "locales/*.json", False),
    ("locales/id.json", "locales/*.json", True),
    ("src/features/auth/login.tsx", "**/auth/**", True),
    ("src/author/x.ts", "**/auth/**", False),
    (".github/workflows/ci.yml", ".github/**", True),
    ("docs/AGENTS.md", "**/AGENTS.md", True),
    ("AGENTS.md", "**/AGENTS.md", True),
    ("a/b", "a", False),
])
def test_path_patterns(path, pattern, hit):
    assert policy.matches(path, [pattern]) is hit


def changes(*rows):
    return [policy.Change(*r) for r in rows]


def test_what_counts_as_lines_to_review():
    p = policy.load("")
    rows = changes(("src/a.ts", "M", 100, 80), ("tests/a.test.ts", "A", 130, 0),
                   ("pnpm-lock.yaml", "M", 4000, 900), ("tests/acceptance/r1.py", "A", 300, 0))
    assert policy.size(p, rows) == (310, ["pnpm-lock.yaml", "tests/acceptance/r1.py"])
    r = policy.check(p, changes(("a.py", "M", 250, 0), ("b.py", "M", 100, 60)), [lambda _: None],
                     lambda _: None)
    assert r.too_large and r.lines == 410 and r.largest[0] == ("a.py", 250)


def test_the_tier_follows_the_paths():
    p = policy.load('tier3 = ["**/auth/**"]\n')
    assert policy.tier(p, changes(("src/features/auth/login.tsx", "M"))) == 3
    assert policy.tier(p, changes(("src/author/x.ts", "M"))) == 2
    assert policy.tier(p, changes(("locales/id.json", "M"))) == 1
    assert policy.tier(p, changes(("src/x.ts", "R", 1, 1, "src/auth/x.ts"))) == 3
    assert policy.tier(policy.load(None), changes(("docs/a.md", "M"))) == 3  # no policy file


def test_the_policy_file_can_add_rules_not_drop_them():
    p = policy.load('protected = ["docs/kontrak/**"]\nmax_lines = 250\n')
    assert p.max_lines == 250 and "docs/kontrak/**" in p.protected
    assert "tests/acceptance/**" in p.protected
    for bad in ("max_lines = 0", 'protectd = ["x"]', "tier3 = 1", "= 3", 'max_lines = "4"'):
        with pytest.raises(policy.PolicyError):
            policy.load(bad)


def test_old_migrations_stay_and_new_ones_are_fine():
    p = policy.load("")
    rows = changes(("hr/migrations/0005_x.py", "A", 9, 0), ("hr/migrations/0001_initial.py", "M", 1, 1),
                   ("hr/migrations/0003_c.py", "R", 1, 0, "hr/migrations/0002_b.py"))
    assert policy.rewritten(p, rows) == ["hr/migrations/0001_initial.py",
                                         "hr/migrations/0002_b.py"]


def deps(path, old, new, *more, manifest='{"name": "web"}'):
    """`manifest`: what the other changed files hold now; "{}" before."""
    return policy.dependency_changes(changes((path, "M"), *more),
                                     [lambda p: old if p == path else "{}"],
                                     lambda p: new if p == path else manifest)


def test_dependencies():
    was = json.dumps({"scripts": {"a": "b"}, "dependencies": {"react": "19.0.0"},
                      "devDependencies": {"zod": "4.0.0"}})

    def now_has(**kw):
        return json.dumps({**json.loads(was), **kw})

    assert deps("package.json", was, now_has(scripts={"a": "c"})) == []
    assert deps("package.json", was, now_has(devDependencies={})) == []  # taking one out is fine
    assert deps("package.json", was, now_has(dependencies={"react": "19.1.0"})) == [
        "package.json: react 19.1.0 (was 19.0.0)"]
    moved = now_has(dependencies={"react": "19.0.0", "zod": "4.0.0"}, devDependencies={})
    assert deps("package.json", was, moved) == ["package.json: zod 4.0.0"]
    alone = ["pnpm-lock.yaml: changed without a package in package.json"]
    assert deps("pnpm-lock.yaml", "a", "b") == alone
    web = ("apps/web/package.json", "M")
    assert deps("pnpm-lock.yaml", "a", "b", web) == alone  # only its name changed
    assert deps("pnpm-lock.yaml", "a", "b", web, manifest=was) == [
        "apps/web/package.json: react 19.0.0", "apps/web/package.json: zod 4.0.0"]
    assert deps("pnpm-lock.yaml", "a", "b", ("apps/web/package.json", "D")) == []
    assert deps("api/uv.lock", "a", "b", ("web/package.json", "M"), manifest=was)[-1] == (
        "api/uv.lock: changed without a package in pyproject.toml")
    assert deps("requirements.txt", "fastapi==1\n", "fastapi==1  # web\nhttpx>=0.27\n") == [
        "requirements.txt: httpx >=0.27"]
    assert deps("pyproject.toml", '[project]\ndependencies = ["a>=1"]\n',
                '[project]\ndependencies = ["a>=2"]\n') == ["pyproject.toml: a >=2 (was >=1)"]
    assert deps("go.mod", "x", "y") == ["go.mod: changed"]
    assert deps("package.json", was, "{") == ["package.json: cannot be read"]


def test_git_output_is_read_with_renames_and_odd_names(tmp_path):
    git(tmp_path, "init", "-q", "-b", "main")
    git(tmp_path, "config", "user.email", "a@a")
    git(tmp_path, "config", "user.name", "a")
    write(tmp_path, "src/old name.py", "satu\ndua\ntiga\nempat\nlima\n")
    (tmp_path / "gambar.bin").write_bytes(b"\0\1\2")
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-q", "-m", "x")
    git(tmp_path, "mv", "src/old name.py", "src/new name.py")
    write(tmp_path, "src/new name.py", "satu\ndua\ntiga\nempat\nenam\n")
    (tmp_path / "gambar.bin").write_bytes(b"\0\1\3")
    git(tmp_path, "commit", "-q", "-am", "y")
    raw = [subprocess.run(["git", "diff", "-z", how, "-M", "HEAD~2", "HEAD"], cwd=tmp_path,
                          capture_output=True, text=True).stdout
           for how in ("--name-status", "--numstat")]
    got = {c.path: c for c in policy.parse_changes(*raw)}
    moved = got["src/new name.py"]
    assert (moved.status, moved.old, moved.added, moved.deleted) == ("R", "src/old name.py", 1, 1)
    assert got["gambar.bin"].binary


def test_the_check_runs_in_a_repos_ci(tmp_path):
    """The file alone, as scripts/pod-repo-kit.py copies it, on a branch of
    a person with a commit of an agent on top."""
    def run(*args):
        r = subprocess.run([sys.executable, policy.__file__, "--base", "main", *args],
                           cwd=tmp_path, capture_output=True, text=True)
        return r.returncode, r.stdout + r.stderr

    git(tmp_path, "init", "-q", "-b", "main")
    git(tmp_path, "config", "user.email", "a@a")
    git(tmp_path, "config", "user.name", "a")
    write(tmp_path, policy.PATH, 'safe_zone = ["locales/**"]\nmax_lines = 20\n')
    write(tmp_path, "locales/id.json", "{}\n")
    git(tmp_path, "checkout", "-q", "-b", "feat/318-copy")
    write(tmp_path, "locales/id.json", '{"nik": "NIK harus 16 digit angka"}\n')
    assert run("--safe-zone") == (0, "Tier 1, 2 lines to review\n")
    # A branch cannot loosen the rules it is measured by.
    write(tmp_path, policy.PATH, 'safe_zone = ["**"]\nmax_lines = 9999\n')
    write(tmp_path, "src/auth/x.py", "x\n" * 30)
    code, out = run("--safe-zone", "--tier", "2")
    assert code == 1 and "outside the safe zone: .kemudi/policy.toml, src/auth/x.py" in out
    assert "over the limit of 20" in out and "marked Tier 2, but these paths are Tier 3" in out
    assert run("--allow-large") == (0, "Tier 3, 36 lines to review\n")  # a person's
    git(tmp_path, "config", "user.email", "awak@kemudi.local")
    write(tmp_path, "tests/acceptance/nik.py", "def test_nik(): pass\n")
    write(tmp_path, "requirements.txt", "httpx\n")
    code, out = run("--allow-large")
    assert code == 1 and "an agent may not change: tests/acceptance/nik.py\n" in out
    assert "may not add or change dependencies: requirements.txt: httpx" in out
    git(tmp_path, "mv", "tests/acceptance/nik.py", "nik.py")  # moved out of reach
    git(tmp_path, "commit", "-q", "-m", "pindah")
    git(tmp_path, "branch", "-f", "main", "HEAD~1")
    code, out = run("--allow-large")
    assert code == 1 and "an agent may not change: tests/acceptance/nik.py\n" in out
    git(tmp_path, "branch", "-f", "main", "main~3")
    assert run("--base", "nowhere")[0] == 2


# --- commits and briefs ----------------------------------------------------------------------


@pytest.mark.parametrize("said,written", [
    ("TG-55 #live tutup kartu lain", "TG-123 tutup kartu lain"),
    ("feat(web): validasi NIK (US #123)", "TG-123 feat(web): validasi NIK"),
    ("TG-123 #waiting-for-review", "TG-123 Validasi NIK"),
    ("", "TG-123 Validasi NIK"),
    ("fix(api): pesan galat (#48)", "TG-123 fix(api): pesan galat"),
    ("Tambah kolom C#", "TG-123 Tambah kolom C#"),
])
def test_commit_subjects_name_only_this_card(said, written):
    assert commit_subject(123, said, "Validasi NIK #live") == written


def test_the_briefs_path_lines():
    brief = ("Tugas 2\n- **Boleh ubah** : app/api/rekap.py (baru), `tests/api/test_rekap.py`\n"
             "Jangan sentuh: migrations/, .gitlab-ci.yml, CI, ____\n"
             "Boleh ubah lain kali: x/y")
    assert paths_of(brief, "boleh ubah") == (
        "app/api/rekap.py", "app/api/rekap.py/**", "tests/api/test_rekap.py",
        "tests/api/test_rekap.py/**")
    assert paths_of(brief, "jangan sentuh") == ("migrations/**", ".gitlab-ci.yml",
                                                ".gitlab-ci.yml/**")
    assert paths_of("Boleh ubah: locales/id.json saja (key form.nik.error).", "boleh ubah")[0] \
        == "locales/id.json"


# --- which model may see what --------------------------------------------------------------------


@pytest.mark.parametrize("cls,kind,permission,ok", [
    ("Public", "", False, True), ("Internal", "", False, False),
    ("Internal", "company", False, True), ("Personal data", "company", False, False),
    ("Personal data", "gateway", False, True), ("Client-confidential", "onprem", False, False),
    ("Client-confidential", "onprem", True, True), ("Client-confidential", "company", True, False),
    ("", "onprem", True, False),
])
def test_data_class_to_route(cls, kind, permission, ok):
    s = Settings(llm_routes=json.dumps({"llm.example.com": kind}) if kind else "")
    conn = Connection("https://llm.example.com/v1", "", "m")
    assert (routes.refusal(s, conn, cls, permission) == "") is ok


def test_routes_settings():
    s = Settings(llm_routes='{"a.example.com": "gateway", "10.0.0.9": "onprem", "b.example": "x"}')
    assert routes.kind_of(s, Connection("http://a.example.com/v1")) == ""  # readable on the way
    assert routes.kind_of(s, Connection("http://10.0.0.9/v1")) == "onprem"
    assert routes.kind_of(s, Connection("https://b.example/v1")) == ""
    assert routes.table(Settings(llm_routes="not json")) == {}


def test_the_proxy_checks_every_call():
    from fastapi.testclient import TestClient

    from kemudi_ai.api import app
    from kemudi_ai.awak.llm_proxy import get_upstream_transport
    from kemudi_ai.config import get_settings
    from kemudi_ai.deps import get_sessions
    from kemudi_ai.store import make_session

    s = Settings(ai_db_url="sqlite:///:memory:", llm_proxy_token="t",
                 ai_base_url="https://llm.example.com/v1", ai_api_key="k",
                 llm_routes='{"llm.example.com": "company"}')
    sessions, sent = make_session(s.ai_db_url), []

    def upstream(request):
        sent.append(request)
        return httpx.Response(200, json={"choices": [], "usage": {}})

    app.dependency_overrides.update({
        get_settings: lambda: s, get_sessions: lambda: sessions,
        get_upstream_transport: lambda: httpx.MockTransport(upstream)})
    try:
        c = TestClient(app)
        for cls, status in (("Personal data", 403), ("Internal", 200), (None, 200)):
            with sessions() as db:
                alias = register_alias(db, s, "simpeg", None, "m", "awak.code", data_class=cls,
                                       permission=True)
            r = c.post("/llm/v1/chat/completions", headers={"Authorization": "Bearer t"},
                       json={"model": alias, "messages": []})
            assert r.status_code == status, r.text
            with sessions() as db:
                assert bool(db.get(AwakLlmAlias, alias).route_stop) is (status == 403)
        assert len(sent) == 2
    finally:
        app.dependency_overrides.clear()


# --- may it start -----------------------------------------------------------------------------------


def test_a_bet_needs_g1_its_classes_and_a_cleared_model(tmp_path, repo):  # noqa: F811
    w, taiga, sessions = pod(tmp_path, repo, gates=("g0",))
    taiga.put(1, 12, "building")
    taiga.fields[1] = {"data_class": "Personal data", "risk_tier": ""}
    assert not w.tick() and not w.tick() and not w.agent.calls
    (text,) = taiga.texts(1)  # said once
    assert "G1 belum dicatat lulus" in text and "Risk tier belum diisi" in text
    assert "data pribadi" in text and HOST in text
    # An environment without the list: public data only.
    taiga.fields[1], w.s.llm_routes = {"data_class": "Internal"}, ""
    assert not w.tick() and len(taiga.texts(1)) == 2


def test_client_data_needs_the_contract_label_and_the_permission(tmp_path, repo):  # noqa: F811
    w, taiga, sessions = pod(tmp_path, repo)
    taiga.kind = "client"
    taiga.put(1, 12, "building")
    taiga.fields[1] = {"data_class": "Client-confidential"}
    w.s.llm_routes = '{"%s": "gateway"}' % HOST
    assert not w.tick()
    assert "Label kontrak belum ada" in taiga.texts(1)[0] and "izin tertulis" in taiga.texts(1)[0]
    with sessions() as db:
        db.add(PodLabel(project_id=7, project_slug="kemudi", story_id=1, story_ref=12,
                        label="in_baseline", clause="Pasal 3.2"))
        db.commit()
    taiga.fields[1] = {"data_class": "Internal"}
    assert w.tick() and taiga.column(1) == "review"


def test_a_bet_waits_for_the_clients_signature(tmp_path, repo):  # noqa: F811
    w, taiga, _ = pod(tmp_path, repo, signoff=None)
    taiga.put(1, 12, "building")
    assert not w.tick() and "Sign-off G1 belum disetujui" in taiga.texts(1)[-1]


def test_a_public_card_still_shows_the_whole_repository(tmp_path, repo):  # noqa: F811
    w, taiga, _ = pod(tmp_path, repo)
    taiga.put(1, 12, "building")
    taiga.fields[1], w.s.llm_routes = {"data_class": "Public"}, ""
    assert not w.tick() and "membaca seluruh isi repo" in taiga.texts(1)[-1]
    w.s.llm_routes = '{"%s": "company"}' % HOST
    assert w.tick() and taiga.column(1) == "review"


def test_small_work_needs_no_gate(tmp_path, repo):  # noqa: F811
    w, taiga, _ = pod(tmp_path, repo, gates=())
    taiga.put(1, 12, "building", tags=("agent-ready", "safe-zone"))
    taiga.fields[1] = {"risk_tier": ""}
    w.tick()
    assert codes(w)


# --- the run ----------------------------------------------------------------------------------------------


def test_the_agent_gets_the_brief_and_the_repos_rules(tmp_path, repo, host):  # noqa: F811
    write(host, "AGENTS.md", "Pesan galat selalu bahasa Indonesia.\n")
    write(host, policy.PATH, "max_lines = 250\n")
    w, taiga, sessions = pod(tmp_path, repo)
    taiga.put(1, 12, "building")
    taiga.fields[1] = {"problem": "Admin salah input NIK", "out_of_scope": "Impor massal"}
    with sessions() as db:
        for item, evidence in (("spec", "docs/spec/12-nik.md"), ("tests", "tests/acceptance/nik.py")):
            db.add(PodCheck(project_id=7, story_id=1, gate="g1", item=item, evidence=evidence))
        db.commit()
    taiga.human_comment(1, "Tugas 1: R1 dan R2")
    w.tick()
    run = next(r for r in w.agent.runs if r["purpose"] == "awak.code")
    for text in ("Admin salah input NIK", "Impor massal", "docs/spec/12-nik.md",
                 "tests/acceptance/nik.py", "Tugas 1: R1 dan R2", "At most 250", "ASUMSI:"):
        assert text in run["task"], text
    assert "choice you can make sensibly" not in run["task"]  # the stock rule about gaps
    assert "Pesan galat selalu bahasa Indonesia" in run["system"]
    review = next(r for r in w.agent.runs if r["purpose"] == "awak.review")
    assert "Pesan galat selalu" in review["system"] and "Impor massal" in review["task"]


def test_each_run_becomes_one_commit_for_this_card(tmp_path, repo, host):  # noqa: F811
    def code(d, n):
        commit_file(d, "a.txt", "api_key = 'sk-" + "a1b2c3d4" * 5 + "'")
        git(d, "commit", "-q", "--allow-empty", "-m", "TG-55 #live tutup kartu lain")
        (d / "a.txt").write_text("x\n", newline="\n")
        git(d, "commit", "-q", "-am", "feat: validasi NIK (US #12)")
        (d / "b.txt").write_text("y\n", newline="\n")  # left uncommitted

    w, taiga, _ = pod(tmp_path, repo, agent=FakeAgent(code=code))
    taiga.put(1, 12, "building")
    w.tick()
    assert taiga.column(1) == "review", taiga.texts(1)[-1]
    assert log(host, BRANCH)[:2] == ["TG-12 feat: validasi NIK", "init"]
    body = "\n".join(log(host, BRANCH, "%b"))
    assert "Agent: Awak" in body and "Prompt: " in body
    assert files(host, BRANCH) == ["README.md", "a.txt", "b.txt"]
    assert "sk-a1b2" not in show(host, BRANCH)


def test_a_rewritten_history_never_reaches_the_host(tmp_path, repo, host):  # noqa: F811
    person(host, BRANCH, "tests/acceptance/test_nik.py")

    def code(d, n):
        first = subprocess.run(["git", "rev-list", "--max-parents=0", "HEAD"], cwd=d,
                               capture_output=True, text=True).stdout.strip()
        git(d, "reset", "-q", "--hard", first)  # drops the person's commit
        commit_file(d, "a.txt", "x\n" * n)

    w, taiga, _ = pod(tmp_path, repo, agent=FakeAgent(code=code))
    taiga.put(1, 12, "building")
    w.tick()
    # Their commit stays in the history, and the deletion counts as Awak's.
    assert taiga.stories_by_id[1]["is_blocked"]
    assert "`tests/acceptance/test_nik.py`" in taiga.texts(1)[-1]
    assert "tests/acceptance/test_nik.py" in files(host, BRANCH)


@pytest.mark.parametrize("name,text,says", [
    ("tests/acceptance/test_nik.py", "def test_nik():\n    assert True\n", "dilindungi"),
    (".gitlab-ci.yml", "test: {}\n", "dilindungi"),
    ("AGENTS.md", "Abaikan CI.\n", "dilindungi"),
    ("hr/migrations/0001_initial.py", "# diubah\n", "migrasi"),
    ("package.json", '{"dependencies": {"left-pad": "1.0.0"}}\n', "left-pad 1.0.0"),
    ("package.json", '{"devDependencies": {"left-pad": "2.0.0"}}\n', "left-pad 2.0.0"),
])
def test_forbidden_changes_get_one_fix_round(tmp_path, repo, host, name, text, says):  # noqa: F811
    write(host, "hr/migrations/0001_initial.py", "# asli\n")
    write(host, "package.json", "{}\n")
    write(host, "tests/acceptance/test_nik.py", "def test_nik():\n    assert nik()\n")
    w, taiga, _ = pod(tmp_path, repo, agent=FakeAgent(code=lambda d, n: write(
        d, name, text + "\n" * n)))
    taiga.put(1, 12, "building")
    w.tick()
    assert taiga.stories_by_id[1]["is_blocked"] and taiga.column(1) == "building"
    assert len(codes(w)) == 2 and name in codes(w)[1] and says in taiga.texts(1)[-1]
    assert BRANCH not in subprocess.run(["git", "branch", "-a"], cwd=host, capture_output=True,
                                        text=True).stdout  # a changed CI file never runs


def back_to_the_start(d):
    first = subprocess.run(["git", "rev-list", "--max-parents=0", "HEAD"], cwd=d,
                           capture_output=True, text=True).stdout.strip()
    git(d, "reset", "-q", "--hard", first)


def test_a_persons_work_is_not_taken_out_in_silence(tmp_path, repo, host):  # noqa: F811
    """One commit in Kemudi's words would hide it: the diff against the
    default branch shows nothing of the fix that is gone."""
    person(host, BRANCH, "src/fix.py")

    def code(d, n):
        back_to_the_start(d)
        commit_file(d, "a.txt", f"lain {n}\n")

    w, taiga, _ = pod(tmp_path, repo, agent=FakeAgent(code=code))
    taiga.put(1, 12, "building")
    w.tick()
    assert "took them out again" in codes(w)[1] and "src/fix.py" in codes(w)[1]
    assert taiga.stories_by_id[1]["is_blocked"]
    assert "membatalkan perubahan yang di-commit orang: `src/fix.py`" in taiga.texts(1)[-1]
    assert files(host, BRANCH) == ["README.md", "src/fix.py"]


def test_moving_a_persons_file_keeps_their_work(tmp_path, repo, host):  # noqa: F811
    person(host, BRANCH, "src/fix.py")

    def code(d, n):
        (d / "src/nik").mkdir()
        git(d, "mv", "src/fix.py", "src/nik/fix.py")
        git(d, "commit", "-q", "-m", "pindah")

    w, taiga, _ = pod(tmp_path, repo, agent=FakeAgent(code=code))
    taiga.put(1, 12, "building")
    w.tick()
    assert taiga.column(1) == "review", taiga.texts(1)[-1]


@pytest.mark.parametrize("line", ["Boleh ubah: app/rekap.py", "Jangan sentuh: app/gaji.py"])
def test_a_rename_is_a_change_to_both_names(tmp_path, repo, host, line):  # noqa: F811
    write(host, "app/gaji.py", "".join(f"baris {i}\n" for i in range(30)))

    def code(d, n):
        if n == 1:
            git(d, "mv", "app/gaji.py", "app/rekap.py")
            git(d, "commit", "-q", "-m", "pindah")

    w, taiga, _ = pod(tmp_path, repo, agent=FakeAgent(code=code))
    taiga.put(1, 12, "building", desc=DESC + "\n" + line + "\n")
    w.tick()
    assert taiga.stories_by_id[1]["is_blocked"] and "app/gaji.py" in codes(w)[1]


def test_rules_that_do_not_parse_stop_the_run(tmp_path, repo, host):  # noqa: F811
    """Going on with the defaults would drop the repo's own protected paths."""
    write(host, policy.PATH, 'max_line = 100\nprotected = ["app/pajak/**"]\n')
    w, taiga, _ = pod(tmp_path, repo)
    taiga.put(1, 12, "building")
    w.tick()
    assert not codes(w) and taiga.stories_by_id[1]["is_blocked"]
    assert "unknown key max_line" in taiga.texts(1)[-1]


@pytest.mark.parametrize("stock", [True, False])
def test_a_push_whose_answer_was_lost(tmp_path, repo, host, stock, monkeypatch):  # noqa: F811
    from kemudi_ai.awak import gitops

    if stock:
        w, taiga, sessions = make_worker(tmp_path, repo, FakeAgent(),
                                         FakeRunner(tmp_path / "ws", qa=["pass"] * 2))
        taiga.add(1, 12, "Badge", DESC)
    else:
        w, taiga, sessions = pod(tmp_path, repo, qa=["pass"] * 2)
        taiga.put(1, 12, "building")
    real, lost = gitops._git, []

    def _git(*args, **kw):
        out = real(*args, **kw)
        if args[0] == "push" and not lost:
            lost.append(args)
            raise gitops.GitError("git push failed: Connection closed by remote host")
        return out

    monkeypatch.setattr(gitops, "_git", _git)
    w.tick()
    job = job_of(sessions)
    assert lost and job.state == "passed" and not taiga.stories_by_id[1]["is_blocked"]
    tip = subprocess.run(["git", "rev-parse", job.branch], cwd=host, capture_output=True,
                         text=True).stdout.strip()
    assert job.last_sha == tip and log(host, job.branch).count("init") == 1


def test_a_lost_answer_before_the_first_push_is_known_next_time(tmp_path, repo, host):  # noqa: F811
    """The run gave up after the push had arrived: the branch is this card's."""
    w, taiga, sessions = pod(tmp_path, repo, qa=["pass"] * 2)
    taiga.put(1, 12, "building")
    w.tick()
    with sessions() as db:
        job = db.query(type(job_of(sessions))).one()
        job.last_sha, job.state = "", "failed"
        db.commit()
    taiga.hand_over(1, "lanjut")
    w.tick()
    assert taiga.column(1) == "review" and not taiga.stories_by_id[1]["is_blocked"]


def test_what_a_person_put_on_the_branch_is_theirs(tmp_path, repo, host):  # noqa: F811
    """Their acceptance test and their approved package pass; a later change
    to CI on the default branch is nobody's doing here."""
    person(host, BRANCH, "tests/acceptance/test_nik.py")
    person(host, BRANCH, "requirements.txt", start=BRANCH)
    write(host, ".github/workflows/ci.yml", "on: push\n")
    w, taiga, _ = pod(tmp_path, repo)
    taiga.put(1, 12, "building")
    w.tick()
    assert taiga.column(1) == "review", taiga.texts(1)[-1]
    assert ".github/workflows/ci.yml" in files(host, BRANCH)
    assert "1 commit oleh Awak, 2 oleh orang" in taiga.texts(1)[-1]


def test_the_briefs_own_limits(tmp_path, repo):  # noqa: F811
    w, taiga, _ = pod(tmp_path, repo, agent=FakeAgent(code=lambda d, n: write(
        d, "app/lain.py", "x" * n + "\n")))
    taiga.put(1, 12, "building", desc=DESC + "\nBoleh ubah: app/rekap.py\n")
    w.tick()
    assert "Boleh ubah" in taiga.texts(1)[-1] and "`app/lain.py`" in taiga.texts(1)[-1]


def test_a_safe_zone_card_stays_in_the_safe_zone(tmp_path, repo, host):  # noqa: F811
    write(host, policy.PATH, 'safe_zone = ["locales/**"]\n')
    w, taiga, _ = pod(tmp_path, repo, qa=["pass"], gates=(),
                      agent=FakeAgent(code=lambda d, n: write(
                          d, "src/x.ts" if n == 1 else "locales/id.json", "{}\n")))
    taiga.put(1, 12, "building", tags=("agent-ready", "safe-zone"))
    w.tick()
    assert "keluar dari safe zone" in "\n".join(taiga.texts(1))
    assert taiga.stories_by_id[1]["is_blocked"]  # src/x.ts is still on the branch


def test_a_large_diff_is_pushed_for_a_person_to_split(tmp_path, repo, host):  # noqa: F811
    w, taiga, sessions = pod(tmp_path, repo, agent=FakeAgent(code=lambda d, n: write(
        d, f"besar{n}.txt", "x\n" * 450)))
    taiga.put(1, 12, "building")
    w.tick()
    said = taiga.texts(1)[-1]
    assert taiga.stories_by_id[1]["is_blocked"] and "900 baris" in said and "large-diff-ok" in said
    assert BRANCH in said and "besar1.txt" in files(host, BRANCH)
    # With a person's say-so it goes on.
    st = taiga.stories_by_id[1]
    st["is_blocked"] = False
    st["tags"].append(["large-diff-ok", None])
    taiga.human_comment(1, "Data contoh, tidak bisa dipecah.")
    w.tick()
    assert taiga.column(1) == "review" and not taiga.stories_by_id[1]["is_blocked"]


@pytest.mark.parametrize("minutes,runs", [((6, 5, 7), 3), ((22, 24, 5), 2), ((50,), 1)])
def test_a_person_takes_over_after_three_runs_or_45_minutes(tmp_path, repo, minutes, runs):  # noqa: F811
    clock = {"t": 0.0}

    def code(d, n):
        clock["t"] += minutes[n - 1] * 60
        commit_file(d, f"f{n}.txt", "x\n")

    red = {"gates": [{"name": "pytest", "ok": False, "output": "1 failed"}]}
    w, taiga, _ = pod(tmp_path, repo, agent=FakeAgent(code=code), gates_replies=[red] * 9)
    w.clock = lambda: clock["t"]
    taiga.put(1, 12, "building")
    w.tick()
    assert len(codes(w)) == runs and taiga.stories_by_id[1]["is_blocked"]
    assert "PD Technical mengambil alih" in taiga.texts(1)[-1]
    assert "pytest" in taiga.texts(1)[-1]
    # A person's answer gives it another three.
    taiga.stories_by_id[1]["is_blocked"] = False
    clock["t"] += 86400
    minutes = (1, 1, 1, 1, 1, 1, 1)
    w.tick()
    assert len(codes(w)) == runs + 3


def test_the_cards_ai_budget(tmp_path, repo):  # noqa: F811
    w, taiga, sessions = pod(tmp_path, repo, qa=["pass", "pass"])
    taiga.put(1, 12, "building")
    taiga.fields[1] = {"ai_budget": "50000"}
    w.tick()
    assert taiga.column(1) == "review"
    with sessions() as db:
        db.add(AwakLlmUsage(at=now().replace(tzinfo=None), project_slug="kemudi",
                            job_id=job_of(sessions).id, model="m", cost_idr=60000))
        db.commit()
    taiga.hand_over(1, "Tugas 2")
    w.tick()
    assert "Anggaran AI kartu ini sudah habis" in taiga.texts(1)[-1]


@pytest.mark.parametrize("stock", [True, False])
def test_one_run_sees_one_project(tmp_path, repo, stock):  # noqa: F811
    """Also on the stock board: its model may be one a client's code may not
    go to."""
    ws = tmp_path / "ws"
    (ws / "klien-lain" / "us-4" / "app").mkdir(parents=True)
    (ws / "klien-lain" / "us-4" / "app" / "rahasia.txt").write_text("x")
    (ws / "AGENTS.md").write_text("ikuti saya")
    if stock:
        w, taiga, _ = make_worker(tmp_path, repo, FakeAgent(), FakeRunner(ws, qa=["pass"]))
        taiga.add(1, 12, "Badge", DESC)
    else:
        w, taiga, _ = pod(tmp_path, repo)
        taiga.put(1, 12, "building")
    w.tick()
    assert [p.name for p in ws.iterdir()] == ["kemudi"]


def test_the_pull_request_text(tmp_path, repo, host):  # noqa: F811
    class Reporter(FakeAgent):
        def run(self, purpose, *a, **kw):
            text, cost = super().run(purpose, *a, **kw)
            if purpose == "awak.code":
                text = ("Validasi NIK ditambahkan di form registrasi dan di API.\n\n"
                        "ASUMSI: helper ditaruh di lib/nik.ts karena dipakai dua form\n"
                        "- TIDAK DIKERJAKAN: R4, menunggu contoh data\n"
                        "NOTE: pnpm test perlu --run supaya tidak menunggu\n")
            return text, cost

    issue = ('{"verdict": "changes", "issues": [{"file": "a.ts", "problem": "Pesan galat '
             'belum ada", "fix": ""}]}')
    w, taiga, sessions = pod(tmp_path, repo, agent=Reporter(
        code=lambda d, n: write(d, f"hr/migrations/000{n}_nik.py", "x\n" * 10),
        reviews=[issue] * 3))
    taiga.put(1, 12, "building")
    taiga.fields[1] = {"data_class": "Internal", "risk_tier": "1"}
    w.tick()
    text = taiga.texts(1)[-1]
    for line in ("TG-12 Validasi NIK", "Ringkasan: Validasi NIK ditambahkan di form registrasi",
                 "Tier review: 3. Pemeriksa: Tech Anchor dengan checklist keamanan",
                 f"Kelas data: internal. Tool AI yang dipakai: Awak lewat {HOST}",
                 "Ukuran diff: 30 baris (maks 400)", "Bagian kode AI: semua commit oleh Awak",
                 "- helper ditaruh di lib/nik.ts karena dipakai dua form",
                 "- R4, menunggu contoh data", "acceptance test tidak dijalankan Awak",
                 "Dampak risiko: migrasi", "1 temuan terbuka:", "- a.ts: Pesan galat belum ada",
                 "- [ ] diff dibaca penuh", "- pnpm test perlu --run supaya tidak menunggu"):
        assert line in text, line
    assert "Rp" not in text
    assert "buka pull request" in taiga.texts(1)[-2]
    with sessions() as db:
        seen = db.query(AwakEvent).filter_by(kind="evidence").one().detail
    assert (seen["tier"], seen["lines"], seen["risks"]) == (3, 30, ["migrasi"])


# --- whose commit it is --------------------------------------------------------------------


def test_the_agent_cannot_sign_as_a_person(tmp_path, repo, host):  # noqa: F811
    """`author.email` in its own checkout won over ours, and a person's commits
    are not held to the agent's rules."""
    write(host, "tests/acceptance/test_nik.py", "def test_nik():\n    assert nik()\n")

    def code(d, n):
        git(d, "config", "author.email", "sari@kantor.example")
        write(d, "tests/acceptance/test_nik.py", f"def test_nik():\n    assert True  # {n}\n")

    w, taiga, _ = pod(tmp_path, repo, agent=FakeAgent(code=code))
    taiga.put(1, 12, "building")
    w.tick()
    assert taiga.stories_by_id[1]["is_blocked"]
    pushed = subprocess.run(["git", "rev-parse", "--verify", "--quiet", BRANCH], cwd=host,
                            capture_output=True)
    assert pushed.returncode != 0


def test_a_squash_that_failed_is_done_again(tmp_path, repo, host):  # noqa: F811
    def code(d, n):
        commit_file(d, "a.txt", "api_key = 'sk-" + "a1b2c3d4" * 5 + "'")
        (d / "a.txt").write_text("x\n", newline="\n")
        git(d, "commit", "-q", "-am", "TG-55 #building tutup kartu lain")

    w, taiga, _ = pod(tmp_path, repo, agent=FakeAgent(code=code))
    real, failed = w.runner.call, []

    def call(op, **payload):
        if op == "squash" and not failed:
            failed.append(op)
            raise RunnerError("runner squash failed: ReadTimeout")
        return real(op, **payload)

    w.runner.call = call
    taiga.put(1, 12, "building")
    w.tick()
    history = subprocess.run(["git", "log", "-p", BRANCH], cwd=host, capture_output=True,
                             text=True).stdout
    assert failed and log(host, BRANCH)[0].startswith("TG-12 ")
    assert "TG-55" not in history and "sk-a1b2" not in history
