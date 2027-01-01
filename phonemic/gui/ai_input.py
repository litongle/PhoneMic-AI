"""Windows 图文输入。入口只从 Qt 主线程调用，图片预检在后台执行。

目标指纹反映 Win32 窗口和焦点控件。前台窗口标题只用于手机展示，不读取输入控件内容。
浏览器和 Electron 内部切换 DOM 焦点时，控件句柄有可能不变。
"""
import hashlib
import os
import re
import secrets
import sys
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass

import psutil
from PySide6.QtCore import QBuffer, QIODevice, QMimeData, QThreadPool, QTimer
from PySide6.QtGui import QImage, QImageReader
from PySide6.QtWidgets import QApplication

from phonemic.gui import direct_input, text_input

if sys.platform == "win32":
    import win32api
    import win32con
    import win32gui
    import win32process
    import win32service


_SALT = secrets.token_bytes(16)
SNIP_APPS = frozenset({"snippingtool", "screenclippinghost", "screensketch"})
_APP_LABELS = {
    "weixin": ("微信", "wechat"),
    "wechat": ("微信", "weixin"),
    "chrome": ("google chrome",),
    "msedge": ("microsoft edge",),
    "firefox": ("mozilla firefox",),
    "code": ("visual studio code", "vs code"),
    "codex": ("openai codex",),
}
_ADDRESS = re.compile(
    r"://|\bwww\.|\b(?:file|data|mailto):|[a-z]:[\\/]|\\\\|"
    r"\b[\w.-]+\.[a-z]{2,}(?:[:/?#]|$)|\b(?:\d{1,3}\.){3}\d{1,3}\b", re.I)
_TERMINALS = {
    "cmd", "powershell", "powershell_ise", "pwsh", "windowsterminal", "openconsole",
    "conhost", "wsl", "bash", "git-bash", "mintty", "putty", "mobaxterm", "xshell",
    "conemu", "conemu64", "alacritty", "wezterm-gui", "tabby", "hyper", "warp",
}
_TERMINAL_CLASSES = {
    "consolewindowclass", "cascadia_hosting_window_class", "mintty", "putty",
    "virtualconsoleclass", "virtualconsoleclassmain", "xfconhostclass",
}
_MAX_PIXELS = 20_000_000
_MIB = 1024 * 1024
_PRIVATE = 'application/x-qt-windows-mime;value="ExcludeClipboardContentFromMonitorProcessing"'


@dataclass(frozen=True)
class _Window:
    hwnd: int
    focus: int
    pid: int
    name: str
    window_class: str
    focus_class: str
    style: int


def _probe(*, allow_unfocused: bool = False) -> _Window | None:
    """仅识别截图遮罩时允许无焦点窗口。此时 focus 保持为 0。"""
    hwnd, focus = direct_input._focus_signature()
    if not hwnd or (not focus and not allow_unfocused):
        return None
    # 切换到锁屏或 UAC 安全桌面时，应用桌面可能仍能看到旧窗口的句柄。
    # 无权读取当前输入桌面或不是本进程所在的桌面时，一律拒绝。
    desktop = win32service.OpenInputDesktop(0, False, win32con.DESKTOP_READOBJECTS)
    try:
        active = win32service.GetUserObjectInformation(desktop, win32con.UOI_NAME)
    finally:
        desktop.CloseDesktop()
    thread = win32service.GetThreadDesktop(win32api.GetCurrentThreadId())
    try:
        if active != win32service.GetUserObjectInformation(thread, win32con.UOI_NAME):
            return None
    finally:
        thread.Detach()  # 线程桌面为借用的句柄
    pid = win32process.GetWindowThreadProcessId(hwnd)[1]
    info = _Window(hwnd, focus, pid, psutil.Process(pid).name(),
                   win32gui.GetClassName(hwnd), win32gui.GetClassName(focus) if focus else "",
                   win32gui.GetWindowLong(focus, win32con.GWL_STYLE) if focus else 0)
    # 两次读取之间，目标窗口可能已关闭或切换。
    if direct_input._focus_signature() != (hwnd, focus):
        return None
    return info


def _blocked(window: _Window, app: str) -> str:
    if window.pid == os.getpid():
        return "请先在电脑上点击目标输入框"
    classes = {window.window_class.lower(), window.focus_class.lower()}
    if app in SNIP_APPS:
        return "正在截图"
    if app in {"lockapp", "logonui", "consent", "credentialuibroker", "winlogon"}:
        return "系统安全界面不可输入"
    if classes & {"shell_traywnd", "progman", "workerw", "#32768"}:
        return "请先在电脑上点击目标输入框"
    if app in _TERMINALS or classes & _TERMINAL_CLASSES:
        return "已暂停向终端输入"
    # ES_PASSWORD 只对编辑控件有意义，在其他控件上 0x20 有别的含义。
    if "edit" in window.focus_class.lower() and window.style & 0x20:
        return "已暂停向密码框输入"
    return ""


