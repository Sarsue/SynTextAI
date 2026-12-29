from fastapi import FastAPI, WebSocket, WebSocketDisconnect, Depends, HTTPException, Request, Response
from fastapi.responses import FileResponse
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from .core.websocket_manager import websocket_manager
from .core.rate_limit import limiter
from .repositories.repository_manager import RepositoryManager
from dotenv import load_dotenv
import asyncio
import os
import logging
from urllib.parse import urlparse

from api.core.log_safety import safe_text
from .core.sessions import COOKIE_NAME, SESSION_TTL, hash_token
# Load environment variables
load_dotenv()

# Initialize FastAPI
# FastAPI() used to swallow unknown keyword arguments, so the
# max_request_body_size=2GB that sat here never limited anything. 0.162
# rejects it at startup; it is gone rather than kept as a pretend limit.
#
# The framework's automatic API pages are off: /docs is the developer guide
# (routes/guide.py), and the automatic page never worked here anyway, since it
# loads its script from a CDN the security policy below blocks.
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

# Rate limiting (see core/rate_limit.py for the shared Limiter instance and
# budget rationale). Endpoints opt in individually via @limiter.limit(...).
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

# Middleware to add COOP and COEP headers
@app.middleware("http")
async def add_coop_coep_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["Cross-Origin-Opener-Policy"] = "same-origin-allow-popups"
    # response.headers["Cross-Origin-Embedder-Policy"] = "unsafe-none" # or "require-corp"
    return response

# Content-Security-Policy, built from the actual third-party origins this app
# loads (frontend/index.html, frontend/src/services/analytics.ts, Firebase
# Auth's fixed API domains, GCS-hosted uploaded files).
#
# ENFORCING as of 2026-08-15. It ran in Report-Only mode before that, which
# sounds like an observation period and was not one: the policy carried no
# report-uri, so every violation went to an individual user's devtools console
# and nowhere else. Nobody was ever going to read those.
#
# Checked before switching it on: every external origin referenced anywhere in
# frontend/src and index.html was matched against this policy. The only three
# outside it are a bit.ly link href, schema.org inside a JSON-LD block, and
# syntextai.com itself, none of which is a resource load.
#
# What is NOT verified: the signed-in paths. The Drive picker
# and the citation iframes could not be exercised from here without account
# credentials, so report-uri is what covers them. A violation now means a
# feature broke for a real person, and it arrives in the logs rather than in
# their console.
#
# The policy below is Google-free now: sign-in is local (no Firebase auth
# iframe, no identitytoolkit/securetoken) and document import is gone (no Drive
# picker). What remains is this app's own origin, Google Fonts, and the document
# storage origin. Google Fonts could be self-hosted later to drop the last
# google.com entries, but that is a cosmetic dependency, not an auth one.
#
# Storage: the local backend serves documents from this app's own origin, which
# 'self' already covers, so nothing is needed for it. An S3 backend serves them
# from the object store's origin instead, so that origin has to be allowed in
# the directives a cited document loads through. Set STORAGE_FRAME_ORIGIN (or let
# it derive from S3_ENDPOINT_URL) to the scheme+host the presigned URLs come
# from, e.g. https://minio.example.com.
def _storage_origin() -> str:
    explicit = (os.getenv("STORAGE_FRAME_ORIGIN") or "").strip()
    if explicit:
        return explicit.rstrip("/")
    if (os.getenv("STORAGE_BACKEND") or "local").strip().lower() == "s3":
        endpoint = (os.getenv("S3_ENDPOINT_URL") or "").strip()
        if endpoint:
            parsed = urlparse(endpoint)
            if parsed.scheme and parsed.netloc:
                return f"{parsed.scheme}://{parsed.netloc}"
    return ""


_STORAGE_ORIGIN = _storage_origin()
_storage_src = f" {_STORAGE_ORIGIN}" if _STORAGE_ORIGIN else ""

_CSP_POLICY = "; ".join([
    "default-src 'self'",
    "script-src 'self'",
    "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com",
    "font-src 'self' https://fonts.gstatic.com",
    "img-src 'self' data:" + _storage_src,
    "media-src 'self'" + _storage_src,
    "connect-src 'self' wss:" + _storage_src,
    # 'self' IS NOT OPTIONAL in frame-src: an explicit frame-src replaces
    # default-src entirely, so omitting it blocks our own origin. Cited documents
    # open in an iframe. Local storage serves them from this app's own origin,
    # which 'self' covers; an S3 backend serves them from its own origin, added
    # by _storage_src.
    "frame-src 'self'" + _storage_src,
    "object-src 'none'",
    "base-uri 'self'",
    # Without this, Report-Only reported to nobody. A violation appeared in one
    # customer's devtools console, which nobody opens, so the observation period
    # this policy was supposed to be having produced no observations at all. It
    # stays on after enforcement, because that is when a violation means a
    # feature just broke for somebody.
    "report-uri /api/csp-report",
])

