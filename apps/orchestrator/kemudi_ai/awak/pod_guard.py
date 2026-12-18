"""What holds for Awak on a project with the pod workflow, and nowhere else:
when a card may start, what its brief says, what its diff may touch, when it
stops, and the pull request text it leaves.

The worker calls in at a few places; projects on the stock board never get
here. Merging is always a person's, on the Git host: no pull request means no
CI, no reviewer and no times for the scorecard.
"""

from __future__ import annotations

import hashlib
import logging
import re
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import TYPE_CHECKING

from sqlalchemy import func

from ..pods import board, changes, gates, records
from ..pods import settings as pod_settings
from ..pods.work import interim_on
from ..store import AwakEvent, AwakJob, AwakLlmUsage, PodProject, now
from . import llm_conn, policy, routes, secrets
from .gitops import AWAK_EMAIL, Repo
from .taiga import Project, TaigaError, tag_names

if TYPE_CHECKING:
    from .worker import Route, Worker

log = logging.getLogger(__name__)

# Three tries or 45 minutes, then a person takes over.
MAX_RUNS = 3
MAX_MINUTES = 45
LARGE_OK = "large-diff-ok"
AGENTS_MD = "AGENTS.md"
AGENTS_CHARS = 16_000
LEFTOVERS = "awak: uncommitted changes"
WIB = timezone(timedelta(hours=7))
# Commits only Kemudi makes: everything else on a branch is a person's.
OWN = {AWAK_EMAIL, "kemudi@kemudi.local"}

REPORT_RULES = """Endings of your report, each on its own line:
- `BLOCKED: <your question>` when the brief leaves a gap in a business rule, a message people read, a limit or an access right: never fill it yourself. Also when the cause is outside your role's scope. Keep the work that is correct and ask one clear question. Not because the work is hard, and not for a tool, package or network that is missing in your sandbox (Kemudi runs the project's checks after you).
- `ASUMSI: <what you chose and why>` for every technical choice the brief left open (a name, a default, where a helper lives). Make the choice and go on.
- `TIDAK DIKERJAKAN: <what>` for every part of the brief you did not do.
- Up to 3 lines `NOTE: <one fact>` about this repository that will save the next run time (a command that needs a flag, a convention that is not written down). No secrets, nothing about this card's content."""

ASSUMED, UNDONE = "ASUMSI:", "TIDAK DIKERJAKAN:"


@dataclass(frozen=True)
class Card:
    """What the rules need to know about a card, read when a run starts."""

    kind: str = "bet"
    fields: dict = field(default_factory=dict)
    data_class: str = ""
    risk_tier: int | None = None
    permission: bool = False  # the client allows AI to read its data
    spec: str = ""  # evidence of G1: the spec and the acceptance tests
    tests: str = ""
    version: int | None = None
    label_problem: str = ""
    passed: frozenset[str] = frozenset()
    signoff: str = ""  # the client's answer to G1 (pods/board.py)
    safe_zone: bool = False

    @property
    def reads(self) -> str:
        """The class of what a run on this card has in front of it: the whole
        repository, whatever the card itself is about."""
        return "Internal" if self.data_class == "Public" else self.data_class


@dataclass(frozen=True)
class Guard:
    """One attempt on a pod card: the card and the rules it runs under."""

    card: Card
    policy: policy.Policy
    main: str  # the default branch as this attempt saw it
    note: str = ""  # what a person last wrote on the card: the slice to do
    conventions: str = ""  # AGENTS.md
    may: tuple[str, ...] = ()  # "Boleh ubah:" of the brief; empty: anything
    never: tuple[str, ...] = ()  # "Jangan sentuh:"


