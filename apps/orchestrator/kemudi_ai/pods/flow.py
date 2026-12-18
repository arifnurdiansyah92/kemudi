"""kemudi-back's `kemudi_flow`, read and written as the caller.

Taiga decides what a person may see and change; this module only adds who
they are in the pod workflow (pod people, not Taiga's admin flag).
"""

import threading
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import httpx
from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from ..auth import TaigaUser, _client, current_user
from ..config import Settings, get_settings
from ..deps import get_db
from ..store import PodProject
from . import settings as pod_settings

BASE = "/kemudi-flow"
ROLES = ("delivery_manager", "pd_business", "pd_technical", "tech_anchor", "account_manager")


def now() -> datetime:
    """The clock of this package (tests replace it)."""
    return datetime.now(UTC)


class Flow:
    """One caller's connection to kemudi-back."""

    def __init__(self, settings: Settings, token: str):
        self.settings, self.token = settings, token

    def call(self, method: str, path: str, **kw) -> Any:
        try:
            with _client(self.settings, self.token) as c:
                r = c.request(method, path, **kw)
        except httpx.HTTPError as e:
            raise HTTPException(502, "kemudi-back does not answer") from e
        if r.status_code in (200, 201):
            return r.json()
        if r.status_code == 204:
            return None
        try:
            body = r.json()
        except ValueError:
            body = {}
        if not isinstance(body, dict):
            body = {"_error_message": str(body)}
        text = body.get("_error_message") or "; ".join(
            f"{k}: {v}" for k, v in body.items() if not k.startswith("_")) or "refused"
        if r.status_code == 409:
            raise HTTPException(409, {"message": text, **{k: v for k, v in body.items()
                                                          if not k.startswith("_")}})
        if r.status_code in (400, 422):
            raise HTTPException(422, text)
        if r.status_code in (401, 403, 404):
            raise HTTPException(r.status_code, text)
        raise HTTPException(502, f"kemudi-back answered HTTP {r.status_code}")

    # --- reads ---------------------------------------------------------------
    def project(self, project_id: int) -> dict:
        return self.call("GET", f"{BASE}/projects/{project_id}")

    def cards(self, project_id: int, archived: bool = False) -> dict:
        return self.call("GET", f"{BASE}/projects/{project_id}/cards",
                         params={"archived": "1"} if archived else {})

    def card(self, story_id: int) -> dict:
        return self.call("GET", f"{BASE}/cards/{story_id}")

    def clusters(self) -> list[dict]:
        return self.call("GET", f"{BASE}/clusters")

    def load(self, cluster_id: int) -> dict:
        return self.call("GET", f"{BASE}/clusters/{cluster_id}/load")

    def story(self, story_id: int) -> dict:
        return self.call("GET", f"/userstories/{story_id}")

    # --- writes -----------------------------------------------------------------
    def change(self, story_id: int, **data) -> dict:
        return self.call("PATCH", f"{BASE}/cards/{story_id}", json=data)

    def create(self, **data) -> dict:
        return self.call("POST", f"{BASE}/cards", json=data)

    def attach(self, project_id: int, story_id: int, name: str, content: bytes,
               content_type: str, description: str = "") -> dict:
        return self.call("POST", "/userstories/attachments",
                         data={"project": str(project_id), "object_id": str(story_id),
                               "description": description[:500]},
                         files={"attached_file": (name, content, content_type)})


