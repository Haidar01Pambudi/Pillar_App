"""Issue pages: board, list, new, detail, edit, change status, comment, delete."""
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import audit
from app.core.module import Module, NavItem
from app.core.security import require
from app.core.templating import render
from app.db import get_db
from app.modules.auth.models import User
from app.modules.issues import service as issue_service
from app.modules.issues.models import Issue
from app.modules.lookups import service as lookup_service
from app.modules.releases.models import SoftwareVersion

router = APIRouter(prefix="/issues", tags=["issues"])

# form fields that hold an id number (dropdowns)
ID_FIELDS=[
    "status_id",
    "category_id",
    "priority_id",
    "pic_id",
    "previous_system_status_id",
    "current_system_status_id",
    "sw_version_id",
    "fixed_in_version_id",
]

# ---------- small helpers ----------
def to_int(value):
    """'12' -> 12. Empty or not a number -> None."""
    if value is None:
        return None
    text = str(value).strip()
    if text.isdigit():
        return int(text)
    return None

def all_version(db):
    query = select(SoftwareVersion).order_by(SoftwareVersion.name)
    return list(db.scalars(query))

def read_filters(request):
    """Read search box + dropdown filters from the URL."""
    params = request.query_params
    filters = issue_service.Filters()
    filters.q = params.get("q", "")
    filters.status_id = to_int(params.get("status_id"))
    filters.category_id = to_int(params.get("category_id"))
    filters.priority_id = to_int(params.get("priority_id"))
    filters.pic_id = to_int(params.get("pic_id"))
    filters.customer_id = to_int(params.get("customer_id"))
    filters.open_only = params.get("open") == "1"
    return filters

def form_values_from_post(form):
    """Posted form -> values to show again when form has errors."""
    values = dict(form)
    for name in ID_FIELDS:
        values[name] = to_int(form.get(name))
    return values

def form_values_from_issue(issue):
    """Saved issue -> values for the edit form."""
    values = {}
    for name in issue_service.LABELS:
        values[name] = getattr(issue, name)
    values["serial_number"] = issue.system.serial_number
    return values

def form_page_data(db, issue, values, errors=None):
    """Everything the new/edit form needs."""
    if errors is None:
        errors = {}
    return{
        "issue": issue,
        "values": values,
        "errors": errors,
        "options": lookup_service.all_options(db),
        "people": issue_service.technicians(db),
        "versions": all_version(db),
    }

def get_issue_or_404(db, issue_id, allow_deleted=False):
    issue = db.get(Issue, issue_id)
    if issue is None:
        raise HTTPException(404, "Issue not found")
    if issue.deleted_at is not None and not allow_deleted:
        raise HTTPException(404, "Issue not found")
    return issue

# ---------- board / list ----------
@router.get("")
def board(request:Request, db: Session = Depends(get_db), user: User = Depends(require("issue.view"))):
    filters = read_filters(request)
    view = request.query_params.get("view", "board")
    rows = issue_service.search(db, filters)

    # one board column per status, in list order: Open, Ongoing, Closed
    columns = []
    for status in lookup_service.items(db, "issue_status"):
        issues_in_column = []
        for issue in rows:
            if issue.status_id == status.id:
                issues_in_column.append(issue)
        columns.append({"status": status, "issues": issues_in_column})

    page_data = {
        "rows": rows,
        "columns": columns,
        "filters": filters,
        "view": view,
        "params": dict(request.query_params),
        "options": lookup_service.all_options(db),
        "people": issue_service.technicians(db),
    }

    # htmx asks only for the results (filter change, card moved) -> send results only
    if request.headers.get("hx-target") == "issue-results":
        return render(request, "issues/_results.html", page_data)
    return render(request, "issues/board.html", page_data)

# ---------- new ----------
@router.get("/new")
def new_form(request: Request, serial: str="", db: Session = Depends(get_db),
             user: User = Depends(require("issue.create"))):
    default_status_id = None
    for status in lookup_service.items(db, "issue_status"):
        if not status.meta.get("closed"):
            default_status_id = status.id
            break

    values = {
        "serial_number": serial,
        "issue_date": date.today(),
        "status_id": default_status_id,
        "pic_id": user.id,
    }
    return render(request, "issues/form.html", form_page_data(db, None, values))