@app.post("/api/csp-report", include_in_schema=False)
@limiter.limit("30/minute")
async def csp_report(request: Request):
    """Where the browser posts a Content-Security-Policy violation.

    Public by necessity: the browser sends these with no credentials, and a
    violation is most interesting precisely when it happens to somebody who is
    not signed in.

    Deliberately narrow about what it keeps. Only three fields are logged, and
    each is truncated. The body is attacker-controlled -- anyone can post here,
    and a blocked URI is a URL the page tried to load -- so storing it whole
    would put arbitrary text of arbitrary length into the logs on request.

    Never raises. A malformed report is a report, not an incident, and this
    endpoint failing must not show up as an error to the browser that sent it.
    """
    try:
        body = await request.json()
        report = body.get("csp-report") or body
        logger.warning(
            "CSP violation: directive=%s blocked=%s on=%s",
            str(report.get("violated-directive") or report.get("effectiveDirective"))[:80],
            str(report.get("blocked-uri") or report.get("blockedURL"))[:200],
            str(report.get("document-uri") or report.get("documentURL"))[:200],
        )
    except Exception:
        logger.debug("Unparseable CSP report", exc_info=True)
    # 204: the browser wants nothing back, and an empty body cannot be reflected.
    return Response(status_code=204)


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["Content-Security-Policy"] = _CSP_POLICY
    # Nobody may show Syntext in a frame, except Syntext showing an add-on's own
    # page (api/addon/pages.py).
    response.headers["X-Frame-Options"] = "SAMEORIGIN" if may_be_framed(request.url.path) else "DENY"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    # TLS ends in front of this app (Cloudflare Tunnel or a reverse proxy).
    # HSTS tells browsers to only ever use HTTPS for this domain from then on.
    response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    return response
# allow_origins=["*"] combined with allow_credentials=True let any site on the
# internet make authenticated requests using a logged-in user's credentials.
# Lock this to the real frontend domain(s). CORS_ORIGINS (comma-separated) lets
# this be widened for staging/other domains via env without a code change;
# falls back to production + common local dev ports if unset.
cors_origins_env = os.getenv("CORS_ORIGINS", "")
if cors_origins_env:
    allowed_origins = [o.strip() for o in cors_origins_env.split(",") if o.strip()]
else:
    allowed_origins = [
        "https://syntextai.com",
        "https://www.syntextai.com",
        "http://localhost:3000",
        "http://localhost:5173",
    ]

app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# Set up logging
logging.basicConfig(level=logging.DEBUG)
logger = logging.getLogger(__name__)

# Health check endpoint
@app.get("/health")
async def health_check():
    # release: the commit the running image was built from (see Dockerfile),
    # which the deploy workflow waits for after a master push.
    return {"status": "healthy", "release": os.getenv("SYNTEXT_RELEASE", "unknown")}
# Initialize Firebase on application startup
@app.on_event("startup")
async def startup_event():
    """Start the background relay from the worker to connected browsers.

    Sign-in is local now, so there is no Firebase SDK to initialize here.
    """
    # Relay the worker's announcements to the browser. Replaces the worker
    # making a blocking HTTP call back into this process for every file status
    # change and every finished answer. That endpoint still exists as the
    # fallback for when Redis is unreachable, and now requires a shared secret.
    from .core.events import CLIENT_CHANNEL, listen as listen_for_events

    async def _relay(payload: dict) -> None:
        user_id = payload.get("user_id")
        event_type = payload.get("event_type")
        if not user_id or not event_type:
            logger.warning("Ignoring a client event with no user or type")
            return
        await websocket_manager.send_message(
            user_id=str(user_id),
            event_type=str(event_type),
            data=payload.get("data") or {},
        )

    app.state.event_listener = asyncio.create_task(
        listen_for_events(CLIENT_CHANNEL, _relay)
    )

    await _set_up_from_env()
    await _apply_install_settings()


async def _apply_install_settings() -> None:
    """Generated secret, stored model key, and the setup link while unset up.

    See core/install.py. Never stops the app from starting."""
    from .core import install

    try:
        config = await install.apply(app.state.store)
    except Exception:
        logger.exception("Could not read the install settings; using the environment only")
        return
    if config.get("setup_code"):
        logger.warning("Not set up yet. Open %s to finish setup.", install.setup_url(config["setup_code"]))


