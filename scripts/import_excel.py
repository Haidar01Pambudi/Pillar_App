"""Import PILLAR_Import_Template.xlsx into PostgreSQL.

Usage:
    python -m scripts.import_excel <file.xlsx> [--dry-run] [--update]

Order: Lists -> Regions -> Systems -> Issues.
Every row goes through the same validation as the web form.
Bad row = skipped + reported. Good rows = saved. Re-run safe.
"""

import argparse
import re
import sys
from collections import Counter
from datetime import date, datetime
from pathlib import Path

import openpyxl
from sqlalchemy import func, select

import app.models
from app.db import SessionLocal
from app.modules.auth.models import User
from app.modules.distribution import service as dis_service
from app.modules.distribution.fields import FIELDS
from app.modules.issues import service as iss_service
from app.modules.issues.models import Issue, IssueCounter
from app.modules.lookups import service as look_service
from app.modules.lookups.models import City, Province
from app.modules.releases.models import SoftwareVersion

SOURCE = "excel-import"
LIST_COLUMNS = {
    "Customer": "customer",
    "System Type": "system_type",
    "Antenna Position": "antenna_position",
    "System Status": "system_status",
    "Server": "server",
    "Issue Status": "issue_status",
    "Issue Category": "issue_category",
    "Issue Priority": "issue_priority",
}
ISSUE_LOOKUPS = {
    "Status": ("status_id", "issue_status"),
    "Category": ("category_id", "issue_category"),
    "Priority": ("priority_id", "issue_priority"),
    "Previous Status": ("previous_system_status_id", "system_status"),
    "Current Status": ("current_system_status_id", "system_status"),
}
ISSUE_TEXT = {
    "Title": "title",
    "Description": "description",
    "Action Taken": "action_taken",
    "Remarks": "remarks",
    "Documentation URL": "documentation_url",
}
ISSUE_LABELS = {**iss_service.LABELS, "serial_number": "Serial Number"}
KEY_RE = re.compile(r"^ISS-(\d{4})-(\d+)$")

# ---------- cell helpers ----------
def clean(v):
    if isinstance(v, str):
        v = re.sub(r"\s+", " ",v).strip()
        return v or None
    return v

def as_text(v) -> str:
    v = clean(v)
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v)

def as_date(v) -> str:
    """Excel cell -> ISO string for the form parser. Unparsable text passes through -> 'Invalid'."""
    v = clean(v)
    if v is None:
        return ""
    if isinstance(v, datetime):
        return v.date().isoformat()
    if isinstance(v, date):
        return v.isoformat()
    for fmt in ("%Y-%m-%d", "%d-%b-%Y", "%d %b %Y", "%d/%m/%Y", "%d-%m-%Y"):
        try:
            return datetime.strptime(str(v), fmt).date().isoformat()
        except ValueError:
            pass
    return str(v)

def as_bool(v) -> str:
    v = as_text(v).lower()
    if not v:
        return ""
    return "1" if v in ("yes", "y", "true", "1") else "0"

def sheet_rows(wb, name):
    """Yield (row number, {header: value}) for non-empty rows."""
    if name not in wb.sheetnames:
        raise SystemExit(f"Sheet '{name}' missing. Use PILLAR_Import_Template.xlsx.")
    ws = wb[name]
    headers = [clean(c.value) for c in ws[1]]
    for row in ws.iter_rows(min_row=2):
        vals = {h: row[i].value for i, h in enumerate(headers) if h}
        if any(clean(x) is not None for x in vals.values()):
            yield row[0].row, vals

def require_headers(wb, name, needed):
    have = {clean(c.value) for c in wb[name][1]}
    missing = [h for h in needed if h not in have]
    if missing:
        raise SystemExit(f"Sheet '{name}': missing column(s) {missing}. Do not rename headers. ")
    

class Report:
    def __init__(self):
        self.c = Counter()
        self.errors: list[str] = []
        self.notes: list[str] = []

    def error(self, sheet, row, problems: dict[str, str]):
        self.c[f"{sheet.lower()}.rejected"] += 1
        for field, msg in problems.items():
            self.errors.append(f"{sheet} row {row} | {field}: {msg}")

    def print(self):
        print("\n=== IMPORT REPORT ===")
        for k,v in sorted(self.c.items()):
            print(f"{k:28} {v}")
        for n in self.notes:
            print(" -", n)
        if self.errors:
            print(f"\nREJECTED ({len(self.errors)} problem(s)) - fix in excel, running again:")
            for e in self.errors:
                print(" x", e)

