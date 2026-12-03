# Pillar App: Bug Fix Report

Fixed and verified on 2026-12-03. The starting point was commit `7382ed3` (Step 11) plus your own in-progress edits.

**How it was checked**
- Each item from the previous BUGS.md was re-checked against the current code before fixing.
- `pyflakes` was run over the code.
- The SQLAlchemy models were compared to the live PostgreSQL schema. There are now **0 differences**.
- **43 automated checks** were run with a logged-in admin session: every page, plus each original bug scenario. They ran inside a database transaction that was rolled back, and I confirmed afterwards that no test data was left behind.

Status meanings:
- **✅ Fixed**: changed and verified by running it.
- **✅ Fixed (by you)**: your edit was correct as written, and I verified it.
- **✅ Fixed (yours, corrected)**: you started it, I corrected it, then verified it.

| Severity | Bugs | Fixed | Verified by running |
|---|---|---|---|
| 🔴 Critical | 6 | 6 | 6 |
| 🟠 Medium | 7 | 7 | 7 |
| 🟡 Easy | 13 | 13 | 13 (E1–E5, E7–E11 compile-checked + every page loads; E6, E12, E13 tested directly) |

> **One action for you:** restart the server from a new terminal. `.env` changed (`releases` was added), and `.env` is only read at startup.
> Migration `0004` is **already applied** to your database (`alembic current` → `0004 (head)`).

---

## 🔴 Critical

### C1. System model and field list used different names → Systems pages crashed
**Status: ✅ Fixed (yours, corrected)**

**Was:** `/systems/<id>`, `/systems/<id>/edit`, `/systems/export.csv` and `POST /systems/new` returned 500 (`AttributeError: 'System' object has no attribute 'interception_module'`).

**Your edit:** renamed `interception_Module` → `interception_module` and `SAT_start/SAT_end` → `sat_start/sat_end`.

**Problem with it:** the database columns are still named `"interception_Module"`, `"SAT_start"` and `"SAT_end"`. With the rename alone, SQLAlchemy asked for columns that don't exist, so **every query on systems** would have failed. The schema compare showed `system.sat_start: MISSING IN DB`. That includes the Systems list, the dashboard, issues, and releases.

**Fix:** keep the new Python names, and point them at the real column names:

| File:line | Now |
|---|---|
| [app/modules/distribution/models.py:48](app/modules/distribution/models.py) | `interception_module: Mapped[bool \| None] = mapped_column("interception_Module", BOOL)` |
| [app/modules/distribution/models.py:60-61](app/modules/distribution/models.py) | `sat_start = mapped_column("SAT_start", Date)`, `sat_end = mapped_column("SAT_end", Date)` |
| [app/modules/distribution/fields.py:44-45](app/modules/distribution/fields.py) | `regional_training_start` / `regional_training_end` (yours). The labels were both "Regional Training"; they're now "… Start" and "… End" |
| [app/modules/distribution/fields.py:61](app/modules/distribution/fields.py) | `("regional_training_start", "regional_training_end")` added to `DATE_PAIRS` (yours) |

**Verified:**
- System detail, edit, list and CSV export all return 200, and the CSV has the Regional Training Start/End columns.
- Creating a system returns 303, and `interception_module`, `sat_start` and `regional_training_end` are saved to the real columns.
- An end date before the start date now shows "Before Regional Training Start" (422).

---

### C2. `User.__str__` was outside the class → history showed `<User object at 0x…>`
**Status: ✅ Fixed (by you)**

[app/modules/auth/models.py:17-18](app/modules/auth/models.py): the method is now indented inside `class User`.

**Verified:** changing an issue's PIC records `PIC | Administrator -> None`. History rows saved before the fix keep the old text.

---

### C3. Dashboard "System type" filter compared against the customer id
**Status: ✅ Fixed (by you)**

[app/modules/dashboard/service.py:25](app/modules/dashboard/service.py): `System.system_type_id == system_type_id`

