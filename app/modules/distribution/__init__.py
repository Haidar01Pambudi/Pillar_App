"""Systems pages: list, search, CSV export, detail, add, edit, delete."""
import csv
import io
import math

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse, StreamingResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.core import audit
from app.core.module import Module, NavItem
from app.core.security import require
from app.core.templating import render
from app.db import get_db
from app.modules.auth.models import User
from app.modules.distribution import service
from app.modules.distribution.models import System
from app.modules.distribution.fields import FIELDS, GROUPS, LIST_FIELDS
from app.modules.issues import service as issue_service
from app.modules.lookups import service as lookup_service
from app.modules.releases.models import SoftwareVersion

router = APIRouter(prefix="/systems", tags=["distribution"])
settings = get_settings()

ID_KINDS = ["lookup", "province", "city", "version"]

# ---------- small helpers ----------
def to_int(value):
    """'12' -> 12. Empty or not a number -> None."""
    if value is None:
        return None
    text = str(value).strip()
    if text.isdigit():
        return int(text)
    return None

def all_versions(db):
    query = select(SoftwareVersion).order_by(SoftwareVersion.name)
    return list(db.scalars(query))

def read_filters(request):
    """Read search box + dropdown filters from the URL."""
    params = request.query_params
    filters = service.Filter()
    filters.q = params.get("q", "")
    filters.customer_id = to_int(params.get("customer_id"))
    filters.system_type_id = to_int(params.get("system_type_id"))
    filters.status_id = to_int(params.get("status_id"))
    filters.province_id = to_int(params.get("province_id"))
    filters.sw_version_id = to_int(params.get("sw_version_id"))
    filters.project_year = to_int(params.get("project_year"))
    filters.needs_review = params.get("needs_review") == "1"
    filters.sort = params.get("sort", "serial_number")

    page = to_int(params.get("page"))
    if page is None or page < 1:
        page = 1
    filters.page = page
    return filters

def form_values_from_post(form):
    """Posted form -> values to show again when form has errors.

    Dropdown values come as text '12'; template compares with numbers, so convert.
    """
    values = {}
    for field in FIELDS:
        raw = form.get(field.name)
        if field.kind in ID_KINDS:
            values[field.name] = to_int(raw)
        else:
            values[field.name] = raw
    return values

def form_page_data(db, system, values, errors=None):
    """Everything the add/edit form needs."""
    if errors is None:
        errors = {}
    selected_province = values.get("province_id")
    return {
        "system": system,
        "fields": FIELDS,
        "groups": GROUPS,
        "values": values,
        "errors": errors,
        "options": lookup_service.all_options(db),
        "provinces": lookup_service.provinces(db),
        "cities": lookup_service.cities(db, selected_province),
        "versions": all_versions(db),
    }

def get_system_or_404(db, system_id, allow_deleted=False):
    system = db.get(System, system_id)
    if system is None:
        raise HTTPException(404, "System not found")
    if system.deleted_at is not None and not allow_deleted:
        raise HTTPException(404, "System not found")
    return system

# ---------- list ----------
@router.get("")
def list_system(request: Request, db:Session=Depends(get_db), user: User = Depends(require("system.view"))):
    filters = read_filters(request)
    rows, total = service.search(db, filters, settings.page_size)

    pages = math.ceil(total/settings.page_size)
    if pages < 1:
        pages = 1

    page_data = {
        "rows": rows,
        "total": total,
        "pages": pages,
        "filters": filters,
        "params": dict(request.query_params),
        "columns": LIST_FIELDS,
        "show_value": service.display_value,
        "options": lookup_service.all_options(db),
        "provinces": lookup_service.provinces(db),
        "versions": all_versions(db),
    }

    # htmx asks only for the table (search typing, paging) -> send table only
    if request.headers.get("hx-target") == "systems-table":
        return render(request, "distribution/_table.html", page_data)
    return render(request, "distribution/list.html", page_data)