def read_card(w: Worker, project: Project, story_id: int) -> Card:
    card = w.taiga.card(story_id)
    internal = project.flow.get("kind") == "internal"
    cluster = (project.flow.get("cluster") or {}).get("id") or 0
    with w.sessions() as db:
        rec = records.load(db, [project.id], story_id)[story_id]
        row = db.get(PodProject, project.id)
        cal = pod_settings.load(db, cluster).calendar
        terms, permission = (row.terms, row.ai_permission) if row else (None, None)
        early = rec.change is not None and changes.work_allowed(
            rec.change.state, interim_on(rec, cal), (terms or {}).get("buyer") or "",
            cal.today(now()), cal)
        facts = board.facts(card, rec, internal, early)
        ticks = {item: c.evidence for (gate, item), c in rec.checks.items()
                 if gate == "g1" and c.done}
        fields = card.get("fields") or {}
        tier = str(fields.get("risk_tier") or "")
        return Card(
            kind=board.kind(card), fields=fields, data_class=str(fields.get("data_class") or ""),
            risk_tier=int(tier) if tier in ("1", "2", "3") else None,
            permission=internal or bool((permission or {}).get("allowed")),
            spec=ticks.get("spec") or "", tests=ticks.get("tests") or "",
            version=card.get("version"), label_problem=gates.label_problem(facts),
            passed=frozenset(board.passed(rec, card)), signoff=facts.signoff or "",
            safe_zone=board.SAFE_ZONE in (card.get("tags") or []))


# --- may it start ------------------------------------------------------------------


_LABEL = {"missing": "Label kontrak belum ada.",
          "needs_clarification": "Label kontraknya masih perlu klarifikasi.",
          "cr_waiting": "CR-nya belum disetujui klien secara tertulis."}


def start_problem(w: Worker, project: Project, card: Card) -> str:
    """Why this card may not go to a model yet (for a comment), or ""."""
    missing = []
    if card.kind == "bet":
        if "g1" not in card.passed:
            missing.append("G1 belum dicatat lulus, jadi arahnya belum terkunci.")
        elif card.signoff != "approved":
            missing.append("Sign-off G1 belum disetujui, jadi arahnya belum terkunci.")
        if card.label_problem:
            missing.append(_LABEL[card.label_problem])
        if card.risk_tier is None:
            missing.append("Risk tier belum diisi.")
    with w.sessions() as db:
        conn = llm_conn.describe(db, w.s, project.slug, None)
    refused = routes.refusal(w.s, conn, card.reads, card.permission)
    if refused:
        missing.append(refused)
        if card.reads != card.data_class:
            missing.append("Awak membaca seluruh isi repo, jadi kartu publik pun dihitung "
                           "internal.")
    return " ".join(missing)


def may_start(w: Worker, project: Project, st: dict) -> bool:
    """Checked at every look at the board (fields change without the card's
    version changing), and said once: a poll every 20 seconds must not fill
    the card."""
    try:
        problem = start_problem(w, project, read_card(w, project, st["id"]))
        if not problem:
            w._pod_said.pop(st["id"], None)
            return True
        if w._pod_said.get(st["id"]) == problem:
            return False
        w._pod_said[st["id"]] = problem
        text = (f"Awak belum mulai. {problem} Awak memeriksa kartu ini lagi sendiri; tag "
                "`agent-ready` tidak perlu dipasang ulang.")
        if not any((c.get("comment") or "").strip() == text
                   for c in w.taiga.comments(st["id"])[:5]):
            w.taiga.comment(st["id"], text)
    except TaigaError as e:
        log.warning("start conditions of story %s: %s", st["id"], e)
    return False


# --- when to stop ------------------------------------------------------------------------------


def stop_reason(w: Worker, job: AwakJob) -> str:
    """The coding runs that finished and the minutes inside any of them, since
    a person last handed the card over. Waiting and restarts cost nothing."""
    with w.sessions() as db:
        rows = [d or {} for (d,) in
                db.query(AwakEvent.detail).filter(
                    AwakEvent.job_id == job.id, AwakEvent.kind == "code_run",
                    AwakEvent.at >= job.started_at.replace(tzinfo=None))]
    runs = sum(bool(d.get("ok")) for d in rows)
    minutes = sum(float(d.get("seconds") or 0) for d in rows) / 60
    if runs < MAX_RUNS and minutes < MAX_MINUTES:
        return ""
    spent = f"{runs} kali" if runs >= MAX_RUNS else f"{round(minutes)} menit"
    return (f"Awak sudah {spent} menulis kode dan belum lolos pemeriksaan. Sesuai aturan pod "
            "(3 kali atau 45 menit), PD Technical mengambil alih.")


