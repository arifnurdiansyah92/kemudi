"""Which model connection may see which data.

The server says what its model hosts are, agreed with whoever owns ISO 27001:

    KEMUDI_LLM_ROUTES={"api.example.com": "company", "llm.internal": "gateway"}

- company: a company account at an approved provider, without training on our
  data;
- gateway: the logged internal gateway;
- onprem: a model on our own machines.

A host that is not listed, or plain http to a public address, is good enough
for public data only. Nothing here masks data: a rewritten number breaks code
and tests, so the call is refused instead.
"""

import json
import logging
from urllib.parse import urlsplit

from ..config import Settings
from .llm_conn import Connection, _private

log = logging.getLogger(__name__)


class RouteRefused(Exception):
    """The proxy refused a call: this data may not go to this model host."""

    def __init__(self, message: str, cost_idr: float = 0.0):
        super().__init__(message)
        self.cost_idr = cost_idr


KINDS = ("company", "gateway", "onprem")
NEEDS = {
    "Public": ("", *KINDS),
    "Internal": KINDS,
    "Personal data": ("gateway", "onprem"),
    "Client-confidential": ("gateway", "onprem"),
}
NAME = {"Public": "publik", "Internal": "internal", "Personal data": "data pribadi",
        "Client-confidential": "rahasia klien"}


def table(settings: Settings) -> dict[str, str]:
    raw = (settings.llm_routes or "").strip()
    if not raw:
        return {}
    try:
        data = json.loads(raw)
        rows = {str(h).strip().lower(): str(k).strip().lower() for h, k in data.items()}
    except (ValueError, AttributeError):
        log.error("KEMUDI_LLM_ROUTES is not a JSON object; every model host counts as public")
        return {}
    unknown = {h: k for h, k in rows.items() if k not in KINDS}
    for host, kind in unknown.items():
        log.error("KEMUDI_LLM_ROUTES: %r is not company, gateway or onprem (%s)", kind, host)
    return {h: k for h, k in rows.items() if k in KINDS}


def kind_of(settings: Settings, conn: Connection) -> str:
    """company | gateway | onprem, or "" for a host nobody vouched for."""
    kind = table(settings).get(conn.host.lower(), "")
    if kind and urlsplit(conn.base_url).scheme == "http" and not _private(conn.host, False):
        return ""  # anybody on the way can read it
    return kind


def refusal(settings: Settings, conn: Connection, data_class: str, permission: bool = False
            ) -> str:
    """Why this data may not go to this connection (for the card), or ""."""
    allowed = NEEDS.get(data_class)
    if allowed is None:
        return "Kelas data kartu ini belum diisi."
    if data_class == "Client-confidential" and not permission:
        return ("Data kartu ini rahasia klien dan izin tertulis klien belum dicatat di "
                "pengaturan alur kerja pod.")
    if kind_of(settings, conn) in allowed:
        return ""
    return (f"Kelas data kartu ini {NAME[data_class]}, sedangkan koneksi model "
            f"`{conn.host or 'belum diatur'}` belum dinyatakan boleh memprosesnya "
            "(KEMUDI_LLM_ROUTES di server).")
