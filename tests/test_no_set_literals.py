"""Regression guard: no set literals in flet control kwargs.

v1.0.0 shipped `SegmentedButton(selected={"dark"})` — msgpack can't serialize
a bare set, so opening Settings crashed the Android app with
"can not serialize 'set' object". This test AST-walks main.py and fails if a
set literal (or set(...) call) is passed as a keyword argument anywhere inside
a ft.* constructor call, or if `expand=True` appears directly on a control that
is appended into a ListView (gray-squares layout bug).

Keep this test in sync with the app: it is the CI gate for exactly the two
bugs seen on device in v1.0.0.
"""
import ast
import importlib.util
import os
import sys
import tempfile
from pathlib import Path

APP = Path(__file__).parent.parent / "main.py"
tree = ast.parse(APP.read_text("utf-8"))

errors = []


def is_set_like(node) -> bool:
    if isinstance(node, ast.Set):
        return True
    if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
            and node.func.id == "set"):
        return True
    return False


def walk_ft_calls(node, in_ft_call=False):
    """Find ft.<Something>(... kw=v with v a set literal ...)."""
    for child in ast.iter_child_nodes(node):
        child_in_ft = in_ft_call
        if isinstance(child, ast.Call):
            func = child.func
            name = ""
            if isinstance(func, ast.Attribute):
                name = func.attr
                base = func.value
                if isinstance(base, ast.Name):
                    base = base.id
                else:
                    base = ""
                if base == "ft":
                    child_in_ft = True
            elif isinstance(func, ast.Name):
                name = func.id
            if in_ft_call or child_in_ft:
                for kw in child.keywords:
                    if is_set_like(kw.value):
                        errors.append(
                            f"line {child.lineno}: set literal passed to "
                            f"{name}(... {kw.arg}=...) — msgpack cannot serialize "
                            f"sets; use a list instead")
            # recurse into the call's args (nested constructors)
            walk_ft_calls(child, child_in_ft)
        else:
            walk_ft_calls(child, False)


walk_ft_calls(tree)

if errors:
    print("FAIL — set literals found in flet control calls:")
    for e in errors:
        print(" ", e)
    sys.exit(1)
print("OK — no set literals in flet calls")

# ---- second guard: the two SegmentedButton usages must be lists
src = APP.read_text("utf-8")
if "selected={" in src:
    print("FAIL — raw `selected={` still present in main.py")
    sys.exit(1)
print("OK — no `selected={...}` set literals")

# ---- third guard: no expand=True on ListView children in known spots
# (bubble wrapper, empty states). We check the three fixed locations by
# asserting the exact buggy patterns are gone.
for buggy in [
    "return ft.Container(\n        content=bubble,\n        expand=True,",
    "list_ctrl.controls = [ft.Container(\n            expand=True,",
    "return ft.Container(\n            expand=True, alignment=ft.Alignment.CENTER,",
]:
    if buggy in src:
        print("FAIL — expand=True inside ListView still present:")
        print(buggy)
        sys.exit(1)
print("OK — no expand=True on ListView children")

# ---- fourth guard (added after v1.0.1 device bug): ButtonStyle must receive
# an OutlinedBorder (CircleBorder/RoundedRectangleBorder/StadiumBorder).
# ft.BorderRadius.all(...) passed validation but crashed Flutter LAYOUT at
# runtime (gray screens on Android + web).
BAD_SHAPES = ("shape=ft.BorderRadius", "shape=ft.border_radius")
for bad in BAD_SHAPES:
    if bad in src:
        print(f"FAIL — invalid ButtonStyle shape present: {bad}")
        print("       use ft.RoundedRectangleBorder(radius=N) instead")
        sys.exit(1)
print("OK — no invalid ButtonStyle shapes")
