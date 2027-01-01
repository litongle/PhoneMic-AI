"""AI 图文输入的可见行为。全部按键和剪贴板操作都在内存中模拟。"""
import os
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QBuffer, QIODevice, QMimeData, QThread
from PySide6.QtGui import QImage

from phonemic.gui import ai_input as ai


def photo(width=2):
    image = QImage(width, 1, QImage.Format.Format_RGB32)
    image.fill(0)
    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    assert image.save(buf, "PNG")
    return bytes(buf.data())


class FakeClipboard:
    def __init__(self):
        self.data = QMimeData()
        self.data.setText("原来的内容")
        self.data.setHtml("<b>原来的内容</b>")
        self.owned = False

    def mimeData(self):
        return self.data

    def ownsClipboard(self):
        return self.owned

    def setMimeData(self, data):
        self.data = data
        self.owned = True

    def clear(self):
        self.data = QMimeData()


@pytest.fixture
def pc(monkeypatch, qapp):
    state = SimpleNamespace(target="A", blocked="", active=True, keyboard=[], done=[],
                            timers=[], clipboard=FakeClipboard())

    def send(*keys):
        data = state.clipboard.data
        if keys == (0x11, ord("V")):
            state.keyboard.append(data.imageData().width() if data.hasImage() else data.text())
        else:
            state.keyboard.append(keys)

    def start(text="描述", images=None, submit=False, token="A"):
        ai.deliver(token, text, [] if images is None else images, submit,
                   lambda: state.active, lambda ok, msg: state.done.append((ok, msg)))

    def drain():
        while state.timers:
            state.timers.pop(0)()

    state.start, state.drain = start, drain
    monkeypatch.setattr(ai, "_current", None)
    monkeypatch.setattr(ai, "_clipboard", lambda: state.clipboard)
    monkeypatch.setattr(ai, "_shortcut", send)
    monkeypatch.setattr(ai, "target_info", lambda: dict(token=state.target, app="Code",
                                                        blocked=state.blocked))
    monkeypatch.setattr(ai, "_later", lambda delay, callback: state.timers.append(callback))
    monkeypatch.setattr(ai, "_run_decode", lambda job: job())
    return state


def test_fill_pastes_in_order_and_restores_rich_text(pc):
    pc.start("看图\n请修改", [photo(2), photo(3)])
    pc.drain()
    assert pc.keyboard == [2, 3, "看图\n请修改"]
    assert len(pc.done) == 1 and pc.done[0][0]
    assert pc.clipboard.data.text() == "原来的内容"
    assert pc.clipboard.data.html() == "<b>原来的内容</b>"


def test_unknown_clipboard_data_is_not_discarded(pc):
    original = QMimeData()
    original.setData("application/x-proprietary", b"important")
    pc.clipboard.data = original
    pc.start()
    pc.drain()
    assert pc.clipboard.data is original
    assert not pc.keyboard and not pc.done[0][0]


def test_submit_runs_last_and_enter_alone_does_not_touch_clipboard(pc):
    pc.start("文字", [photo()], submit=True)
    pc.drain()
    assert pc.keyboard == [2, "文字", (0x0D,)]
    original = pc.clipboard.data
    pc.start("", submit=True)
    pc.drain()
    assert pc.keyboard[-2:] == [(0x0D,), (0x0D,)]
    assert pc.clipboard.data is original


def test_async_decode_returns_to_main_thread(monkeypatch, qtbot):
    cb = FakeClipboard()
    events = []
    monkeypatch.setattr(ai, "_current", None)
    monkeypatch.setattr(ai, "_clipboard", lambda: cb)
    monkeypatch.setattr(ai, "_shortcut", lambda *keys: events.append(QThread.isMainThread()))
    monkeypatch.setattr(ai, "target_info", lambda: dict(token="A", app="Test", blocked=""))
    ai.deliver("A", "", [photo()], False, lambda: True,
               lambda ok, msg: events.append(ok and QThread.isMainThread()))
    qtbot.waitUntil(lambda: len(events) == 2, timeout=5000)
    assert events == [True, True]


@pytest.mark.parametrize("bad", [
    {"text": ""}, {"text": "a\0b"}, {"submit": "false"}, {"token": ""},
    {"images": [b"invalid"]}, {"images": [photo(), b""]},
    {"images": [photo(), b"broken"]}, {"images": [photo()] * 5},
])
def test_invalid_payload_rejected_before_first_paste(pc, bad):
    original = pc.clipboard.data
    pc.start(**bad)
    pc.drain()
    assert pc.keyboard == []
    assert pc.clipboard.data is original
    assert len(pc.done) == 1 and not pc.done[0][0]


