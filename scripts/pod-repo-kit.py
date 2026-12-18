#!/usr/bin/env python3
"""Puts the pod workflow's files into a repository: AGENTS.md, the policy and
its CI check, the pull request text and the document templates.

    python scripts/pod-repo-kit.py ../simpeg --host github   # or gitlab

A file that is there already stays as it is. Only `.kemudi/check.py` is
replaced: it is Kemudi's own checker (kemudi_ai/awak/policy.py), so Awak and
the repo's CI keep the same rules. Nothing is committed.
"""

import argparse
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
KIT = ROOT / "docs" / "pod" / "repo-kit"
CHECKER = ROOT / "apps" / "orchestrator" / "kemudi_ai" / "awak" / "policy.py"
HOSTS = {"github": ".github", "gitlab": ".gitlab"}


def install(repo: Path, host: str) -> tuple[list[str], list[str]]:
    """(files written, files that were there already)."""
    written, kept = [], []
    other = {folder for name, folder in HOSTS.items() if name != host}
    for source in sorted(p for p in KIT.rglob("*") if p.is_file()):
        rel = source.relative_to(KIT)
        if rel.parts[0] in other:
            continue
        target = repo / rel
        if target.exists():
            kept.append(rel.as_posix())
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        written.append(rel.as_posix())
    checker = repo / ".kemudi" / "check.py"
    if not checker.exists() or checker.read_bytes() != CHECKER.read_bytes():
        shutil.copyfile(CHECKER, checker)
        written.append(".kemudi/check.py")
    return written, kept


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("repo", type=Path)
    ap.add_argument("--host", choices=HOSTS, required=True)
    a = ap.parse_args(argv)
    if not (a.repo / ".git").exists():
        sys.exit(f"{a.repo} bukan repo Git")
    written, kept = install(a.repo, a.host)
    for name in written:
        print(f"ditulis  {name}")
    for name in kept:
        print(f"tetap    {name}")
    print("\nBerikutnya: isi AGENTS.md, minta Tech Anchor menyetujui .kemudi/policy.toml, lalu "
          "commit ke branch utama.")
    if a.host == "gitlab":
        print("Tambahkan ke .gitlab-ci.yml:  include: { local: .gitlab/kemudi-policy.yml }")
    print("Di Git host: branch utama dilindungi, check kemudi-policy wajib, minimal satu review.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