# ---------- reference data ----------
def load_lists(db, wb,rep):
    rep.c["lists.seeded_defaults"] += look_service.seed_defaults(db)
    ws = wb["Lists"]
    for col in ws.iter_cols(min_row=1):
        header = clean(col[0].value)
        values = [clean(c.value) for c in col[1:] if clean(c.value) is not None]
        if header in LIST_COLUMNS:
            known = {i.value.lower() for i in look_service.items(db, LIST_COLUMNS[header], True)}
            for v in values:
                if str(v).lower() not in known:
                    look_service.get_or_create(db, LIST_COLUMNS[header], str(v))
                    known.add(str(v).lower())
                    rep.c["lists.added"] += 1
        elif header == "SW Version":
            for v in values:
                if not db.scalar(select(SoftwareVersion.id).where(func.lower(SoftwareVersion.name) == str(v).lower())):
                    db.add(SoftwareVersion(name=str(v), product=str(v).split(" ")[0]))
                    db.flush()
                    rep.c["versions.added"] += 1
    db.flush()

def load_regions(db, wb, rep):
    require_headers(wb, "Regions", ["Province", "City/Regency", "Lat", "Lng"])
    provs = {p.name: p for p in db.scalars(select(Province))}
    have = {(c.province_id, c.name) for c in db.scalars(select(City))}
    for _, v in sheet_rows(wb, "Regions"):
        pn, cn = clean(v.get("Province")), clean(v.get("City/Regency"))
        if not pn or not cn:
            continue
        if pn not in provs:
            provs[pn] = Province(name=pn, map_name=pn)
            db.add(provs[pn])
            db.flush()
            rep.c["regions.provinces_added"] += 1
        if (provs[pn].id, cn) not in have:
            db.add(City(province_id=provs[pn].id, name=cn, lat=v.get("Lat"), lng=v.get("Lng")))
            have.add((provs[pn].id, cn))
            rep.c["regions.cities_added"] += 1
    db.flush()

class Ref:
    """Name -> id maps, built once after Lists + Regions are loaded."""

    def __init__ (self, db):
        self.lookup = {
            cat: {i.value.lower(): i.id for i in look_service.items(db, cat, True)}
            for cat in set(LIST_COLUMNS.values())
        }
        self.version = {v.name.lower(): v.id for v in db.scalars(select(SoftwareVersion))}
        self.province = {p.name.lower(): p.id for p in db.scalars(select(Province))}
        self.city = {(c.province_id, c.name.lower()): c.id for c in db.scalars(select(City))}

    def find(self, table: dict, raw, errors: dict, label: str) -> str:
        text = as_text(raw)
        if not text:
            return ""
        found = table.get(text.lower())
        if found is None:
            errors[label] = f"'{text}' not in Lists sheet"
            return ""
        return str(found)

# ---------- systems ----------
def system_form(v: dict, ref: Ref) -> tuple[dict, dict]:
    form, errors = {}, {}
    for f in FIELDS:
        if f.label not in v:
            continue
        raw = v[f.label]
        if f.kind == "lookup":
            form[f.name] = ref.find(ref.lookup[f.lookup], raw, errors, f.label)
        elif f.kind == "version":
            form[f.name] = ref.find(ref.version, raw, errors, f.label)
        elif f.kind == "province":
            form[f.name] = ref.find(ref.province, raw, errors, f.label)
        elif f.kind == "city":
            continue
        elif f.kind == "date":
            form[f.name] = as_date(raw)
        elif f.kind == "bool":
            form[f.name] = as_bool(raw)
        else:
            form[f.name] = as_text(raw)
    city = as_text(v.get("City/Regency"))
    if city:
        pid = form.get("province_id")
        if not pid:
            errors.setdefault("City/Regency", "Fill Region first")
        else:
            cid = ref.city.get((int(pid), city.lower()))
            if cid is None:
                errors["City/Regency"] = f"'{city}' not in {as_text(v.get('Region'))} (see Regions sheet)"
            else:
                form["city_id"] = str(cid)
    return form, errors

def load_systems(db, wb, ref, rep, update):
    require_headers(wb, "Systems", ["Serial Number"])
    labels = {f.name: f.label for f in FIELDS}
    seen: set[str] = set()
    for rownum, v in sheet_rows(wb, "Systems"):
        form, errors = system_form(v, ref)
        serial = form.get("serial_number", "").upper()
        if serial and serial in seen:
            errors["Serial Number"] = f"{serial} appears twice in file"
        existing = dis_service.get_by_serial(db, serial) if serial else None
        if existing and not update and not errors:
            seen.add(serial)
            rep.c["systems.skipped_existing"] += 1
            continue
        data = None
        if not errors:
            try:
                data = dis_service.parse_form(db, form, current=existing)
            except dis_service.ValidationError as err:
                errors = {labels.get(k,k): msg for k, msg in err.errors.items()}
        if errors:
            rep.error("System", rownum, errors)
            continue
        seen.add(serial)
        if existing:
            data.pop("needs_review", None)
            data.pop("review_note", None)
            rep.c["systems.updated_fields"] += dis_service.update(db, existing, data, None, source=SOURCE)
        else:
            dis_service.create(db, data, None, source=SOURCE)
            rep.c["systems.created"] += 1
    db.flush()

