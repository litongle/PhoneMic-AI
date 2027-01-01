"""Windows physical desktop and foreground-window views for an approved session.

A source is owned by one capture worker. No global handle catalogue, disk files,
clipboard reads, authentication, network I/O or background capture loops here.
Window views are cropped from the *visible* desktop, not PrintWindow: never ask
another app to render hidden contents. Mask occluders before encoding.
"""

from __future__ import annotations

import ctypes
import math
import os
import secrets
import sys
import time
from dataclasses import dataclass
from functools import wraps

import psutil
from PySide6.QtCore import QBuffer, QIODevice, Qt
from PySide6.QtGui import QImage, QPainter, QRegion

from phonemic.gui import ai_input, text_input

if sys.platform == "win32":
    from ctypes import wintypes as wt

    import win32api
    import win32con
    import win32gui
    import win32process
    import win32service

    def _bind(library, name, result, *args):
        fn = getattr(library, name)
        fn.restype, fn.argtypes = result, args
        return fn

    _user = ctypes.WinDLL("user32", use_last_error=True)
    _dwm = ctypes.WinDLL("dwmapi", use_last_error=True)
    _gdi = ctypes.WinDLL("gdi32", use_last_error=True)
    _ptr = ctypes.c_void_p
    _dpi = _bind(_user, "SetThreadDpiAwarenessContext", _ptr, _ptr)
    _restore = _bind(_user, "ShowWindowAsync", wt.BOOL, wt.HWND, ctypes.c_int)
    _attr = _bind(_dwm, "DwmGetWindowAttribute", wt.LONG, wt.HWND, wt.DWORD, _ptr, wt.DWORD)
    _affinity = _bind(_user, "GetWindowDisplayAffinity", wt.BOOL, wt.HWND, _ptr)
    _make_dc = _bind(_gdi, "CreateCompatibleDC", wt.HDC, wt.HDC)
    _delete_dc = _bind(_gdi, "DeleteDC", wt.BOOL, wt.HDC)
    _dib = _bind(
        _gdi,
        "CreateDIBSection",
        wt.HBITMAP,
        wt.HDC,
        _ptr,
        wt.UINT,
        ctypes.POINTER(_ptr),
        wt.HANDLE,
        wt.DWORD,
    )
    _select = _bind(_gdi, "SelectObject", wt.HGDIOBJ, wt.HDC, wt.HGDIOBJ)
    _delete = _bind(_gdi, "DeleteObject", wt.BOOL, wt.HGDIOBJ)
    _blit = _bind(
        _gdi,
        "BitBlt",
        wt.BOOL,
        wt.HDC,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wt.HDC,
        ctypes.c_int,
        ctypes.c_int,
        wt.DWORD,
    )
    _flush = _bind(_gdi, "GdiFlush", wt.BOOL)

    class _DibInfo(ctypes.Structure):
        # BI_RGB, 32 bits, top-down. No palette or channel masks.
        _fields_ = [
            ("size", wt.DWORD),
            ("width", wt.LONG),
            ("height", wt.LONG),
            ("planes", wt.WORD),
            ("depth", wt.WORD),
            ("compression", wt.DWORD),
            ("size_image", wt.DWORD),
            ("xppm", wt.LONG),
            ("yppm", wt.LONG),
            ("colors", wt.DWORD),
            ("important", wt.DWORD),
        ]


_Box = tuple[int, int, int, int]  # physical left, top, exclusive right, bottom
_SYSTEM = {"lockapp", "logonui", "consent", "credentialuibroker", "winlogon"}
_NAMES = {
    "chatgpt": "ChatGPT",
    "codex": "Codex",
    "code": "VS Code",
    "cursor": "Cursor",
    "claude": "Claude",
    "windsurf": "Windsurf",
    "antigravity": "Antigravity",
    "trae": "Trae",
    "wechat": "微信",
    "weixin": "微信",
    "msedge": "Edge",
    "chrome": "Chrome",
    "firefox": "Firefox",
    "explorer": "资源管理器",
    "notepad": "记事本",
}
_AI = {"chatgpt", "codex", "code", "cursor", "claude", "windsurf", "antigravity", "trae"}


