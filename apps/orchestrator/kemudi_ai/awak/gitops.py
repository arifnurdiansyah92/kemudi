"""Git plumbing the orchestrator owns.

The agent controls the workspace repo, so the orchestrator never runs git
*inside* it except a hardened `fetch` (no hooks, no fsmonitor, a fixed
upload-pack). Everything else happens in an orchestrator-owned bare repo,
and only `awak/us-<n>` branches are ever pushed to the remote.

The remote is a local path (the Kemudi repo at /host-git) or an SSH URL; for
SSH, `git_env` supplies GIT_SSH_COMMAND with a deploy key that exists on disk
only while one remote command runs.
"""

import os
import re
import shutil
import subprocess
import unicodedata
import uuid
from contextlib import AbstractContextManager, contextmanager
from pathlib import Path
from typing import Callable, Iterator

# `awak/us-<ref>` (stock boards, every job from before) or `awak/<ref>-<name>`.
BRANCH_RE = re.compile(r"awak/(?:us-(\d+)|(\d+)-[a-z0-9]+(?:-[a-z0-9]+)*)\Z")
# Path parts of a story checkout, <workspace>/<slug>/us-<ref>/<repo name>; the
# runner validates the same shapes (infra/runner/runner.py PATH_RE).
SLUG_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,99}")
REPO_NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")
AWAK_EMAIL = "awak@kemudi.local"  # the author of commits made in a workspace
# Passed as GIT_CONFIG_* environment ("command line" scope), so every git
# process inherits it, including the upload-pack a local fetch spawns. The
# workspace belongs to another uid (Awak), hence safe.directory.
SAFE_CONFIG = {
    "core.hooksPath": "/dev/null",
    "core.fsmonitor": "false",
    "protocol.file.allow": "always",
    "safe.directory": "*",
}
UPLOAD_PACK = ("git -c core.hooksPath=/dev/null -c core.fsmonitor=false "
               "-c 'safe.directory=*' upload-pack")

# A fixed environment for remote commands, or a factory that yields one for the
# duration of a single command (so a decrypted key file is deleted right after).
GitEnv = dict[str, str] | Callable[[], AbstractContextManager[dict[str, str]]] | None


class GitError(Exception):
    pass


class MergeConflict(GitError):
    """The branch does not merge cleanly onto the default branch."""


class PushRejected(GitError):
    """The remote refused a (non-forced) push: its branch moved."""


class BranchMoved(GitError):
    """The remote branch holds commits Awak did not push."""


def branch_for(ref: int, subject: str = "") -> str:
    """`awak/us-<ref>`, or with a subject `awak/<ref>-<name>`. Kept on the job
    from its first pick; never worked out again (a subject can change)."""
    if not subject:
        return f"awak/us-{ref}"
    text = unicodedata.normalize("NFKD", subject).encode("ascii", "ignore").decode().lower()
    name = ""
    for word in re.findall(r"[a-z0-9]+", text):
        if len(name) + len(word) + 1 > 40:
            break
        name = f"{name}-{word}" if name else word
    return f"awak/{ref}-{name or 'story'}"


def ref_of(branch: str) -> int:
    m = BRANCH_RE.match(branch)
    if m is None:
        raise GitError(f"refusing branch {branch!r}")
    return int(m.group(1) or m.group(2))


def git_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    """The hardened environment every orchestrator git process runs with."""
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": "/tmp",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_CONFIG_COUNT": str(len(SAFE_CONFIG)),
    }
    for i, (k, v) in enumerate(SAFE_CONFIG.items()):
        env[f"GIT_CONFIG_KEY_{i}"] = k
        env[f"GIT_CONFIG_VALUE_{i}"] = v
    env.update(extra or {})
    return env


def _git(*args: str, git_dir: str | None = None, cwd: str | None = None, timeout=300,
         env_extra: dict[str, str] | None = None) -> str:
    cmd = ["git"]
    if git_dir:
        cmd += ["--git-dir", git_dir]
    cmd += list(args)
    # `replace`: a diff may hold bytes that are not UTF-8.
    p = subprocess.run(cmd, cwd=cwd, env=git_env(env_extra), capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=timeout)
    if p.returncode != 0:
        raise GitError(f"git {' '.join(args[:2])} failed: {p.stderr.strip()[:500]}")
    return p.stdout.strip()