**Verified:** the dashboard total with a type filter now equals the real count (it was 1 vs 0 before; it's now 0 vs 0).

---

### C4. Releases module was built but not enabled
**Status: ✅ Fixed (by you) + `.env.example` updated**

| File:line | Now |
|---|---|
| [.env:5](.env) | `PILLAR_ENABLED_MODULES=["dashboard", "distribution", "issues", "releases", "lookups", "admin"]` (yours) |
| [.env.example:5](.env.example) | The same line added, so new installs get every module (it was missing entirely) |

**Verified:** `/releases` and `/releases/<id>` return 200. **Restart the server** to see it live.

---

### C5. Database required columns that the form treated as optional
**Status: ✅ Fixed (by you)**: you chose the "required in the form" option.

[app/modules/distribution/fields.py:22](app/modules/distribution/fields.py) `project_year` and [:26](app/modules/distribution/fields.py) `customer_division` now have `required=True`.

**Verified:** submitting a new system without them returns 422 with "Required" on both fields, instead of a 500 database error.

> Note: Excel import rows with no Project Year or Customer Division will now be rejected with "Required" instead of crashing. If your sheet has such rows, fill them in, or make the columns nullable with a migration instead.

---

### C6. `issue_comment` table was the opposite of the model
**Status: ✅ Fixed**

New migration [migrations/versions/0004_fix_issue_comment_nulls.py](migrations/versions/0004_fix_issue_comment_nulls.py):
```python
def upgrade():
    op.alter_column('issue_comment', 'author_id', nullable=True)
    op.execute("UPDATE issue_comment SET body = '' WHERE body IS NULL")
    op.alter_column('issue_comment', 'body', nullable=False)
```
The downgrade restores the old settings and doesn't delete any comments. If any comment has no author, the downgrade stops instead of losing data.

**Applied** with `alembic upgrade head` → `0004 (head)`.

**Verified:** the schema compare now shows 0 differences, and a comment with no author (as the importer writes) saves.

---

## 🟠 Medium

### M1. Trash linked to deleted issues → 404
**Status: ✅ Fixed**

[app/modules/issues/__init__.py:164](app/modules/issues/__init__.py)
```python
issue = get_issue_or_404(db, issue_id, allow_deleted=True)
```
Only the detail page allows this. Edit, status change, comment and delete still return 404 for a deleted issue.

**Verified:**
- A deleted issue opens (200) and shows the Restore button.
- `/issues/<id>/edit` still returns 404.
- Restore redirects back to the issue (303).

---

### M2. Renaming a list value to an existing one → 500
**Status: ✅ Fixed**

[app/modules/lookups/__init__.py:76-85](app/modules/lookups/__init__.py): before saving, it checks (ignoring case) for another value with the same name in the same list. If one exists, it returns 400 with `'<value>' already exists in this list`.

**Verified:**
- Renaming to an existing customer name (even in different case) returns 400 with the message.
- A normal save still redirects (303).

---

### M3. Release note "Kind" wasn't validated
**Status: ✅ Fixed**

[app/modules/releases/__init__.py:176-180](app/modules/releases/__init__.py): `kind_id` must be a `release_note_kind` list item, otherwise it returns 400 "Unknown note kind". `LookupItem` is imported at line 18.

**Verified:**
- A kind id from another list → 400.
- A non-existent id → 400.
- A valid kind → 303, and the version page loads.

---

### M4. Issue number counter could clash on the first issue of a year
**Status: ✅ Fixed**

[app/modules/issues/service.py:36-45](app/modules/issues/service.py): replaced the read-then-insert with one atomic Postgres upsert:
```python
stmt = (insert(IssueCounter).values(year=d.year, last_no=1)
        .on_conflict_do_update(index_elements=["year"], set_={"last_no": IssueCounter.last_no + 1})
        .returning(IssueCounter.last_no))
```
**Verified:**
- For a new year it gives `ISS-2099-001`, then `ISS-2099-002`.
- For the current year it continues the existing count (`ISS-2026-003`).

---

### M5. Dashboard map crashed if a city had latitude but no longitude
**Status: ✅ Fixed**

[app/modules/dashboard/service.py:117](app/modules/dashboard/service.py): `if city is None or city.lat is None or city.lng is None: continue`

**Verified:** with a city set to `lat=1, lng=None`, the dashboard returns 200.

---

### M6. Map tooltip inserted city names as raw HTML
**Status: ✅ Fixed**

[app/templates/dashboard/index.html:78](app/templates/dashboard/index.html) adds an `esc()` helper, and [:94](app/templates/dashboard/index.html) uses it: `.bindTooltip(esc(point.city) + ", " + esc(point.province) + ...)`

**Verified:** the escaped version is in the rendered page.

---

### M7. Username rules were only checked in the browser
**Status: ✅ Fixed**

[app/modules/admin/__init__.py:29](app/modules/admin/__init__.py) `USERNAME_PATTERN = re.compile(r"^[a-z0-9._-]{2,60}$")`, checked at [:64](app/modules/admin/__init__.py). The username is lowercased first, so uppercase typing still works.

**Verified:** `"Bad User!"` → 400 with the message, and `zz.tester` is accepted.

---

## 🟡 Easy

| # | File:line | Status | Was → Now |
|---|---|---|---|
| E1 | [distribution/models.py:53](app/modules/distribution/models.py) | ✅ Fixed | `hardware_status: Mapped[int \| None]` → `Mapped[str \| None]` |
| E2 | [lookups/models.py:15](app/modules/lookups/models.py) | ✅ Fixed | `sort_order: Mapped[str]` → `Mapped[int]` |
| E3 | [lookups/models.py:16](app/modules/lookups/models.py) | ✅ Fixed | `is_active: Mapped[str]` → `Mapped[bool]` |
| E4 | [distribution/service.py:198](app/modules/distribution/service.py) | ✅ Fixed | `get_by_serial(...) -> str` → `-> System \| None` |
| E5 | [distribution/service.py:141](app/modules/distribution/service.py) | ✅ Fixed | "serail" → "serial" |
| E6 | [dashboard/__init__.py:58](app/modules/dashboard/__init__.py) | ✅ Fixed | Menu label "dashboard" → "Dashboard" (verified in the rendered menu) |
| E7 | [dashboard/__init__.py:26](app/modules/dashboard/__init__.py) | ✅ Fixed | `def  bar_rows` → `def bar_rows` |
| E8 | [releases/__init__.py:40](app/modules/releases/__init__.py) | ✅ Fixed | `except ValueError as Varr:` → `except ValueError:` |
| E9 | [releases/models.py:3](app/modules/releases/models.py) | ✅ Fixed | Removed the unused `Integer as INT, Numeric` imports |
| E10 | [issues/models.py:6](app/modules/issues/models.py) | ✅ Fixed | `from app.core.models import *` → explicit `Base, IdMixin, SoftDeleteMixin, TimestampMixin, UserStampMixin` |
| E11 | [main.py:11](app/main.py) | ✅ Fixed | `import app.models` (shadowed by `app = FastAPI`) → `from app import models as _all_models  # noqa: F401`. pyflakes still lists it as "unused" because pyflakes ignores `noqa`; the import is intentional, since it registers every table |
| E12 | [admin/__init__.py:41-54, 87, 126](app/modules/admin/__init__.py) | ✅ Fixed | Create user and Save user now redirect (303) to `/admin/users`, so a refresh doesn't re-submit. The temporary password is kept in the session and shown **once**. Verified: shown on the first load, gone on the second |
| E13 | [core/security.py:59-64](app/core/security.py) | ✅ Fixed | CSRF reads the form body only for `application/x-www-form-urlencoded` / `multipart/form-data`. Anything else must send the `X-CSRF-Token` header. Verified: a JSON POST without a token gets a clean 403, a bad form token is still blocked, and normal forms and htmx still work |

---

## Not changed (needs your decision)
- **`.env` is tracked in git**, with the secret key and database password. To stop tracking it: `git rm --cached .env`, add `.env` to `.gitignore`, and change `PILLAR_SECRET_KEY`, because the old value stays in git history.
- **`__pycache__/*.pyc` files are tracked.** `git rm -r --cached` them and add `__pycache__/` to `.gitignore`.
- **E12 trade-off:** the temporary password sits in the signed session cookie for one request, between the redirect and the page load. The cookie is signed, not encrypted, but it only goes to the admin's own browser and is removed as soon as it's shown.

## Files changed
- **Python:** `app/main.py`, `app/core/security.py`, `app/modules/admin/__init__.py`, `app/modules/auth/models.py`*, `app/modules/dashboard/__init__.py`, `app/modules/dashboard/service.py`*, `app/modules/distribution/fields.py`*, `app/modules/distribution/models.py`*, `app/modules/distribution/service.py`, `app/modules/issues/__init__.py`, `app/modules/issues/models.py`, `app/modules/issues/service.py`, `app/modules/lookups/__init__.py`, `app/modules/lookups/models.py`, `app/modules/releases/__init__.py`, `app/modules/releases/models.py`
- **Template:** `app/templates/dashboard/index.html`
- **Config:** `.env`*, `.env.example`
- **New:** `migrations/versions/0004_fix_issue_comment_nulls.py`

\* also contains your own edits.

Nothing is committed.
