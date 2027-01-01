"""Windows opt-in device grants. Every active capture retains a visible stop control."""

import math
import os
import sys
from collections.abc import Callable
from ipaddress import IPv4Address
from time import monotonic as _now

from PySide6.QtCore import QTimer, Qt, Signal
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
    QMessageBox,
)
from phonemic.server.desktop_trust import Device, TrustBook
from phonemic.utils.paths import get_config_dir

if sys.platform == "win32":
    import win32gui
    import win32process


def _desktop_ready() -> bool:
    if sys.platform != "win32" or QApplication.platformName() != "windows":
        return False
    try:
        from phonemic.gui.desktop_source import desktop_available

        return desktop_available()
    except Exception:
        return False


def _foreground():
    try:
        hwnd = win32gui.GetForegroundWindow()
        if hwnd:
            return hwnd, win32process.GetWindowThreadProcessId(hwnd)[1]
    except Exception:
        pass
    return None


def _restore(previous):
    """Let Windows decide whether restoration is allowed. Never steal another app's focus."""
    if not previous:
        return
    try:
        current = _foreground()
        hwnd, pid = previous
        if current and current[1] != os.getpid():
            return
        if (
            win32gui.IsWindowVisible(hwnd)
            and not win32gui.IsIconic(hwnd)
            and win32process.GetWindowThreadProcessId(hwnd)[1] == pid
        ):
            win32gui.SetForegroundWindow(hwnd)
    except Exception:
        pass


class _Approval(QDialog):
    def __init__(self, peer: str, device: Device | None = None):
        super().__init__(
            None,
            Qt.Dialog
            | Qt.WindowStaysOnTopHint
            | Qt.WindowTitleHint
            | Qt.WindowCloseButtonHint,
        )
        self.setAttribute(Qt.WA_QuitOnClose, False)
        self.setWindowTitle("PhoneMic AI · 桌面共享")
        self.setStyleSheet("""
            QDialog { background: #f8f9fc }
            QLabel { color: #172335; font-size: 14px }
            QLabel#title { font-size: 20px; font-weight: bold }
            QLabel#address { color: #174ec4; font-size: 21px; font-weight: bold }
            QLabel#expiry { color: #535f73; font-size: 13px }
            QPushButton { background: #ffffff; color: #1b293b; font-size: 14px;
                          border: 1px solid #c6cedb; border-radius: 8px; min-height: 38px }
            QPushButton:hover { background: #edf1fb }
            QPushButton:focus { border: 2px solid #3457a2 }
            QPushButton#allowShare { background: #2153dc; color: white; border: 0 }
            QPushButton#allowShare:hover { background: #1844b9 }
            QPushButton#allowShare:focus { border: 2px solid #0b276d }
        """)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 22)
        layout.setSpacing(12)
        title = QLabel("允许手机查看并操作桌面？")
        title.setObjectName("title")
        layout.addWidget(title)
        address = QLabel(peer)
        address.setTextFormat(Qt.PlainText)
        address.setObjectName("address")
        layout.addWidget(address)
        detail = QLabel(
            "这台已配对的手机将看到桌面及通知，并可以操作鼠标、切换窗口。"
            + (
                "请核对手机上的设备码。记住后，手机可在局域网内直接发起共享。"
                if device
                else "请确认是你发起的请求。仅安装新版安卓端可记住设备。"
            )
        )
        detail.setWordWrap(True)
        detail.setFixedWidth(342)
        layout.addWidget(detail)
        self.remember = False
        if device:
            code = QLabel("设备码    " + device.code)
            code.setStyleSheet(
                "color:#194bc0; background:#eaf1ff; padding:10px; border-radius:8px; font-weight:600"
            )
            layout.addWidget(code)
        self.expiry = QLabel()
        self.expiry.setObjectName("expiry")
        layout.addWidget(self.expiry)
        row = QHBoxLayout()
        row.setSpacing(10)
        deny = QPushButton("拒绝")
        deny.setObjectName("denyShare")
        deny.setDefault(True)
        deny.clicked.connect(self.reject)
        allow = QPushButton("仅允许本次")
        allow.setObjectName("allowShare")
        allow.setAutoDefault(False)
        allow.clicked.connect(self.accept)
        row.addWidget(deny)
        row.addWidget(allow)
        layout.addLayout(row)
        if device:
            remember = QPushButton("允许并记住这台手机")
            remember.setObjectName("rememberShare")
            remember.setAutoDefault(False)
            remember.setStyleSheet(
                "background:#2153dc;color:white;border:0;font-weight:bold;"
            )

            def persistent():
                self.remember = True
                self.accept()

            remember.clicked.connect(persistent)
            layout.addWidget(remember)
            hint = QLabel("可在「程序 → 已记住的手机」中撤销。")
            hint.setStyleSheet("color:#535f73; font-size:12px")
            layout.addWidget(hint)
        deny.setFocus()


