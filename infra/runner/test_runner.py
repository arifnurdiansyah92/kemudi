"""Tests for kemudi-runner's command handling (stdlib + pytest only).

Run: python -m pytest infra/runner -q
"""

import importlib.util
import os
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).parent
JOB = "demo/us-1/web"


@pytest.fixture
def runner(tmp_path, monkeypatch):
    monkeypatch.setenv("RUNNER_WORKSPACE", str(tmp_path))
    spec = importlib.util.spec_from_file_location("kemudi_runner_under_test", HERE / "runner.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    (tmp_path / "demo" / "us-1" / "web" / "apps" / "web").mkdir(parents=True)
    (tmp_path / "demo" / "us-1" / "web" / "svc").mkdir()
    yield mod
    sys.modules.pop(spec.name, None)


def test_commands_allowlist_and_subdir(runner, monkeypatch):
    calls = []
    monkeypatch.setattr(runner, "run", lambda cmd, cwd, timeout, env=None:
                        calls.append((cmd, cwd, timeout)) or (0, "ok"))
    job = {"path": JOB}

    # explicit commands run in the subdir, without a shell
    res = runner.op_gates({**job, "subdir": "svc", "commands": [
        {"name": "test", "argv": ["uv", "run", "pytest"], "timeout": 60}]})
    assert res["ok"] and res["gates"][0]["name"] == "test"
    assert calls[-1][0] == ["uv", "run", "pytest"]
    assert calls[-1][1] == runner.WORKSPACE / "demo" / "us-1" / "web" / "svc"

    # argv[0] outside the allowlist
    with pytest.raises(ValueError, match="not allowed"):
        runner.op_gates({**job, "commands": [{"name": "x", "argv": ["rm", "-rf", "/"]}]})
    with pytest.raises(ValueError, match="not allowed"):
        runner.op_install({**job, "commands": [{"name": "x", "argv": ["/bin/pnpm"]}]})
    # a subdir outside the job, or missing
    for bad in ("../x", "svc/../../x", "/etc", "C:\\x", "missing"):
        with pytest.raises(ValueError):
            runner.op_gates({**job, "subdir": bad, "commands": []})

    # empty list: nothing to run, still ok
    assert runner.op_gates({**job, "subdir": "", "commands": []}) == {"ok": True, "gates": []}

    # omitted: iteration 1's apps/web behaviour
    calls.clear()
    runner.op_gates(job)
    assert [c[0][:3] for c in calls][0] == ["pnpm", "exec", "tsc"]
    assert calls[0][1] == runner.WORKSPACE / "demo" / "us-1" / "web" / "apps" / "web"
    calls.clear()
    assert runner.op_install({**job, "subdir": "svc",
                              "commands": [{"name": "i", "argv": ["uv", "sync"]}]})["ok"]
    assert calls == [(["uv", "sync"], runner.WORKSPACE / "demo" / "us-1" / "web" / "svc", 900)]


def test_workspace_path_validation(runner, tmp_path):
    (tmp_path / "demo" / "setup" / "pf-web").mkdir(parents=True)
    (tmp_path / "demo" / "us-1" / "file.txt").write_text("x")
    assert runner.job_dir({"path": JOB}) == tmp_path / "demo" / "us-1" / "web"
    assert runner.job_dir({"path": "demo/setup/pf-web"}) == tmp_path / "demo" / "setup" / "pf-web"
    bad = ["", "demo", "demo/us-1", "awak-us-1", "../demo/us-1/web", "demo/../us-1/web",
           "demo/us-1/..", "demo/us-1/.git", "Demo/us-1/web", "demo/us-x/web",
           "demo/other/web", "/demo/us-1/web", "demo/us-1/web/", "demo\\us-1\\web",
           "demo/us-1/web\n", "demo/us-1/missing", "demo/us-1/file.txt"]
    for path in bad:
        with pytest.raises(ValueError):
            runner.job_dir({"path": path})
    # the old `job` name is gone
    with pytest.raises(ValueError):
        runner.job_dir({"job": "awak-us-1"})


def test_workspace_path_refuses_symlinks(runner, tmp_path):
    outside = tmp_path.parent / f"{tmp_path.name}-outside"
    outside.mkdir()
    try:
        (tmp_path / "demo" / "us-3").mkdir(parents=True)
        (tmp_path / "demo" / "us-3" / "web").symlink_to(outside, target_is_directory=True)
        (tmp_path / "evil").symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("symlinks not available")
    (outside / "us-1" / "web").mkdir(parents=True)
    for path in ("demo/us-3/web", "evil/us-1/web"):
        with pytest.raises(ValueError):
            runner.job_dir({"path": path})


def test_children_get_a_clean_env_without_the_runner_key(runner, monkeypatch):
    key_name = "KEMUDI_" + "RUNNER_KEY"
    monkeypatch.setenv(key_name, "k" * 24)  # built at runtime: not a literal secret
    monkeypatch.setenv("KEMUDI_DEV_GATEWAY", "http://gw")
    monkeypatch.setenv("SOME_HOST_SETTING", "x")
    env = runner.child_env({"FOO": "1"})
    assert not any(k.upper().startswith("KEMUDI_") for k in env)
    assert "SOME_HOST_SETTING" not in env
    assert env["FOO"] == "1" and env["npm_config_store_dir"] == "/pnpm-store"
    assert env["PATH"] == os.environ["PATH"]
    # a real child: the key is not in its environment, the request's env is
    code, out = runner.run([sys.executable, "-c",
                            "import os; print(sorted(k for k in os.environ "
                            "if k.upper().startswith('KEMUDI_')), os.environ['APP_MODE'])"],
                           runner.WORKSPACE, 60, {"APP_MODE": "test"})
    assert code == 0 and out.strip() == "[] test"


def test_install_and_gates_take_a_validated_env(runner, monkeypatch):
    calls = []
    monkeypatch.setattr(runner, "run", lambda cmd, cwd, timeout, env=None:
                        calls.append(env) or (0, "ok"))
    cmds = [{"name": "i", "argv": ["npm", "ci", "--ignore-scripts", "--legacy-peer-deps"]}]
    assert runner.op_install({"path": JOB, "commands": cmds, "env": {"NEXT_X": "1"}})["ok"]
    assert runner.op_gates({"path": JOB, "commands": [
        {"name": "t", "argv": ["npx", "--no-install", "tsc", "--noEmit"]}],
        "env": {"A": "b"}})["ok"]
    assert calls == [{"NEXT_X": "1"}, {"A": "b"}]
    for bad in ({"KEMUDI_RUNNER_KEY": "x"}, {"PATH": "/x"}, {"node_options": "x"},
                {"GIT_DIR": "/"}, {"bad-name": "x"}, {"A": 1}, ["A"]):
        with pytest.raises(ValueError):
            runner.op_gates({"path": JOB, "commands": cmds, "env": bad})


def _service(name="web", **kw):
    return {"name": name, "subdir": "svc", "health": "/",
            "argv": ["python", "-m", "http.server", "{port}", "--bind", "127.0.0.1"],
            "env": {}, "ready_timeout": 30, **kw}


def _spec(tmp_path):
    spec = tmp_path / "demo" / "us-1" / "web" / ".qa" / "spec"
    spec.mkdir(parents=True)
    (spec / "story.spec.ts").write_text("test('AC1: x', () => {})")
    return spec


def test_qa_starts_process_services_and_stops_them(runner, tmp_path, monkeypatch):
    import urllib.request

    _spec(tmp_path)
    d = tmp_path / "demo" / "us-1" / "web"
    (d / "svc" / "index.html").write_text("hello")
    (d / ".qa" / "routes.txt").write_text("/index.html\nnot-a-path\n/\n")
    seen = {}

    def fake_specs(job, spec_dir, base, state, extra, deadline):
        seen.update(base=base, state=state, extra=extra)
        with urllib.request.urlopen(base + "/index.html", timeout=5) as r:
            seen["body"] = r.read().decode()
        return {"ok": True, "runs": []}

    monkeypatch.setattr(runner, "_run_specs", fake_specs)
    procs = []
    real_spawn = runner._spawn
    monkeypatch.setattr(runner, "_spawn", lambda *a: procs.append(real_spawn(*a)) or procs[-1])
    warmed = []
    monkeypatch.setattr(runner, "_warm", lambda base, paths, deadline: warmed.extend(paths))
    api = _service("api", env={"FROM": "x"})
    web = _service("web", env={"API_URL": "{services.api.url}/v1"})
    res = runner.op_qa({"path": JOB, "services": [api, web], "base_service": "web",
                        "warm": ["/"]})
    assert res == {"ok": True, "runs": []}, res
    assert seen["body"] == "hello" and seen["state"] is None and seen["extra"] == {}
    assert seen["base"].startswith("http://localhost:52")
    assert warmed == ["/", "/index.html"]
    assert (d / ".qa" / "logs" / "web.log").exists() and (d / ".qa" / "logs" / "api.log").exists()
    assert len(procs) == 2 and all(p.poll() is not None for p in procs)


def test_qa_service_env_gets_port_and_resolved_urls(runner, tmp_path, monkeypatch):
    _spec(tmp_path)
    envs = []

    class Proc:
        pid, returncode = 0, None

        def poll(self):
            return None

    monkeypatch.setattr(runner, "_spawn", lambda argv, cwd, env, log: envs.append(
        (argv, env)) or Proc())
    monkeypatch.setattr(runner, "_stop", lambda p: None)
    monkeypatch.setattr(runner, "_wait_http", lambda *a, **k: True)
    monkeypatch.setattr(runner, "_warm", lambda *a: None)
    monkeypatch.setattr(runner, "_run_specs", lambda *a: {"ok": True, "runs": []})
    api = _service("api")
    web = _service("web", argv=["pnpm", "exec", "next", "dev", "--port", "{port}"],
                   env={"INTERNAL_API_URL": "{services.api.url}"})
    runner.op_qa({"path": JOB, "services": [api, web], "base_service": "web"})
    (_, api_env), (web_argv, web_env) = envs
    port = web_env["PORT"]
    assert web_argv == ["pnpm", "exec", "next", "dev", "--port", port]
    assert web_env["INTERNAL_API_URL"] == f"http://localhost:{api_env['PORT']}"
    assert web_env["NEXT_TELEMETRY_DISABLED"] == "1"
    assert web_env["NODE_OPTIONS"] == "--max-old-space-size=2048"
    assert web_env["npm_config_store_dir"] == "/pnpm-store"
    assert "HOSTNAME" not in web_env
    assert not any(k.upper().startswith("KEMUDI_") for k in web_env)


def test_qa_service_that_dies_is_an_infra_error_with_its_log(runner, tmp_path):
    _spec(tmp_path)
    svc = _service(argv=["python", "-c", "import sys; print('boom: no config'); sys.exit(3)"])
    res = runner.op_qa({"path": JOB, "services": [svc], "base_service": "web"})
    assert "did not start" in res["infra_error"] and "exited with 3" in res["infra_error"]
    assert "boom: no config" in res["infra_error"]


def test_qa_services_are_validated(runner, tmp_path):
    _spec(tmp_path)
    for services, base in (
        ([_service(argv=["bash", "-c", "x"])], "web"),
        ([_service(subdir="../x")], "web"),
        ([_service(env={"KEMUDI_X": "1"})], "web"),
        ([_service(health="nope")], "web"),
        ([_service(), _service()], "web"),
        ([_service(name="Web")], "Web"),
        ([_service(repo="../../x")], "web"),
        ([_service()], "other"),
        ([], "web"),
    ):
        with pytest.raises(ValueError):
            runner.op_qa({"path": JOB, "services": services, "base_service": base})


def test_failing_install_command_is_an_infra_error(runner, monkeypatch):
    monkeypatch.setattr(runner, "run", lambda cmd, cwd, timeout, env=None: (1, "boom"))
    res = runner.op_install({"path": JOB, "commands": [{"name": "i", "argv": ["npm", "ci"]}]})
    assert "infra_error" in res and "boom" in res["infra_error"]


def test_deploy_runs_command_in_job_dir(runner, monkeypatch):
    calls = []
    monkeypatch.setattr(runner, "run", lambda cmd, cwd, timeout, env=None:
                        calls.append((cmd, cwd, timeout)) or (3, "deploy log"))
    res = runner.op_deploy({"path": JOB, "command": "make deploy"})
    assert res == {"ok": False, "exit": 3, "output": "deploy log"}
    assert calls == [(["sh", "-c", "make deploy"], runner.WORKSPACE / "demo" / "us-1" / "web", 900)]
    with pytest.raises(ValueError):
        runner.op_deploy({"path": JOB, "command": " "})
    with pytest.raises(ValueError):
        runner.op_deploy({"path": "../x", "command": "make deploy"})


def _git(cwd, *args):
    import subprocess
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def test_clean_check_reports_head_and_every_stray_path(runner, tmp_path):
    d = tmp_path / "demo" / "us-2" / "web"
    d.mkdir(parents=True)
    _git(d, "init", "-q", "-b", "main")
    _git(d, "config", "user.email", "t@t")
    _git(d, "config", "user.name", "t")
    _git(d, "config", "core.autocrlf", "false")
    (d / ".gitignore").write_text("secret.local\n")
    (d / "app.ts").write_text("export const a = 1\n")
    _git(d, "add", "-A")
    _git(d, "commit", "-q", "-m", "init")
    head = (d / ".git" / "refs" / "heads" / "main").read_text().strip()

    res = runner.op_clean_check({"path": "demo/us-2/web"})
    assert res == {"ok": True, "head": head, "entries": [], "truncated": False}

    (d / "secret.local").write_text("x")       # gitignored
    (d / "extra.ts").write_text("x")            # untracked
    (d / "app.ts").write_text("export const a = 2\n")
    _git(d, "update-index", "--assume-unchanged", "app.ts")  # hidden from a plain status
    (d / "node_modules" / "pkg").mkdir(parents=True)
    (d / "node_modules" / "pkg" / "i.js").write_text("x")
    res = runner.op_clean_check({"path": "demo/us-2/web"})
    got = {(e["status"], e["path"]) for e in res["entries"]}
    assert got == {("!!", "secret.local"), ("??", "extra.ts"), (" M", "app.ts"),
                   ("??", "node_modules/")}
    assert res["head"] == head


def test_discard_puts_the_workspace_back_to_the_commit(runner, tmp_path):
    d = tmp_path / "demo" / "us-3" / "web"
    d.mkdir(parents=True)
    _git(d, "init", "-q", "-b", "main")
    _git(d, "config", "user.email", "t@t")
    _git(d, "config", "user.name", "t")
    _git(d, "config", "core.autocrlf", "false")
    (d / ".gitignore").write_text("node_modules/\n")
    (d / "app.ts").write_text("export const a = 1\n")
    _git(d, "add", "-A")
    _git(d, "commit", "-q", "-m", "init")
    head = (d / ".git" / "refs" / "heads" / "main").read_text().strip()
    # What a read-only run should not have done: edit, hide the edit, add a
    # file, commit.
    (d / "app.ts").write_text("export const a = 2\n")
    _git(d, "update-index", "--assume-unchanged", "app.ts")
    (d / "notes.md").write_text("x")
    (d / "node_modules").mkdir()
    (d / "node_modules" / "i.js").write_text("x")
    (d / "b.ts").write_text("x")
    _git(d, "add", "b.ts")
    _git(d, "commit", "-q", "-m", "reviewer commit")

    assert runner.op_discard({"path": "demo/us-3/web", "sha": head}) == {"ok": True}
    res = runner.op_clean_check({"path": "demo/us-3/web"})
    assert res["head"] == head
    assert {(e["status"], e["path"]) for e in res["entries"]} == {("!!", "node_modules/")}
    assert (d / "app.ts").read_text() == "export const a = 1\n"
    assert runner.op_discard({"path": "demo/us-3/web", "sha": "main; rm -rf /"}) == {
        "infra_error": "discard needs a commit sha"}


# --- uid split: the server is root, every child runs as CHILD_UID -------------


class _Done:
    def __init__(self, text):
        self.returncode = 0
        self.stdout = self.stderr = "" if text else b""


def test_children_drop_to_the_child_uid_when_the_server_is_root(runner, monkeypatch, tmp_path):
    import subprocess

    monkeypatch.setattr(runner, "dropping", lambda: True)
    monkeypatch.setattr(runner, "_child_home", lambda: "/opt/data")
    calls = []

    def fake_run(argv, **kw):
        calls.append((argv, kw))
        return _Done(kw.get("text"))

    monkeypatch.setattr(subprocess, "run", fake_run)
    runner.run(["node", "x.js"], tmp_path, 60, {"A": "1"})
    argv, kw = calls[-1]
    assert kw["user"] == 10000 and kw["group"] == 10000 and kw["extra_groups"] == []
    assert kw["env"]["HOME"] == "/opt/data" and kw["env"]["A"] == "1"
    assert not any(k.upper().startswith("KEMUDI_") for k in kw["env"])

    popens = []
    monkeypatch.setattr(subprocess, "Popen", lambda argv, **kw: popens.append((argv, kw)))
    runner._spawn(["pnpm", "dev"], tmp_path, runner.child_env(), tmp_path / "web.log")
    argv, kw = popens[-1]
    # the log is opened by the child's shell, not by the root server
    assert argv[:2] == ["sh", "-c"] and argv[-2:] == ["pnpm", "dev"]
    assert str(tmp_path / "web.log") in argv and kw["stdout"] == subprocess.DEVNULL
    assert kw["user"] == 10000 and kw["extra_groups"] == []

    # files the agent can write are read with the child's rights
    runner.read_as_child(tmp_path / "report.json")
    argv, kw = calls[-1]
    assert argv[0] == "head" and kw["user"] == 10000

    # git for the clean check runs as the child too
    runner._git_out(["status"], {"PATH": "/usr/bin"})
    argv, kw = calls[-1]
    assert argv[0] == "git" and kw["user"] == 10000


def test_qa_reset_and_logs_dir_are_made_by_the_child(runner, monkeypatch):
    monkeypatch.setattr(runner, "dropping", lambda: True)
    calls = []
    monkeypatch.setattr(runner, "run", lambda cmd, cwd, timeout, env=None:
                        calls.append(cmd) or (0, ""))
    assert runner.op_qa_reset({"path": JOB}) == {"ok": True}
    assert calls == [["rm", "-rf", "--", ".qa"], ["mkdir", "-p", "--", ".qa/spec"]]


def test_without_root_children_keep_the_server_uid(runner):
    assert runner.child_kw() == {} or runner.dropping()

ROOT_ONLY = pytest.mark.skipif(
    os.name != "posix" or not hasattr(os, "geteuid") or os.geteuid() != 0,
    reason="needs root to drop to the child uid")


@ROOT_ONLY
def test_a_child_cannot_read_the_server_environment(runner):
    for pid in (1, os.getpid()):
        code, out = runner.run(["cat", f"/proc/{pid}/environ"], Path("/"), 30)
        assert code != 0, out
        assert runner.read_as_child(Path(f"/proc/{pid}/environ")) is None
    code, out = runner.run(["id", "-u"], Path("/"), 30)
    assert out.strip() == str(runner.CHILD_UID)


@ROOT_ONLY
def test_the_server_never_writes_through_a_workspace_symlink(runner, monkeypatch):
    import tempfile

    ws = runner.child_tmpdir("ws-")
    # like a real checkout (0755): Python enters cwd before it switches uid
    assert runner.run(["chmod", "755", str(ws)], Path("/"), 30)[0] == 0
    victim = Path(tempfile.mkdtemp(prefix="victim-"))  # root's, 0700
    try:
        monkeypatch.setattr(runner, "WORKSPACE", ws)
        job = "demo/us-9/web"
        assert runner.run(["mkdir", "-p", f"{job}/svc"], ws, 30)[0] == 0
        assert runner.op_qa_reset({"path": job}) == {"ok": True}
        d = ws / "demo" / "us-9" / "web"
        assert (d / ".qa" / "spec").stat().st_uid == runner.CHILD_UID
        assert runner.run(["ln", "-s", str(victim), ".qa/logs"], d, 30)[0] == 0
        assert runner.run(["touch", ".qa/spec/a.spec.ts"], d, 30)[0] == 0
        res = runner.op_qa({"path": job, "services": [_service(ready_timeout=5)],
                            "base_service": "web"})
        assert "did not start" in res.get("infra_error", ""), res
        assert not (victim / "web.log").exists()
        # the clean check runs git as the child
        res = runner.op_clean_check({"path": job})
        assert res["entries"] == [{"status": "!?", "path": ".git"}]
    finally:
        runner.remove_child_tmpdir(ws)
        import shutil
        shutil.rmtree(victim, ignore_errors=True)
    assert not ws.exists()


@ROOT_ONLY
def test_the_server_stops_a_child_process_group(runner):
    proc = runner._spawn(["sh", "-c", "sleep 60 & sleep 60"], Path("/"), runner.child_env(),
                         None)
    runner._stop(proc)
    assert proc.poll() is not None
    code, out = runner.run(["sh", "-c", "pgrep -u %d -x sleep || true" % runner.CHILD_UID],
                           Path("/"), 30)
    assert out.strip() == ""


# --- stage 1b: compose URLs, health, login, spec env, reap ---------------------------

def _mock_services(runner, monkeypatch, envs):
    class Proc:
        pid, returncode = 0, None

        def poll(self):
            return None

    monkeypatch.setattr(runner, "_spawn", lambda argv, cwd, env, log: envs.append(
        (argv, env)) or Proc())
    monkeypatch.setattr(runner, "_stop", lambda p: None)
    monkeypatch.setattr(runner, "_wait_http", lambda *a, **k: True)
    monkeypatch.setattr(runner, "_warm", lambda *a: None)
    monkeypatch.setattr(runner, "_npm_root", lambda: "/npm")


def test_qa_resolves_compose_urls_for_process_services(runner, tmp_path, monkeypatch):
    _spec(tmp_path)
    envs, seen = [], {}
    _mock_services(runner, monkeypatch, envs)
    monkeypatch.setattr(runner, "_run_specs", lambda d, s, base, state, extra, dl: seen.update(
        base=base, state=state, extra=extra) or {"ok": True, "runs": []})
    web = _service("web", env={"INTERNAL_API_URL": "{services.api.url}"})
    res = runner.op_qa({"path": JOB, "services": [web], "base_service": "web",
                        "external": {"api": "http://kemudi-dind:32768"}})
    assert res == {"ok": True, "runs": []}
    assert envs[0][1]["INTERNAL_API_URL"] == "http://kemudi-dind:32768"
    assert seen["state"] is None and seen["extra"] == {}
    for external in ({"api": "http://evil:1"}, {"api": "http://kemudi-dind:1/x"},
                     {"web": "http://kemudi-dind:1"}, {"Bad": "http://kemudi-dind:1"},
                     ["http://kemudi-dind:1"]):
        with pytest.raises(ValueError):
            runner.op_qa({"path": JOB, "services": [web], "base_service": "web",
                          "external": external})


def test_qa_login_runs_once_and_the_specs_get_its_state(runner, tmp_path, monkeypatch):
    import json

    _spec(tmp_path)
    envs, seen, logins = [], {}, []
    _mock_services(runner, monkeypatch, envs)
    value = "pw-" + os.urandom(6).hex()

    def fake_run(argv, cwd, timeout, env=None):
        logins.append((argv, cwd, env))
        Path(env["QA_STATE_OUT"]).write_text("{}")
        return 0, ""

    monkeypatch.setattr(runner, "run", fake_run)
    monkeypatch.setattr(runner, "_run_specs", lambda d, s, base, state, extra, dl: seen.update(
        state=state, state_ok=state.is_file(), extra=extra) or {"ok": True, "runs": []})
    login = {"path": "/login", "submit": "button[type=submit]", "success_url": "/store",
             "fields": [{"selector": "input[type=password]", "value": value}]}
    res = runner.op_qa({"path": JOB, "services": [_service()], "base_service": "web",
                        "login": login, "spec_env": {"QA_ADMIN_PASSWORD": value}})
    assert res == {"ok": True, "runs": []}
    [(argv, cwd, env)] = logins
    assert argv == ["node", runner.LOGIN_SCRIPT] and cwd.name == ".qa"
    assert json.loads(env["QA_LOGIN"]) == login and value not in " ".join(argv)
    assert env["QA_BASE_URL"].startswith("http://localhost:") and env["NODE_PATH"] == "/npm"
    assert seen["state_ok"] and seen["extra"] == {"QA_ADMIN_PASSWORD": value}
    assert not seen["state"].parent.exists()  # the state's temp dir is removed
    # the process services never get the login or the spec's values
    assert value not in str(envs)


def test_qa_login_failure_is_reported_and_services_stop(runner, tmp_path, monkeypatch):
    _spec(tmp_path)
    envs, stopped = [], []
    _mock_services(runner, monkeypatch, envs)
    monkeypatch.setattr(runner, "_stop", lambda p: stopped.append(p))
    monkeypatch.setattr(runner, "run", lambda *a, **k: (
        1, "login failed: still at /login 30 s after submitting the login form"))
    monkeypatch.setattr(runner, "_run_specs", lambda *a: pytest.fail("specs must not run"))
    login = {"path": "/login", "submit": "#go", "fields": [{"selector": "#u", "value": "x"}]}
    res = runner.op_qa({"path": JOB, "services": [_service()], "base_service": "web",
                        "login": login})
    assert "still at /login" in res["login_error"] and len(stopped) == 1


@pytest.mark.parametrize("body", [
    {"login": {"path": "login", "submit": "#go", "fields": [{"selector": "#u", "value": "x"}]}},
    {"login": {"path": "/login", "submit": "", "fields": [{"selector": "#u", "value": "x"}]}},
    {"login": {"path": "/login", "submit": "#go", "fields": []}},
    {"login": {"path": "/login", "submit": "#go", "fields": [{"selector": "#u"}]}},
    {"login": {"path": "/l", "submit": "#go", "success_url": "x",
               "fields": [{"selector": "#u", "value": "x"}]}},
    {"spec_env": {"QA_BASE_URL": "http://evil"}},
    {"spec_env": {"KEMUDI_RUNNER_KEY": "x"}},
    {"spec_env": {"NODE_OPTIONS": "--require x"}},
])
def test_qa_login_and_spec_env_are_validated(runner, tmp_path, body):
    _spec(tmp_path)
    with pytest.raises(ValueError):
        runner.op_qa({"path": JOB, "services": [_service()], "base_service": "web", **body})


def test_health_waits_for_a_published_compose_port(runner, monkeypatch):
    import http.server
    import threading

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            self.send_response(200 if self.path == "/api/health" else 503)
            self.end_headers()

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        monkeypatch.setattr(runner, "DIND_HOST", "127.0.0.1")
        url = f"http://127.0.0.1:{srv.server_address[1]}"
        assert runner.op_health({"url": url, "path": "/api/health", "timeout": 5})["ok"]
        res = runner.op_health({"url": url, "path": "/down", "timeout": 1})
        assert not res["ok"] and "/down" in res["error"]
    finally:
        srv.shutdown()
    for body in ({"url": "http://kemudi-gateway:80"}, {"url": "file:///etc/passwd"},
                 {"url": "http://127.0.0.1:1", "path": "x"}):
        with pytest.raises(ValueError):
            runner.op_health(body)


def test_reap_stops_left_over_process_services(runner, tmp_path):
    import sys as _sys

    proc = runner._spawn([_sys.executable, "-c", "import time; time.sleep(60)"], tmp_path,
                         runner.child_env(), None)
    assert proc in runner.LIVE
    res = runner.op_reap({})
    assert res["ok"] and res["stopped"] == 1 and proc.poll() is not None
    assert not runner.LIVE
    assert runner.OPS["reap"] is runner.op_reap and runner.OPS["health"] is runner.op_health


# --- screenshot (Setup Assistant proof) ---------------------------------------------

SETUP = "demo/setup/web"


def _setup_dir(tmp_path):
    d = tmp_path / "demo" / "setup" / "web"
    (d / "svc").mkdir(parents=True)
    (d / "svc" / "index.html").write_text("hello")
    return d


def test_screenshot_starts_services_saves_a_png_and_stops_them(runner, tmp_path, monkeypatch):
    d = _setup_dir(tmp_path)
    shots = []
    monkeypatch.setattr(runner, "_npm_root", lambda: "/npm")

    def fake_run(argv, cwd, timeout, env=None):
        import urllib.request

        shots.append((argv, cwd, env))
        with urllib.request.urlopen(env["QA_BASE_URL"] + "/index.html", timeout=5) as r:
            assert r.read() == b"hello"
        Path(env["QA_SHOT_OUT"]).write_bytes(b"\x89PNG\r\n\x1a\n")
        return 0, ""

    monkeypatch.setattr(runner, "run", fake_run)
    procs = []
    real_spawn = runner._spawn
    monkeypatch.setattr(runner, "_spawn", lambda *a: procs.append(real_spawn(*a)) or procs[-1])
    res = runner.op_screenshot({"path": SETUP, "services": [_service()], "base_service": "web",
                                "out": "setup/home.png"})
    assert res["ok"] and res["screenshot"] == ".qa/setup/home.png", res
    assert (d / ".qa" / "setup" / "home.png").read_bytes().startswith(b"\x89PNG")
    [(argv, cwd, env)] = shots
    assert argv == ["node", runner.SHOT_SCRIPT] and cwd == d / ".qa"
    assert "QA_STATE" not in env and env["NODE_PATH"] == "/npm"
    [p] = res["processes"]
    assert p["name"] == "web" and isinstance(p["log"], str)
    assert len(procs) == 1 and procs[0].poll() is not None
    assert not runner.LIVE


def test_screenshot_logs_in_first_and_passes_the_state(runner, tmp_path, monkeypatch):
    _setup_dir(tmp_path)
    envs, calls = [], []
    _mock_services(runner, monkeypatch, envs)

    def fake_run(argv, cwd, timeout, env=None):
        calls.append((argv, env))
        if argv[1] == runner.LOGIN_SCRIPT:
            Path(env["QA_STATE_OUT"]).write_text("{}")
        else:
            assert Path(env["QA_STATE"]).is_file()
        return 0, ""

    monkeypatch.setattr(runner, "run", fake_run)
    login = {"path": "/login", "submit": "#go", "fields": [{"selector": "#u", "value": "x"}]}
    res = runner.op_screenshot({"path": SETUP, "services": [_service()], "base_service": "web",
                                "out": "setup/home.png", "login": login,
                                "external": {"api": "http://kemudi-dind:32768"}})
    assert res["ok"], res
    assert [c[0][1] for c in calls] == [runner.LOGIN_SCRIPT, runner.SHOT_SCRIPT]


def test_screenshot_reports_a_service_that_dies_with_its_log(runner, tmp_path):
    _setup_dir(tmp_path)
    svc = _service(argv=["python", "-c", "import sys; print('boom: no config'); sys.exit(3)"])
    res = runner.op_screenshot({"path": SETUP, "services": [svc], "base_service": "web",
                                "out": "setup/home.png"})
    assert "did not start" in res["infra_error"] and "boom: no config" in res["infra_error"]
    assert res["processes"][0]["name"] == "web"


def test_screenshot_login_and_page_failures(runner, tmp_path, monkeypatch):
    _setup_dir(tmp_path)
    envs, stopped = [], []
    _mock_services(runner, monkeypatch, envs)
    monkeypatch.setattr(runner, "_stop", lambda p: stopped.append(p))
    monkeypatch.setattr(runner, "run", lambda *a, **k: (1, "login failed: still at /login"))
    login = {"path": "/login", "submit": "#go", "fields": [{"selector": "#u", "value": "x"}]}
    body = {"path": SETUP, "services": [_service()], "base_service": "web",
            "out": "setup/home.png"}
    res = runner.op_screenshot({**body, "login": login})
    assert "still at /login" in res["login_error"] and len(stopped) == 1
    monkeypatch.setattr(runner, "run", lambda *a, **k: (1, "screenshot failed: / answered 500"))
    res = runner.op_screenshot(body)
    assert "answered 500" in res["shot_error"] and len(stopped) == 2


@pytest.mark.parametrize("change", [
    {"out": "../x.png"}, {"out": "/abs.png"}, {"out": "setup/home.jpg"}, {"out": "Setup.png"},
    {"out": ""}, {"base_service": "other"}, {"services": []},
    {"services": [_service(argv=["bash", "-c", "x"])]},
    {"external": {"api": "http://evil:1"}},
    {"login": {"path": "login", "submit": "#go", "fields": [{"selector": "#u", "value": "x"}]}},
    {"path": "demo/setup/../us-1/web"},
])
def test_screenshot_request_is_validated(runner, tmp_path, change):
    _setup_dir(tmp_path)
    body = {"path": SETUP, "services": [_service()], "base_service": "web",
            "out": "setup/home.png", **change}
    with pytest.raises(ValueError):
        runner.op_screenshot(body)
    assert runner.OPS["screenshot"] is runner.op_screenshot


def test_programs_lists_only_installed_allowed_programs(monkeypatch):
    import runner as r
    monkeypatch.setattr(r.shutil, "which", lambda p: "/usr/bin/" + p if p in {"node", "npm"} else None)
    assert r.op_programs({}) == {"ok": True, "programs": ["node", "npm"]}


def _trace_zip(path, network=(), events=(), resources=None):
    import json
    import zipfile

    with zipfile.ZipFile(path, "w") as z:
        z.writestr("0-trace.network", "\n".join(json.dumps(
            {"type": "resource-snapshot", "snapshot": n}) for n in network))
        z.writestr("0-trace.trace", "\n".join(json.dumps(e) for e in events) + "\nnot json\n")
        for name, body in (resources or {}).items():
            z.writestr(f"resources/{name}", body)


def _trace_module():
    spec = importlib.util.spec_from_file_location("trace_evidence_under_test",
                                                  HERE / "trace_evidence.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_trace_evidence_lists_failed_requests_and_console_errors(tmp_path):
    def snap(method, url, status, sha="", mime="application/json"):
        return {"request": {"method": method, "url": url},
                "response": {"status": status, "content": {"_sha1": sha, "mimeType": mime}}}

    z = tmp_path / "trace.zip"
    _trace_zip(z, network=[
        snap("GET", "http://localhost:5200/admin/users", 200),
        snap("DELETE", "http://localhost:5200/api/admin/users/7?x=1", 500, "aa.json"),
        snap("DELETE", "http://localhost:5200/api/admin/users/7?x=1", 500, "aa.json"),  # same
        snap("GET", "http://localhost:5200/logo.png", 404, "bb.png", "image/png"),
        snap("POST", "http://localhost:5200/api/x", -1),
    ], events=[
        {"type": "console", "messageType": "error", "text": "TypeError: x is undefined"},
        {"type": "console", "messageType": "error",
         "text": "Failed to load resource: the server responded with a status of 500"},
        {"type": "console", "messageType": "log", "text": "hello"},
        {"type": "event", "method": "pageError",
         "params": {"error": {"error": {"message": "boom"}}}},
    ], resources={"aa.json": '{"error":\n "Internal server error"}', "bb.png": "\x89PNG"})
    out = _trace_module().evidence(str(z))
    assert out["http"] == [
        {"method": "DELETE", "url": "/api/admin/users/7?x=1", "status": 500,
         "body": '{"error": "Internal server error"}'},
        {"method": "GET", "url": "/logo.png", "status": 404, "body": ""},
        {"method": "POST", "url": "/api/x", "status": -1, "body": ""},
    ]
    assert out["console"] == ["TypeError: x is undefined", "Uncaught boom"]


def test_trace_evidence_survives_a_broken_trace(tmp_path):
    bad = tmp_path / "trace.zip"
    bad.write_bytes(b"not a zip")
    mod = _trace_module()
    assert mod.evidence(str(bad)) == {"http": [], "console": []}
    assert mod.evidence(str(tmp_path / "missing.zip")) == {"http": [], "console": []}


def test_a_failed_test_carries_its_trace_evidence(runner, tmp_path, monkeypatch):
    import json

    monkeypatch.setattr(runner, "TRACE_SCRIPT", str(HERE / "trace_evidence.py"))
    z = tmp_path / "trace.zip"
    _trace_zip(z, network=[{"request": {"method": "DELETE", "url": "http://h/api/u/1"},
                            "response": {"status": 500, "content": {}}}])

    def result(status, attach):
        return {"status": status, "error": {"message": "nope"} if status != "passed" else None,
                "attachments": attach}

    trace = {"name": "trace", "contentType": "application/zip", "path": str(z)}
    report = tmp_path / "report.json"
    report.write_text(json.dumps({"suites": [{"specs": [
        {"title": "AC1: ok", "tests": [{"results": [result("passed", [trace])]}]},
        {"title": "AC2: bad", "tests": [{"results": [result("failed", [trace])]}]},
        {"title": "AC3: bad, no trace", "tests": [{"results": [result("failed", [])]}]},
    ]}]}))
    tests, _ = runner._parse_report(report)
    assert "evidence" not in tests[0] and "evidence" not in tests[2]
    assert tests[1]["evidence"] == {"http": [{"method": "DELETE", "url": "/api/u/1",
                                              "status": 500, "body": ""}], "console": []}


def test_squash_leaves_one_commit_in_kemudis_words(runner, tmp_path):
    import subprocess

    def out(*args):
        return subprocess.run(["git", *args], cwd=d, capture_output=True, text=True,
                              check=True).stdout.strip()

    d = tmp_path / "demo" / "us-4" / "web"
    d.mkdir(parents=True)
    _git(d, "init", "-q", "-b", "main")
    _git(d, "config", "user.email", "agen@lain")
    _git(d, "config", "user.name", "x")
    _git(d, "config", "core.autocrlf", "false")
    (d / "a.txt").write_text("1\n")
    _git(d, "add", "-A")
    _git(d, "commit", "-q", "-m", "init")
    start = out("rev-parse", "HEAD")
    _git(d, "checkout", "-q", "-b", "awak/4-x")
    (d / "a.txt").write_text("rahasia\n")
    _git(d, "commit", "-q", "-am", "satu")
    (d / "a.txt").write_text("2\n")
    _git(d, "commit", "-q", "-am", "TG-9 #live dua")
    (d / "b.txt").write_text("sisa\n")
    here = {"path": "demo/us-4/web"}
    res = runner.op_commit({**here, "message": "sisa", "since": [start, start]})
    assert res["ok"] and res["committed"] and res["subjects"] == ["TG-9 #live dua", "satu"]
    assert runner.op_squash({**here, "onto": start, "main": start, "message": "TG-4 dua"})["ok"]
    assert out("log", "--format=%s|%ae|%P") == f"TG-4 dua|awak@kemudi.local|{start}\ninit|agen@lain|"
    assert out("show", "HEAD:a.txt") == "2" and out("status", "--porcelain") == ""

    # The default branch moved and was merged in: it stays a parent.
    one = out("rev-parse", "HEAD")
    _git(d, "checkout", "-q", "main")
    (d / "c.txt").write_text("main\n")
    _git(d, "add", "-A")
    _git(d, "commit", "-q", "-m", "main")
    main = out("rev-parse", "HEAD")
    _git(d, "checkout", "-q", "awak/4-x")
    _git(d, "merge", "-q", "--no-edit", "main")
    runner.op_squash({**here, "onto": one, "main": main, "message": "TG-4 tiga"})
    assert out("log", "-1", "--format=%P") == f"{one} {main}"

    # Work that was undone again leaves nothing, not an empty commit.
    two = out("rev-parse", "HEAD")
    (d / "a.txt").write_text("3\n")
    _git(d, "commit", "-q", "-am", "coba")
    _git(d, "revert", "--no-edit", "HEAD")
    assert runner.op_squash({**here, "onto": two, "main": main, "message": "m"}) == {
        "ok": True, "sha": two}
    assert out("rev-parse", "HEAD") == two
    # Asked again because the answer was lost: the same commit, not another.
    (d / "a.txt").write_text("4\n")
    _git(d, "commit", "-q", "-am", "empat")
    call = {**here, "onto": two, "main": main, "message": "TG-4 empat"}
    assert runner.op_squash(call) == runner.op_squash(call) == {
        "ok": True, "sha": out("rev-parse", "HEAD")}
    two = out("rev-parse", "HEAD")

    # The checkout's config is the agent's, and it does not get to sign.
    _git(d, "config", "author.email", "orang@kantor")
    _git(d, "config", "committer.email", "orang@kantor")
    (d / "a.txt").write_text("5\n")
    (d / ".git" / "index.lock").write_text("")  # left by a git that was killed
    assert runner.op_commit({**here, "since": [two]})["committed"]
    assert runner.op_squash({**here, "onto": two, "main": main, "message": "TG-4 lima"})["ok"]
    assert out("log", "-1", "--format=%ae %ce") == "awak@kemudi.local awak@kemudi.local"
    assert out("show", "HEAD:a.txt") == "5"

    # A run that only moves a file, committed or not, has done something.
    two = out("rev-parse", "HEAD")
    _git(d, "mv", "b.txt", "b2.txt")
    assert runner.op_commit({**here, "since": [two]})["committed"]
    runner.op_squash({**here, "onto": two, "main": main, "message": "TG-4 enam"})
    assert out("log", "-1", "--format=%s") == "TG-4 enam"
    assert "b2.txt" in out("ls-tree", "--name-only", "HEAD").split()
    two = out("rev-parse", "HEAD")
    for bad in ({"onto": "main", "main": main, "message": "m"},
                {"onto": two, "main": main, "message": " "}):
        assert "infra_error" in runner.op_squash({**here, **bad})
    assert "infra_error" in runner.op_commit({**here, "since": ["--all"]})