def over_budget(w: Worker, job_id: int, card: Card) -> str:
    """The card's own AI budget in Rupiah, when it has one, over all its runs
    (`job.cost_idr` starts over at each rework)."""
    try:
        budget = float(card.fields.get("ai_budget") or 0)
    except (TypeError, ValueError):
        return ""
    if budget <= 0:
        return ""
    with w.sessions() as db:
        used = (db.query(func.coalesce(func.sum(AwakLlmUsage.cost_idr), 0))
                .filter(AwakLlmUsage.job_id == job_id).scalar())
    if float(used or 0) < budget:
        return ""
    return "Anggaran AI kartu ini sudah habis. Naikkan di bet card, atau teruskan tanpa Awak."


# --- the rules of one attempt ------------------------------------------------------------------


_SCOPE = re.compile(r"^[ \t>*_-]*(boleh ubah|jangan sentuh)[ \t*_]*:[ \t*_]*(.+)$", re.I | re.M)


def paths_of(text: str, what: str) -> tuple[str, ...]:
    """The paths of a brief's "Boleh ubah:" or "Jangan sentuh:" lines, as
    patterns. Words between them ("saja", "CI") are for people."""
    out: list[str] = []
    for name, rest in _SCOPE.findall(text or ""):
        if name.lower() != what:
            continue
        for word in re.split(r"[,;\s]+", re.sub(r"\([^)]*\)", " ", rest)):
            p = word.strip("`'\"").rstrip(".").removeprefix("./").lstrip("/")
            if not re.fullmatch(r"[\w.*\[\]@+\-/]+", p) or not re.search(
                    r"/|\w\.\w|\*|^\.\w", p):
                continue
            out += [p + "**"] if p.endswith("/") else [p, p + "/**"]
    return tuple(dict.fromkeys(out))


def agents_md(repo: Repo, values: list[str]) -> str:
    """AGENTS.md from the default branch (the root's, then the app folder's)."""
    parts = []
    for path in dict.fromkeys((AGENTS_MD, f"{repo.subdir.strip('/')}/{AGENTS_MD}".lstrip("/"))):
        text = repo.file_at(f"refs/heads/{repo.default_branch}", path)
        # A secret never goes to a model, whoever wrote it there.
        if text and text.strip() and not secrets.find(text, values):
            parts.append(f"From {path} in the repository:\n{text.strip()}")
    text = "\n\n".join(parts)
    return text[:AGENTS_CHARS] + "\n(cut here)" if len(text) > AGENTS_CHARS else text


def open_guard(w: Worker, project: Project, story: dict, repo: Repo, main: str) -> Guard:
    """PolicyError when the repo's rules do not parse: the paths it protects
    are in that file, and nobody would see that they no longer count."""
    text, note = story.get("description") or "", w._human_feedback(story["id"])
    rules = policy.load(repo.file_at(f"refs/heads/{repo.default_branch}", policy.PATH))
    return Guard(card=read_card(w, project, story["id"]), policy=rules, main=main,
                 note=note, conventions=agents_md(repo, w.scan_values_for(project.slug)),
                 # The next slice's list replaces the one in the description.
                 may=paths_of(note, "boleh ubah") or paths_of(text, "boleh ubah"),
                 never=paths_of(text + "\n" + note, "jangan sentuh"))


def with_conventions(route: Route, guard: Guard) -> Route:
    """AGENTS.md goes where the project's own conventions go in the prompt, for
    the coder and the reviewer, and so into the prompt version."""
    if not guard.conventions:
        return route
    overlay = "\n\n".join(filter(None, [route.role.prompt_overlay.strip(), guard.conventions]))
    return replace(route, role=replace(route.role, prompt_overlay=overlay))


