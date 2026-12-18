#!/usr/bin/env python3
"""What a change may touch, how large it may be and who has to look at it.

One file for both sides: Awak checks its own work with it, and a repo's CI
runs the same file on everybody's pull requests (scripts/pod-repo-kit.py
copies it to `.kemudi/check.py`), so the rules hold while Kemudi is down.
Python 3.11, standard library only.

The rules are `.kemudi/policy.toml` on the DEFAULT branch, never the one
being checked: a change cannot loosen the rules it is measured by.

    python .kemudi/check.py --base origin/main              # any pull request
    python .kemudi/check.py --base origin/main --safe-zone  # a safe-zone change
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tomllib
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

PATH = ".kemudi/policy.toml"
AGENT = "awak@kemudi.local"  # whose commits an agent wrote
MAX_LINES = 400
SAFE_ZONE_LINES = 100

# An agent never edits what decides whether its work is right, or what steers
# its next run.
PROTECTED = ("tests/acceptance/**", "**/tests/acceptance/**", ".kemudi/**", ".github/**",
             ".gitlab-ci.yml", ".gitlab/**", "**/CODEOWNERS", "**/AGENTS.md")
APPEND_ONLY = ("**/migrations/**",)
TIER3 = ("**/auth/**", "**/login*", "**/payment*/**", "**/migrations/**", "infra/**",
         "**/Dockerfile*", "**/docker-compose*", "**/*.tf", ".github/**", ".gitlab-ci.yml",
         ".kemudi/**")
TIER1 = ("docs/**", "**/*.md", "**/locales/**", "tests/**", "**/*.test.*", "**/*.spec.*")
GENERATED = ("**/package-lock.json", "**/pnpm-lock.yaml", "**/yarn.lock", "**/uv.lock",
             "**/poetry.lock", "**/Pipfile.lock", "**/Cargo.lock", "**/composer.lock",
             "**/Gemfile.lock", "**/go.sum", "**/*.gen.*", "**/*.min.js", "**/*.snap")
LOCKS = {"package-lock.json": "package.json", "pnpm-lock.yaml": "package.json",
         "yarn.lock": "package.json", "uv.lock": "pyproject.toml", "poetry.lock": "pyproject.toml",
         "Pipfile.lock": "Pipfile", "Cargo.lock": "Cargo.toml", "composer.lock": "composer.json",
         "Gemfile.lock": "Gemfile", "go.sum": "go.mod"}
# Manifests this file does not read entry by entry: any change counts.
OTHER_MANIFESTS = {"go.mod", "Cargo.toml", "composer.json", "Gemfile", "Pipfile", "pom.xml",
                   "build.gradle", "build.gradle.kts", "requirements.in"}


# --- paths -------------------------------------------------------------------------


def _regex(pattern: str) -> re.Pattern[str]:
    """`*` stays inside one folder, `**` crosses them (fnmatch mixes the two up)."""
    out, i = "", 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out, i = out + "(?:.*/)?", i + 3
        elif pattern.startswith("**", i):
            out, i = out + ".*", i + 2
        elif pattern[i] == "*":
            out, i = out + "[^/]*", i + 1
        elif pattern[i] == "?":
            out, i = out + "[^/]", i + 1
        else:
            out, i = out + re.escape(pattern[i]), i + 1
    return re.compile(out + r"\Z")


def matches(path: str, patterns: Iterable[str]) -> bool:
    return any(_regex(p.strip().lstrip("/")).match(path) for p in patterns if p.strip())


# --- the policy ------------------------------------------------------------------------


@dataclass(frozen=True)
class Policy:
    """`found` False: the repo has no policy file. Then nobody has said what
    is safe, so every change is Tier 3 and the safe zone is empty."""

    found: bool = False
    max_lines: int = MAX_LINES
    protected: tuple[str, ...] = PROTECTED
    append_only: tuple[str, ...] = APPEND_ONLY
    tier3: tuple[str, ...] = TIER3
    tier1: tuple[str, ...] = TIER1
    safe_zone: tuple[str, ...] = ()
    generated: tuple[str, ...] = GENERATED


class PolicyError(ValueError):
    pass


def load(text: str | None) -> Policy:
    if text is None:
        return Policy()
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise PolicyError(f"{PATH} does not parse: {e}") from e
    known = {"max_lines", "protected", "append_only", "tier3", "tier1", "safe_zone", "generated"}
    unknown = set(data) - known
    if unknown:
        # A misspelt key would silently drop a rule.
        raise PolicyError(f"{PATH}: unknown key {', '.join(sorted(unknown))}")
    kw: dict = {"found": True}
    for key, value in data.items():
        if key == "max_lines":
            if not isinstance(value, int) or isinstance(value, bool) or value < 1:
                raise PolicyError(f"{PATH}: max_lines is a number above 0")
            kw[key] = value
        elif not isinstance(value, list) or not all(isinstance(v, str) for v in value):
            raise PolicyError(f"{PATH}: {key} is a list of paths")
        else:
            kw[key] = tuple(value)
    # These hold whatever the file says: it can add to them, not drop them.
    kw["protected"] = tuple(dict.fromkeys((*PROTECTED, *kw.get("protected", ()))))
    return Policy(**kw)


# --- what changed --------------------------------------------------------------------------


@dataclass(frozen=True)
class Change:
    path: str
    status: str  # A M D R
    added: int = 0
    deleted: int = 0
    old: str = ""  # where a renamed file came from
    binary: bool = False


def parse_changes(status: str, numstat: str) -> list[Change]:
    """From `git diff -z --name-status -M` and `git diff -z --numstat -M`."""
    counts: dict[str, tuple[int, int, bool]] = {}
    parts = numstat.split("\0")
    i = 0
    while i < len(parts) and parts[i]:
        added, deleted, path = parts[i].split("\t", 2)
        if not path:  # a rename: the two names follow
            path, i = parts[i + 2], i + 2
        binary = added == "-"
        counts[path] = (0 if binary else int(added), 0 if binary else int(deleted), binary)
        i += 1
    out = []
    parts = status.split("\0")
    i = 0
    while i < len(parts) and parts[i]:
        kind, old = parts[i][0], ""
        if kind in "RC":
            old, path, i = parts[i + 1], parts[i + 2], i + 3
        else:
            path, i = parts[i + 1], i + 2
        added, deleted, binary = counts.get(path, (0, 0, False))
        out.append(Change(path, "A" if kind == "C" else kind, added, deleted,
                          old if kind == "R" else "", binary))
    return out


def size(policy: Policy, changes: list[Change]) -> tuple[int, list[str]]:
    """(the lines a reviewer has to read, the files left out of that count):
    generated files, binaries and the acceptance tests people wrote."""
    total, left_out = 0, []
    for c in changes:
        if c.binary or matches(c.path, policy.generated) or matches(
                c.path, ("tests/acceptance/**", "**/tests/acceptance/**")):
            left_out.append(c.path)
        else:
            total += c.added + c.deleted
    return total, left_out


def largest(policy: Policy, changes: list[Change], n: int = 5) -> list[tuple[str, int]]:
    skipped = set(size(policy, changes)[1])
    rows = [(c.path, c.added + c.deleted) for c in changes if c.path not in skipped]
    return sorted(rows, key=lambda r: -r[1])[:n]


def tier(policy: Policy, changes: list[Change]) -> int:
    """The review tier the paths ask for. A person may ask for more, not less."""
    paths = [p for c in changes for p in (c.path, c.old) if p]
    if not policy.found or any(matches(p, policy.tier3) for p in paths):
        return 3
    return 1 if paths and all(matches(p, policy.tier1) for p in paths) else 2


def protected(policy: Policy, changes: list[Change]) -> list[str]:
    """Files an agent must not have touched; moving one is a change to it."""
    return [p for c in changes for p in (c.path, c.old) if p and matches(p, policy.protected)]


def rewritten(policy: Policy, changes: list[Change]) -> list[str]:
    """Append-only files (migrations) that were changed, renamed or deleted."""
    return [c.old or c.path for c in changes
            if c.status != "A" and matches(c.old or c.path, policy.append_only)]


def outside_safe_zone(policy: Policy, changes: list[Change]) -> list[str]:
    return [c.path for c in changes if not matches(c.path, policy.safe_zone)
            or (c.old and not matches(c.old, policy.safe_zone))]


# --- dependencies ------------------------------------------------------------------------------


def _name(requirement: str) -> tuple[str, str]:
    m = re.match(r"\s*([A-Za-z0-9][\w.\-]*)(.*)", requirement)
    if m is None:
        return requirement.strip(), ""
    return re.sub(r"[-_.]+", "-", m.group(1)).lower(), re.sub(r"\s+", "", m.group(2))


def _entries(path: str, text: str) -> dict[tuple[str, str], str]:
    """{(group, package): version} of one manifest."""
    name = path.rsplit("/", 1)[-1]
    out: dict[tuple[str, str], str] = {}
    if name == "package.json":
        data = json.loads(text or "{}")
        for group in ("dependencies", "devDependencies", "peerDependencies",
                      "optionalDependencies", "overrides", "resolutions"):
            for k, v in (data.get(group) or {}).items():
                out[group, k] = str(v)
        for k, v in ((data.get("pnpm") or {}).get("overrides") or {}).items():
            out["overrides", k] = str(v)
    elif name == "pyproject.toml":
        data = tomllib.loads(text or "")
        project = data.get("project") or {}
        groups = {"dependencies": project.get("dependencies") or []}
        groups |= {f"extra:{k}": v for k, v in (project.get("optional-dependencies") or {}).items()}
        groups |= {f"group:{k}": v for k, v in (data.get("dependency-groups") or {}).items()}
        groups["build"] = (data.get("build-system") or {}).get("requires") or []
        for group, rows in groups.items():
            for row in rows:
                if isinstance(row, str):
                    k, v = _name(row)
                    out[group, k] = v
        poetry = (data.get("tool") or {}).get("poetry") or {}
        tables = {"poetry": poetry, **(poetry.get("group") or {})}
        for group, table in tables.items():
            for k, v in (table.get("dependencies") or {}).items():
                out[f"poetry:{group}", k.lower()] = json.dumps(v, sort_keys=True)
    else:  # requirements*.txt
        for line in (text or "").splitlines():
            line = line.split("#", 1)[0].strip()
            if line:
                k, v = _name(line) if not line.startswith("-") else (line, "")
                out["", k] = v
    return out


Read = Callable[[str], str | None]


def dependency_changes(changes: list[Change], before: list[Read], after: Read) -> list[str]:
    """New packages, changed versions, and lockfiles that moved without a
    package in their manifest. Removing a package is fine. `before`: the
    versions that are accepted already (the default branch, and what a person
    committed)."""
    out: list[str] = []
    moved: list[str] = []  # manifests with another list of packages than before

    def accepted(c: Change) -> bool:
        return any(b(c.old or c.path) == after(c.path) for b in before)

    for c in changes:
        name = c.path.rpartition("/")[2]
        listed = name in ("package.json", "pyproject.toml") or re.fullmatch(
            r"requirements[\w.\-]*\.txt", name)
        if not listed and name not in OTHER_MANIFESTS:
            continue
        if c.status == "D":
            moved.append(c.path)
            continue
        if accepted(c):
            continue
        if not listed:
            moved.append(c.path)
            out.append(f"{c.path}: changed")
            continue
        try:
            old = [_entries(c.path, b(c.old or c.path) or "") for b in before]
            new = _entries(c.path, after(c.path) or "")
        except (ValueError, TypeError, AttributeError):
            moved.append(c.path)
            out.append(f"{c.path}: cannot be read")
            continue
        if new not in old:
            moved.append(c.path)
        for key, version in new.items():
            was = [o[key] for o in old if key in o]
            if version not in was:
                out.append(f"{c.path}: {key[1]} {version}".strip()
                           + (f" (was {was[0]})" if was and was[0] else ""))
    for c in changes:
        folder, _, name = c.path.rpartition("/")
        if name not in LOCKS or c.status == "D" or accepted(c):
            continue
        # A changed script in package.json is no reason for another lockfile.
        if not any(m.rpartition("/")[2] == LOCKS[name]
                   and (not folder or m.startswith(folder + "/")) for m in moved):
            out.append(f"{c.path}: changed without a package in {LOCKS[name]}")
    return out


# --- everything together ------------------------------------------------------------------------


@dataclass
class Report:
    tier: int
    lines: int
    max_lines: int
    left_out: list[str] = field(default_factory=list)
    largest: list[tuple[str, int]] = field(default_factory=list)
    protected: list[str] = field(default_factory=list)
    rewritten: list[str] = field(default_factory=list)
    dependencies: list[str] = field(default_factory=list)
    migrations: list[str] = field(default_factory=list)
    policy_found: bool = True

    @property
    def too_large(self) -> bool:
        return self.lines > self.max_lines

    @property
    def risks(self) -> list[str]:
        """For the pull request text ("Dampak risiko")."""
        return [name for name, hit in (("migrasi", self.migrations),
                                       ("dependensi", self.dependencies)) if hit]


def check(policy: Policy, changes: list[Change], before: list[Read], after: Read) -> Report:
    lines, left_out = size(policy, changes)
    return Report(
        tier=tier(policy, changes), lines=lines, max_lines=policy.max_lines, left_out=left_out,
        largest=largest(policy, changes), protected=protected(policy, changes),
        rewritten=rewritten(policy, changes),
        dependencies=dependency_changes(changes, before, after),
        migrations=[c.path for c in changes if matches(c.path, policy.append_only)],
        policy_found=policy.found)


# --- the command, for CI -----------------------------------------------------------------------------


def _git(*args: str) -> str | None:
    r = subprocess.run(["git", *args], capture_output=True, text=True, encoding="utf-8",
                       errors="replace")
    return r.stdout if r.returncode == 0 else None


def touched_by(author: str, base: str, head: str) -> set[str]:
    """Files an author's commits changed. A merge commit counts against its
    first parent: Awak's own commit may carry the default branch along."""
    out = _git("log", "-z", "--format=", "--name-only", "--no-renames", "-m", "--first-parent",
               f"--author={author}", f"{base}..{head}") or ""
    return {p.strip("\n") for p in out.split("\0") if p.strip("\n")}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Kemudi's change policy for this repo.")
    ap.add_argument("--base", default="origin/main", help="the branch this one goes into")
    ap.add_argument("--head", default="HEAD")
    ap.add_argument("--agent", default=AGENT, metavar="EMAIL",
                    help="the author of an agent's commits: files only people may change, and "
                         "dependencies, are checked in those (default: %(default)s)")
    ap.add_argument("--safe-zone", action="store_true", help="a safe-zone change: only listed paths, and fewer lines")
    ap.add_argument("--allow-large", action="store_true",
                    help="a person accepted the size, with a reason in the pull request")
    ap.add_argument("--tier", type=int, choices=(1, 2, 3), help="the tier the author gave it")
    a = ap.parse_args(argv)
    span = f"{a.base}...{a.head}"
    status = _git("diff", "-z", "--name-status", "-M", span)
    numstat = _git("diff", "-z", "--numstat", "-M", span)
    merge_base = (_git("merge-base", a.base, a.head) or "").strip()
    if status is None or numstat is None or not merge_base:
        print(f"check: cannot compare {span}; fetch the base branch with its history",
              file=sys.stderr)
        return 2
    try:
        policy = load(_git("show", f"{a.base}:{PATH}"))
    except PolicyError as e:
        print(f"check: {e}", file=sys.stderr)
        return 2
    changes = parse_changes(status, numstat)
    r = check(policy, changes, [lambda p: _git("show", f"{merge_base}:{p}")],
              lambda p: _git("show", f"{a.head}:{p}"))
    errors = []
    limit = min(policy.max_lines, SAFE_ZONE_LINES) if a.safe_zone else policy.max_lines
    if r.lines > limit and not a.allow_large:
        errors.append(f"{r.lines} lines to review, over the limit of {limit}. Split it. Largest: "
                      + ", ".join(f"{p} ({n})" for p, n in r.largest))
    if a.safe_zone:
        outside = outside_safe_zone(policy, changes)
        if outside:
            errors.append("outside the safe zone: " + ", ".join(outside))
    if r.rewritten:
        errors.append("a migration that was merged cannot change; add a new one: "
                      + ", ".join(r.rewritten))
    by_agent = touched_by(a.agent, merge_base, a.head)
    theirs = [p for p in r.protected if p in by_agent]
    if theirs:
        errors.append("an agent may not change: " + ", ".join(theirs))
    packages = [d for d in r.dependencies if d.split(": ", 1)[0] in by_agent]
    if packages:
        errors.append("an agent may not add or change dependencies: " + "; ".join(packages))
    if a.tier is not None and a.tier < r.tier:
        errors.append(f"marked Tier {a.tier}, but these paths are Tier {r.tier}")
    print(f"Tier {r.tier}, {r.lines} line{'' if r.lines == 1 else 's'} to review"
          + (f" ({len(r.left_out)} generated or binary files left out)" if r.left_out else ""))
    if not policy.found:
        print(f"No {PATH} on {a.base}: every change counts as Tier 3.")
    if r.dependencies:
        print("Dependencies (the Tech Anchor approves): " + "; ".join(r.dependencies))
    for e in errors:
        print(f"ERROR: {e}", file=sys.stderr)
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