def test_oversized_image_disallowed_before_delivery(pc, monkeypatch):
    monkeypatch.setattr(ai, "_MAX_PIXELS", 10)
    pc.start(images=[photo(), photo(11)])
    pc.drain()
    assert pc.keyboard == [] and not pc.done[0][0]


@pytest.mark.parametrize("change", [{"target": "B"}, {"active": False}, {"blocked": "受保护"}])
def test_guard_at_start_and_midway(pc, change):
    pc.start(images=[photo()], submit=True)
    while not pc.keyboard:
        pc.timers.pop(0)()
    vars(pc).update(change)
    pc.drain()
    assert pc.keyboard == [2] and not pc.done[0][0] and "部分" in pc.done[0][1]
    pc.start(submit=True)
    pc.drain()
    assert pc.keyboard == [2] and not pc.done[1][0]


def test_never_overwrite_new_clipboard_content_or_submit(pc):
    pc.start(submit=True)
    pc.clipboard.data = QMimeData()
    pc.clipboard.data.setText("用户刚刚复制的内容")
    pc.clipboard.owned = False
    pc.drain()
    assert pc.keyboard == ["描述"]
    assert not pc.done[0][0]
    assert pc.clipboard.data.text() == "用户刚刚复制的内容"


def test_overlapping_requests_are_refused(pc):
    pc.start()
    pc.start("第二条", submit=True)
    assert not ai.trigger_snip("A")
    pc.drain()
    assert pc.keyboard == ["描述"]
    assert [ok for ok, _ in pc.done] == [False, True]


def test_sendinput_failure_restores_clipboard_and_allows_retry(pc, monkeypatch):
    with monkeypatch.context() as patch:
        def fail(*keys):
            raise OSError("UIPI")
        patch.setattr(ai, "_shortcut", fail)
        pc.start(submit=True)
        pc.drain()
    assert not pc.done[0][0] and pc.clipboard.data.text() == "原来的内容"
    pc.start()
    pc.drain()
    assert pc.keyboard == ["描述"] and pc.done[1][0]


def test_snip_requires_matching_safe_target(pc):
    assert not ai.trigger_snip("B")
    assert ai.trigger_snip("A")
    pc.blocked = "请先解锁"
    assert not ai.trigger_snip("A")
    assert pc.keyboard == [(0x5B, 0x10, ord("S"))]


@pytest.mark.parametrize("override", [
    dict(pid=os.getpid()), dict(name="pwsh.exe"), dict(name="WindowsTerminal.exe"),
    dict(name="LockApp.exe"), dict(window_class="ConsoleWindowClass"),
    dict(focus_class="Edit", style=0x20), dict(focus_class="RichEditD2DPT", style=0x20),
])
def test_protected_targets_never_get_tokens(monkeypatch, override):
    data = dict(hwnd=11, focus=12, pid=10101, name="Code.exe", window_class="Chrome_WidgetWin_1",
                focus_class="Chrome_RenderWidgetHostHWND", style=0)
    monkeypatch.setattr(ai, "_probe", lambda: ai._Window(**data))
    original = ai.target_info()
    assert original["token"] and not original["blocked"] and original["app"] == "Code"
    assert ai.target_info() == original
    data["focus"] += 1
    assert ai.target_info()["token"] != original["token"]
    data.update(override)
    blocked = ai.target_info()
    assert blocked["blocked"] and not blocked["token"]


@pytest.fixture
def foreground(monkeypatch):
    state = SimpleNamespace(hwnd=21, focus=76, pid=10101, name="ChatGPT.exe",
                            window_class="Chrome_WidgetWin_1", focus_class="Chrome_RenderWidgetHostHWND",
                            style=0)
    monkeypatch.setattr(ai, "_probe", lambda: ai._Window(**vars(state)))
    return state