def max_lines(guard: Guard) -> int:
    limit = guard.policy.max_lines
    return min(limit, policy.SAFE_ZONE_LINES) if guard.card.safe_zone else limit


def brief(guard: Guard) -> str:
    """The task for the agent, from the bet card, G1 and the hand-over comment."""
    f = guard.card.fields
    rows = [("Problem", f.get("problem")), ("Outcome", f.get("outcome")),
            ("Out of scope", f.get("out_of_scope")), ("Rabbit holes", f.get("rabbit_holes")),
            ("Spec", guard.card.spec), ("Acceptance tests (written by people)", guard.card.tests),
            ("Last comment by a person (the task to do now, if it names one)", guard.note)]
    lines = [f"- {k}: {' '.join(str(v).split())[:2000]}" for k, v in rows if v]
    if guard.may:
        lines.append("- Change only: " + ", ".join(f"`{p}`" for p in guard.may) + ".")
    if guard.card.safe_zone:
        lines.append("- Safe-zone card. Change only: "
                     + (", ".join(f"`{p}`" for p in guard.policy.safe_zone) or "(nothing)") + ".")
    never = ", ".join(f"`{p}`" for p in (*guard.policy.protected, *guard.never))
    lines += [
        "- The acceptance tests are the definition of done. Make them pass; never change, skip "
        "or delete them. If one contradicts the spec, stop with BLOCKED.",
        f"- Never touch: {never}. A migration that was merged never changes; add a new one.",
        "- No new package and no changed version. If you need one, stop with BLOCKED.",
        f"- At most {max_lines(guard)} added plus deleted lines on this branch against the "
        "default branch, tests included. If the card needs more, do the first slice that works "
        "on its own and list the rest under TIDAK DIKERJAKAN."]
    return "Brief (from the card; these limits are checked):\n" + "\n".join(lines)


# --- the commit -----------------------------------------------------------------------------------------

_JUNK = re.compile(r"\bTG-\d+\b:?|\(?\b(?:US|TG)\s*#?\d+\b\)?|\(#\d+\)|(?<!\w)#[\w-]+", re.I)


def commit_subject(ref: int, subject: str, fallback: str) -> str:
    """`TG-<card> <subject>`. The agent's own words must not name another
    card or a column: "TG-55 #live" in a commit moves card 55."""
    for text in (subject, fallback):
        clean = " ".join(_JUNK.sub(" ", text or "").split()).strip(" :-")
        if len(clean) >= 3:
            return f"TG-{ref} {clean}"[:120].rstrip()
    return f"TG-{ref}"


def write_commit(w: Worker, job: AwakJob, route: Route, story: dict, workdir: Path,
                 guard: Guard) -> None:
    """The run's work as one commit in Kemudi's words, on top of what was last
    pushed: a person's commits and the history on the Git host stay, whatever
    the agent did to its own copy."""
    repo, path = route.repo, w._path(workdir)
    job = w._job(job.id)
    onto = job.last_sha or (repo.merge_base(guard.main, f"refs/heads/{job.branch}")
                            if repo.has_branch(job.branch) else guard.main)
    res = w._runner("commit", path=path, message=LEFTOVERS, since=[onto, guard.main])
    mine = [s for s in res.get("subjects") or [] if not s.startswith((LEFTOVERS, "Merge "))]
    with w.sessions() as db:
        conn = llm_conn.describe(db, w.s, job.project_slug, route.role.id, route.role.model)
    w._runner("squash", path=path, onto=onto, main=guard.main, message="\n".join([
        commit_subject(job.story_ref, mine[0] if mine else "", story["subject"]), "",
        "Agent: Awak", f"Model: {conn.model or '-'}", f"Prompt: {job.prompt_version or '-'}"]))


# --- the diff ---------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Checked:
    feedback: str = ""  # to the agent
    comment: str = ""  # to people
    # Only the size: the branch may go to the Git host, where a person can
    # take it over. A changed CI file would run there.
    size_only: bool = False


