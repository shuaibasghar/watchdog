"""Serves the collector installer and the collector code, so a server can be set up with one copied command.

Both are public and hold no secret: the collector is the code in this repository, and the token is never sent here (the
installer script reads it from the command the owner pastes on their own server). Only .py files and requirements.txt are
packed, so an .env or a deploy file next to the code can never end up in the download.
"""

import io
import tarfile
from functools import lru_cache
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import PlainTextResponse, Response

router = APIRouter(prefix="/collector", tags=["collector"])



def _find_collector_dir() -> Path:
    """The repo's collector folder (running from a checkout) or /collector (the production image puts it there)."""
    here = Path(__file__).resolve()
    for candidate in ([here.parents[3] / "collector"] if len(here.parents) > 3 else []) + [Path("/collector")]:
        if (candidate / "install.sh").is_file():
            return candidate
    return here.parents[min(3, len(here.parents) - 1)] / "collector"


COLLECTOR_DIR = _find_collector_dir()
INSTALLER = COLLECTOR_DIR / "install.sh"


@lru_cache(maxsize=1)
def _bundle(directory: Path) -> bytes:
    package = directory / "collector"
    requirements = directory / "requirements.txt"
    if not package.is_dir() or not requirements.is_file():
        raise FileNotFoundError(str(directory))
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w:gz") as tar:
        tar.add(requirements, arcname="requirements.txt")
        for path in sorted(package.glob("*.py")):
            tar.add(path, arcname=f"collector/{path.name}")
    return out.getvalue()


@router.get("/install.sh", response_class=PlainTextResponse)
def install_script() -> PlainTextResponse:
    if not INSTALLER.is_file():
        raise HTTPException(404, "This server does not include the collector installer.")
    # Unix line endings: the file may have been checked out with Windows ones.
    text = INSTALLER.read_text(encoding="utf-8").replace("\r\n", "\n")
    return PlainTextResponse(text, media_type="text/x-shellscript", headers={"Cache-Control": "no-cache"})


@router.get("/bundle.tgz")
def bundle() -> Response:
    try:
        data = _bundle(COLLECTOR_DIR)
    except FileNotFoundError:
        raise HTTPException(404, "This server does not include the collector code.")
    return Response(data, media_type="application/gzip", headers={"Cache-Control": "no-cache"})
