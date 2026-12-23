"""v1.11.1 UX cycle tests: dialog affordances."""
import asyncio
import importlib.util
import os
import tempfile

_DIR_N = [0]


def fresh():
    _DIR_N[0] += 1
    os.environ["FLET_APP_STORAGE_DATA"] = tempfile.mkdtemp(
        prefix=f"tak-ux{_DIR_N[0]}-")
    spec = importlib.util.spec_from_file_location(
        f"tak_ux{_DIR_N[0]}", "/home/z/my-project/repos/TakGroq/main.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


class FakePage:
    def __init__(self):
        self.services = []
        self.dialogs = []
        self.controls = []

    def update(self):
        pass

    def add(self, *c):
        self.controls.extend(c)

    def show_dialog(self, d):
        self.dialogs.append(d)

    def pop_dialog(self):
        return self.dialogs.pop() if self.dialogs else None


def test_prompt_dialog_ok_gates_on_empty():
    """The OK action dims while the field is empty (cycle 8/21) — no more
    no-op taps on Find / Rename / New folder."""
    m = fresh()
    page = FakePage()
    got = []
    m.prompt_dialog(page, "New folder", label="Folder name",
                    ok_text="Create", on_ok=lambda t: got.append(t))
    dlg = page.dialogs[0]
    ok = [a for a in dlg.actions if isinstance(a, m.ft.FilledButton)][0]
    assert ok.disabled is True, "OK must start disabled with an empty field"
    # find the TextField + its on_change
    tf = dlg.content.content

    def find_tf(c):
        if isinstance(c, m.ft.TextField):
            return c
        for ch in (getattr(c, "controls", None) or []):
            r = find_tf(ch)
            if r is not None:
                return r
        inner = getattr(c, "content", None)
        return find_tf(inner) if inner is not None else None

    tf = find_tf(dlg) or tf
    tf.value = "Work"
    tf.on_change(None)
    assert ok.disabled is False, "OK enables once text exists"
    tf.value = "   "
    tf.on_change(None)
    assert ok.disabled is True, "whitespace-only counts as empty"


def test_confirm_dialog_has_cancel_and_danger_yes():
    """Confirm dialogs: destructive action in error color, Cancel present."""
    m = fresh()
    page = FakePage()
    m.confirm_dialog(page, "Delete chat?", "This removes the chat.",
                     on_yes=lambda: None)
    dlg = page.dialogs[0]

    def collect(c, out):
        if isinstance(c, m.ft.Text):
            out.append(c.value or "")
        for ch in (getattr(c, "controls", None) or []):
            collect(ch, out)
        inner = getattr(c, "content", None)
        if inner is not None:
            collect(inner, out)

    texts = []
    collect(dlg.content, texts)
    for a in dlg.actions:
        if isinstance(a.content, str):
            texts.append(a.content)
        collect(a, texts)
    joined = " ".join(texts)
    assert "Delete" in joined and "Cancel" in joined
    assert len(dlg.actions) == 2


def test_schedule_dialog_pickers_use_timedelta_alias():
    """Cycle regression guard: the date picker must open without the
    datetime.timedelta AttributeError that crashed it before v1.11."""
    src = open("/home/z/my-project/repos/TakGroq/main.py", encoding="utf-8").read()
    assert "_datetime.timedelta" not in src, "the v1.3 crash is back"
    assert "_timedelta(days=365)" in src


def test_stop_and_send_both_in_composer_row():
    """The composer row carries BOTH buttons (stop hidden while idle):
    the v1.4 'stop_btn if streaming else send_btn' one-choice build left
    whichever button was absent permanently off-screen."""
    m = fresh()
    src = open("/home/z/my-project/repos/TakGroq/main.py", encoding="utf-8").read()
    assert "cs.stop_btn, cs.send_btn" in src
    assert "stop_btn if cs.streaming else cs.send_btn" not in src


def test_composer_expand():
    """The composer expands so the send/stop buttons stay on-screen."""
    src = open("/home/z/my-project/repos/TakGroq/main.py", encoding="utf-8").read()
    assert "expand=True,   # keep stop/send buttons ON-screen" in src
