#!/usr/bin/env python3
"""Baseline numbers for the pod scorecard, from the old Taiga, Git and the Git
host. Reads only; nothing is sent anywhere else. Python 3.11, no packages.

1. A list of finished features to correct by hand (10 to 15 is enough):

     python scripts/pod-baseline.py features --taiga https://taiga.example.id \\
         --project simpeg --start "In progress" --live "Done" --since 2026-09-15

   It writes fitur.csv. Check the dates (approved = direction agreed, live = in
   use by the client) and fill in needed_fix: did the release need a fix or a
   rollback? Nobody's system knows that one.

2. The numbers, to type into Flow -> Flow review bulanan -> Baseline dan angka
   isian:

     python scripts/pod-baseline.py report --features fitur.csv \\
         --repo ../simpeg --modules "apps/*" --github org/simpeg --since 2026-09-15

Keys come from the environment, never the command line: TAIGA_TOKEN (or
TAIGA_USERNAME and a prompt), GITHUB_TOKEN, GITLAB_TOKEN.
"""

import argparse
import csv
import getpass
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
from fnmatch import fnmatch
from pathlib import Path
from statistics import median

# Kemudi's own calendar (standard library only), so a baseline and the
# scorecard count the same days.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "apps" / "orchestrator"))
from kemudi_ai.pods.holidays import HOLIDAYS  # noqa: E402
from kemudi_ai.pods.workdays import WorkCalendar  # noqa: E402

CAL = WorkCalendar(HOLIDAYS)
COLUMNS = ["ref", "name", "approved", "live", "reopened", "needed_fix", "note"]
YES = {"ya", "y", "yes", "1", "x", "true", "benar"}
BOT = re.compile(r"\[bot\]|\bbot\b|@kemudi\.local\b|renovate|dependabot", re.I)


def say(text: str) -> None:
    print(text, file=sys.stderr)


def get(url: str, headers: dict[str, str], body: dict | None = None):
    """(JSON, response headers) of one request."""
    req = urllib.request.Request(
        url, headers={"Accept": "application/json", "User-Agent": "pod-baseline", **headers},
        data=None if body is None else json.dumps(body).encode(),
        method="GET" if body is None else "POST")
    if body is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.load(r), r.headers
    except urllib.error.HTTPError as e:
        sys.exit(f"{urllib.parse.urlsplit(url).path}: HTTP {e.code}. Periksa alamat dan kuncinya.")
    except urllib.error.URLError as e:
        sys.exit(f"{urllib.parse.urlsplit(url).netloc} tidak bisa dihubungi: {e.reason}")


def when(text: str) -> datetime:
    t = datetime.fromisoformat(text.replace("Z", "+00:00"))
    return t if t.tzinfo else t.replace(tzinfo=UTC)


# --- step 1: features from Taiga --------------------------------------------------------


def taiga_headers(base: str) -> dict[str, str]:
    token = os.environ.get("TAIGA_TOKEN", "").strip()
    if not token:
        user = os.environ.get("TAIGA_USERNAME") or input("Nama pengguna Taiga: ")
        answer, _ = get(f"{base}/auth", {}, {"type": "normal", "username": user,
                                              "password": getpass.getpass("Kata sandi: ")})
        token = answer["auth_token"]
    return {"Authorization": f"Bearer {token}", "x-disable-pagination": "True"}


def moves(history: list[dict]) -> list[tuple[datetime, str, str]]:
    """(time, from, to) of every change of column, oldest first."""
    out = []
    for h in history:
        pair = (h.get("values_diff") or {}).get("status")
        if pair and len(pair) == 2:
            out.append((when(h["created_at"]), str(pair[0] or ""), str(pair[1] or "")))
    return sorted(out)