def _window_caption(hwnd: int) -> str:
    """只取仍处于前台的顶层窗口标题，窗口不可读时只显示应用名。"""
    try:
        if win32gui.GetForegroundWindow() != hwnd:
            return ""
        title = win32gui.GetWindowText(hwnd)
        return title if win32gui.GetForegroundWindow() == hwnd else ""
    except Exception:  # 目标窗口退出或权限不足
        return ""


def _session_label(app: str, caption: str) -> str:
    # 去掉控制字符和方向标记，防止污染手机顶部一行。带网址或路径的标题整体省略。
    if not caption or len(caption) > 1024:
        return ""
    title = "".join(c for c in " ".join(caption.split())
                    if not unicodedata.category(c).startswith("C")).strip()
    aliases = (app, *_APP_LABELS.get(app, ()))

    def generic(label: str) -> bool:
        return re.sub(r"\s*[(（]\d+\+?[)）]$", "", label).casefold() in aliases

    separators = list(re.finditer(r" [-–—|·] ", title))
    if separators:
        first, last = separators[0], separators[-1]
        if generic(title[last.end():]):
            title = title[:last.start()]
        elif generic(title[:first.start()]):
            title = title[first.end():]
    if generic(title) or _ADDRESS.search(title):
        return ""
    return title if len(title) <= 64 else title[:63] + "…"


def target_info() -> dict[str, str]:
    """会话标题仅供显示，标题变化不改变本次启动有效的目标标识。"""
    try:
        window = _probe()
    except Exception:  # 进程退出、窗口在探测中关闭或系统拒绝访问
        window = None
    if not window:
        return {"token": "", "app": "", "title": "", "blocked": "请解锁电脑并点击目标输入框"}
    app = os.path.splitext(window.name)[0]
    reason = _blocked(window, app.lower())
    key = f"{window.pid}:{window.hwnd}:{window.focus}".encode()
    token = hashlib.blake2s(key, key=_SALT, digest_size=16).hexdigest() if not reason else ""
    title = "" if reason else _session_label(app.casefold(), _window_caption(window.hwnd))
    return {"token": token, "app": app, "title": title, "blocked": reason}


def _target_error(target: str) -> str:
    info = target_info()
    if info["blocked"]:
        return info["blocked"]
    if not target or info["token"] != target:
        return "电脑焦点已改变，请重新确认目标"
    return ""


def _shortcut(*keys: int) -> None:
    # 一次 SendInput 写入完整组合，检查注入结果。物理修饰键会改变快捷键语义。
    if any(win32api.GetAsyncKeyState(key) & 0x8000 for key in (0x10, 0x11, 0x12, 0x5B, 0x5C)):
        raise RuntimeError("modifier down")
    down = [text_input._make_input(key, 0, 0) for key in keys]
    up = [text_input._make_input(key, 0, text_input.KEYEVENTF_KEYUP)
          for key in reversed(keys)]
    text_input._send(down + up)


def trigger_snip(target: str) -> bool:
    """启动系统区域截图工具。这里只发快捷键，不读取、转发剪贴板。"""
    if _current is not None or _target_error(target):
        return False
    try:
        _shortcut(0x5B, 0x10, ord("S"))
        return True
    except Exception:
        return False


def _decode(images: list[bytes]) -> list[QImage]:
    """先验证全部图片再操作剪贴板，避免最后一张损坏时只发出前几张。"""
    result = []
    total = 0
    for data in images:
        buf = QBuffer()
        buf.setData(data)
        buf.open(QIODevice.OpenModeFlag.ReadOnly)
        reader = QImageReader(buf)
        if bytes(reader.format()).lower() not in {b"png", b"jpeg", b"webp", b"bmp", b"gif"}:
            raise ValueError("格式不支持")
        size = reader.size()
        area = size.width() * size.height()
        total += area
        if size.isEmpty() or area > _MAX_PIXELS or total > 40_000_000:
            raise ValueError("图片过大")
        reader.setAutoTransform(True)
        image = reader.read()
        if image.isNull() or image.width() * image.height() != area:
            raise ValueError("图片损坏")
        result.append(image)
    return result


def _clipboard():
    return QApplication.clipboard()


