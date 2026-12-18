"""May this project's documents go to a model?

Contracts and a client's messages are confidential ("Rahasia klien"):
only with the client's written permission, and only through a model host that
may see them (awak/routes.py). On a client project of the pod workflow the
permission is off until the Delivery Manager records it. Every feature that
sends such text asks here first, so a person can do the same work by hand
and nothing leaves by accident. Projects without the pod workflow keep
working as they did.
"""

from fastapi import HTTPException
from sqlalchemy.orm import Session

from ..auth import TaigaUser, _client
from ..awak import llm_conn, routes
from ..config import Settings
from ..store import PodProject


def require(db: Session, settings: Settings, user: TaigaUser, slug: str) -> None:
    """409 with code `ai_permission` when the client has not allowed it, or
    `ai_route` when the server's model host is not cleared for such data."""
    with _client(settings, user.token) as c:
        r = c.get("/projects/by_slug", params={"slug": slug})
        if r.status_code != 200 or not r.json().get("id"):
            return  # the caller's own access check answers this
        project = r.json()["id"]
        cfg = c.get(f"/kemudi-flow/projects/{project}")
    if cfg.status_code == 404:
        return  # a kemudi-back without the pod workflow
    if cfg.status_code != 200:
        raise HTTPException(502, "kemudi-back does not say whether AI may read this project")
    data = cfg.json()
    if not data.get("enabled"):
        return
    internal = data.get("kind") == "internal"
    # By id: a slug can be given out again, and with it somebody's permission.
    row = db.get(PodProject, project)
    allowed = row is not None and bool((row.ai_permission or {}).get("allowed"))
    if not internal and not allowed:
        raise HTTPException(409, {
            "code": "ai_permission",
            "message": "the client has not given written permission to let AI read its "
                       "documents; do this step by hand, or record the permission in the "
                       "project's pod workflow settings"})
    # These features go through the server's own connection (llm.py).
    conn = llm_conn.server_default(settings, settings.ai_model)
    needs = routes.NEEDS["Internal" if internal else "Client-confidential"]
    if routes.kind_of(settings, conn) not in needs:
        raise HTTPException(409, {
            "code": "ai_route", "host": conn.host, "needs": list(needs),
            "message": f"the model connection {conn.host or '(none)'} is not cleared for this "
                       "project's data (KEMUDI_LLM_ROUTES on the server)"})
