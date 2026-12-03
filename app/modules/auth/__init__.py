"""Login, logout, account page, change password. Always loaded."""
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.module import Module
from app.core.security import current_user, hash_password, verify_password
from app.core.templating import render
from app.db import get_db
from app.modules.auth.models import User


router = APIRouter(tags=["auth"])
AUTH_MODULE = Module(name="auth", router=router, nav=[])
MODULE = AUTH_MODULE
MIN_PASSWORD_LENGTH = 12
DUMMY_HASH = hash_password("dummy-password-for-timing")

def safe_next_url(next_url):
    """Only allow links inside this site. Blocks '//evil.com' and 'https://evil.com'."""
    if not next_url:
        return "/"
    next_url = str(next_url)
    if not next_url.startswith("/"):
        return "/"
    if next_url.startswith("//"):
        return "/"
    return next_url

@router.get("/login")
def login_form(request: Request, next:str="/"):
    page_data = {"next": safe_next_url(next)}
    return render(request, "auth/login.html", page_data)

@router.post("/login")
async def login(request:Request, db: Session = Depends(get_db)):
    form = await request.form()
    username = str(form.get("username", "")).strip().lower()
    password = str(form.get("password", ""))
    next_url = safe_next_url(form.get("next"))

    user = db.scalar(select(User).where(func.lower(User.username) == username))

    if user is None:
        verify_password(password, DUMMY_HASH)  # same time cost whether or not the user exists
    login_ok = True
    if user is None:
        login_ok = False
    elif not user.is_active:
        login_ok = False
    elif not verify_password(password, user.password_hash):
        login_ok = False

    if not login_ok:
        page_data = {"error": "Wrong username or password", "next": next_url}
        return render(request, "auth/login.html", page_data, 401)

    # new session on login: old cookie content thrown away
    request.session.clear()
    request.session["uid"] = user.id
    user.last_login_at = datetime.now(timezone.utc)
    db.commit()
    return RedirectResponse(next_url, status_code=303)

@router.post("/logout")
def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/login", status_code=303)

@router.get("/account")
def account(request:Request, user: User = Depends(current_user)):
    return render(request, "auth/account.html")

@router.post("/account/password")
async def change_password(request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    form = await request.form()
    current_password = str(form.get("current", ""))
    new_password = str(form.get("new", ""))
    repeat_password = str(form.get("repeat", ""))

    error = None
    if not verify_password(current_password, user.password_hash):
        error = "Current password wrong"
    elif len(new_password) < MIN_PASSWORD_LENGTH:
        error = "New Password: min 12 characters"
    elif new_password != repeat_password:
        error = "New passwords do not match"

    if error is not None:
        return render(request, "auth/account.html", {"error": error}, 400)

    user.password_hash = hash_password(new_password)
    db.commit()
    return render(request, "auth/account.html", {"ok": "Password changed"})