class DesktopFrameChanged(RuntimeError):
    """The selected bounds changed during capture. Drop this frame and retry."""


@dataclass(frozen=True)
class _Item:
    kind: str
    native: str | int
    box: _Box
    pid: int = 0
    label: str = ""
    app: str = ""
    blocked: bool = False
    iconic: bool = False
    translucent: bool = False

    @property
    def key(self):
        return self.kind, self.native, self.pid


def _overlap(a: _Box, b: _Box) -> _Box | None:
    left, top, right, bottom = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    return (left, top, right, bottom) if left < right and top < bottom else None


def _contains(box, point):
    return box[0] <= point[0] < box[2] and box[1] <= point[1] < box[3]


def _unit(n):
    if type(n) not in (int, float) or not 0 <= n <= 1:
        raise ValueError("坐标必须在画面内")
    return n


def _crop(box, rect):
    if not isinstance(rect, (list, tuple)) or len(rect) != 4:
        raise ValueError("请重新框选画面")
    x, y, w, h = map(_unit, rect)
    if not w or not h or x + w > 1.000001 or y + h > 1.000001:
        raise ValueError("请重新框选画面")
    left, top, right, bottom = box
    width, height = right - left, bottom - top
    x0, y0 = min(width - 1, int(x * width)), min(height - 1, int(y * height))
    x1 = min(width, max(x0 + 1, math.ceil((x + w) * width - 1e-9)))
    y1 = min(height, max(y0 + 1, math.ceil((y + h) * height - 1e-9)))
    return (left + x0, top + y0, left + x1, top + y1), [
        x0 / width,
        y0 / height,
        (x1 - x0) / width,
        (y1 - y0) / height,
    ]


def desktop_available() -> bool:
    """Fail closed on UAC, session lock, desktop switch or inaccessible security UI."""
    if sys.platform != "win32":
        return False
    try:
        desktop = win32service.OpenInputDesktop(0, False, win32con.DESKTOP_READOBJECTS)
        try:
            current = win32service.GetUserObjectInformation(desktop, win32con.UOI_NAME)
        finally:
            desktop.CloseDesktop()
        own = win32service.GetThreadDesktop(win32api.GetCurrentThreadId())
        try:
            if current != win32service.GetUserObjectInformation(own, win32con.UOI_NAME):
                return False
        finally:
            own.Detach()
        hwnd = win32gui.GetForegroundWindow()
        if hwnd:
            pid = win32process.GetWindowThreadProcessId(hwnd)[1]
            if psutil.Process(pid).name().casefold().removesuffix(".exe") in _SYSTEM:
                return False
        return True
    except Exception:
        return False


def _physical(fn):
    @wraps(fn)
    def call(*args, **kwargs):
        # Qt's logical units and primary-screen DPI cannot describe mixed-DPI monitors.
        old = _dpi(-4)  # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2
        if not old:
            raise RuntimeError("无法确认显示缩放比例")
        try:
            return fn(*args, **kwargs)
        except (ValueError, RuntimeError):
            raise
        except Exception:
            raise RuntimeError("显示或窗口状态已改变，请重选画面") from None
        finally:
            _dpi(old)

    return call


def _caption(hwnd, pid):
    exe = os.path.splitext(psutil.Process(pid).name())[0]
    app = exe.casefold()
    name = _NAMES.get(app, exe[:24])
    title = win32gui.GetWindowText(hwnd)
    if not title or app in _SYSTEM or app in ai_input.SNIP_APPS:
        return "", ""
    cleaned = ai_input._session_label(app, title)
    return app, (f"{name} · {cleaned}" if cleaned else name)