def feature(story: dict, steps: list[tuple[datetime, str, str]], start: set[str],
            live: set[str]) -> dict | None:
    """One line of the list; None when the story never went live."""
    first = next((t for t, _, to in steps if to.lower() in live), None)
    if first is None:
        return None
    approved = next((t for t, _, to in steps if to.lower() in start and t <= first), None)
    back = any(t > first and was.lower() in live and to.lower() not in live
               for t, was, to in steps)
    return {"ref": story["ref"], "name": story["subject"],
            "approved": CAL.today(approved or when(story["created_date"])).isoformat(),
            "live": CAL.today(first).isoformat(), "reopened": "ya" if back else "",
            "needed_fix": "", "note": "" if approved else "tanggal mulai: kartu dibuat"}


def cmd_features(a: argparse.Namespace) -> int:
    base = a.taiga.rstrip("/")
    base = base if base.endswith("/api/v1") else f"{base}/api/v1"
    headers = taiga_headers(base)
    start, live = ({s.strip().lower() for s in v.split(",")} for v in (a.start, a.live))
    rows = []
    for slug in a.project:
        project, _ = get(f"{base}/projects/by_slug?slug={urllib.parse.quote(slug)}", headers)
        names = {s["name"].lower() for s in project["us_statuses"]}
        for wanted, flag in ((start, "--start"), (live, "--live")):
            if not wanted & names:
                sys.exit(f"{slug}: tidak ada status untuk {flag}. Yang ada: "
                         + ", ".join(s["name"] for s in project["us_statuses"]))
        stories, _ = get(f"{base}/userstories?project={project['id']}", headers)
        recent = [s for s in stories if when(s["modified_date"]).date() >= a.since]
        say(f"{slug}: {len(recent)} story berubah sejak {a.since}, membaca riwayatnya...")
        for s in recent:
            history, _ = get(f"{base}/history/userstory/{s['id']}", headers)
            row = feature(s, moves(history), start, live)
            if row and a.since <= date.fromisoformat(row["live"]) <= a.until:
                rows.append(row)
    rows.sort(key=lambda r: r["live"])
    with open(a.out, "w", encoding="utf-8-sig", newline="") as f:
        # Excel with Indonesian settings splits on semicolons.
        w = csv.DictWriter(f, COLUMNS, delimiter=";")
        w.writeheader()
        w.writerows(rows)
    say(f"{len(rows)} fitur ditulis ke {a.out}. Koreksi tanggalnya dan isi needed_fix.")
    return 0


# --- step 2: the report ----------------------------------------------------------------------


def day(text: str) -> date:
    """2026-11-03, 3/11/2026 or 3-11-2026 (day first, as Excel saves it here)."""
    text = text.strip()
    m = re.fullmatch(r"(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})", text)
    return date(int(m[3]), int(m[2]), int(m[1])) if m else date.fromisoformat(text)


def read_features(path: str) -> list[dict]:
    raw = Path(path).read_bytes()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp1252")
    head = text.splitlines()[0] if text.strip() else ""
    rows = []
    for n, r in enumerate(csv.DictReader(text.splitlines(), delimiter=";" if ";" in head
                                         else ","), 2):
        if not (r.get("live") or "").strip():
            continue
        try:
            row = {"name": r.get("name") or f"baris {n}", "approved": day(r["approved"]),
                   "live": day(r["live"])}
        except (KeyError, ValueError):
            sys.exit(f"{path} baris {n}: tanggal approved atau live tidak terbaca")
        if row["live"] < row["approved"]:
            sys.exit(f"{path} baris {n}: live lebih awal dari approved")
        row |= {k: (r.get(k) or "").strip().lower() in YES for k in ("reopened", "needed_fix")}
        row["asked"] = bool((r.get("needed_fix") or "").strip())
        rows.append(row)
    return rows


def lead_days(row: dict) -> int:
    """Working days, the first date being day 0, like the scorecard."""
    d, n = row["approved"], 0
    while d < row["live"]:
        d += timedelta(days=1)
        n += CAL.is_workday(d)
    return n


