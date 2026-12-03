"""Admin pages: users, trash (restore deleted systems/issues), audit log."""
import re
import secrets

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core import audit
from app.core.audit import AuditLog
from app.core.module import Module, NavItem
from app.core.permissions import Role
from app.core.security import hash_password, require
from app.core.templating import render
from app.db import get_db
from app.modules.auth.models import User
from app.modules.distribution import service as system_service
from app.modules.distribution.models import System
from app.modules.issues import service as issue_service
from app.modules.issues.models import Issue

router = APIRouter(prefix="/admin", tags=["admin"])

ROLE_NAMES = []
for role in Role:
    ROLE_NAMES.append(role.value) # admin, engineer, technician, viewer

USERNAME_PATTERN = re.compile(r"^[a-z0-9._-]{2,60}$")

AUDIT_ENTITIES = ["system", "issue", "software_version", "release_note", "lookup_item", "user"]

def new_temporary_password():
    """Random 12-character password, shown once to the admin."""
    return secrets.token_urlsafe(9)

def all_users(db):
    query = select(User).order_by(User.is_active.desc(), User.full_name)
    return list(db.scalars(query))

def back_to_users(request, temporary=None):
    """After a POST: redirect to the users page (refresh won't re-submit).
    temporary = (username, password) is kept in the session and shown once."""
    if temporary is not None:
        request.session["temporary_password"] = list(temporary)
    return RedirectResponse("/admin/users", status_code=303)

# ---------- users ----------
@router.get("/users")
def users(request: Request, db: Session = Depends(get_db), user: User = Depends(require("user.manage"))):
    temporary = request.session.pop("temporary_password", None)  # shown once
    page_data = {"rows": all_users(db), "roles": ROLE_NAMES, "temporary": temporary}
    return render(request, "admin/users.html", page_data)

@router.post("/users")
async def create_user(request: Request, db: Session = Depends(get_db), user: User = Depends(require("user.manage"))):
    form = await request.form()
    username = str(form.get("username", "")).strip().lower()
    full_name = str(form.get("full_name", "")).strip()
    role = str(form.get("role", "viewer"))

    if username == "":
        raise HTTPException(400, "Username required")
    if not USERNAME_PATTERN.match(username):
        raise HTTPException(400, "Username: 2-60 characters, letters, digits, . _ - only")
    taken = db.scalar(select(User.id).where(func.lower(User.username) == username))
    if taken is not None:
        raise HTTPException(400, "Username " + username + " already taken.")
    if role not in ROLE_NAMES:
        raise HTTPException(400, "Unknown role")
    if full_name == "":
        full_name = username

    password = new_temporary_password()
    new_user = User(
        username=username,
        full_name=full_name,
        role=role,
        password_hash=hash_password(password),
        is_active=True,
    ) 
    db.add(new_user)
    db.flush()
    audit.record(db, user_id=user.id, entity="user", entity_id=new_user.id,label=new_user.username,
                 action="create", new=role)
    db.commit()
    return back_to_users(request, temporary=(new_user.username, password))

@router.post("/users/{user_id}")
async def update_user(user_id: int, request: Request, db: Session = Depends(get_db),
                      user: User = Depends(require("user.manage"))):
    person = db.get(User, user_id)
    if person is None:
        raise HTTPException(404, "User not found.")
    form = await request.form()

    new_role = str(form.get("role", person.role))
    new_full_name = str(form.get("full_name", "")).strip()
    new_active = form.get("is_active") == "1"

    if new_role not in ROLE_NAMES:
        raise HTTPException(400, "Unknown role")

    # admin cannot lock themselves out
    if person.id == user.id and (new_role != "admin" or not new_active):
        raise HTTPException(400, "You cannot demote or deactivate your own account.")
    
    before = {"Role": person.role, "Active": person.is_active, "Full name": person.full_name}
    person.role = new_role
    person.is_active = new_active
    if new_full_name != "":
        person.full_name = new_full_name
    after = {"Role": person.role, "Active": person.is_active, "Full name": person.full_name}
    audit.record_diff(db, user_id=user.id, entity="user", entity_id=person.id, label=person.username,
                      before=before, after=after)

    temporary = None
    if form.get("reset_password") == "1":
        password = new_temporary_password()
        person.password_hash = hash_password(password)
        audit.record(db, user_id=user.id, entity="user", entity_id=person.id, label=person.username,
                     action="update", field="Password", new="(reset)")

        temporary = (person.username, password)
    db.commit()
    return back_to_users(request, temporary=temporary)

# ---------- trash ----------
@router.get("/trash")
def trash(request: Request, db: Session = Depends(get_db), user: User = Depends(require("trash.restore"))):
    system_filters = system_service.Filter()
    system_filters.deleted = True
    issue_filters = issue_service.Filters()
    issue_filters.deleted = True

    page_data = {
        "systems": system_service.all_matching(db, system_filters),
        "issues": issue_service.search(db, issue_filters),
    }
    return render(request, "admin/trash.html", page_data)

@router.post("/trash/system/{system_id}")
def restore_system(system_id: int, db: Session = Depends(get_db), user: User = Depends(require("trash.restore"))):
    system = db.get(System, system_id)
    if system is None:
        raise HTTPException(404, "System not found.")
    try:
        system_service.restore(db, system, user.id)
    except system_service.ValidationError as Verr:
        # e.g. a new system with the same serial was made meanwhile
        message = ""
        for text in Verr.errors.values():
            message = message + text + " "
        raise HTTPException(409, message.strip())
    db.commit()
    return RedirectResponse("/systems/" + str(system.id), status_code=303)

@router.post("/trash/issue/{issue_id}")
def restore_issue(issue_id: int, db: Session = Depends(get_db), user: User = Depends(require("trash.restore"))):
    issue = db.get(Issue, issue_id)
    if issue is None:
        raise HTTPException(404, "Issue not found.")
    issue_service.restore(db, issue, user.id)
    db.commit()
    return RedirectResponse("/issues/" + str(issue.id), status_code=303)

# ---------- audit log ----------
@router.get("/audit")
def audit_log(request: Request, q: str = "", entity: str = "", db: Session = Depends(get_db),
              user: User = Depends(require("audit.view"))):
    query = select(AuditLog).order_by(AuditLog.ts.desc(), AuditLog.id.desc()).limit(500)
    if q != "":
        query = query.where(AuditLog.entity_label.ilike("%" + q + "%"))
    if entity != "":
        query = query.where(AuditLog.entity == entity)

    page_data = {
        "rows": list(db.scalars(query).unique()),
        "q": q,
        "entity": entity,
        "entities": AUDIT_ENTITIES,
    }
    return render(request, "admin/audit.html", page_data)

MODULE = Module(
    name="admin",
    router=router,
    nav = [
        NavItem("Users", "/admin/users", "user.manage"),
        NavItem("Trash", "/admin/trash", "trash.restore"),
        NavItem("Audit", "/admin/audit", "audit.view"),
    ],
)