@pytest.mark.parametrize(("app", "caption", "title"), [
    ("ChatGPT", "修改登录页 - ChatGPT", "修改登录页"),
    ("ChatGPT", "ChatGPT — 比较两种方案", "比较两种方案"),
    ("Codex", "Codex", ""),
    ("Weixin", "微信 (18)", ""),
    ("Weixin", "工作群 - 微信", "工作群"),
    ("chrome", "手机输入 · ChatGPT - Google Chrome", "手机输入 · ChatGPT"),
    ("msedge", "开发进度 - Microsoft\u200b Edge", "开发进度"),
    ("Code", "composer.html - APP - Visual Studio Code", "composer.html - APP"),
    ("Code", "  file\n  name\u202e - Code", "file name"),
    ("chrome", "https://account.example/path?token=secret - Google Chrome", ""),
    ("chrome", "account.example.com - Google Chrome", ""),
    ("firefox", "内部页面 - www.example.com/login?user=u", ""),
    ("Explorer", r"C:\Users\private\workspace", ""),
    ("Editor", "secret\x00document - Editor", "secretdocument"),
])
def test_title_shows_session_only(monkeypatch, foreground, app, caption, title):
    foreground.name = app + ".exe"
    monkeypatch.setattr(ai, "_window_caption", lambda hwnd: caption)
    info = ai.target_info()
    assert info["app"] == app
    assert info["title"] == title


def test_caption_tracks_same_window_without_changing_token(monkeypatch, foreground):
    read = []
    def read_caption(hwnd):
        read.append(hwnd)
        return "原会话" if len(read) == 1 else "内容" * 100
    monkeypatch.setattr(ai, "win32gui", SimpleNamespace(GetForegroundWindow=lambda: foreground.hwnd,
                        GetWindowText=read_caption), raising=False)
    first, second = ai.target_info(), ai.target_info()
    assert read == [foreground.hwnd, foreground.hwnd]
    assert first["title"] == "原会话" and 0 < len(second["title"]) <= 64
    assert first["token"] == second["token"]


@pytest.mark.parametrize("changes", [
    dict(name="ScreenClippingHost.exe"), dict(name="SnippingTool.exe"),
    dict(name="ScreenSketch.exe"), dict(name="pwsh.exe"), dict(name="LogonUI.exe"),
    dict(style=0x20, focus_class="Edit"),
])
def test_no_caption_read_for_protected_target(monkeypatch, foreground, changes):
    vars(foreground).update(changes)
    monkeypatch.setattr(ai, "_window_caption", lambda hwnd: pytest.fail("protected target"))
    info = ai.target_info()
    assert not info["title"] and info["blocked"] and not info["token"]


def test_stale_or_closed_window_has_no_title(monkeypatch, foreground):
    def closed(hwnd):
        raise OSError("closed")
    monkeypatch.setattr(ai, "win32gui", SimpleNamespace(GetForegroundWindow=lambda: foreground.hwnd,
                        GetWindowText=closed), raising=False)
    assert ai.target_info()["title"] == ""
    monkeypatch.setattr(ai.win32gui, "GetForegroundWindow", lambda: 27)
    monkeypatch.setattr(ai.win32gui, "GetWindowText", lambda hwnd: pytest.fail("background target"))
    assert ai.target_info()["title"] == ""
    monkeypatch.setattr(ai, "_probe", lambda: None)
    assert ai.target_info()["title"] == ""


def test_overlay_probe_can_recognize_no_focus_without_making_it_typable(monkeypatch):
    signature = (21, 0)
    monkeypatch.setattr(ai.direct_input, "_focus_signature", lambda: signature)
    assert not ai.target_info()["token"]
    service = SimpleNamespace(
        OpenInputDesktop=lambda *args: SimpleNamespace(CloseDesktop=lambda: None),
        GetUserObjectInformation=lambda *args: "desktop",
        GetThreadDesktop=lambda tid: SimpleNamespace(Detach=lambda: None),
    )
    mock_modules = dict(win32service=service, win32api=SimpleNamespace(GetCurrentThreadId=lambda: 7),
                        win32con=SimpleNamespace(DESKTOP_READOBJECTS=1, UOI_NAME=2, GWL_STYLE=3),
                        win32process=SimpleNamespace(GetWindowThreadProcessId=lambda hwnd: (7, 9123)),
                        win32gui=SimpleNamespace(GetClassName=lambda hwnd: "Window" if hwnd else None,
                                                 GetWindowLong=lambda *args: 0))
    for name, module in mock_modules.items():
        monkeypatch.setattr(ai, name, module, raising=False)
    monkeypatch.setattr(ai.psutil, "Process", lambda pid: SimpleNamespace(name=lambda: "SnippingTool.exe"))
    overlay = ai._probe(allow_unfocused=True)
    assert (overlay.hwnd, overlay.focus, overlay.name) == (21, 0, "SnippingTool.exe")
    assert not ai.target_info()["token"]
