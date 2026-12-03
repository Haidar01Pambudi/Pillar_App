"""App entry point. Run: uvicorn app.main:app --reload"""
from pathlib import Path
from urllib.parse import quote

from fastapi import Depends, FastAPI, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException
from starlette.middleware.sessions import SessionMiddleware

from app import models as _all_models  # noqa: F401  (registers every table with SQLAlchemy)
from app.config import get_settings
from app.core import templating
from app.core.module import load
from app.core.security import Forbidden, NotAuthenticated, csrf_protect
from app.modules.auth import MODULE as AUTH_MODULE

settings = get_settings()
APP_FOLDER = Path(__file__).resolve().parent

app = FastAPI(
    title=settings.app_name,
    docs_url="/api/docs",
    redoc_url=None,
    dependencies=[Depends(csrf_protect)],
)

app.add_middleware(
    SessionMiddleware,
    secret_key=settings.secret_key,
    session_cookie="pillar_session",
    max_age=settings.session_max_age,
    same_site="lax",
    https_only=settings.https_only_cookies,
)

app.mount("/static", StaticFiles(directory=APP_FOLDER / "static"), name="static")

app.include_router(AUTH_MODULE.router)

for feature in load(settings.enabled_modules):
    app.include_router(feature.router)
    for menu_link in feature.nav:
        templating.NAV.append(menu_link)

@app.get("/", include_in_schema=False)
def home(request: Request):
    if not request.session.get("uid"):
        return RedirectResponse("/login", status_code=303)
    if len(templating.NAV) == 0:
        return RedirectResponse("/account", status_code=303)
    first_link = templating.NAV[0]
    return RedirectResponse(first_link.path, status_code=303)

@app.get("/healthz", include_in_schema=False)
def health():
    return {"ok": True}

# ---------- error pages ----------
async def handle_not_logged_in(request: Request, error: NotAuthenticated):
    if request.headers.get("hx-request"):
        return HTMLResponse("", status_code=401, headers={"HX-Redirect": "/login"})
    login_url = "/login?next=" + quote(request.url.path)
    return RedirectResponse(login_url, status_code=303)

async def handle_forbidden(request: Request, error: Forbidden):
    page_data = {"code": 403, "msg": "No permission: " + error.prem}
    return templating.render(request, "error.html", page_data, 403)

async def handle_http_error(request: Request, error: HTTPException):
    page_data = {"code": error.status_code, "msg": error.detail}
    return templating.render(request, "error.html", page_data, error.status_code)

app.add_exception_handler(NotAuthenticated, handle_not_logged_in)
app.add_exception_handler(Forbidden, handle_forbidden)
app.add_exception_handler(HTTPException, handle_http_error)