def list_dirs(bare: str, branch: str, path: str = "") -> list[str]:
    """Directory names under `path` on `branch` of a bare repo (`ls-tree`, no
    checkout); [] when the path or branch does not exist."""
    spec = f"refs/heads/{branch}:{path}" if path else f"refs/heads/{branch}"
    try:
        out = _git("ls-tree", "-z", spec, git_dir=bare, timeout=30)
    except GitError:
        return []
    names = []
    for entry in out.split("\0"):
        meta, _, name = entry.partition("\t")
        if name and meta.split(" ")[1:2] == ["tree"]:
            names.append(name)
    return sorted(names)


class Repo:
    def __init__(self, bare: str, remote: str, workspace: str, uid: int,
                 default_branch: str = "main", subdir: str = "", git_env: GitEnv = None,
                 scratch_dir: str | None = None, slug: str = "", name: str = ""):
        self.scratch_dir = scratch_dir
        # The project and the repo's name: they place its checkouts.
        self.slug = slug
        self.name = name
        self.bare = bare
        self.remote = remote
        self.workspace = workspace
        self.uid = uid
        self.default_branch = default_branch
        self.subdir = subdir
        self.git_env = git_env

    @property
    def host_git(self) -> str:  # iteration 1 name
        return self.remote

    @contextmanager
    def _remote_env(self) -> Iterator[dict[str, str]]:
        if callable(self.git_env):
            with self.git_env() as env:
                yield env
        else:
            yield dict(self.git_env or {})

    def ensure_bare(self) -> None:
        if not Path(self.bare, "HEAD").exists():
            Path(self.bare).parent.mkdir(parents=True, exist_ok=True)
            _git("init", "--bare", self.bare)

    def sync_default(self) -> str:
        """Bring the remote's default branch into the bare repo; returns its sha."""
        self.ensure_bare()
        d = self.default_branch
        with self._remote_env() as env:
            _git("fetch", "--no-tags", self.remote, f"+refs/heads/{d}:refs/heads/{d}",
                 git_dir=self.bare, env_extra=env)
        return _git("rev-parse", f"refs/heads/{d}", git_dir=self.bare)

    sync_main = sync_default  # iteration 1 name

    def has_branch(self, branch: str) -> bool:
        try:
            _git("rev-parse", "--verify", f"refs/heads/{branch}", git_dir=self.bare)
            return True
        except GitError:
            return False

    def has_commit(self, sha: str) -> bool:
        try:
            _git("cat-file", "-e", f"{sha}^{{commit}}", git_dir=self.bare)
            return True
        except GitError:
            return False

    def sha(self, branch: str) -> str:
        return _git("rev-parse", f"refs/heads/{branch}", git_dir=self.bare)

    def root(self, branch: str) -> Path:
        """The story's folder, `<workspace>/<slug>/us-<ref>`: the story's repo and
        the project's other repos sit side by side in it. Per project, so two
        projects' US #1 never share a folder."""
        ref = ref_of(branch)
        if not SLUG_RE.fullmatch(self.slug) or not REPO_NAME_RE.fullmatch(self.name):
            raise GitError(f"no workspace for repo {self.name!r} of project {self.slug!r}")
        return Path(self.workspace) / self.slug / f"us-{ref}"

    def job_dir(self, branch: str) -> Path:
        return self.root(branch) / self.name

    def prepare(self, branch: str) -> Path:
        """A fresh clone for the attempt, on the branch (new from the default
        branch, or the previous attempt's tip for rework). The whole story
        folder starts empty: siblings are cloned again by `checkout_default`."""
        if not BRANCH_RE.match(branch):
            raise GitError(f"refusing branch {branch!r}")
        root, d = self.root(branch), self.job_dir(branch)
        if root.exists():
            shutil.rmtree(root, onerror=_force_remove)
        root.mkdir(parents=True)
        start = branch if self.has_branch(branch) else self.default_branch
        _git("clone", "--no-tags", "--branch", start, self.bare, str(d))
        if start != branch:
            _git("checkout", "-b", branch, cwd=str(d))
        # The clone points at the bare repo; drop the remote so nothing in the
        # workspace knows where it came from or can push back.
        _git("remote", "remove", "origin", cwd=str(d))
        _git("config", "user.name", "Awak", cwd=str(d))
        _git("config", "user.email", AWAK_EMAIL, cwd=str(d))
        exclude = d / ".git" / "info" / "exclude"
        exclude.parent.mkdir(parents=True, exist_ok=True)
        with exclude.open("a") as fh:
            fh.write("\n.qa/\nnode_modules/\n")
        _chown(d, self.uid)
        return d

    def merge_default(self, branch: str) -> list[str] | None:
        """Bring the default branch into the story's workspace (after
        `prepare`), so a branch made before other stories landed is worked on,
        checked and tested with them. None: the branch already has it. []:
        merged cleanly (a merge commit). Otherwise the conflicted paths: the
        merge is left open with its conflict markers, for the coder to resolve
        and commit."""
        if not BRANCH_RE.match(branch):
            raise GitError(f"refusing branch {branch!r}")
        d = str(self.job_dir(branch))
        _git("fetch", "--quiet", "--no-tags", self.bare, self.default_branch, cwd=d)
        p = subprocess.run(["git", "merge-base", "--is-ancestor", "FETCH_HEAD", "HEAD"],
                           cwd=d, env=git_env(), capture_output=True, text=True, timeout=60)
        if p.returncode == 0:
            return None
        conflicts: list[str] = []
        try:
            _git("merge", "--no-ff", "--no-edit", "-m",
                 f"Merge {self.default_branch} into {branch}", "FETCH_HEAD", cwd=d)
        except GitError:
            out = _git("diff", "--name-only", "--diff-filter=U", cwd=d)
            conflicts = [line for line in out.splitlines() if line]
            if not conflicts:
                raise
        _chown(Path(d), self.uid)
        return conflicts

    def checkout_default(self, branch: str) -> Path:
        """This repo at its default branch in story `branch`'s folder: read-only
        context for a story of another repo of the project. Nothing in it is
        ever collected; no remote, like prepare()."""
        return self._clone_default(self.job_dir(branch))

    def setup_dir(self) -> Path:
        """`<workspace>/<slug>/setup/<repo name>`: the Setup Assistant's checkout."""
        if not SLUG_RE.fullmatch(self.slug) or not REPO_NAME_RE.fullmatch(self.name):
            raise GitError(f"no workspace for repo {self.name!r} of project {self.slug!r}")
        return Path(self.workspace) / self.slug / "setup" / self.name

    def checkout_setup(self) -> Path:
        """This repo at its default branch in the project's setup folder (fresh)."""
        return self._clone_default(self.setup_dir(), exclude=True)

    def _clone_default(self, d: Path, exclude: bool = False) -> Path:
        if d.exists():
            shutil.rmtree(d, onerror=_force_remove)
        d.parent.mkdir(parents=True, exist_ok=True)
        _git("clone", "--no-tags", "--quiet", "--branch", self.default_branch, self.bare, str(d))
        _git("remote", "remove", "origin", cwd=str(d))
        if exclude:
            f = d / ".git" / "info" / "exclude"
            f.parent.mkdir(parents=True, exist_ok=True)
            with f.open("a") as fh:
                fh.write("\n.qa/\nnode_modules/\n")
        _chown(d, self.uid)
        return d

    def collect(self, branch: str) -> str:
        """Fetch the branch from the workspace into the bare repo (hardened)."""
        if not BRANCH_RE.match(branch):
            raise GitError(f"refusing branch {branch!r}")
        d = self.job_dir(branch)
        _git("fetch", "--no-tags", "--upload-pack", UPLOAD_PACK, str(d),
             f"+refs/heads/{branch}:refs/heads/{branch}", git_dir=self.bare)
        return self.sha(branch)

    def diff_from_main(self, branch: str) -> str:
        return _git("diff", f"refs/heads/{self.default_branch}...refs/heads/{branch}",
                    git_dir=self.bare, timeout=120)

    def changed_files(self, branch: str) -> list[str]:
        """Every path the branch touches. `--no-renames`: a rename lists both its
        old (deleted) and new path, so a move out of a denied path is caught."""
        out = _git("diff", "--name-only", "--no-renames",
                   f"refs/heads/{self.default_branch}...refs/heads/{branch}", git_dir=self.bare)
        return [line for line in out.splitlines() if line]

    # What the pod guard rails read (pod_guard.py), from the bare repo only.
    def merge_base(self, a: str, b: str) -> str:
        return _git("merge-base", a, b, git_dir=self.bare)

    def diff_stat(self, base: str, sha: str) -> tuple[str, str]:
        """(`--name-status`, `--numstat`) of base..sha, NUL-separated, for
        policy.parse_changes."""
        return tuple(_git("diff", "-z", how, "-M", base, sha, git_dir=self.bare)
                     for how in ("--name-status", "--numstat"))

    def changed(self, a: str, b: str) -> set[str]:
        """The paths that differ between two commits, a renamed file's both."""
        out = _git("diff", "--name-only", "--no-renames", "-z", a, b, git_dir=self.bare)
        return {p for p in out.split("\0") if p}

    def file_at(self, rev: str, path: str) -> str | None:
        try:
            return _git("cat-file", "blob", f"{rev}:{path}", git_dir=self.bare)
        except GitError:
            return None

    def blob(self, rev: str, path: str) -> str:
        """The object id of a file, '' when it is not there: two versions are
        the same when their ids are."""
        try:
            return _git("rev-parse", "--verify", "--quiet", f"{rev}:{path}", git_dir=self.bare)
        except GitError:
            return ""

    def commits(self, base: str, sha: str) -> list[tuple[str, str]]:
        """(sha, author email) of the branch's own commits, newest first (not
        those that came in with the default branch)."""
        out = _git("log", "--first-parent", "--format=%H %ae", f"{base}..{sha}",
                   git_dir=self.bare)
        return [tuple(line.split(" ", 1)) for line in out.splitlines() if " " in line]

    def reset_branch(self, branch: str, sha: str) -> None:
        ref_of(branch)
        _git("update-ref", f"refs/heads/{branch}", sha, git_dir=self.bare)

    def remote_branch(self, branch: str) -> str:
        """The remote's tip of an Awak branch; '' when it is not there."""
        ref_of(branch)
        with self._remote_env() as env:
            out = _git("ls-remote", self.remote, f"refs/heads/{branch}", git_dir=self.bare,
                       env_extra=env)
        return out.split()[0] if out else ""

    def branches_of(self, ref: int) -> list[str]:
        """The remote's `awak/<ref>-...` branches, without the `-gagal` copies
        kept of failed work: a person may have made the card's branch, under
        their own short name, to commit the acceptance test first."""
        with self._remote_env() as env:
            out = _git("ls-remote", self.remote, f"refs/heads/awak/{int(ref)}-*",
                       git_dir=self.bare, env_extra=env)
        names = [line.split("\t", 1)[1].removeprefix("refs/heads/")
                 for line in out.splitlines() if "\t" in line]
        return sorted(n for n in names
                      if BRANCH_RE.match(n) and not re.search(r"-gagal(-\d+)?$", n))

    def adopt(self, branch: str, pushed: str, sent: str = "") -> str:
        """Before an attempt: commits a person added on top of what Awak pushed
        (`pushed`; '' before its first push) become the branch's tip. Returns
        the new tip, or '' when there is nothing new. History that does not
        follow from `pushed` raises BranchMoved. `sent`: the commit this card
        last tried to push; the push may have arrived without its answer."""
        tip = self.remote_branch(branch)
        if not tip or tip == pushed:
            return ""
        with self._remote_env() as env:
            _git("fetch", "--no-tags", self.remote, f"+refs/heads/{branch}:refs/kemudi/remote",
                 git_dir=self.bare, env_extra=env)
        author = _git("log", "-1", "--format=%ae", tip, git_dir=self.bare)
        if pushed and not self.is_ancestor(pushed, tip):
            raise BranchMoved(f"branch {branch} was rewritten on the remote")
        if not pushed and author == AWAK_EMAIL and tip != sent:
            # Another project's, or an earlier database's: not this card's work.
            raise BranchMoved(f"branch {branch} already exists and this card never pushed it")
        _git("update-ref", f"refs/heads/{branch}", tip, git_dir=self.bare)
        return tip

    def push_branch(self, branch: str, known: str | None = None) -> None:
        """Push an Awak branch. `known`: the tip Awak last saw there. A remote
        tip that is neither that nor gone is a person's work: never
        overwritten. The lease closes the moment between the look and the push."""
        if not BRANCH_RE.match(branch):
            raise GitError(f"refusing to push {branch!r}")
        expected = self.remote_branch(branch)
        if expected == self.sha(branch):
            return  # an earlier push arrived, only its answer was lost
        if known is not None and expected not in ("", known):
            raise BranchMoved(f"branch {branch} has new commits on the remote")
        ref = f"refs/heads/{branch}"
        with self._remote_env() as env:
            try:
                _git("push", f"--force-with-lease={ref}:{expected}", self.remote,
                     f"{ref}:{ref}", git_dir=self.bare, env_extra=env)
            except GitError as e:
                if "stale info" in str(e) or "rejected" in str(e):
                    raise BranchMoved(f"branch {branch} has new commits on the remote") from e
                raise

    push_host = push_branch  # iteration 1 name

    # ------------------------------------------------------------- merging
    def is_ancestor(self, a: str, b: str) -> bool:
        """Whether commit `a` is an ancestor of (or equal to) `b`."""
        p = subprocess.run(["git", "--git-dir", self.bare, "merge-base", "--is-ancestor", a, b],
                           env=git_env(), capture_output=True, text=True, timeout=60)
        if p.returncode not in (0, 1):
            raise GitError(f"git merge-base failed: {p.stderr.strip()[:500]}")
        return p.returncode == 0

    def _scratch_root(self) -> Path:
        return Path(self.scratch_dir) if self.scratch_dir else Path(self.bare).parent / "scratch"

    def merge_commit(self, onto: str, branch_sha: str, message: str, ref: str) -> str:
        """`merge --no-ff` of `branch_sha` onto `onto` in an orchestrator-owned
        scratch clone; the result is stored in the bare repo as `ref`
        (refs/kemudi/merge/...) and its sha returned. Conflict -> MergeConflict."""
        if not ref.startswith("refs/kemudi/merge/"):
            raise GitError(f"refusing merge ref {ref!r}")
        root = self._scratch_root()
        root.mkdir(parents=True, exist_ok=True)
        d = root / uuid.uuid4().hex
        try:
            _git("clone", "--no-tags", "--quiet", "--no-checkout", self.bare, str(d))
            _git("checkout", "--quiet", "--detach", onto, cwd=str(d))
            ident = ["-c", "user.name=Kemudi", "-c", "user.email=kemudi@kemudi.local"]
            try:
                _git(*ident, "merge", "--no-ff", "--no-edit", "-m", message, branch_sha,
                     cwd=str(d))
            except GitError as e:
                raise MergeConflict(str(e)) from e
            sha = _git("rev-parse", "HEAD", cwd=str(d))
            _git("update-ref", "-d", ref, git_dir=self.bare)
            _git("push", "--quiet", self.bare, f"{sha}:{ref}", cwd=str(d))
            return sha
        finally:
            if d.exists():
                shutil.rmtree(d, onerror=_force_remove)

    def prepare_at(self, branch: str, ref: str, sha: str) -> Path:
        """The job workspace as a detached checkout of `ref` (expected at `sha`),
        for re-running the gates on a merge result. No remote, like prepare()."""
        if not BRANCH_RE.match(branch):
            raise GitError(f"refusing branch {branch!r}")
        d = self.job_dir(branch)
        if d.exists():
            shutil.rmtree(d, onerror=_force_remove)
        _git("clone", "--no-tags", "--quiet", "--no-checkout", self.bare, str(d))
        _git("fetch", "--quiet", "--no-tags", "origin", f"+{ref}:refs/kemudi/target", cwd=str(d))
        _git("checkout", "--quiet", "--detach", "refs/kemudi/target", cwd=str(d))
        if _git("rev-parse", "HEAD", cwd=str(d)) != sha:
            raise GitError(f"{ref} is not at {sha[:8]}")
        _git("remote", "remove", "origin", cwd=str(d))
        _git("update-ref", "-d", "refs/kemudi/target", cwd=str(d))
        exclude = d / ".git" / "info" / "exclude"
        exclude.parent.mkdir(parents=True, exist_ok=True)
        with exclude.open("a") as fh:
            fh.write("\n.qa/\nnode_modules/\n")
        _chown(d, self.uid)
        return d

    def push_default(self, sha: str) -> None:
        """Push `sha` to the remote's default branch. Never forced: if the
        remote moved, git refuses and PushRejected is raised."""
        with self._remote_env() as env:
            try:
                _git("push", self.remote, f"{sha}:refs/heads/{self.default_branch}",
                     git_dir=self.bare, env_extra=env)
            except GitError as e:
                text = str(e).lower()
                if any(w in text for w in ("rejected", "non-fast-forward", "fetch first")):
                    raise PushRejected(str(e)) from e
                raise


def _force_remove(func, path, _exc) -> None:
    # git object files are read-only; Windows refuses to delete those.
    os.chmod(path, 0o700)
    func(path)


def _chown(path: Path, uid: int) -> None:
    if getattr(os, "geteuid", lambda: -1)() != 0:
        return
    for root, dirs, files in os.walk(path):
        os.chown(root, uid, uid)
        for name in files:
            os.lchown(os.path.join(root, name), uid, uid)
