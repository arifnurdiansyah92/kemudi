"""scripts/pod-repo-kit.py and the files it copies: a repo that got the kit
passes its own check, and the check holds."""

import importlib.util
import subprocess
import sys
from pathlib import Path

from kemudi_ai.awak import policy

from .awak_fakes import git
from .test_pod_guard import write

ROOT = Path(__file__).resolve().parents[3]


def kit():
    spec = importlib.util.spec_from_file_location("pod_repo_kit", ROOT / "scripts/pod-repo-kit.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_the_kit_lands_once_and_keeps_what_is_there(tmp_path):
    git(tmp_path, "init", "-q", "-b", "main")
    (tmp_path / "AGENTS.md").write_text("punya kami")
    written, kept = kit().install(tmp_path, "gitlab")
    assert kept == ["AGENTS.md"] and (tmp_path / "AGENTS.md").read_text() == "punya kami"
    assert ".gitlab/kemudi-policy.yml" in written and not (tmp_path / ".github").exists()
    (tmp_path / ".kemudi/check.py").write_text("lama")
    (tmp_path / ".kemudi/policy.toml").write_text("max_lines = 200\n")
    written, _ = kit().install(tmp_path, "gitlab")
    assert written == [".kemudi/check.py"]
    assert (tmp_path / ".kemudi/policy.toml").read_text() == "max_lines = 200\n"


def test_a_repo_with_the_kit_checks_its_pull_requests(tmp_path):
    git(tmp_path, "init", "-q", "-b", "main")
    git(tmp_path, "config", "user.email", "a@a")
    git(tmp_path, "config", "user.name", "a")
    kit().install(tmp_path, "github")
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-q", "-m", "kit")
    git(tmp_path, "checkout", "-q", "-b", "feat/1-copy")
    write(tmp_path, "src/locales/id.json", "{}\n")
    run = subprocess.run([sys.executable, ".kemudi/check.py", "--base", "main", "--safe-zone"],
                         cwd=tmp_path, capture_output=True, text=True)
    assert (run.returncode, run.stdout) == (0, "Tier 1, 1 line to review\n"), run.stderr


def test_the_kits_policy_names_what_the_documents_do():
    p = policy.load((ROOT / "docs/pod/repo-kit/.kemudi/policy.toml").read_text(encoding="utf-8"))
    assert p.max_lines == 400 and p.append_only == policy.APPEND_ONLY
    assert (p.tier3, p.tier1) == (policy.TIER3, policy.TIER1)
    assert policy.matches("apps/web/src/locales/id.json", p.safe_zone)


def test_both_hosts_ask_for_the_same_description():
    k = ROOT / "docs/pod/repo-kit"
    assert (k / ".github/pull_request_template.md").read_bytes() == (
        k / ".gitlab/merge_request_templates/Default.md").read_bytes()