@router.post("/new")
async def create(request: Request, db: Session = Depends(get_db), user : User = Depends(require("issue.create"))):
    form = dict(await request.form())
    try:
        data = issue_service.parse_form(db, form)
    except issue_service.ValidationError as Err:
        page_data = form_page_data(db, None, form_values_from_post(form), Err.errors)
        return render(request, "issues/form.html", page_data, 422)

    issue = issue_service.create(db, data, user.id)
    db.commit()
    return RedirectResponse("/issues/" + str(issue.id), status_code=303)

# ---------- detail ----------
@router.get("/{issue_id}")
def detail(issue_id:int, request: Request, db: Session = Depends(get_db),
           user: User = Depends(require("issue.view"))):
    # deleted issues stay viewable (Trash links here, page shows Restore)
    issue = get_issue_or_404(db, issue_id, allow_deleted=True)
    page_data = {
        "issue": issue,
        "history": audit.history(db, "issue", issue.id),
        "statuses": lookup_service.items(db, "issue_status"),
    }
    return render(request,"issues/detail.html", page_data)

# ---------- edit ----------
@router.get("/{issue_id}/edit")
def edit_form(issue_id: int, request: Request, db: Session = Depends(get_db),
              user: User = Depends(require("issue.edit"))):
    issue = get_issue_or_404(db, issue_id)
    page_data = form_page_data(db, issue, form_values_from_issue(issue))
    return render(request, "issues/form.html", page_data)

@router.post("/{issue_id}/edit")
async def edit(issue_id: int, request: Request, db: Session = Depends(get_db),
               user: User = Depends(require("issue.edit"))):
    issue = get_issue_or_404(db, issue_id)
    form = dict(await request.form())
    try:
        data = issue_service.parse_form(db, form)
    except issue_service.ValidationError as Err:
        page_data = form_page_data(db, issue, form_values_from_post(form), Err.errors)
        return render(request, "issues/form.html", page_data, 422)

    issue_service.update(db, issue, data, user.id)
    db.commit()
    return RedirectResponse("/issues/" + str(issue.id), status_code=303)

# ---------- change status (board dropdown + detail page dropdown) ----------
@router.post("/{issue_id}/status")
async def change_status(issue_id:int, request: Request, db: Session = Depends(get_db),
                        user: User = Depends(require("issue.edit"))):
    issue =get_issue_or_404(db, issue_id)
    form = await request.form()
    status_id = to_int(form.get("status_id"))
    if status_id is None:
        raise HTTPException(400, "Status required")

    try:
        issue_service.set_status(db, issue, status_id, user.id)
    except issue_service.ValidationError as Verr:
        message = ""
        for text in Verr.errors.values():
            message = message + text + " "
        raise HTTPException(400, message.strip())
    db.commit()

    if request.headers.get("hx-request"):
        page_data = {"issue": issue, "options": lookup_service.all_options(db)}
        response = render(request, "issues/_card.html", page_data)
        response.headers["HX-Trigger"] = "issueMoved"
        return response

    return RedirectResponse("/issues/" + str(issue.id), status_code=303)

# ---------- comment ----------
@router.post("/{issue_id}/comment")
async def comment(issue_id:int, request: Request, db: Session = Depends(get_db),
                  user: User = Depends(require("issue.comment"))):
    issue = get_issue_or_404(db, issue_id)
    form = await request.form()
    body = str(form.get("body", "")).strip()
    if body != "":
        issue_service.add_comment(db, issue, body, user.id)
        db.commit()
    return RedirectResponse("/issues/" + str(issue.id) + "#comments", status_code=303)

# ---------- delete (soft: goes to Trash) ----------
@router.post("/{issue_id}/delete")
def delete(issue_id:int, db: Session = Depends(get_db), user: User = Depends(require("issue.delete"))):
    issue = get_issue_or_404(db, issue_id)
    issue_service.soft_delete(db, issue, user.id)
    db.commit()
    return RedirectResponse("/issues", status_code=303)

MODULE = Module(
    name="issues",
    router=router,
    nav=[NavItem("Issues", "/issues", "issue.view")]
)

