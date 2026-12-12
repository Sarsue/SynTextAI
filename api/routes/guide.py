"""The developer guide at /docs (api/guide.py says where its text comes from).

Public: somebody deciding whether to build on Syntext has no account yet.
"""
from fastapi import APIRouter, Response
from fastapi.responses import RedirectResponse

from .. import guide

guide_router = APIRouter(tags=["guide"])


@guide_router.get("/api/v1/guide")
async def read_guide(response: Response, language: str = "en"):
    """The guide in one of the interface's languages; English for any other."""
    response.headers["Cache-Control"] = "no-cache"
    return guide.guide(language if language in guide.LANGUAGES else "en")


# The web app's own addresses live after a #. These are the ones people type,
# link to and remember.
@guide_router.api_route("/docs", methods=["GET", "HEAD"], include_in_schema=False)
async def docs():
    return RedirectResponse("/#/docs")


@guide_router.api_route("/docs/{section}", methods=["GET", "HEAD"], include_in_schema=False)
async def docs_section(section: str):
    known = {s["id"] for s in guide.guide("en")["sections"]}
    return RedirectResponse(f"/#/docs/{section}" if section in known else "/#/docs")