@router.get("/export.csv")
def export_csv(request: Request, db: Session = Depends(get_db), user: User = Depends(require("system.view"))):
    filters = read_filters(request)
    rows = service.all_matching(db, filters)

    buffer = io.StringIO()
    writer = csv.writer(buffer)

    header = []
    for field in FIELDS:
        header.append(field.label)
    writer.writerow(header)

    for system in rows:
        line = []
        for field in FIELDS:
            line.append(service.display_value(system, field))
        writer.writerow(line)

    headers = {"Content-Disposition": "attachment; filename=systems.csv"}
    return StreamingResponse(iter([buffer.getvalue()]), media_type="text/csv", headers=headers)

@router.get("/cities")
def city_options(request: Request, province_id: str = "", db: Session = Depends(get_db),
                 user: User = Depends(require("system.view"))):
    """Region dropdown changed -> htmx asks for that region's cities."""
    cities = lookup_service.cities(db, to_int(province_id))
    return render(request, "distribution/_city_options.html", {"cities": cities, "selected": None})

# ---------- add ----------
@router.get("/new")
def new_form(request: Request, db: Session = Depends(get_db), user: User = Depends(require("system.create"))):
    page_data = form_page_data(db, None, {})
    return render(request, "distribution/form.html", page_data)

@router.post("/new")
async def create(request: Request, db: Session = Depends(get_db), user: User = Depends(require("system.create"))):
    form = dict(await request.form())
    try:
        data = service.parse_form(db, form)
    except service.ValidationError as ValErr:
        page_data = form_page_data(db, None, form_values_from_post(form), ValErr.errors)
        return render(request, "distribution/form.html", page_data, 422)

    system = service.create(db, data, user.id)
    db.commit()
    return RedirectResponse("/systems/" + str(system.id), status_code=303)

# ---------- detail ----------
@router.get("/{system_id}")
def detail(system_id: int, request: Request, db: Session = Depends(get_db),
           user: User = Depends(require("system.view"))):
    system = get_system_or_404(db, system_id, allow_deleted=True)

    issue_filters = issue_service.Filters()
    issue_filters.system_id = system.id
    issues = issue_service.search(db, issue_filters, limit=100)

    page_data = {
        "system":system,
        "fields":FIELDS,
        "groups":GROUPS,
        "show_value": service.display_value,
        "issues": issues,
        "history": audit.history(db, "system", system.id),
    }
    return render(request, "distribution/detail.html", page_data)

# ---------- edit ----------
@router.get("/{system_id}/edit")
def edit_form(system_id: int, request: Request, db: Session = Depends(get_db),
              user: User = Depends(require("system.edit"))):
    system = get_system_or_404(db, system_id)
    page_data = form_page_data(db, system, service.snapshot(system))
    return render(request, "distribution/form.html", page_data)

@router.post("/{system_id}/edit")
async def edit(system_id: int, request: Request, db: Session = Depends(get_db),
               user: User = Depends(require("system.edit"))):
    system = get_system_or_404(db, system_id)
    form = dict(await request.form())
    try:
        data = service.parse_form(db, form, current=system)
    except service.ValidationError as err:
        page_data = form_page_data(db, system, form_values_from_post(form), err.errors)
        return render(request, "distribution/form.html", page_data, 422)

    service.update(db, system, data, user.id)
    db.commit()
    return RedirectResponse("/systems/" + str(system.id), status_code=303)

# ---------- delete (soft: goes to Trash) ----------
@router.post("/{system_id}/delete")
def delete(system_id:int, db:Session = Depends(get_db), user: User = Depends(require("system.delete"))):
    system = get_system_or_404(db, system_id)
    service.soft_delete(db, system, user.id)
    db.commit()
    return RedirectResponse("/systems", status_code=303)

MODULE = Module(
    name="distribution",
    router=router,
    nav=[NavItem("Systems", "/systems", "system.view")],
)