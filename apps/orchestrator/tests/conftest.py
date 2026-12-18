import os

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from kemudi_ai import auth
from kemudi_ai.api import _sessions, app, get_sessions
from kemudi_ai.awak import agent_api
from kemudi_ai.config import Settings, get_settings
from kemudi_ai.store import make_session

SECRET_KEY = Fernet.generate_key().decode()
ADMIN = {"Authorization": "Bearer admin-token"}
MEMBER = {"Authorization": "Bearer member-token"}
_USERS = {"admin-token": (1, "pm", True), "member-token": (2, "dev", False)}


def taiga_auth(request: httpx.Request) -> httpx.Response:
    token = request.headers.get("authorization", "").split(" ")[-1]
    if token not in _USERS:
        return httpx.Response(401)
    uid, name, is_admin = _USERS[token]
    if request.url.path.endswith("/users/me"):
        return httpx.Response(200, json={"id": uid, "username": name})
    if request.url.path.endswith("/projects/by_slug"):
        return httpx.Response(200, json={"i_am_admin": is_admin, "i_am_member": True})
    return httpx.Response(404)


@pytest.fixture(autouse=True)
def _skill_dirs(tmp_path, monkeypatch):
    """Skill sets and Hermes profiles go to the test's tmp dir (never
    /opt/...), and nobody waits for Hermes to serve a profile."""
    monkeypatch.setenv("KEMUDI_AWAK_SKILLS_DIR", str(tmp_path / "awak-skills"))
    monkeypatch.setenv("KEMUDI_AWAK_PROFILES_DIR", str(tmp_path / "awak-profiles"))
    monkeypatch.setenv("KEMUDI_AWAK_PROFILE_WAIT_S", "0")
    monkeypatch.setenv("KEMUDI_EVIDENCE_DIR", str(tmp_path / "evidence"))


@pytest.fixture
def agent_settings(tmp_path):
    return Settings(
        secret_key=SECRET_KEY,
        ssh_dir=str(tmp_path / "ssh"),
        repos_dir=str(tmp_path / "repos"),
        bare_repo=str(tmp_path / "awak.git"),
        host_git=str(tmp_path / "host-git"),
        workspace_dir=str(tmp_path / "ws"),
        skills_fetch_dir=str(tmp_path / "skills-fetch"),
        # the fake fetch runner writes as the test's own uid
        skills_fetch_uid=os.getuid() if hasattr(os, "getuid") else 0,
        ai_db_url="sqlite:///:memory:",
    )


class FakeBotAccess:
    """Stands in for bot_access.BotAccess: the bot is a member once granted."""

    username = "awak"

    def __init__(self, member: bool = True):
        self.member = member
        self.grants: list[tuple[str, str]] = []
        self.fail: Exception | None = None

    def check(self, slug: str, fresh: bool = False) -> dict:
        if self.member:
            return {"ok": True, "member": True, "error": None}
        return {"ok": False, "member": False, "error": "Awak (user awak) is not a member"}

    def grant(self, slug: str, token: str) -> dict:
        self.grants.append((slug, token))
        if self.fail is not None:
            raise self.fail
        if self.member:
            return {"added": False, "role": None}
        self.member = True
        return {"added": True, "role": "Back"}


@pytest.fixture
def agent_client(agent_settings):
    """A TestClient for the agent router, with an in-memory DB and fake Taiga auth."""
    S = make_session("sqlite:///:memory:")
    auth._transport = httpx.MockTransport(taiga_auth)
    started: list[bool] = []
    bot = FakeBotAccess()
    app.dependency_overrides[get_sessions] = lambda: S
    app.dependency_overrides[get_settings] = lambda: agent_settings
    app.dependency_overrides[agent_api.get_worker_starter] = lambda: lambda: started.append(True)
    app.dependency_overrides[agent_api.get_bot_access] = lambda: bot
    with TestClient(app) as c:
        c.S = S
        c.settings = agent_settings
        c.started = started
        c.bot = bot
        yield c
    app.dependency_overrides.clear()
    auth._transport = None
    _sessions.cache_clear()