def _layer(hwnd, labels):
    if not win32gui.IsWindowVisible(hwnd):
        return None
    iconic = bool(win32gui.IsIconic(hwnd))
    if iconic and not labels:
        return None
    cloaked = wt.DWORD()
    if not _attr(hwnd, 14, ctypes.byref(cloaked), ctypes.sizeof(cloaked)) and cloaked.value:
        return None
    ext = wt.RECT()
    if not _attr(hwnd, 9, ctypes.byref(ext), ctypes.sizeof(ext)):
        box = ext.left, ext.top, ext.right, ext.bottom
    else:
        box = win32gui.GetWindowRect(hwnd)
    if not iconic and (box[2] <= box[0] or box[3] <= box[1]):
        return None
    pid = win32process.GetWindowThreadProcessId(hwnd)[1]
    privacy = wt.DWORD()
    blocked = pid == os.getpid() or bool(_affinity(hwnd, ctypes.byref(privacy)) and privacy.value)
    label = app = ""
    style = win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE)
    translucent = bool(style & (win32con.WS_EX_LAYERED | win32con.WS_EX_TRANSPARENT))
    if labels and not blocked:
        cls = win32gui.GetClassName(hwnd).casefold()
        if not style & (win32con.WS_EX_TOOLWINDOW | win32con.WS_EX_NOACTIVATE) and cls not in {
            "progman",
            "workerw",
            "shell_traywnd",
            "shell_secondarytraywnd",
            "#32768",
        }:
            try:
                app, label = _caption(hwnd, pid)
            except (OSError, psutil.Error):
                pass
    return _Item("window", hwnd, box, pid, label, app, blocked, iconic, translucent)


def _grab_visible(region):
    left, top, right, bottom = region
    width, height = right - left, bottom - top
    if not 0 < width * height <= 36_000_000:
        raise ValueError("画面过大，请放大局部")
    src = win32gui.GetDC(0)
    dc = bmp = old = None
    try:
        dc = _make_dc(src)
        bits = _ptr()
        header = _DibInfo(ctypes.sizeof(_DibInfo), width, -height, 1, 32)
        bmp = _dib(src, ctypes.byref(header), 0, ctypes.byref(bits), None, 0)
        if not dc or not bmp or not bits.value:
            raise RuntimeError("无法创建桌面画布")
        old = _select(dc, bmp)
        # SRCCOPY with CAPTUREBLT includes visible layered menus. Windows' own
        # exclusion policy remains in effect; no PrintWindow or hidden-window reads.
        if (
            not old
            or not _blit(dc, 0, 0, width, height, src, left, top, win32con.SRCCOPY | 0x40000000)
            or not _flush()
        ):
            raise RuntimeError("Windows 无法采集桌面")
        buffer = (ctypes.c_ubyte * (width * height * 4)).from_address(bits.value)
        image = QImage(
            memoryview(buffer), width, height, width * 4, QImage.Format.Format_RGB32
        ).copy()
        if image.isNull():
            raise RuntimeError("桌面画布为空")
        return image
    finally:
        if old:
            _select(dc, old)
        if bmp:
            _delete(bmp)
        if dc:
            _delete_dc(dc)
        win32gui.ReleaseDC(0, src)


