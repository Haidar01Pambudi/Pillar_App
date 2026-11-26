"""Jinja2 setup: template folder, filters, helpers, and render() used by every page."""
from datetime import date, datetime
from pathlib import Path
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from fastapi.templating import Jinja2Templates
from markdown_it import MarkdownIt
from markupsafe import Markup

from app.config import get_settings
from app.core.permissions import has_permission
from app.core.security import csrf_token

settings = get_settings()

TEMPLATE_FOLDER = Path(__file__).resolve().parent.parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATE_FOLDER))

# html=False: raw HTML typed in release notes is shown as text, never run
markdown_parser = MarkdownIt("commonmark", {"html": False})
markdown_parser.enable("table")

local_timezone = ZoneInfo(settings.timezone)

# Menu links. app/main.py fills this list from enabled modules.
NAV = []

def format_date(value):
    """Template filter |d  ->  '21 Apr 2026' or '21 Apr 2026 14:05'."""
    if not value:
        return ""
    if isinstance(value, datetime):
        local_time = value.astimezone(local_timezone)
        return local_time.strftime("%d %b %Y %H:%M")
    if isinstance(value, date):
        return value.strftime("%d %b %Y")
    return str(value)

def render_markdown(text):
    """Template filter |md  ->  Markdown text to safe HTML."""
    if not text:
        return ""
    html = markdown_parser.render(text)
    return Markup(html)

def build_query(params, **changes):
    """Template helper qs(params, page=2)  ->  'q=abc&page=2'.

    Keeps current filters, applies changes, drops empty values.
    """
    merged = {}
    for key in params:
        merged[key] = params[key]
    for key in changes:
        merged[key] = changes[key]

    kept = {}
    for key in merged:
        value = merged[key]
        if value is None or value == "" or value is False:
            continue
        kept[key] = value
    return urlencode(kept)

templates.env.filters["d"] = format_date
templates.env.filters["md"] = render_markdown
templates.env.globals["settings"] = settings
templates.env.globals["has_permission"] = has_permission
templates.env.globals["qs"] = build_query

def render(request, template_name, context=None, status_code=200):
    """Render a page. Adds user, csrf token, menu, and can() to every template."""
    user = getattr(request.state, "user", None)

    visible_nav = []
    for item in NAV:
        if user is not None and has_permission(user.role, item.permission):
            visible_nav.append(item)

    def can(permission):
        # used in templates: {% if can('system.edit') %}
        if user is None:
            return False
        return has_permission(user.role, permission)

    page_data = {
        "user": user,
        "csrf": csrf_token(request),
        "nav": visible_nav,
        "path": request.url.path,
        "can": can,
    }
    if context is not None:
        for key in context:
            page_data[key] = context[key]

    return templates.TemplateResponse(request, template_name, page_data, status_code=status_code)