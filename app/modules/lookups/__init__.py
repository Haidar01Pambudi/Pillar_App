"""Admin > Lists: add, rename, reorder, hide dropdown values (Excel 'Lists' sheet)."""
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
from app.modules.lookups import service as lookup_service
from app.modules.lookups.categories import CATEGORIES
from app.modules.lookups.models import LookupItem

router = APIRouter(prefix="/lists", tags=["lookups"])

def check_category(category):
    if category not in CATEGORIES:
        raise HTTPException(404, "Unknown list")

def to_whole_number(text, fallback):
    """'20' -> 20, '-5' -> -5. Anything else -> fallback."""
    text = str(text or "").strip()
    if text.startswith("-") and text[1:].isdigit():
        return int(text)
    if text.isdigit():
        return int(text)
    return fallback

@router.get("")
def index(request: Request, category: str = "customer", db: Session = Depends(get_db),
          user : User = Depends(require("lookup.manage"))):
    check_category(category)
    page_data = {
        "categories": CATEGORIES,
        "category": category,
        "items": lookup_service.items(db, category, include_inactive=True),
    }
    return render(request, "admin/lists.html", page_data)

@router.post("/{category}")
async def add_item(category: str, request: Request, db: Session = Depends(get_db),
                   user: User = Depends(require("lookup.manage"))):
    check_category(category)
    form = await request.form()
    value = str(form.get("value", "")).strip()

    if value != "":
        existing = db.scalar(
            select(LookupItem.id).where(
                LookupItem.category == category,
                func.lower(LookupItem.value) == value.lower(),
            )
        )
        if existing is None:
            item = lookup_service.get_or_create(db, category, value)
            audit.record(db, user_id=user.id, entity="lookup_item", entity_id=item.id,
                         label=category + ":" + value, action="create")
            db.commit()

    return RedirectResponse("/lists?category=" + category, status_code=303)

@router.post("/item/{item_id}")
async def edit_item(item_id: int, request: Request, db: Session = Depends(get_db),
                    user: User = Depends(require("lookup.manage"))):
    item = db.get(LookupItem, item_id)
    if item is None:
        raise HTTPException(404, "Not found")
    form = await request.form()

    before = {"Value": item.value, "Order": item.sort_order, "Active": item.is_active}

    new_value = str(form.get("value", "")).strip()
    if new_value != "" and new_value.lower() != item.value.lower():
        clash = db.scalar(
            select(LookupItem.id).where(
                LookupItem.category == item.category,
                func.lower(LookupItem.value) == new_value.lower(),
                LookupItem.id != item.id,
            )
        )
        if clash is not None:
            raise HTTPException(400, "'" + new_value + "' already exists in this list")
    if new_value != "":
        item.value = new_value
    item.sort_order = to_whole_number(form.get("sort_order"), item.sort_order)
    item.is_active = form.get("is_active") == "1"

    after = {"Value": item.value, "Order": item.sort_order, "Active": item.is_active}
    audit.record_diff(db, user_id=user.id, entity="lookup_item", entity_id=item.id,
                      label=item.category + ":" + item.value, before=before, after=after)
    db.commit()
    return RedirectResponse("/lists?category=" + item.category, status_code=303)

MODULE = Module(
    name="lookups",
    router=router,
    nav=[NavItem("Lists", "/lists", "lookup.manage")],
)