# ---------- issues ----------
def pic_user(db, name: str, cache: dict, rep) -> str:
    if not name:
        return ""
    key = name.lower()
    if key not in cache:
        u = db.scalar(select(User).where(func.lower(User.full_name) == key))
        if not u:
            base = re.sub(r"[^a-z0-9]+", ".", key).strip(".") or "User"
            uname, n = base, 1
            while db.scalar(select(User.id).where(User.username == uname)):
                n += 1
                uname = f"{base}{n}"
            u = User(username=uname, full_name=name, role="technician", password_hash=None, is_active=True)
            db.add(u)
            db.flush()
            rep.c["users.created_from_pic"] += 1
            rep.notes.append(f"User '{uname}' created from PIC '{name}'. No password until admin sets one.")
        cache[key] = u.id
    return str(cache[key])

def load_issues(db, wb, ref, rep):
    require_headers(wb, "Issues", ["Serial Number", "Title", "Issue Date", "Status"])
    users: dict = {}
    for rownum, v in sheet_rows(wb, "Issues"):
        errors: dict[str, str] = {}
        key = as_text(v.get("Issue ID")).upper()
        if key and not KEY_RE.match(key):
            errors["Issue ID"] = "Format ISS-YYYY-NNN, or leave blank"
        form = {
            "serial_number": as_text(v.get("Serial Number")),
            "issue_date": as_date(v.get("Issue Date")),
            "closed_date": as_date(v.get("Closed Date")),
            "sw_version_id": ref.find(ref.version, v.get("SW Version"), errors, "SW Version"),
            "fixed_in_version_id": ref.find(ref.version, v.get("Fixed In Version"), errors, "Fixed In Version"),
        }
        for header, name in ISSUE_TEXT.items():
            form[name] = as_text(v.get(header))
        for header, (name, cat) in ISSUE_LOOKUPS.items():
            form[name] = ref.find(ref.lookup[cat], v.get(header), errors, header)
        if not form["issue_date"]:
            errors["Issue Date"] = "Required"
        data = None
        if not errors:
            try:
                data = iss_service.parse_form(db, form)
            except iss_service.ValidationError as err:
                errors = {ISSUE_LABELS.get(k,k): msg for k, msg in err.errors.items()}
        if errors:
            rep.error("Issues", rownum, errors)
            continue
        if key:
            duplicate = db.scalar(select(Issue.id).where(Issue.key == key))
        else:
            duplicate = db.scalar(
                select(Issue.id).where(
                    Issue.system_id == data["system_id"],
                    Issue.title == data["title"],
                    Issue.issue_date == data["issue_date"],
                )
            )
        if duplicate:
            rep.c["issues.skipped_existing"] += 1
            continue
        pic = pic_user(db, as_text(v.get("PIC")), users, rep)
        data["pic_id"] = int(pic) if pic else None
        if key:
            year, number = (int(x) for x in KEY_RE.match(key).groups())
            counter = db.get(IssueCounter, year)
            if counter is None:
                counter = IssueCounter(year=year, last_no=0)
                db.add(counter)
            counter.last_no = max(counter.last_no, number)
            db.flush()
        iss_service.create(db, data, None, source=SOURCE, key=key or None, sync_system=False)
        rep.c["issues.created"] += 1
        db.flush()

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("xlsx", type=Path)
    ap.add_argument("--dry-run", action="store_true", help="check everything, save nothing")
    ap.add_argument("--update", action="store_true", help="overwrite systems that already exist (by serial)")
    a = ap.parse_args(argv)
    wb = openpyxl.load_workbook(a.xlsx, data_only=True)
    for name in ("Lists", "Regions", "Systems", "Issues"):
        if name not in wb.sheetnames:
            raise SystemExit(f"Sheet '{name}' missing. Use PILLAR_Import_template.xlsx.")
    rep = Report()
    with SessionLocal() as db:
        try:
            load_lists(db, wb, rep)
            load_regions(db, wb, rep)
            ref = Ref(db)
            load_systems(db, wb, ref, rep, a.update)
            load_issues(db, wb, ref, rep)
        except BaseException:
            db.rollback()
            raise
            
        if a.dry_run:
            db.rollback()
            rep.notes.append("DRY RUN - nothing saved")
        else:
            db.commit()
    rep.print()
    return 1 if rep.errors else 0

if __name__ == "__main__":
    sys.exit(main())