class _Indicator(QWidget):
    ended = Signal()

    def __init__(self):
        super().__init__(
            None,
            Qt.Tool
            | Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.WindowDoesNotAcceptFocus,
        )
        self.setAttribute(Qt.WA_QuitOnClose, False)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setWindowTitle("PhoneMic AI · 桌面共享中")
        self.setCursor(Qt.OpenHandCursor)
        self._offset = None
        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        panel = QFrame()
        panel.setObjectName("banner")
        outer.addWidget(panel)
        layout = QHBoxLayout(panel)
        layout.setContentsMargins(12, 5, 5, 5)
        layout.setSpacing(9)
        dot = QLabel()
        dot.setObjectName("dot")
        dot.setFixedSize(8, 8)
        layout.addWidget(dot)
        layout.addWidget(QLabel("桌面共享中"))
        stop = QPushButton("停止")
        stop.setObjectName("stopShare")
        stop.setAccessibleName("停止桌面共享")
        stop.setCursor(Qt.PointingHandCursor)
        stop.setFocusPolicy(Qt.NoFocus)
        stop.clicked.connect(self.close)
        layout.addWidget(stop)
        panel.setStyleSheet("""
            #banner { background: #192438; border: 1px solid #606b80; border-radius: 12px }
            QLabel { color: #ffffff; font-size: 13px; font-weight: bold }
            #dot { background: #ff7268; border-radius: 4px }
            QPushButton { color: white; background: #c72b39; border: 0;
                          font-size: 13px; min-width: 55px; min-height: 30px; border-radius: 8px }
            QPushButton:hover { background: #e03945 }
        """)
        self.setFixedSize(self.sizeHint())

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._offset = event.globalPosition().toPoint() - self.pos()
            self.setCursor(Qt.ClosedHandCursor)

    def mouseMoveEvent(self, event):
        if self._offset is None or not event.buttons() & Qt.LeftButton:
            return
        pos = event.globalPosition().toPoint()
        area = (QApplication.screenAt(pos) or self.screen()).availableGeometry()
        corner = pos - self._offset
        self.move(
            max(area.left(), min(corner.x(), area.right() - self.width() + 1)),
            max(area.top(), min(corner.y(), area.bottom() - self.height() + 1)),
        )

    def mouseReleaseEvent(self, event):
        self._offset = None
        self.setCursor(Qt.OpenHandCursor)

    def hideEvent(self, event):
        super().hideEvent(event)
        self.ended.emit()


class SharePrompt:
    """Use on the Qt GUI thread. reset() silently invalidates every old callback."""

    def __init__(self, parent: QWidget, *, trust=None):
        # Top-level controls stay visible even when the dashboard is hidden in the tray.
        self.parent = parent
        self.dialog = None
        self.indicator = None
        self.trust = trust or TrustBook(get_config_dir() / "desktop-trust.json")
        self._device = None
        self._timer = QTimer()
        self._timer.setInterval(500)
        self._timer.timeout.connect(self._check)

    @property
    def pending(self) -> bool:
        return self.dialog is not None

    @property
    def active(self) -> bool:
        return self.indicator is not None

    def bind_menu(self, menu):
        def refresh():
            menu.clear()
            entries = self.trust.entries()
            if not entries:
                menu.addAction("尚未记住手机").setEnabled(False)
            for digest, date in entries.items():
                label = f"撤销  {Device(digest).code}  ·  {date[:10]}"
                action = menu.addAction(label)
                action.triggered.connect(lambda _, key=digest: self.forget(key))

        menu.aboutToShow.connect(refresh)

    def forget(self, device_id):
        if self._device and self._device.id == device_id and self.active:
            self.indicator.close()
        try:
            self.trust.forget(device_id)
        except OSError:
            QMessageBox.warning(
                self.parent, "未能保存更改", "请检查本机配置目录的写入权限，重试撤销。"
            )

    def _show_indicator(self, decide, stop, device, screen):
        indicator = self.indicator = _Indicator()
        self._device = device

        def ended():
            if self.indicator is indicator:
                self.reset()
                stop()

        indicator.ended.connect(ended)
        rect = screen.availableGeometry()
        indicator.move(rect.center().x() - indicator.width() // 2, rect.top() + 8)
        indicator.show()
        self._timer.start()
        if device:
            indicator.setToolTip("已记住的手机 · " + device.code)
            decide(True, True)
        else:
            decide(True)

    def request(
        self,
        peer: str,
        decide: Callable,
        stop: Callable[[], None],
        *,
        device: Device | None = None,
        active=lambda: True,
    ):
        try:
            address = str(IPv4Address(peer))
        except ValueError:
            return decide(False)
        if self.pending or self.active or not active() or not _desktop_ready():
            return decide(False)
        if device and self.trust.contains(device):
            return self._show_indicator(decide, stop, device, self.parent.screen())
        previous = _foreground()
        self._deadline = _now() + 30
        dialog = self.dialog = _Approval(address, device)

        def resolve(result):
            if self.dialog is not dialog:
                return
            self.dialog = None
            dialog.deleteLater()
            if (
                result != QDialog.Accepted
                or _now() >= self._deadline
                or not active()
                or not _desktop_ready()
            ):
                self._timer.stop()
                return decide(False)
            remembered = None
            if device and dialog.remember:
                try:
                    self.trust.remember(device)
                except OSError:
                    self._timer.stop()
                    decide(False)
                    QMessageBox.warning(
                        self.parent,
                        "记住手机失败",
                        "请检查配置目录权限，再次发起请求。",
                    )
                    return
                remembered = device
            _restore(previous)
            self._show_indicator(decide, stop, remembered, dialog.screen())

        dialog.finished.connect(resolve)
        dialog.expiry.setText("本次请求将在 30 秒后自动拒绝")
        dialog.setFixedSize(dialog.sizeHint())
        rect = self.parent.screen().availableGeometry()
        dialog.move(rect.center() - dialog.rect().center())
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()
        self._timer.start()

    def _check(self):
        if self.dialog is not None:
            remaining = math.ceil(self._deadline - _now())
            if remaining <= 0 or not _desktop_ready():
                self.dialog.reject()
            else:
                self.dialog.expiry.setText(f"本次请求将在 {remaining} 秒后自动拒绝")
        elif self.indicator is not None and not _desktop_ready():
            self.indicator.close()

    def reset(self):
        self._timer.stop()
        self._device = None
        dialog, indicator = self.dialog, self.indicator
        self.dialog = self.indicator = None
        for widget in (dialog, indicator):
            if widget is not None:
                widget.hide()
                widget.deleteLater()