def _snapshot(source: QMimeData | None) -> QMimeData:
    # 克隆常用格式。不能持有原 QMimeData 引用，写入剪贴板后它可能立即失效。
    saved = QMimeData()
    if source is not None:
        if source.hasUrls():
            saved.setUrls(source.urls())
        if source.hasText():
            saved.setText(source.text())
        if source.hasHtml():
            saved.setHtml(source.html())
        if source.hasImage():
            saved.setImageData(source.imageData())
        if not saved.formats() and source.formats():
            raise ValueError("此剪贴板格式无法安全还原")
        if saved.formats():
            # 恢复旧内容也不应导致原本被排除的敏感信息进入 Windows 历史/云同步。
            saved.setData(_PRIVATE, b"1")
    return saved


def _later(ms: int, callback: Callable[[], None]) -> None:
    # 带上下文的重载确保即使在解码线程中调用，后续操作也只在 GUI 线程运行。
    QTimer.singleShot(ms, QApplication.instance(), callback)


def _run_decode(job: Callable[[], None]) -> None:
    QThreadPool.globalInstance().start(job)


@dataclass
class _Delivery:
    target: str
    text: str
    submit: bool
    active: Callable[[], bool]
    done: Callable[[bool, str], None]
    items: list[QImage | str]
    saved: QMimeData | None = None
    own: QMimeData | None = None
    pasted: int = 0
    with_images: bool = False

    def decode(self, images: list[bytes]) -> None:
        try:
            self.items.extend(_decode(images))
            self.with_images = True
            _later(0, self.start)
        except Exception:
            _later(0, lambda: self.finish(False, "图片损坏、过大或格式不支持"))

    def start(self) -> None:
        if self.text:
            self.items.append(self.text)
        self.step()

    def owns_clipboard(self) -> bool:
        cb = _clipboard()
        return cb.ownsClipboard() and cb.mimeData() is self.own

    def guard(self) -> str:
        if not self.active():
            return "连接已中断，已停止输入"
        if self.own is not None and not self.owns_clipboard():
            return "电脑剪贴板已被修改，已停止输入"
        return _target_error(self.target)

    def step(self) -> None:
        try:
            if reason := self.guard():
                return self.finish(False, reason)
            if self.items:
                self.paste(self.items.pop(0))
            else:
                if self.submit:
                    _shortcut(0x0D)
                self.finish(True, "已按回车，请在电脑确认" if self.submit else "已执行粘贴，请在电脑确认")
        except Exception:
            self.finish(False, "电脑输入失败，请检查权限及键盘状态")

    def paste(self, item: QImage | str) -> None:
        if self.saved is None:
            self.saved = _snapshot(_clipboard().mimeData())
        data = QMimeData()
        if isinstance(item, str):
            data.setText(item)
        else:
            data.setImageData(item)
        data.setData(_PRIVATE, b"1")
        if reason := self.guard():
            return self.finish(False, reason)
        _clipboard().setMimeData(data)
        self.own = data
        if reason := self.guard():
            return self.finish(False, reason)
        _shortcut(0x11, ord("V"))
        self.pasted += 1
        # 目标应用异步读取剪贴板。等待不代表已上传成功，因此不自动重试。
        delay = 180 if isinstance(item, str) else 650
        if self.with_images and self.submit and not self.items:
            delay += 1200
        _later(delay, self.step)

    def finish(self, ok: bool, message: str) -> None:
        global _current
        if _current is not self:
            return
        try:
            if self.own is not None and self.saved is not None and self.owns_clipboard():
                if self.saved.formats():
                    _clipboard().setMimeData(self.saved)
                else:
                    _clipboard().clear()
        except Exception:
            message += "，原剪贴板未能恢复"
        if not ok and self.pasted:
            message += "，可能已填入部分内容，请先核对电脑"
        _current = None
        self.done(ok, message)


_current: _Delivery | None = None


def deliver(target: str, text: str, images: list[bytes], submit: bool,
            active: Callable[[], bool], done: Callable[[bool, str], None]) -> None:
    """向同一目标依次粘贴图片、文字，只在显式要求时发送回车。

    active 在 Qt 主线程检查原手机会话是否仍有效，done 回报按键注入结果，
    不能保证第三方应用接受了附件或已完成上传。
    """
    global _current
    if _current is not None:
        return done(False, "上一条仍在输入，请稍候")
    if (not isinstance(target, str) or not target
            or not isinstance(text, str) or "\0" in text or len(text) > 100_000
            or not isinstance(submit, bool) or not isinstance(images, list)
            or len(images) > 4
            or any(not isinstance(raw, bytes) or not 0 < len(raw) <= 6 * _MIB for raw in images)
            or sum(map(len, images)) > 16 * _MIB or not (images or text or submit)):
        return done(False, "请检查目标、文字和图片大小")
    task = _Delivery(target, text, submit, active, done, [])
    _current = task
    try:
        if reason := task.guard():
            return task.finish(False, reason)
        if images:
            _run_decode(lambda: task.decode(images))
        else:
            task.start()
    except Exception:
        task.finish(False, "电脑输入失败，请重新确认目标")
