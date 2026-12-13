"""The addresses of the docs (api/guide.py makes the pages).

Public: somebody deciding whether to use Syntext has no account yet, and
neither does a search engine.

    /docs               the docs in the browser's language
    /docs/fr            the first page in French; /docs/fr/run, /docs/fr/build
    /docs/fr/build#tools    one part of a page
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
        return HTMLResponse(guide.html(name, guide.PAGES[0]), headers=_FRESH)
    page = guide.places().get(name)
    return _in_their_language(request, f"{page.path}#{name}" if page else "")


@guide_router.head("/docs/{language}/{name}")
@guide_router.get("/docs/{language}/{name}")
async def docs_other_page(language: str, name: str, request: Request):
    page = next((p for p in guide.PAGES if p.path == f"/{name}"), None)
    if page is None or language not in guide.NAMES:
        return _in_their_language(request, page.path if page else "")
    return HTMLResponse(guide.html(language, page), headers=_FRESH)


@guide_router.head("/sitemap.xml")
@guide_router.get("/sitemap.xml")
async def sitemap():
    return Response(guide.sitemap(), media_type="application/xml", headers=_FRESH)