async def _set_up_from_env() -> None:
    """Create the company and its owner from .env on a fresh install.

    OWNER_EMAIL, OWNER_PASSWORD and COMPANY_NAME, read once on the first start
    and ignored after that. See create_owner_from_env.
    """
    from .routes.auth import create_owner_from_env

    try:
        result = await create_owner_from_env(
            app.state.store,
            os.getenv("OWNER_EMAIL", ""),
            os.getenv("OWNER_PASSWORD", ""),
            os.getenv("COMPANY_NAME", ""),
        )
    except Exception:
        # Never stop the app from starting over this. The sign-in page says the
        # install is not set up, and the next start tries again.
        logger.exception("Could not check or create the owner from .env")
        return
    # "missing" is the normal fresh install now: the setup page does it.

@app.on_event("shutdown")
async def shutdown_event():
    """
    Cleanup shared database resources on application shutdown.
    """
    logger.info("Executing shutdown event: Cleaning up database resources...")

    listener = getattr(app.state, "event_listener", None)
    if listener is not None:
        # listen() blocks on the next message, so it ends by being cancelled.
        listener.cancel()
        try:
            await listener
        except asyncio.CancelledError:
            pass
    from .core.events import aclose as aclose_events
    await aclose_events()

    from .repositories.async_base_repository import cleanup_shared_db_resources
    await cleanup_shared_db_resources()
    # The inference client pools connections for the life of the process, so it
    # holds sockets open until told otherwise.
    from .services.llm_service import aclose_client
    await aclose_client()
    logger.info("Database and inference resources cleaned up successfully.")

from .models.async_db import get_database_url

# Get centralized async database URL
DATABASE_URL = get_database_url()

store = RepositoryManager(database_url=DATABASE_URL)
app.state.store = store
from . import privacy  # noqa: E402

privacy.use_store(store)  # the privacy filter reads its settings here (api/privacy.py)
app.state.websocket_manager = websocket_manager  # ⬅️ Make websocket_manager available in app state

# WebSocket endpoint
@app.websocket("/ws/{user_id}")
async def websocket_endpoint(websocket: WebSocket, user_id: str):
    await websocket.accept()
    db_user_id: str | None = None
    try:
        # Authenticate from the session cookie. A browser sends its cookies on
        # the WebSocket upgrade request automatically, so there is nothing to
        # pass in-band and no token in the URL to leak into a log. The path's
        # user_id is not trusted; the connection is only ever registered under
        # the id the cookie resolves to, which is what the worker routes to.
        raw = websocket.cookies.get(COOKIE_NAME)
        if not raw:
            await websocket.close(code=1008, reason="Authentication required")
            return

        account = await store.auth_repo.resolve_session(hash_token(raw), SESSION_TTL)
        if not account:
            await websocket.close(code=1008, reason="Invalid session")
            return
        # The same two refusals the HTTP door applies (core/auth.py). This
        # endpoint reads the cookie itself, so without them somebody removed in
        # Team kept receiving their company's live updates, and an owner still
        # on the starting password from .env got a connection the API refuses.
        if account.get("no_company") or account.get("must_change_password"):
            await websocket.close(code=1008, reason="Not allowed")
            return

        try:
            db_user_id = str(account["id"])
            websocket_manager.active_connections[db_user_id] = websocket
            logger.info(f"WebSocket authenticated for db_user_id={db_user_id}")
        except Exception as e:
            logger.warning(f"WebSocket connected but failed to register db user id: {e}")
            await websocket.close(code=1011, reason="WebSocket registration failed")
            return

        # Keep the connection alive and handle incoming messages
        while True:
            try:
                message = await websocket.receive_text()
                # Handle incoming messages if needed
                logger.debug(f"Received message from user {user_id}: {safe_text(message)}")
            except Exception as e:
                logger.warning(f"Error receiving WebSocket message from user {user_id}: {str(e)}")
                break

    except WebSocketDisconnect:
        logger.info(f"User {user_id} disconnected via WebSocket")
    except Exception as e:
        logger.error(f"WebSocket error for user {user_id}: {str(e)}")
    finally:
        # Clean up the connection
        websocket_manager.disconnect(db_user_id or user_id)

