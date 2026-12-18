"""The slice of the Taiga API the Awak loop uses, acting as one bot user."""

from dataclasses import dataclass, field
from urllib.parse import urlparse

import httpx

LOCAL_HOSTS = {"kemudi-back", "kemudi-gateway", "localhost", "127.0.0.1"}

# The pod workflow (services/kemudi-back/kemudi_flow): which of its stages plays
# the part of the stock column the loop names.
POD_STAGES = {"new": "intake", "ready": "ready", "in-progress": "building",
              "ready-for-test": "building", "done": "review"}
# Stages after the human merge: a card there has its code on the default branch.
POD_MERGED = ("client", "live", "reviewed", "archived")
# Users Taiga's git webhooks act as (`github-<hash>`...): never a person.
HOOK_USERS = ("github-", "gitlab-", "bitbucket-", "gogs-")


class TaigaError(Exception):
    pass


def assert_local(api_url: str) -> None:
    """The loop writes to Taiga; only ever to the local dev stack."""
    host = urlparse(api_url).hostname or ""
    if host not in LOCAL_HOSTS:
        raise TaigaError(
            f"refusing to run the Awak loop against {host!r}: "
            f"only {sorted(LOCAL_HOSTS)} are allowed"
        )


@dataclass
class Project:
    id: int
    slug: str
    statuses: dict[str, int]  # status slug -> id
    status_names: dict[int, str] = field(default_factory=dict)
    pod: bool = False  # on the pod workflow: `statuses` holds the stock names (board())
    flow: dict = field(default_factory=dict)  # kemudi_flow's view of it: kind, cluster...

    def name(self, slug: str) -> str:
        """The column's name on this board, for comments."""
        return self.status_names.get(self.statuses.get(slug), slug)

    def status(self, slug: str) -> int:
        try:
            return self.statuses[slug]
        except KeyError as e:
            raise TaigaError(
                f"project {self.slug} has no user story status {slug!r}; "
                f"has {sorted(self.statuses)}"
            ) from e


def board(project_id: int, slug: str, statuses: dict[str, int], names: dict[int, str],
          flow: dict | None = None) -> Project:
    """A project with its columns. `flow`: its pod workflow (kemudi_flow), whose
    `stages` map (stage -> status id) the stock names the loop uses then point
    at. Without it nothing changes."""
    if not flow:
        return Project(id=project_id, slug=slug, statuses=statuses, status_names=names)
    stages = flow.get("stages") or {}
    missing = sorted(s for s in set(POD_STAGES.values()) if stages.get(s) not in names)
    if missing:
        raise TaigaError(f"project {slug} is on the pod workflow but has no column for: "
                         + ", ".join(missing))
    return Project(id=project_id, slug=slug, status_names=names, pod=True,
                   statuses={k: stages[v] for k, v in POD_STAGES.items()}, flow=flow)


def tag_names(story: dict) -> list[str]:
    out = []
    for t in story.get("tags") or []:
        out.append(t[0] if isinstance(t, (list, tuple)) else str(t))
    return out


