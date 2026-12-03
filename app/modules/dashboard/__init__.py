"""Dashboard page: KPIs, map, bar charts. Filter by customer and system type."""
from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.core.module import Module, NavItem
from app.core.security import require
from app.core.templating import render
from app.db import get_db
from app.modules.auth.models import User
from app.modules.dashboard import service as dashboard_service
from app.modules.lookups import service as lookup_service

router = APIRouter(prefix="/dashboard", tags=["dashboard"])

CHART = ["status", "customers", "types", "versions", "provinces", "ages",
         "issue_categories", "issue_priorities", "issue_months"]

def to_int(value):
    if value is None:
        return None
    text = str(value).strip()
    if text.isdigit():
        return int(text)
    return None

def  bar_rows(rows):
    """[(name, count)] -> [{label, count, percent}]. Longest bar = 100%."""
    biggest = 0
    for label, count in rows:
        if count > biggest:
            biggest = count

    bars = []
    for label, count in rows:
        percent = 0
        if biggest > 0:
            percent = round(100*count/biggest,1)
        bars.append({"label": label, "count":count, "percent": percent})
    return bars

@router.get("")
def dashboard(request: Request, db: Session = Depends(get_db), user: User = Depends(require("dashboard.view"))):
    customer_id = to_int(request.query_params.get("customer_id"))
    system_type_id = to_int(request.query_params.get("system_type_id"))

    numbers = dashboard_service.build(db, customer_id, system_type_id)
    for key in CHART:
        numbers[key] = bar_rows(numbers[key])

    numbers["customer_id"] = customer_id
    numbers["system_type_id"] = system_type_id
    numbers["options"] = lookup_service.all_options(db)
    return render(request, "dashboard/index.html", numbers)

MODULE = Module(
    name="dashboard",
    router=router,
    nav=[NavItem("dashboard", "/dashboard", "dashboard.view")],
)
