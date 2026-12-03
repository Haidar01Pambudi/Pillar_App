"""Software versions + release notes pages."""
from datetime import date, datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core import audit
from app.core.module import Module, NavItem
from app.core.security import require
from app.core.templating import render
from app.db import get_db
from app.modules.auth.models import User
from app.modules.distribution.models import System
from app.modules.issues.models import Issue
from app.modules.lookups import service as lookup_service
from app.modules.lookups.models import LookupItem
from app.modules.releases.models import ReleaseNote, SoftwareVersion

router = APIRouter(prefix="/releases", tags=["releases"])

# ---------- small helpers ----------
def to_int(value):
    """'12' -> 12. Empty or not a number -> None."""
    if value is None:
       return None
    text = str(value).strip()
    if text.isdigit():
        return int(text)
    return None

def to_date(value):
    """'2026-04-21' -> date. Empty -> None. Wrong text -> error page."""
    text =str(value or "").strip()
    if text == "":
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise HTTPException(400, "Released on: invalid date")

def to_text(value):
    """Trim. Empty -> None."""
    text = str(value or "").strip()
    if text == "":
        return None
    return text

def get_version_or_404(db, version_id):
    version = db.get(SoftwareVersion, version_id)
    if version is None:
        raise HTTPException(404, "Version not found.")
    return version

def systems_per_version(db):
    """{version_id: number of live systems on it}"""
    query = (
        select(System.sw_version_id, func.count(System.id))
        .where(System.deleted_at.is_(None))
        .group_by(System.sw_version_id)
    )
    counts = {}
    for version_id, number in db.execute(query):
        if version_id is not None:
            counts[version_id] = number
    return counts

# ---------- list of versions ----------
@router.get("")
def index(request: Request, db: Session = Depends(get_db), user: User = Depends(require("release.view"))):
    query  = select(SoftwareVersion).order_by(
        SoftwareVersion.released_on.desc().nulls_last(),
        SoftwareVersion.name.desc(),
    )
    versions = list(db.scalars(query))
    page_data = {"versions": versions, "counts": systems_per_version(db)}
    return render(request, "releases/index.html", page_data)

@router.post("/versions")
async def create_version(request: Request, db: Session = Depends(get_db),
                         user: User = Depends(require("release.edit"))):
    form = await request.form()
    name = str(form.get("name", "")).strip()
    if name == "":
        raise HTTPException(400, "Version name required")

    existing = db.scalar(select(SoftwareVersion.id).where(func.lower(SoftwareVersion.name) == name.lower()))
    if existing is not None:
        raise HTTPException(400, "Version " + name + " already exists")

    product = to_text(form.get("product"))
    if product is None:
        product = name.split(" ")[0]

    version = SoftwareVersion(
        name=name,
        product=product,
        released_on=to_date(form.get("released_on")),
        summary=to_text(form.get("summary")),
        is_recommended=form.get("is_recommended") == "1",
    )

    db.add(version)
    db.flush()
    audit.record(db, user_id=user.id, entity="software_version", entity_id=version.id,
                 label=version.name, action="create")
    db.commit()
    return RedirectResponse("/releases/" + str(version.id), status_code=303)

# ---------- one version ----------
@router.get("/{version_id}")
def version_page(version_id: int, request: Request, db: Session = Depends(get_db),
                 user: User = Depends(require("release.view"))):
    version = get_version_or_404(db, version_id)

    system_query = (
        select(System)
        .where(System.sw_version_id == version.id, System.deleted_at.is_(None))
        .order_by(System.serial_number)
    )
    reported_query = (
        select(Issue)
        .where(Issue.sw_version_id == version.id, Issue.deleted_at.is_(None))
        .order_by(Issue.issue_date.desc())
    )
    fixed_query = select(Issue).where(Issue.fixed_in_version_id == version.id, Issue.deleted_at.is_(None))

    page_data = {
        "version": version,
        "systems": list(db.scalars(system_query).unique()),
        "reported": list(db.scalars(reported_query).unique()),
        "fixed": list(db.scalars(fixed_query).unique()),
        "kinds": lookup_service.items(db, "release_note_kind"),
    }
    return render(request, "releases/version.html", page_data)

@router.post("/{version_id}/edit")
async def edit_version(version_id:int, request: Request, db: Session = Depends(get_db),
                       user: User = Depends(require("release.edit"))):

    version = get_version_or_404(db, version_id)
    form = await request.form()

    before = {
        "Summary": version.summary,
        "Released on": version.released_on,
        "Recommended": version.is_recommended,
    }
    version.summary = to_text(form.get("summary"))
    version.released_on = to_date(form.get("released_on"))
    version.is_recommended = form.get("is_recommended") == "1"
    
    after = {
        "Summary": version.summary,
        "Released on": version.released_on,
        "Recommended": version.is_recommended,
    }

    audit.record_diff(db, user_id=user.id, entity="software_version", entity_id=version.id,
                      label=version.name, before=before, after=after)
    db.commit()
    return RedirectResponse("/releases/" + str(version.id), status_code=303)

# ---------- notes ----------
@router.post("/{version_id}/notes")
async def add_note(version_id: int, request: Request, db: Session = Depends(get_db),
                   user: User = Depends(require("release.edit"))):
    version = get_version_or_404(db, version_id)
    form = await request.form()

    title = str(form.get("title", "")).strip()
    if title == "":
        raise HTTPException(400, "Note title required")

    kind_id = to_int(form.get("kind_id"))
    if kind_id is not None:
        kind = db.get(LookupItem, kind_id)
        if kind is None or kind.category != "release_note_kind":
            raise HTTPException(400, "Unknown note kind")

    note = ReleaseNote(
        version_id=version.id,
        kind_id=kind_id,
        title=title[:200],
        body=str(form.get("body") or ""),
        created_by_id=user.id,
        updated_by_id=user.id,
    )
    db.add(note)
    db.flush()
    label = version.name + ": " + title
    audit.record(db, user_id=user.id, entity="release_note", entity_id=note.id, label=label[:120], action="create")
    db.commit()
    return RedirectResponse("/releases/" + str(version.id) + "#note-" + str(note.id), status_code=303)

@router.post("/notes/{note_id}/delete")
def delete_note(note_id:int, db: Session = Depends(get_db), user: User = Depends(require("release.edit"))):
    note = db.get(ReleaseNote, note_id)
    if note is None:
        raise HTTPException(404, "Note not found.")

    note.deleted_at = datetime.now(timezone.utc)
    note.deleted_by_id = user.id
    audit.record(db, user_id=user.id, entity="release_note", entity_id=note.id, label=note.title[:120],
                 action="delete")
    db.commit()
    return RedirectResponse("/releases/" + str(note.version_id), status_code=303)

MODULE = Module(
    name="releases",
    router=router,
    nav=[NavItem("Releases", "/releases", "release.view")],
)