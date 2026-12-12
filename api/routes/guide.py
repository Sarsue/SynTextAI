"""The developer guide's addresses (api/guide.py makes the pages).

Public: somebody deciding whether to build on Syntext has no account yet, and
neither does a search engine.

    /docs               the guide in the browser's language
    /docs/fr            the guide in French
    /docs/fr#tools      one part of it
    /docs/tools         the same part, in the browser's language
"""
from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from .. import guide

guide_router = APIRouter(tags=["guide"], include_in_schema=False)

# A release changes the text and not the address, so browsers check each time.
_FRESH = {"Cache-Control": "no-cache"}


def _in_their_language(request: Request, part: str = "") -> RedirectResponse:
    language = guide.preferred(request.headers.get("accept-language", ""))
    return RedirectResponse(f"/docs/{language}{part}", headers={**_FRESH, "Vary": "Accept-Language"})


@guide_router.head("/docs")
@guide_router.get("/docs")
async def docs(request: Request):
    return _in_their_language(request)


@guide_router.head("/docs/{name}")
@guide_router.get("/docs/{name}")
async def docs_page(name: str, request: Request):
    if name in guide.NAMES:
        return HTMLResponse(guide.page(name), headers=_FRESH)
    known = {s["id"] for s in guide.build(guide.english(), {})}
    return _in_their_language(request, f"#{name}" if name in known else "")


@guide_router.head("/sitemap.xml")
@guide_router.get("/sitemap.xml")
async def sitemap():
    return Response(guide.sitemap(), media_type="application/xml", headers=_FRESH)