class _Windows:
    @_physical
    def monitors(self):
        screens = [win32api.GetMonitorInfo(h) for h, dc, rect in win32api.EnumDisplayMonitors()]
        screens.sort(key=lambda s: not (s["Flags"] & win32con.MONITORINFOF_PRIMARY))
        return [
            _Item(
                "monitor",
                s["Device"],
                tuple(s["Monitor"]),
                label="主屏" if not i else f"屏幕 {i + 1}",
            )
            for i, s in enumerate(screens)
        ]

    @_physical
    def layers(self, labels=False):
        handles = []
        win32gui.EnumWindows(lambda hwnd, result: result.append(hwnd), handles)
        layers = []
        for handle in handles:
            try:
                item = _layer(handle, labels)
            except Exception:
                if win32gui.IsWindow(handle) and win32gui.IsWindowVisible(handle):
                    raise RuntimeError("无法确认遮挡情况，请稍后重试") from None
                continue
            if item:
                layers.append(item)
        return layers

    @property
    def foreground(self):
        return win32gui.GetForegroundWindow()

    @property
    @_physical
    def cursor(self):
        return win32api.GetCursorPos()

    @_physical
    def hit(self, point):
        hwnd = win32gui.WindowFromPoint(point)
        if not hwnd:
            return None
        hwnd = win32gui.GetAncestor(hwnd, win32con.GA_ROOT) or hwnd
        return "window", hwnd, win32process.GetWindowThreadProcessId(hwnd)[1]

    @_physical
    def activate(self, item):
        hwnd = item.native
        if item.iconic:
            _restore(hwnd, win32con.SW_RESTORE)
            for _ in range(12):
                if not win32gui.IsIconic(hwnd):
                    break
                time.sleep(0.02)
        if self.foreground != hwnd:
            try:
                win32gui.SetForegroundWindow(hwnd)
            except Exception:
                pass  # Windows can decline foreground activation.
            for _ in range(6):  # Activation between different input queues can be asynchronous.
                if self.foreground == hwnd:
                    break
                time.sleep(0.02)
        if self.foreground != hwnd or win32gui.IsIconic(hwnd):
            raise RuntimeError("Windows 未切换到此窗口，请在桌面中点选后重试")

    @_physical
    def grab(self, region):
        return _grab_visible(region)

    @_physical
    def move(self, point):
        win32api.SetCursorPos(point)
        if win32api.GetCursorPos() != point:
            raise RuntimeError("指针位置发生变化，已停止操作")

    @_physical
    def button(self, kind, delta=0):
        left = [win32con.MOUSEEVENTF_LEFTDOWN, win32con.MOUSEEVENTF_LEFTUP]
        flags = {
            "click": left,
            "double": left * 2,
            "right": [win32con.MOUSEEVENTF_RIGHTDOWN, win32con.MOUSEEVENTF_RIGHTUP],
            "down": left[:1],
            "up": left[1:],
            "wheel": [win32con.MOUSEEVENTF_WHEEL],
        }[kind]
        events = []
        for flag in flags:
            event = text_input.INPUT()
            event.union.mi.dwFlags = flag
            if kind == "wheel":
                event.union.mi.mouseData = int(delta * win32con.WHEEL_DELTA)
            events.append(event)
        text_input._send(events)


def _mask(image, region, boxes):
    if boxes:
        painter = QPainter(image)
        try:
            for left, top, right, bottom in boxes:
                painter.fillRect(
                    left - region[0],
                    top - region[1],
                    right - left,
                    bottom - top,
                    Qt.GlobalColor.black,
                )
        finally:
            painter.end()


def _visible_protected(layers):
    # A minimized pairing window or one behind the editor should not permanently
    # obscure the editor. Don't subtract transparent/layered foreground windows.
    covers = set()
    for index, layer in enumerate(layers):
        if not layer.blocked or layer.iconic:
            continue
        left, top, right, bottom = layer.box
        visible = QRegion(left, top, right - left, bottom - top)
        for above in layers[:index]:
            if not above.translucent and not above.iconic:
                left, top, right, bottom = above.box
                visible -= QRegion(left, top, right - left, bottom - top)
                if visible.isEmpty():
                    break
        covers.update(
            (rect.x(), rect.y(), rect.x() + rect.width(), rect.y() + rect.height())
            for rect in visible
        )
    return covers


def _encode(image, quality):
    output = QBuffer()
    if not output.open(QIODevice.OpenModeFlag.WriteOnly) or not image.save(output, "JPEG", quality):
        raise RuntimeError("无法编码实时画面")
    return bytes(output.data())


def _hit_regions(area, layers, masks):
    """Only top-level targets that can receive a gesture in the presented crop.

    Keep handles local. Comparing visible regions ignores the cursor, window
    titles, video quality and changes behind an opaque foreground window.
    """

    def region(bounds):
        x0, y0, x1, y1 = bounds
        return QRegion(x0, y0, x1 - x0, y1 - y0)

    remaining = region(area)
    for box in masks:
        remaining -= region(box)
    targets = {}
    for layer in layers:
        if remaining.isEmpty():
            break
        if layer.iconic or not _overlap(layer.box, area):
            continue
        visible = remaining.intersected(region(layer.box))
        if not visible.isEmpty():
            targets[layer.key] = (layer.box, visible)
            remaining -= visible
    return targets


