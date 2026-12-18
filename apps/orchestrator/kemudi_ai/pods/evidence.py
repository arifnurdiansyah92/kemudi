"""Files behind a decision: attached to the card, and kept here as well.

Anybody who may edit a card can delete its attachments in Taiga, and an
audit asks for the signed page years later. So the same bytes are stored
under their SHA-256, next to the database, and the record names the hash.
"""

import hashlib
import logging
import mimetypes
import re
import shutil
from pathlib import Path

from fastapi import HTTPException, UploadFile

from ..config import Settings
from .flow import Ctx

log = logging.getLogger(__name__)

MAX_FILES = 10
MAX_BYTES = 25 * 1024 * 1024
_UNSAFE = re.compile(r"[^\w.\- ()]+")


def root(settings: Settings) -> Path:
    """A folder beside the SQLite file (the volume that is backed up)."""
    if settings.evidence_dir:
        return Path(settings.evidence_dir)
    url = settings.ai_db_url
    if url.startswith("sqlite:///") and ":memory:" not in url:
        return Path(url.removeprefix("sqlite:///")).parent / "evidence"
    return Path("data/evidence")


def clean_name(name: str) -> str:
    name = _UNSAFE.sub("_", Path((name or "").replace("\\", "/")).name).strip(" .")
    return name[-120:] or "file"


async def read(files: list[UploadFile]) -> list[tuple[str, bytes, str]]:
    """[(name, content, type)], within the limits."""
    if len(files) > MAX_FILES:
        raise HTTPException(422, f"at most {MAX_FILES} files at once")
    out = []
    for f in files:
        content = await f.read(MAX_BYTES + 1)
        if len(content) > MAX_BYTES:
            raise HTTPException(413, f"{clean_name(f.filename or '')} is larger than 25 MB")
        if content:
            name = clean_name(f.filename or "")
            kind = f.content_type or mimetypes.guess_type(name)[0] or "application/octet-stream"
            out.append((name, content, kind))
    return out


def keep(settings: Settings, folder_name: int | str, content: bytes) -> str:
    """Stores the bytes under their hash; returns it. One folder per project."""
    digest = hashlib.sha256(content).hexdigest()
    if not re.fullmatch(r"[-\w]+", str(folder_name)):
        raise HTTPException(422, "unusable project name")
    folder = root(settings) / str(folder_name)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / digest
    if not path.exists():
        part = folder / f"{digest}.part"
        part.write_bytes(content)
        part.replace(path)
    return digest


def stored(settings: Settings, project_id: int, digest: str) -> Path | None:
    if not re.fullmatch(r"[0-9a-f]{64}", digest or ""):
        return None
    path = root(settings) / str(project_id) / digest
    return path if path.is_file() else None


def forget(settings: Settings, folder_name: str) -> int:
    """Deletes a folder of kept files; returns how many there were."""
    if not re.fullmatch(r"[-\w]+", folder_name):
        return 0
    folder = root(settings) / folder_name
    n = sum(1 for p in folder.glob("*") if p.is_file()) if folder.is_dir() else 0
    shutil.rmtree(folder, ignore_errors=True)
    return n


def save(ctx: Ctx, settings: Settings, story_id: int, files: list[tuple[str, bytes, str]],
         description: str, attach: bool = True) -> list[dict]:
    """Keeps every file, then attaches it to the card as the caller. Taiga
    may refuse one (its size, its type): the kept copy is the evidence, and
    what was recorded with it must not be lost over the attachment."""
    out = []
    for name, content, kind in files:
        digest, made = keep(settings, ctx.id, content), None
        if attach:
            try:
                made = ctx.flow.attach(ctx.id, story_id, name, content, kind, description)
            except HTTPException as e:
                log.warning("card %s: %s is kept but not attached: %s", story_id, name, e.detail)
        out.append({"name": name, "sha256": digest, "size": len(content), "type": kind,
                    "attachment": (made or {}).get("id"), "url": ""})
    return out


def links(raw: list[str]) -> list[dict]:
    """Links as evidence: a signed document may live in the team's Drive."""
    out = []
    for url in raw:
        url = (url or "").strip()
        if not url:
            continue
        if not re.match(r"^https?://\S+$", url) or len(url) > 1000:
            raise HTTPException(422, {"code": "link", "message": f"not a link: {url[:100]}"})
        out.append({"name": url.split("://", 1)[1][:120], "url": url, "sha256": "",
                    "attachment": None})
    return out