# Import routers after app is set up
from .routes.files import files_router
from .routes.addon_jobs import addon_jobs_router
from .routes.addon_tools import addon_tools_router
from .addon.pages import may_be_framed, report_unserved
from .routes.privacy_settings import privacy_router
from .routes.demo import demo_router
from .routes.watch import watch_router
from .routes.guide import guide_router
from . import builtin  # noqa: F401  Syntext's own tools (Write), declared like an add-on's
from .routes.setup import setup_router
from .routes.histories import histories_router
from .routes.messages import messages_router
from .routes.users import users_router
from .routes.auth import auth_router
from .routes.internal import router as internal_router  # ⬅️ Add internal router
from .routes.search import search_router
from .routes.workspaces import workspaces_router
from .routes.organizations import organizations_router
from .routes.drafts import drafts_router
from .routes.api_keys import api_keys_router
from .routes.mcp import mcp_router
from .routes.oauth import discovery_router, oauth_router

# Include routers
app.include_router(files_router)
app.include_router(histories_router)
app.include_router(messages_router)
app.include_router(users_router)
app.include_router(auth_router)
app.include_router(setup_router)
app.include_router(internal_router, prefix="/api/v1/internal")  # ⬅️ Include internal router
# Finding a passage, as opposed to being told an answer. Carries its own
# prefix, like files/histories/messages, so nothing is added here.
app.include_router(search_router)
app.include_router(workspaces_router)
app.include_router(drafts_router)
app.include_router(organizations_router)
app.include_router(api_keys_router)
app.include_router(mcp_router)
app.include_router(discovery_router)
app.include_router(oauth_router)
app.include_router(addon_jobs_router)
app.include_router(addon_tools_router)
app.include_router(privacy_router)
app.include_router(demo_router)
app.include_router(watch_router)
app.include_router(guide_router)

# Define the build path for React app
build_path = os.path.abspath(os.path.join(os.path.dirname(__file__), "../frontend/build"))



def _is_app_page(path: str) -> bool:
    """A browser route of the web app rather than a file or an API path."""
    path = path.strip("/")
    first = path.split("/", 1)[0]
    last = path.rsplit("/", 1)[-1]
    return first not in ("api", "assets", "health") and "." not in last


_SAME_NAME_EVERY_BUILD = ("", ".", "index.html", "service-worker.js", "manifest.json", "theme.js", "docs.css",
                          "addon.js", "install.sh")


class SPAStaticFiles(StaticFiles):
    """Static files with cache headers that match how the build works.

    Vite fingerprints every asset, so index.html is the only file whose *name*
    stays the same while its contents change. Without a Cache-Control header the
    browser caches it heuristically off Last-Modified and keeps serving an HTML
    file pointing at the previous build's bundle — so a deploy lands and nobody
    sees it until they hard-refresh, which no ordinary user will think to do.

    index.html therefore always revalidates, and the fingerprinted assets it
    names are cached for a year: their names change whenever their contents do,
    so they can never be stale.
    """

    async def get_response(self, path: str, scope):
        try:
            response = await super().get_response(path, scope)
        except StarletteHTTPException as e:
            # The app's own pages (/login, /chat, /invite/<token>, /setup, ...)
            # are routes in the browser, not files, so opened directly they
            # were 404 "Not Found": every refresh, bookmark, invite link,
            # password-reset link and shared citation (found 2026-12-09, on
            # production too). They get index.html and the app routes them.
            # The API and missing files (anything with an extension) still 404.
            if e.status_code != 404:
                raise
            if not _is_app_page(path):
                # Not to be remembered. During a release the old version can be
                # asked for a file only the new one has, and Cloudflare told
                # browsers to keep that "Not Found" for four hours (2026-12-13).
                raise StarletteHTTPException(404, e.detail, headers={"Cache-Control": "no-store"})
            path = "index.html"
            response = await super().get_response(path, scope)
        # These keep their names across builds, like index.html, so they must
        # revalidate too or a browser, or Cloudflare in front of production,
        # keeps an old copy for hours.
        if path in _SAME_NAME_EVERY_BUILD or path.endswith("/index.html"):
            response.headers["Cache-Control"] = "no-cache, must-revalidate"
        elif "/assets/" in f"/{path}":
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return response


# Add-ons (core/addons.py): what an install adds without changing Syntext.
# Loaded before the catch-all static mount so their paths are reached first.
from .core import addons as _addons


@app.get("/api/v1/addons")
async def addon_assets():
    """What the home page should load from add-ons. Empty on almost every install."""
    return {"home": _addons.home_assets()}


_addons.load(app)
report_unserved()

# Mount static files LAST - this ensures the above routes take precedence
# Note: StaticFiles will only handle requests for files that exist
app.mount("/", SPAStaticFiles(directory=build_path, html=True), name="static")

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=3000)