def whole_branch(repo: Repo, sha: str, guard: Guard) -> tuple[str, list[policy.Change],
                                                              policy.Report]:
    """The branch against the default branch, like the pull request shows it."""
    base = repo.merge_base(guard.main, sha)
    delta = policy.parse_changes(*repo.diff_stat(base, sha))
    report = policy.check(replace(guard.policy, max_lines=max_lines(guard)), delta,
                          [lambda p: repo.file_at(base, p)], lambda p: repo.file_at(sha, p))
    return base, delta, report


def undone(repo: Repo, base: str, sha: str, main: str) -> list[str]:
    """Files that are back as they were before a person's commit on this
    branch. The run's work is one commit in Kemudi's words, so nobody would
    see that it took somebody's work out. The newest commit of a person
    decides about a file."""
    seen: set[str] = set()
    out: list[str] = []
    for commit, email in repo.commits(base, sha):
        if email in OWN:
            continue
        before = f"{commit}^"
        theirs = repo.changed(before, commit) - seen
        seen |= theirs
        back = theirs - repo.changed(before, sha) if theirs else set()
        if not back:
            continue
        moved = {c.old for c in policy.parse_changes(*repo.diff_stat(commit, sha)) if c.old}
        fork = repo.merge_base(main, commit)
        out += [p for p in sorted(back - moved)
                if not _came_with_main(repo, policy.Change(p, "M"), fork, base, sha)]
    return out


def not_ours(repo: Repo, since: str, sha: str) -> list[str]:
    """New commits that do not carry Awak's name: the run's work arrives as
    one commit of its own, so these were made around Kemudi."""
    return [c for c, email in repo.commits(since, sha) if email not in OWN]


def check_diff(repo: Repo, sha: str, guard: Guard, story: dict) -> Checked:
    """Size counts the whole branch. What only a person may change is compared
    with the last commit a person put on the branch: a test of theirs that
    the agent deleted counts, the one they added does not."""
    base, delta, report = whole_branch(repo, sha, guard)
    person = next((c for c, email in repo.commits(base, sha) if email not in OWN), "")
    mine, packages = delta, report.dependencies
    if person:
        fork = repo.merge_base(guard.main, person)
        mine = [c for c in policy.parse_changes(*repo.diff_stat(person, sha))
                if not _came_with_main(repo, c, fork, base, sha)]
        packages = policy.dependency_changes(
            delta, [lambda p: repo.file_at(base, p), lambda p: repo.file_at(person, p)],
            lambda p: repo.file_at(sha, p))
    paths = list(dict.fromkeys(p for c in mine for p in (c.path, c.old) if p))
    guarded = policy.protected(guard.policy, mine)
    gone = [p for p in undone(repo, base, sha, guard.main) if p not in guarded] if person else []
    asks, tells = [], []

    def refuse(files: list[str], ask: str, tell: str) -> None:
        if files:
            asks.append(ask + " " + ", ".join(files[:10]))
            tells.append(tell + ": " + ", ".join(f"`{f}`" for f in files[:10]))

    refuse(guarded,
           "An agent may never change these files. Put them back exactly as they were "
           f"(`git checkout {(person or base)[:12]} -- <file>`, or delete the ones you added):",
           "mengubah berkas yang dilindungi")
    refuse(gone,
           "A person committed changes to these files on this branch and your work took them "
           f"out again. Bring them back (`git checkout {person[:12]} -- <file>`) and build on "
           "them; if they stand in the way, stop with BLOCKED:",
           "membatalkan perubahan yang di-commit orang")
    refuse([p for p in paths if policy.matches(p, guard.never)],
           "The brief says not to touch these files. Put them back:",
           "menyentuh berkas yang dilarang di brief")
    refuse([p for p in paths if guard.may and not policy.matches(p, guard.may)],
           f"The brief lets you change only {', '.join(guard.may)}. Put back:",
           "mengubah berkas di luar daftar \"Boleh ubah\"")
    if guard.card.safe_zone:
        refuse(policy.outside_safe_zone(guard.policy, mine),
               "This is a safe-zone card and these files are outside the safe zone. Put them "
               "back; if the card cannot be done without them, stop with BLOCKED:",
               "keluar dari safe zone")
    refuse([p for p in report.rewritten if p in paths],
           "These migrations were merged already and may not change. Restore them and add a new "
           "migration instead:", "mengubah migrasi yang sudah di-merge")
    if packages:
        listed = "; ".join(packages[:10])
        asks.append(f"You added or changed dependencies: {listed}. Undo that and use what the "
                    "project has. If it cannot be done without, stop with BLOCKED and say why.")
        tells.append(f"mengubah dependensi: {listed}")
    size_only = not asks
    if report.too_large and LARGE_OK not in tag_names(story):
        top = ", ".join(f"{p} ({n})" for p, n in report.largest)
        asks.append(f"The branch changes {report.lines} lines against the default branch; the "
                    f"limit is {report.max_lines}. Keep the first slice that works on its own "
                    f"and take the rest out. Largest files: {top}")
        tells.append(f"mengubah {report.lines} baris, di atas batas {report.max_lines} (terbesar: "
                     f"{top}). Bila memang harus sebesar ini, pasang tag `{LARGE_OK}` dan tulis "
                     "alasannya di komentar")
    return Checked("\n".join(asks), "Awak " + "; ".join(tells) + "." if tells else "", size_only)