class Taiga:
    def __init__(
        self,
        api_url: str,
        username: str,
        password: str,
        transport: httpx.BaseTransport | None = None,
    ):
        assert_local(api_url)
        self.username = username
        self._password = password
        self.c = httpx.Client(
            base_url=api_url.rstrip("/"),
            timeout=30,
            transport=transport,
            headers={"x-disable-pagination": "True"},
        )
        self.me: dict = {}
        self._token_only = False

    @classmethod
    def with_token(cls, api_url: str, token: str,
                   transport: httpx.BaseTransport | None = None) -> "Taiga":
        """A client acting as the caller (their Kemudi/Taiga token), so Taiga's
        own permissions apply and the caller is the author. Local stack only."""
        t = cls(api_url, "", "", transport)  # __init__ runs assert_local
        t.c.headers["Authorization"] = f"Bearer {token}"
        t._token_only = True
        return t

    # --- auth -----------------------------------------------------------
    def login(self) -> str:
        if self._token_only:
            raise TaigaError("the caller's Taiga token was refused (HTTP 401)")
        r = self.c.post(
            "/auth",
            json={"type": "normal", "username": self.username, "password": self._password},
        )
        if r.status_code != 200:
            raise TaigaError(f"login as {self.username} failed: HTTP {r.status_code}")
        data = r.json()
        self.c.headers["Authorization"] = f"Bearer {data['auth_token']}"
        self.me = data
        return data["auth_token"]

    def _req(self, method: str, url: str, **kw) -> httpx.Response:
        if "Authorization" not in self.c.headers:
            self.login()
        r = self.c.request(method, url, **kw)
        if r.status_code == 401:
            self.login()
            r = self.c.request(method, url, **kw)
        if r.status_code >= 400:
            raise TaigaError(f"{method} {url}: HTTP {r.status_code} {r.text[:300]}")
        return r

    # --- reads ----------------------------------------------------------
    def project_detail(self, slug: str) -> dict:
        """The raw project, with `members` (usernames) and `roles`."""
        return self._req("GET", "/projects/by_slug", params={"slug": slug}).json()

    def project(self, slug: str) -> Project:
        p = self.project_detail(slug)
        statuses = {s["slug"]: s["id"] for s in p.get("us_statuses", [])}
        names = {s["id"]: s["name"] for s in p.get("us_statuses", [])}
        return board(p["id"], slug, statuses, names, self._flow(p["id"]))

    def _flow(self, project_id: int) -> dict | None:
        """The project's pod workflow; None when it is off, or on a backend
        without it."""
        try:
            flow = self._req("GET", f"/kemudi-flow/projects/{project_id}").json()
        except TaigaError as e:
            if "HTTP 404" in str(e):
                return None
            raise
        return flow if flow.get("enabled") else None

    def card(self, story_id: int) -> dict:
        """The pod workflow's card: stage, lane, bet fields, log, pull requests."""
        return self._req("GET", f"/kemudi-flow/cards/{story_id}").json()

    def stories(self, project_id: int, status_id: int, tag: str) -> list[dict]:
        r = self._req(
            "GET",
            "/userstories",
            params={"project": project_id, "status": status_id, "tags": tag},
        )
        return [s for s in r.json() if tag in tag_names(s)]

    def story(self, story_id: int) -> dict:
        return self._req("GET", f"/userstories/{story_id}").json()

    def story_by_ref(self, project_id: int, ref: int) -> dict | None:
        """The project's story #ref; None when there is none (deleted, or the
        number belongs to a task or an issue)."""
        try:
            return self._req("GET", "/userstories/by_ref",
                             params={"project": project_id, "ref": ref}).json()
        except TaigaError as e:
            if "HTTP 404" in str(e):
                return None
            raise

    def comments(self, story_id: int) -> list[dict]:
        r = self._req("GET", f"/history/userstory/{story_id}", params={"type": "comment"})
        return [h for h in r.json() if (h.get("comment") or "").strip()]

    def history(self, story_id: int) -> list[dict]:
        """Every change of the story (status, tags, block...), newest first."""
        return self._req("GET", f"/history/userstory/{story_id}").json()

    # --- writes ---------------------------------------------------------
    def create_story(self, project_id: int, **fields) -> dict:
        return self._req("POST", "/userstories", json={"project": project_id, **fields}).json()

    def update_story(self, story_id: int, **fields) -> dict:
        """PATCH with optimistic locking; refetches the version once on conflict."""
        version = fields.pop("version", None)
        if version is None:
            version = self.story(story_id)["version"]
        try:
            return self._req(
                "PATCH", f"/userstories/{story_id}", json={**fields, "version": version}
            ).json()
        except TaigaError as e:
            if "HTTP 400" not in str(e) or "version" not in str(e).lower():
                raise
            fresh = self.story(story_id)["version"]
            return self._req(
                "PATCH", f"/userstories/{story_id}", json={**fields, "version": fresh}
            ).json()

    def add_membership(self, project_id: int, role_id: int, username: str) -> dict:
        """Taiga links an existing user by username directly (no invitation)."""
        return self._req("POST", "/memberships",
                         json={"project": project_id, "role": role_id,
                               "username": username}).json()

    def comment(self, story_id: int, text: str) -> dict:
        return self.update_story(story_id, comment=text)

    def attach(self, project_id: int, story_id: int, path: str, name: str) -> dict:
        with open(path, "rb") as fh:
            return self._req(
                "POST",
                "/userstories/attachments",
                data={"project": str(project_id), "object_id": str(story_id)},
                files={"attached_file": (name, fh, "image/png")},
            ).json()