def percent(part: int, whole: int) -> str:
    return f"{round(100 * part / whole)}% ({part} dari {whole})"


def modules_of(repo: str, branch: str, patterns: list[str], since: date) -> dict[str, set[str]]:
    """{module: people who committed to it on the branch}."""
    r = subprocess.run(
        ["git", "-C", repo, "log", branch, f"--since={since.isoformat()}", "--no-merges",
         "--use-mailmap", "--format=%x01%aN <%aE>", "--name-only"],
        capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        sys.exit(f"{repo}: {r.stderr.strip().splitlines()[-1] if r.stderr.strip() else 'git gagal'}")
    out: dict[str, set[str]] = defaultdict(set)
    who = ""
    for line in r.stdout.splitlines():
        if line.startswith("\x01"):
            who = line[1:]
        elif line and not BOT.search(who):
            parts = line.split("/")
            for p in patterns:
                depth = p.count("/") + 1
                name = "/".join(parts[:depth])
                if len(parts) > depth and fnmatch(name, p):
                    out[name].add(who.split(" <")[0])
    return dict(out)


def github_reviews(repo: str, since: date, limit: int) -> tuple[list[float], int]:
    """(working hours from opened to the first human review, merged without one)."""
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    api = f"https://api.github.com/repos/{repo}"
    pulls, page = [], 1
    while len(pulls) < limit:
        got, _ = get(f"{api}/pulls?state=closed&sort=created&direction=desc&per_page=100"
                     f"&page={page}", headers)
        fresh = [p for p in got if when(p["created_at"]).date() >= since]
        pulls += [p for p in fresh if p.get("merged_at")]
        if len(fresh) < len(got) or len(got) < 100:
            break
        page += 1
    hours, none = [], 0
    for p in pulls[:limit]:
        reviews, _ = get(f"{api}/pulls/{p['number']}/reviews?per_page=100", headers)
        seen = [when(r["submitted_at"]) for r in reviews if r.get("submitted_at")
                and r["user"] and r["user"]["login"] != p["user"]["login"]
                and r["user"].get("type") != "Bot" and not BOT.search(r["user"]["login"])]
        if seen:
            hours.append(CAL.hours(when(p["created_at"]), min(seen)))
        else:
            none += 1
    return hours, none


def gitlab_reviews(url: str, since: date, limit: int) -> tuple[list[float], int]:
    """The same from GitLab, by the first comment or approval of another
    person. `url`: https://gitlab.example.id/group/project."""
    parts = urllib.parse.urlsplit(url)
    api = (f"{parts.scheme}://{parts.netloc}/api/v4/projects/"
           + urllib.parse.quote(parts.path.strip("/"), safe=""))
    token = os.environ.get("GITLAB_TOKEN", "").strip()
    headers = {"PRIVATE-TOKEN": token} if token else {}
    merged, page = [], 1
    while len(merged) < limit:
        got, _ = get(f"{api}/merge_requests?state=merged&created_after={since.isoformat()}"
                     f"T00:00:00Z&per_page=100&page={page}", headers)
        merged += got
        if len(got) < 100:
            break
        page += 1
    hours, none = [], 0
    for m in merged[:limit]:
        notes, _ = get(f"{api}/merge_requests/{m['iid']}/notes?sort=asc&per_page=100", headers)
        seen = [when(n["created_at"]) for n in notes
                if n["author"]["username"] != m["author"]["username"]
                and not BOT.search(n["author"]["username"])
                and (not n["system"] or "approved this merge request" in n["body"])]
        if seen:
            hours.append(CAL.hours(when(m["created_at"]), min(seen)))
        else:
            none += 1
    return hours, none


def cmd_report(a: argparse.Namespace) -> int:
    lines: list[tuple[str, str]] = []
    if a.features:
        rows = read_features(a.features)
        if not rows:
            sys.exit(f"{a.features}: tidak ada fitur dengan tanggal live")
        days = [lead_days(r) for r in rows]
        lines.append(("Lead time G1 sampai live",
                      f"{median(days):g} hari kerja (median {len(days)} fitur, "
                      f"{min(days)} sampai {max(days)})"))
        asked = [r for r in rows if r["asked"]]
        lines.append(("Change failure rate",
                      percent(sum(r["needed_fix"] for r in asked), len(asked)) if asked else
                      "isi kolom needed_fix (ya/tidak) dulu"))
        if 0 < len(asked) < len(rows):
            lines.append(("", f"needed_fix masih kosong di {len(rows) - len(asked)} fitur"))
        lines.append(("Rework", percent(sum(r["reopened"] for r in rows), len(rows))))
    hours, none = [], 0
    for repos, read in ((a.github, github_reviews), (a.gitlab, gitlab_reviews)):
        for repo in repos:
            got, missing = read(repo, a.since, a.limit)
            hours, none = hours + got, none + missing
    if hours or none:
        lines.append(("Tunggu review pertama",
                      f"{median(hours):.1f} jam kerja (median {len(hours)} PR)".replace(".", ",")
                      if hours else "tidak ada review oleh orang lain"))
        if none:
            lines.append(("", f"{none} PR di-merge tanpa review orang lain"))
    people: dict[str, set[str]] = {}
    for repo in a.repo:
        label = f"{Path(repo).resolve().name}/" if len(a.repo) > 1 else ""
        found = modules_of(repo, a.branch, a.modules or ["*"], a.until - timedelta(days=90))
        people |= {label + m: who for m, who in found.items()}
    if people:
        alone = {m: who for m, who in people.items() if len(who) < 2}
        lines.append(("Bus factor", percent(len(people) - len(alone), len(people))
                      + " modul punya dua kontributor atau lebih dalam 90 hari"))
        lines += [("", f"hanya satu orang: {m} ({', '.join(who)})")
                  for m, who in sorted(alone.items())]
    if not lines:
        sys.exit("Tidak ada yang dihitung: beri --features, --repo, --github, atau --gitlab")
    for name, value in lines:
        print(f"{name:<26}{value}")
    print("\nTidak bisa dihitung dari sini: CR terdokumentasi dan latensi gate klien (Kemudi "
          "mencatatnya mulai pilot), serta pulse (survei anonim).")
    return 0


def main(argv: list[str] | None = None) -> int:
    today = datetime.now(CAL.tz).date()
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.set_defaults(since=today - timedelta(days=92), until=today)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name, run in (("features", cmd_features), ("report", cmd_report)):
        p = sub.add_parser(name)
        p.set_defaults(run=run)
        p.add_argument("--since", type=date.fromisoformat, default=today - timedelta(days=92),
                       help="first day to count (default: three months ago)")
        p.add_argument("--until", type=date.fromisoformat, default=today)
        if name == "features":
            p.add_argument("--taiga", required=True, help="address of the old Taiga")
            p.add_argument("--project", action="append", required=True, help="slug; repeatable")
            p.add_argument("--start", default="In progress",
                           help="column where work starts, comma separated for several")
            p.add_argument("--live", default="Done", help="column of a finished story")
            p.add_argument("--out", default="fitur.csv")
        else:
            p.add_argument("--features", help="the corrected list from step 1")
            p.add_argument("--repo", action="append", default=[], help="local clone; repeatable")
            p.add_argument("--branch", default="HEAD")
            p.add_argument("--modules", action="append", default=[],
                           help='folders that count as modules, e.g. "apps/*"; repeatable')
            p.add_argument("--github", action="append", default=[], metavar="OWNER/REPO")
            p.add_argument("--gitlab", action="append", default=[], metavar="URL")
            p.add_argument("--limit", type=int, default=200, help="pull requests per repo")
    a = ap.parse_args(argv)
    return a.run(a)


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")  # a Windows console otherwise
    sys.exit(main())
