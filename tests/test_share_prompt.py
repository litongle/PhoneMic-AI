"""Offscreen, no desktop capture or real keyboard/mouse injection."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QPushButton, QWidget

from phonemic.gui import share_prompt as ui


@pytest.fixture
def prompt(qtbot, monkeypatch):
    owner = QWidget()
    qtbot.addWidget(owner)
    state = SimpleNamespace(
        prompt=ui.SharePrompt(owner), allow=Mock(), stop=Mock(),
        unlocked=True, now=10.0, restore=Mock(),
    )
    monkeypatch.setattr(ui, "_desktop_ready", lambda: state.unlocked)
    monkeypatch.setattr(ui, "_now", lambda: state.now)
    monkeypatch.setattr(ui, "_foreground", lambda: (44, 33))
    monkeypatch.setattr(ui, "_restore", state.restore)
    state.start = lambda: state.prompt.request("192.168.1.28", state.allow, state.stop)
    yield state
    state.prompt.reset()


def _button(panel, name):
    return panel.findChild(QPushButton, name)


def test_explicit_allow_shows_persistent_nonactivating_stop(prompt):
    prompt.start()
    p = prompt.prompt
    assert p.pending and not p.active
    assert p.dialog.isVisible() and not p.dialog.isModal()
    assert "192.168.1.28" in [w.text() for w in p.dialog.findChildren(QLabel)]
    assert _button(p.dialog, "denyShare").isDefault()
    prompt.allow.assert_not_called()
    _button(p.dialog, "allowShare").click()
    assert not p.pending and p.active
    assert p.indicator.isVisible()
    assert p.indicator.windowFlags() & Qt.WindowType.WindowDoesNotAcceptFocus
    assert p.indicator.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
    prompt.allow.assert_called_once_with(True)
    prompt.restore.assert_called_once_with((44, 33))
    stop = _button(p.indicator, "stopShare")
    stop.click()
    stop.click()
    prompt.stop.assert_called_once_with()
    assert not p.pending and not p.active


@pytest.mark.parametrize("action", ["reject", "close", "timeout", "late", "lock", "locked_click"])
def test_reject_close_expiry_and_lock_do_not_start_sharing(prompt, action):
    prompt.start()
    p = prompt.prompt
    stale = _button(p.dialog, "allowShare")
    if action == "reject":
        _button(p.dialog, "denyShare").click()
    elif action == "close":
        p.dialog.close()
    elif action in ("timeout", "late"):
        prompt.now += 30
        if action == "timeout":
            p._check()
    else:
        prompt.unlocked = False
        if action == "lock":
            p._check()
    stale.click()
    prompt.allow.assert_called_once_with(False)
    prompt.stop.assert_not_called()
    assert not p.pending and not p.active


def test_refuse_request_while_locked(prompt):
    prompt.unlocked = False
    prompt.start()
    prompt.allow.assert_called_once_with(False)
    assert not prompt.prompt.pending


@pytest.mark.parametrize("event", ["close", "lock", "reset"])
def test_indicator_and_session_end_together(prompt, event):
    prompt.start()
    p = prompt.prompt
    _button(p.dialog, "allowShare").click()
    old = p.indicator
    if event == "lock":
        prompt.unlocked = False
        p._check()
    elif event == "reset":
        p.reset()
    else:
        old.close()
    assert not old.isVisible()
    assert not p.active
    if event == "reset":
        prompt.stop.assert_not_called()
    else:
        prompt.stop.assert_called_once_with()


def test_replaced_session_does_not_inherit_approval_or_stop(prompt):
    prompt.start()
    p = prompt.prompt
    previous = _button(p.dialog, "allowShare")
    p.reset()
    prompt.start()
    previous.click()
    prompt.allow.assert_not_called()
    assert p.pending
    _button(p.dialog, "allowShare").click()
    old_stop = _button(p.indicator, "stopShare")
    p.reset()
    prompt.start()
    _button(p.dialog, "allowShare").click()
    old_stop.click()
    assert p.active
    prompt.stop.assert_not_called()
