"""Plug-in module contract.

Each feature folder in app/modules/<name>/ has, in its __init__.py:
    MODULE = Module(name="...", router=router, nav=[NavItem(...)])

app/main.py loads the names listed in settings.enabled_modules.
Remove a name there -> its pages and menu links disappear. Tables stay.
"""

from importlib import import_module

class NavItem:
    """One link in the top menu."""

    def __init__(self, label, path, permission):
        self.label = label
        self.path = path
        self.permission = permission

class Module:
    """One feature: its routes + its menu links."""

    def __init__(self, name, router, nav=None):
        self.name = name
        self.router = router
        if nav is None:
            nav = []
        self.nav = nav

def load(module_names):
    """Import app/modules/<name>/__init__.py for each name and return its MODULE."""
    modules = []
    for name in module_names:
        package = import_module("app.modules." + name)
        modules.append(package.MODULE)
    return modules