def _came_with_main(repo: Repo, c: policy.Change, fork: str, base: str, sha: str) -> bool:
    """A file that changed since the person's commit because the default
    branch was merged in, not because the agent touched it."""
    version = repo.blob(base, c.path)
    return repo.blob(sha, c.path) == version != repo.blob(fork, c.path)


def warned(w: Worker, job: AwakJob) -> bool:
    """Whether this hand-over already had its one fix round for the policy."""
    with w.sessions() as db:
        return db.query(AwakEvent).filter(
            AwakEvent.job_id == job.id, AwakEvent.kind == "policy",
            AwakEvent.at >= job.started_at.replace(tzinfo=None)).first() is not None


def tier_of(card: Card, report: policy.Report) -> int:
    """The strictest of what the card says, what the paths say, and Tier 3
    for personal data."""
    return max(card.risk_tier or 3, report.tier, 3 if card.data_class == "Personal data" else 1)


# --- the pull request text ---------------------------------------------------------------------------

REVIEWERS = {1: "satu pemeriksa di pod", 2: "PD Technical dan satu engineer dari pod lain",
             3: "Tech Anchor dengan checklist keamanan"}


def parse_lines(report: str, prefix: str) -> list[str]:
    out: list[str] = []
    for raw in (report or "").splitlines():
        line = raw.strip().lstrip("-*> ").strip("`").strip()
        if line.upper().startswith(prefix):
            text = " ".join(line[len(prefix):].split())[:400]
            if text and text not in out:
                out.append(text)
    return out[:12]


def _summary(report: str) -> str:
    """The first paragraph of the agent's report that is prose."""
    for part in re.split(r"\n\s*\n", report or ""):
        text = " ".join(part.split())
        if len(text) > 30 and not text.upper().startswith((ASSUMED, UNDONE, "NOTE:", "#")):
            return text[:600]
    return ""


