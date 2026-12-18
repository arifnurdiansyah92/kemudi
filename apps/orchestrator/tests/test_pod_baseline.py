"""scripts/pod-baseline.py: the old way of working, in the scorecard's units."""

import importlib.util
import subprocess
from datetime import date
from pathlib import Path

import pytest

from .awak_fakes import git

SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "pod-baseline.py"


@pytest.fixture
def b():
    spec = importlib.util.spec_from_file_location("pod_baseline", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def change(at, was, to):
    return {"created_at": at, "values_diff": {"status": [was, to]}}


def test_a_story_becomes_a_line(b):
    story = {"ref": 7, "subject": "Rekap", "created_date": "2026-10-01T02:00:00Z"}
    steps = b.moves([  # Taiga lists newest first
        change("2026-10-20T03:00:00Z", "Done", "In progress"),
        change("2026-10-16T03:00:00Z", "Ready for test", "Done"),
        change("2026-10-05T18:30:00Z", "Ready", "In progress"),
        {"created_at": "2026-10-05T03:00:00Z", "values_diff": {"tags": [None, "x"]}}])
    row = b.feature(story, steps, {"in progress"}, {"done"})
    # 18:30 UTC is already the next day in Jakarta.
    assert (row["approved"], row["live"], row["reopened"]) == ("2026-10-06", "2026-10-16", "ya")
    assert b.feature(story, steps[:1], {"in progress"}, {"done"}) is None
    late = b.feature(story, steps[1:2], {"in progress"}, {"done"})
    assert late["approved"] == "2026-10-01" and "kartu dibuat" in late["note"]


def test_the_report_from_a_corrected_list(b, tmp_path, capsys):
    f = tmp_path / "fitur.csv"
    f.write_bytes("ref;name;approved;live;reopened;needed_fix;note\n"
                  "1;Café;2026-11-02;2026-11-06;;tidak;\n"
                  "2;Rekap;3/11/2026;17/11/2026;ya;ya;\n"
                  "3;Belum jadi;2026-11-02;;;;\n"
                  "4;Natal;2026-12-23;2026-12-28;;;\n".encode("cp1252"))
    assert b.main(["report", "--features", str(f)]) == 0
    out = capsys.readouterr().out
    # 4, 10 and 1 working day: 24 and 25 December are holidays.
    assert "4 hari kerja (median 3 fitur, 1 sampai 10)" in out
    assert "50% (1 dari 2)" in out and "kosong di 1 fitur" in out
    assert "33% (1 dari 3)" in out
    f.write_text("name,approved,live\nx,2026-11-09,2026-11-02\n")
    with pytest.raises(SystemExit, match="lebih awal"):
        b.main(["report", "--features", str(f)])


def test_modules_with_one_contributor(b, tmp_path, capsys):
    def commit(name, email, path):
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_text(f"{name} {path}")
        git(tmp_path, "add", "-A")
        git(tmp_path, "-c", f"user.name={name}", "-c", f"user.email={email}", "commit", "-q",
            "-m", "x")

    subprocess.run(["git", "init", "-q", "-b", "main", str(tmp_path)], check=True)
    commit("Budi", "budi@a", "apps/gaji/a.py")
    commit("Sari", "sari@a", "apps/gaji/b.py")
    commit("Budi", "budi@a", "apps/cuti/a.py")
    commit("Awak", "awak@kemudi.local", "apps/cuti/b.py")
    commit("Budi", "budi@a", "README.md")
    today = date.today().isoformat()
    b.main(["report", "--repo", str(tmp_path), "--modules", "apps/*", "--until", today])
    out = capsys.readouterr().out
    assert "50% (1 dari 2) modul" in out and "hanya satu orang: apps/cuti (Budi)" in out


def test_review_wait_from_github(b, monkeypatch, capsys):
    pulls = [{"number": n, "created_at": at, "merged_at": "x", "user": {"login": "dimas"}}
             for n, at in ((3, "2026-12-11T09:30:00Z"), (2, "2026-12-10T02:00:00Z"),
                           (1, "2026-12-09T02:00:00Z"))]

    def review(login, at, kind="User"):
        return {"submitted_at": at, "user": {"login": login, "type": kind}}

    reviews = {3: [review("nadia", "2026-12-14T02:30:00Z")],  # Friday 16:30 to Monday 09:30
               2: [review("coderabbit[bot]", "2026-12-10T02:05:00Z", "Bot"),
                   review("dimas", "2026-12-10T02:06:00Z"),
                   review("nadia", "2026-12-10T05:00:00Z")],
               1: [review("dimas", "2026-12-09T03:00:00Z")]}

    def get(url, headers, body=None):
        if "/reviews" in url:
            return reviews[int(url.split("/pulls/")[1].split("/")[0])], {}
        return pulls, {}

    monkeypatch.setattr(b, "get", get)
    assert b.github_reviews("org/simpeg", date(2026, 12, 1), 50) == ([1.0, 3.0], 1)
    b.main(["report", "--github", "org/simpeg", "--since", "2026-12-01"])
    out = capsys.readouterr().out
    assert "2,0 jam kerja (median 2 PR)" in out and "1 PR di-merge tanpa review" in out