@dataclass
class Ctx:
    """A project on the pod workflow, and who is asking."""

    flow: Flow
    user: TaigaUser
    cfg: dict
    rules: pod_settings.ClusterRules
    row: PodProject | None
    now: datetime

    # --- the project -------------------------------------------------------------
    @property
    def id(self) -> int:
        return self.cfg["project"]["id"]

    @property
    def slug(self) -> str:
        return self.cfg["project"]["slug"]

    @property
    def name(self) -> str:
        return self.cfg["project"]["name"]

    @property
    def internal(self) -> bool:
        return self.cfg["kind"] == "internal"

    @property
    def sla(self) -> int:
        return int((self.cfg.get("settings") or {}).get("sla_days") or pod_settings.SLA_DAYS)

    @property
    def client(self) -> str:
        return (self.cfg.get("settings") or {}).get("client_name") or ""

    @property
    def lang(self) -> str:
        """The language the cards are written in (one per project, whatever
        language each reader uses)."""
        return (self.cfg.get("settings") or {}).get("lang") or "id"

    @property
    def cluster(self) -> dict:
        return self.cfg["cluster"]

    @property
    def terms(self) -> dict:
        """The contract's type, buyer and value (pods/changes.py)."""
        return (self.row.terms if self.row else None) or {}

    @property
    def terms_shown(self) -> dict:
        """The same for this reader: the value only with the right to see it."""
        return {k: v for k, v in self.terms.items() if self.sees_money or k != "value_idr"}

    @property
    def signatories(self) -> list[dict]:
        return (self.row.signatories if self.row else None) or []

    @property
    def ai_allowed(self) -> bool:
        """Whether the client allows its documents to go to a model."""
        return self.internal or bool(((self.row.ai_permission if self.row else None)
                                      or {}).get("allowed"))

    @property
    def today(self):
        return self.rules.calendar.today(self.now)

    def pod(self, lane) -> dict | None:
        return next((p for p in self.cluster["pods"] if p["id"] == lane), None)

    # --- who -------------------------------------------------------------------------
    def person(self, role: str, lane=None) -> dict | None:
        """The one accountable person for a role: a pod role is the card's
        pod's, or the only one there is."""
        if role == "account_manager":
            return self.cfg.get("account_manager")
        if role in ("pd_business", "pd_technical"):
            pod = self.pod(lane)
            if pod is not None:
                return pod.get(role)
            mine = [self.pod(x["pod"]) for x in self.cfg.get("lanes") or [] if x["pod"]]
            people = {p[role]["id"]: p[role] for p in mine if p and p.get(role)}
            return next(iter(people.values())) if len(people) == 1 else None
        return self.cluster.get(role)

    def has(self, *roles: str) -> bool:
        me = self.cfg["me"]
        return any(bool(me.get(r)) for r in roles)

    @property
    def is_admin(self) -> bool:
        return bool(self.cfg["me"].get("admin")) or self.user.is_superuser

    def may(self, *roles: str) -> bool:
        """One of these roles, or a project admin standing in for a role that
        nobody holds yet."""
        if self.has(*roles) or self.user.is_superuser:
            return True
        return bool(self.cfg["me"].get("admin")) and not any(self.person(r) for r in roles)

    def require(self, *roles: str) -> None:
        if not self.may(*roles):
            raise HTTPException(403, {"code": "role", "roles": list(roles), "message":
                                      "this is for the " + " or ".join(
                                          r.replace("_", " ") for r in roles)})

    def decider(self, role: str, lane=None) -> tuple[bool, str]:
        """(may record this role's decision, on whose behalf). The person
        themself records in their own name; the Delivery Manager, a colleague
        with the same role and a project admin may write it down for them."""
        owner = self.person(role, lane)
        if owner is not None and owner["id"] == self.user.id:
            return True, ""
        stand_in = self.has(role, "delivery_manager") or self.is_admin
        return stand_in, owner["name"] if owner is not None and stand_in else ""

    @property
    def sees_money(self) -> bool:
        return (self.has("delivery_manager", "account_manager", "pd_business", "pd_technical")
                or self.is_admin)

    def our_names(self) -> set[str]:
        """Everybody on our side, so that none of them signs for the client."""
        people = [self.cfg.get("account_manager")]
        people += [self.cluster.get(r) for r in ("delivery_manager", "tech_anchor", "apprentice")]
        for pod in self.cluster["pods"]:
            people += [pod.get("pd_business"), pod.get("pd_technical")]
        return {p["name"].strip().lower() for p in people if p and p.get("name")}


def load_ctx(db: Session, flow: Flow, user: TaigaUser, project_id: int) -> Ctx:
    cfg = flow.project(project_id)
    if not cfg.get("enabled"):
        raise HTTPException(404, "the pod workflow is off for this project")
    if not (cfg["me"].get("member") or user.is_superuser):
        # Taiga shows a public project to anybody; contracts and decisions are
        # for the team.
        raise HTTPException(404, "project not found")
    return Ctx(flow, user, cfg, pod_settings.load(db, cfg["cluster"]["id"]),
               db.get(PodProject, project_id), now())


def get_flow(user: TaigaUser = Depends(current_user),
             settings: Settings = Depends(get_settings)) -> Flow:
    return Flow(settings, user.token)


TURN_S = 30.0
_turns: dict[int, threading.Lock] = {}
_turns_guard = threading.Lock()


def one_at_a_time(project_id: int, request: Request) -> Iterator[None]:
    """A decision reads the record, asks the board and then writes the record.
    Changes to one project wait for each other, or two people answer the same
    question and two change requests get one number. (The service runs as one
    process: SQLite, and one Awak worker.)"""
    if request.method in ("GET", "HEAD"):
        yield
        return
    with _turns_guard:
        turn = _turns.setdefault(project_id, threading.Lock())
    if not turn.acquire(timeout=TURN_S):
        raise HTTPException(409, {"code": "busy", "message": "somebody else's change to this "
                                                             "project is still being saved"})
    try:
        yield
    finally:
        turn.release()


# The turn comes first: what is read after it is what the last change left.
def project_ctx(project_id: int, _: None = Depends(one_at_a_time), flow: Flow = Depends(get_flow),
                user: TaigaUser = Depends(current_user), db: Session = Depends(get_db)) -> Ctx:
    return load_ctx(db, flow, user, project_id)