def evidence(w: Worker, project: Project, job: AwakJob, story: dict, guard: Guard,
             route: Route, sha: str, coder_report: str, gate_rows: list[dict],
             notes: list[str], qa: str = "") -> str:
    """The text for the pull request, ready to paste, and the same facts
    in the event log. No cost in it: every member reads comments."""
    repo, card = route.repo, guard.card
    base, _, report = whole_branch(repo, sha, guard)
    tier = tier_of(card, report)
    with w.sessions() as db:
        conn = llm_conn.describe(db, w.s, project.slug, route.role.id, route.role.model)
        used = (db.query(AwakLlmUsage.model, func.min(AwakLlmUsage.at), func.max(AwakLlmUsage.at))
                .filter(AwakLlmUsage.job_id == job.id).group_by(AwakLlmUsage.model).all())
        found = (db.query(AwakEvent).filter_by(job_id=job.id, kind="review")
                 .order_by(AwakEvent.id.desc()).first())
        reviewed = found is not None
        issues = ((found.detail or {}).get("issues") or []) if found is not None else []
    models = [m for m, _, _ in used if m] or [conn.model or "-"]
    times = [_wib(t) for _, a, b in used for t in (a, b) if t]
    authors = [email for _, email in repo.commits(base, sha)]
    people = sum(email not in OWN for email in authors)
    tests = [f"{g['name']} {'lulus' if g.get('ok') else 'gagal'}" for g in gate_rows] + (
        [qa] if qa else [])
    if not any("acceptance" in t.lower() for t in tests):
        tests.append("acceptance test tidak dijalankan Awak, lihat CI")
    task = hashlib.sha256((story["subject"] + "\n" + (story.get("description") or ""))
                          .encode()).hexdigest()
    assumed, undone = parse_lines(coder_report, ASSUMED), parse_lines(coder_report, UNDONE)
    w._event(job.id, "evidence", {
        "tier": tier, "lines": report.lines, "data_class": card.data_class, "host": conn.host,
        "models": models, "prompt_version": job.prompt_version, "card_version": card.version,
        "task_sha256": task, "risks": report.risks, "assumptions": assumed, "undone": undone,
        "review_issues": len(issues), "commits_by_people": people, "sha": sha})

    def rows(items: list[str]) -> list[str]:
        return [f"- {x}" for x in items] or ["- tidak ada"]

    return "\n".join([
        f"TG-{job.story_ref} {story['subject']}", "",
        f"Ringkasan: {_summary(coder_report) or '(lengkapi: apa yang berubah dan kenapa)'}",
        f"Spec / kartu: {card.spec or '-'} / TG-{job.story_ref}",
        f"Tier review: {tier}. Pemeriksa: {REVIEWERS[tier]}",
        f"Kelas data: {routes.NAME.get(card.data_class, '-')}. Tool AI yang dipakai: Awak lewat "
        f"{conn.host or '-'}",
        f"Ukuran diff: {report.lines} baris (maks {report.max_lines})"
        + (f", {len(report.left_out)} berkas buatan mesin atau biner tidak dihitung"
           if report.left_out else ""),
        "Bagian kode AI: " + (f"{len(authors) - people} commit oleh Awak, {people} oleh orang"
                              if people else "semua commit oleh Awak"),
        f"Prompt: {job.prompt_version or '-'}, kartu versi {card.version or '-'}, tugas sha256 "
        f"{task[:12]}",
        f"Model: {', '.join(models)}",
        "Tanggal sesi: " + (f"{min(times):%d-%m-%Y %H.%M} sampai {max(times):%d-%m-%Y %H.%M} WIB"
                            if times else "-"),
        "Asumsi agent:", *rows(assumed), "Tidak dikerjakan:", *rows(undone),
        "Test: " + ", ".join(tests),
        f"Dampak risiko: {', '.join(report.risks) or 'tidak ada'}",
        *(f"- {x}" for x in report.dependencies[:10]),
        "Pemeriksaan awal AI: " + (
            "tidak dijalankan" if not reviewed else
            "dijalankan (model yang sama dengan penulis kode), "
            + (f"{len(issues)} temuan terbuka:" if issues else "tidak ada temuan")),
        *(f"- {i.get('file') or '(umum)'}: {i.get('problem')}" for i in issues[:10]),
        "Manusia sudah memverifikasi:", "- [ ] diff dibaca penuh", "- [ ] dijalankan lokal",
        "- [ ] tidak ada data klien",
        *(["", "Usulan untuk AGENTS.md (catatan Awak):", *(f"- {n}" for n in notes)]
          if notes else [])])


def _wib(t: datetime) -> datetime:
    return (t if t.tzinfo else t.replace(tzinfo=UTC)).astimezone(WIB)