class DesktopSource:
    """Capture and pointer mapping state, scoped to one paired sharing session."""

    def __init__(self):
        self._os = _Windows()
        self._closed = False
        self._known = {}
        self._selected = None
        self._drag = None
        self._frame = None
        self._epoch = 0
        self._layout = None

    @property
    def scene(self):
        """Monotonic interaction epoch within this one approved stream."""
        return self._epoch

    @property
    def dragging(self) -> bool:
        """True only between a guarded left-button down and our matching release."""
        return self._drag is not None

    def available(self):
        return not self._closed and desktop_available()

    def cursor_sample(self):
        """Small motion updates share the last verified physical coordinate space."""
        self._require()
        if not self._frame:
            return self.scene, None
        box, area, _, masks = self._frame
        pos = self._os.cursor
        if not _contains(area, pos) or any(_contains(m, pos) for m in masks):
            return self.scene, None
        left, top, right, bottom = box
        return self.scene, [(pos[0]-left)/(right-left), (pos[1]-top)/(bottom-top)]

    def _require(self):
        if not self.available():
            self._release()
            self._frame = None
            raise RuntimeError("电脑已锁定或共享已结束")

    def sources(self):
        self._require()
        items = self._os.monitors()
        apps = [w for w in self._os.layers(labels=True) if w.label and not w.blocked]
        apps.sort(key=lambda w: w.app not in _AI)
        items.extend(apps[:100])
        previous = {v.key: k for k, v in self._known.items()}
        self._known = {previous.get(item.key) or secrets.token_urlsafe(12): item for item in items}
        if self._selected is None and self._known:
            self._selected = next(iter(self._known))
        self._require()
        return [
            {"id": key, "label": item.label, "kind": item.kind} for key, item in self._known.items()
        ]

    def select(self, id):
        self._require()
        if type(id) is not str or id not in self._known:
            raise ValueError("应用已关闭或来源已过期，请刷新")
        item = self._known[id]
        choices = self._os.monitors() if item.kind == "monitor" else self._os.layers(labels=True)
        match = next((i for i in choices if i.key == item.key), None)
        if not match or match.blocked or not match.label:
            raise RuntimeError("窗口已关闭或不允许共享")
        self._release()
        if match.kind == "window":
            self._os.activate(match)
        self._selected = id
        self._frame = None

    def _scene(self):
        item = self._known.get(self._selected)
        if item is None:
            raise RuntimeError("请重新选择桌面或窗口")
        screens = self._os.monitors()
        layers = self._os.layers()
        if not screens:
            raise RuntimeError("未找到显示器")
        if item.kind == "monitor":
            for s in screens:
                if s.key == item.key:
                    return s.box, layers, _visible_protected(layers)
            raise RuntimeError("显示器已断开")
        desktop = (
            min(s.box[0] for s in screens),
            min(s.box[1] for s in screens),
            max(s.box[2] for s in screens),
            max(s.box[3] for s in screens),
        )
        covers = set()
        for layer in layers:
            if layer.key == item.key:
                box = _overlap(desktop, layer.box)
                if not box or layer.blocked or layer.iconic:
                    break
                return box, layers, covers
            if not layer.iconic:
                covers.add(layer.box)
        raise RuntimeError("窗口不可见，请切回桌面或重选应用")

    def capture(self, rect, max_width, quality, *, raw=False):
        self._require()
        if type(max_width) is not int or not 1 <= max_width <= 8192:
            raise ValueError("画面宽度不正确")
        if type(quality) is not int or not 1 <= quality <= 100:
            raise ValueError("画面质量不正确")
        box, initial, before = self._scene()
        area, normalized = _crop(box, rect)
        image = self._os.grab(area)
        new_box, layers, after = self._scene()
        masks = {clipped for b in before | after if (clipped := _overlap(area, b))}
        targets = _hit_regions(area, layers, masks)
        if box != new_box or targets != _hit_regions(area, initial, masks):
            self._frame = None
            raise DesktopFrameChanged("窗口位置发生变化，正在刷新")
        _mask(image, area, masks)
        if image.width() > max_width or image.height() > 4096:
            image = image.scaled(
                max_width,
                4096,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        x, y = self._os.cursor
        w, h = box[2] - box[0], box[3] - box[1]
        cursor = [(x - box[0]) / w, (y - box[1]) / h] if _contains(box, (x, y)) else None
        payload = {"image": image} if raw else {"jpeg": _encode(image, quality)}
        self._require()
        self._frame = (box, area, layers, masks)
        item = self._known[self._selected]
        warning = "遮挡或受保护的区域已隐藏" if masks else ""
        background = item.kind == "window" and self._os.foreground != item.native
        layout = self._selected, box, area, masks, targets, background
        if layout != self._layout:
            self._layout = layout
            self._epoch += 1
        if background:
            warning = "窗口已切到后台，请重新选择"
        return dict(
            source=self._selected,
            scene=self.scene,
            w=w,
            h=h,
            rect=normalized,
            cursor=cursor,
            warning=warning,
            **payload,
        )

    def _point(self, x, y):
        self._require()
        if self._frame is None and self._drag is None:
            raise RuntimeError("请等待画面更新")
        # Keep the physical origin at pointer-down: the captured window itself
        # may be moving. Updating the origin on every frame doubles the movement.
        original, area, old, masks = self._drag or self._frame
        box, layers, _ = self._scene()
        if self._drag is None and original != box:
            raise RuntimeError("窗口已移动，请等待刷新")
        left, top, right, bottom = original
        point = (
            min(right - 1, left + int(_unit(x) * (right - left))),
            min(bottom - 1, top + int(_unit(y) * (bottom - top))),
        )
        if not _contains(area, point) or any(_contains(m, point) for m in masks):
            raise RuntimeError("此处不可操作，请查看其他区域")
        prior = next((i.key for i in old if _contains(i.box, point)), None)
        current = next((i for i in layers if _contains(i.box, point)), None)
        hit = self._os.hit(point)
        item = self._known[self._selected]
        if (current and current.blocked) or (
            self._drag is None and ((current.key if current else None) != prior or hit != prior)
        ):
            raise RuntimeError("指针下的窗口已变化，请等待刷新")
        if item.kind == "window" and (
            (self._drag is None and hit != item.key) or self._os.foreground != item.native
        ):
            raise RuntimeError("窗口已被遮挡，已停止操作")
        return point, hit

    def pick(self, x, y):
        _, hit = self._point(x, y)
        for key, item in self._known.items():
            if item.key == hit and item.kind == "window":
                self.select(key)
                return key
        raise ValueError("请选择可见的应用窗口")

    def _release(self):
        if self._drag is not None:
            self._drag = None
            try:
                self._os.button("up")
            except Exception:
                pass  # May already be on the secure desktop.

    def pointer(self, kind, x, y, delta=0):
        if kind not in ("click", "double", "right", "down", "move", "up", "wheel"):
            raise ValueError("不支持的指针操作")
        if kind == "up" and self._drag is None:
            return
        if kind == "wheel" and (
            type(delta) not in (int, float) or not -24 <= delta <= 24 or not delta
        ):
            raise ValueError("滚动距离不正确")
        try:
            if self._drag is not None and kind not in ("up", "move"):
                raise RuntimeError("请先结束拖动")
            point, hit = self._point(x, y)
            self._os.move(point)
            if kind == "up":
                self._release()
            elif kind != "move":
                self._require()
                if self._os.hit(point) != hit or self._os.cursor != point:
                    raise RuntimeError("窗口或指针已移动，请重试")
                if kind == "down":
                    self._drag = self._frame
                self._os.button(kind, delta)
        except Exception:
            self._release()
            raise

    def close(self):
        self._closed = True
        self._release()
        self._frame = None
        self._layout = None
        self._known.clear()
