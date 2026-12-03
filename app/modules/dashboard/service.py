"""Numbers for the dashboard (Excel: Dashboard, Distribution Map, Issue Dashboard).

Method: ask the database for small counts (GROUP BY), then turn ids into names in Python.
"""
from datetime import date

from sqlalchemy import func, select

from app.modules.distribution.models import System
from app.modules.issues.models import Issue
from app.modules.lookups.models import City, LookupItem, Province
from app.modules.releases.models import SoftwareVersion

BLANK = "(blank)"
AGE_BUCKETS = ["0-7 d", "8-30 d", "31-90 d", ">90 d"]
HIGH_PRIORITIES = ["High", "Critical"]

# ---------- filters ----------
def system_conditions(customer_id, system_type_id):
    """WHERE parts shared by every count: live systems + optional customer / type filter."""
    conditions = [System.deleted_at.is_(None)]
    if customer_id is not None:
        conditions.append(System.customer_id == customer_id)
    if system_type_id is not None:
        conditions.append(System.system_type_id == system_type_id)
    return conditions

# ---------- helpers ----------
def count_systems_by(db, column, conditions):
    """{value of column: number of systems}. e.g. {status_id 7: 40, status_id 12: 60}"""
    query = select(column, func.count(System.id)).where(*conditions).group_by(column)
    count = {}
    for key, number in db.execute(query):
        count[key] = number
    return count

def lookup_rows(db, count, category):
    """Turn {lookup id: count} into [(name, count)] in the list's own order."""
    query = select(LookupItem).where(LookupItem.category == category).order_by(LookupItem.sort_order)
    rows = []
    for item in db.scalars(query):
       if item.id in count:
           rows.append((item.value, count[item.id])) 
    if None in count:
        rows.append((BLANK,count[None]))
    return rows

def biggest_first(rows):
    """Sort [(name, count)] by count, highest first."""
    return sorted(rows, key=lambda row: row[1], reverse=True)

def ids_where_meta(db, category, meta_key):
    """Lookup ids whose meta has meta_key = true. e.g. issue_status 'closed' -> {id of Closed}"""
    ids = []
    for item in db.scalars(select(LookupItem).where(LookupItem.category == category)):
        if item.meta.get(meta_key):
            ids.append(item.id)
    return ids

def age_bucket(days):
    if days <= 7:
        return "0-7 d"
    if days <= 30:
        return "8-30 d"
    if days <= 90:
        return "31-90 d"
    return ">90 d"

def load_issues(db, conditions):
    """Small rows for every live issue in the filtered systems:
    (issue_date, closed_date, status_id, category_id, priority_id)"""
    query = (
        select(Issue.issue_date, Issue.closed_date, Issue.status_id, Issue.category_id, Issue.priority_id)
        .join(System, Issue.system_id == System.id)
        .where(Issue.deleted_at.is_(None), *conditions)
    )
    return list(db.execute(query))

# ---------- everything for the page ----------
def build(db, customer_id, system_type_id):
    conditions = system_conditions(customer_id, system_type_id)

    # --- systems ---
    by_status = count_systems_by(db, System.status_id, conditions)
    total = 0
    for number in by_status.values():
        total += number

    delivered = 0
    for status_id in ids_where_meta(db, "system_status", "final"):
        delivered += by_status.get(status_id,0)

    need_review = count_systems_by(db, System.needs_review, conditions).get(True, 0)

    # versions: id -> name
    version_name = {}
    for version in db.scalars(select(SoftwareVersion)):
        version_name[version.id] = version.name
    version_rows = []
    for version_id, number in count_systems_by(db, System.sw_version_id, conditions).items():
        version_rows.append((version_name.get(version_id, BLANK), number))

    # provinces: id -> name
    province_name = {}
    for province in db.scalars(select(Province)):
        province_name[province.id] = province.name
    province_rows = []
    for province_id, number in count_systems_by(db, System.province_id, conditions).items():
        province_rows.append((province_name.get(province_id, "(no region)"), number))

    # map: one bubble per city that has a lat/lng
    map_points = []
    for city_id, number in count_systems_by(db, System.city_id, conditions).items():
        if city_id is None:
            continue
        city = db.get(City, city_id)
        if city is None or city.lat is None or city.lng is None:
            continue
        map_points.append({
            "city":city.name,
            "province": city.province.name,
            "lat": float(city.lat),
            "lng": float(city.lng),
            "n": number,
        })

    # --- issues ---
    closed_ids = ids_where_meta(db, "issue_status", "closed")
    high_ids = []
    for item in db.scalars(select(LookupItem).where(LookupItem.category == "issue_priority")):
        if item.value in HIGH_PRIORITIES:
            high_ids.append(item.id)

    today = date.today()
    open_count = 0
    high_open_count = 0
    resolve_days_total = 0
    resolved_count = 0
    open_by_age = {}
    for bucket in AGE_BUCKETS:
        open_by_age[bucket] = 0
    open_by_category = {}
    open_by_priority = {}
    per_month = {}

    for issue_date, closed_date, status_id, category_id, priority_id in load_issues(db, conditions):
        month = issue_date.strftime("%Y-%m")
        per_month[month] = per_month.get(month, 0) + 1

        if closed_date is not None:
            resolve_days_total += (closed_date - issue_date).days
            resolved_count += 1

        if status_id in closed_ids:
            continue

        open_count += 1
        if priority_id in high_ids:
            high_open_count += 1
        open_by_age[age_bucket((today - issue_date).days)] += 1
        open_by_category[category_id] = open_by_category.get(category_id,0) + 1
        open_by_priority[priority_id] = open_by_priority.get(priority_id,0) + 1

    average_resolve = None
    if resolved_count > 0:
        average_resolve = round((resolve_days_total/resolved_count),2)

    age_rows = []
    for bucket in AGE_BUCKETS:
        age_rows.append((bucket, open_by_age[bucket]))

    month_rows = []
    for month in sorted(per_month)[-12:]: # last 12 months that have issues
        month_rows.append((month, per_month[month]))

    return {
        "kpi": {
            "total": total,
            "delivered": delivered,
            "pipeline": total - delivered,
            "review": need_review,
            "open_issues": open_count,
            "high_open": high_open_count,
            "avg_resolve": average_resolve,
        },
        "status": lookup_rows(db, by_status, "system_status"),
        "customers": lookup_rows(db, count_systems_by(db, System.customer_id, conditions), "customer"),
        "types": lookup_rows(db, count_systems_by(db, System.system_type_id, conditions), "system_type"),
        "versions":biggest_first(version_rows),
        "provinces": biggest_first(province_rows),
        "points": map_points,
        "ages": age_rows,
        "issue_categories": lookup_rows(db, open_by_category, "issue_category"),
        "issue_priorities": lookup_rows(db, open_by_priority, "issue_priority"),
        "issue_months": month_rows,
    }
