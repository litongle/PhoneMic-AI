"""Qt controller for the paired mobile input page. Deliberately no voice commands."""
import logging
import time
import unicodedata

from PySide6.QtCore import QTimer

from phonemic.gui import ai_input
from phonemic.gui.direct_input import DirectInputController, IDLE

logger = logging.getLogger(__name__)


def _line(text):
    # Avoid key presses like Return/Tab and backspacing part of a combined glyph.
    return len(text) <= 1000 and all(
        c.isprintable() and ord(c) < 65536
        and not unicodedata.category(c).startswith("M") for c in text)


def _clipboard_stamp():
    import win32clipboard
    return win32clipboard.GetClipboardSequenceNumber()


def _owned_by_snipping_tool():
    import psutil
    import win32clipboard
    import win32process
    owner = win32clipboard.GetClipboardOwner()
    if not owner or not any(win32clipboard.IsClipboardFormatAvailable(k) for k in (2, 8, 17)):
        return False
    pid = win32process.GetWindowThreadProcessId(owner)[1]
    return psutil.Process(pid).name().casefold().removesuffix(".exe") in ai_input.SNIP_APPS


def _snip_overlay():
    """Identify the foreground screenshot tool without relying on its caption."""
    try:
        # The Snipping Tool can own the foreground with no focused child.
        # All normal input still requires a real focus handle.
        window = ai_input._probe(allow_unfocused=True)
        if window and window.name.casefold().removesuffix(".exe") in ai_input.SNIP_APPS:
            return window.hwnd, window.pid
    except Exception:
        pass  # Window disappeared or Windows denied access. Never press Escape blindly.
    return None


def _dismiss_snip():
    overlay = _snip_overlay()
    if overlay and overlay == _snip_overlay():
        try:
            ai_input._shortcut(0x1B)
            return True
        except Exception:
            pass
    return False


def _snip(target, active, done):
    """Only paste a fresh Windows capture locally. Never read pixels into the phone."""
    initial = _clipboard_stamp()
    if not ai_input.trigger_snip(target):
        return done(False, "无法启动系统截图，请确认目标窗口")
    end = time.monotonic() + 32
    captured_at = None
    saw_overlay = False
    returned_at = None

    def check():
        nonlocal captured_at, saw_overlay, returned_at
        if not active():
            return
        try:
            now = time.monotonic()
            if now >= end:
                _dismiss_snip()
                return done(False, "截图等待已结束", cancelled=True)
            if captured_at is not None and now - captured_at > 2:
                return done(False, "截图已取消或未回到原窗口，请在电脑核对")
            stamp = _clipboard_stamp()
            if stamp != initial:
                if not _owned_by_snipping_tool():
                    return done(False, "无法确认截图来源，请在电脑手动粘贴")
                if captured_at is None:
                    captured_at = now
                if now - captured_at > 0.25 and ai_input.target_info()["token"] == target:
                    if stamp != _clipboard_stamp() or not active():
                        return done(False, "剪贴板已变化，已停止")
                    ai_input._shortcut(0x11, ord("V"))
                    return done(True, "已粘贴截图，请在电脑确认附件")
            elif _snip_overlay():
                saw_overlay = True
                returned_at = None
            elif saw_overlay:
                # On Windows the overlay can close just before the image lands.
                if returned_at is None:
                    returned_at = now
                if now - returned_at >= 0.6:
                    return done(False, "已在电脑取消截图", cancelled=True)
        except Exception:
            return done(False, "无法粘贴截图，请在电脑核对")
        QTimer.singleShot(120, check)

    QTimer.singleShot(80, check)


class DesktopComposer:
    def __init__(self, hud, corrector):
        self.hud = hud
        self.corrector = corrector
        self.live = DirectInputController()
        self.anchor = None
        self.failed = False
        self.generation = 0
        self.busy = False
        self._capture = None

    def reset(self):
        """On disconnect or session replacement never erase already typed characters."""
        self.generation += 1
        self.busy = False
        self._capture = None
        self._clear()

    def _clear(self):
        self.live.reset()
        self.anchor = None
        self.failed = False
        self.hud.on_preview_text("")

    def handle(self, payload):
        msg, connected, reply = payload
        generation = self.generation

        def active():
            return self.generation == generation and connected()

        if not active():
            return
        action = msg["action"]
        if action == "cancel_snip":
            if self._capture and self._capture[0] == msg["id"]:
                self._capture[1]()
            return
        if action == "release":
            # The caller observed a new destination. Forget the old cursor
            # without trying to erase text in a different tab or conversation.
            if not self.busy:
                self._clear()
            return
        info = ai_input.target_info()
        if action == "status":
            if self.anchor and info["token"] != self.anchor:
                self.failed = True
            reply({"type": "compose_target", **info})
            return
        if action == "cancel":
            # If the user switched away, leave existing text at the original cursor.
            if not self.failed and msg["target"] == self.anchor == info["token"]:
                self.live.discard()
            self._clear()
            return

        def done(ok, message, **extra):
            if active():
                if action == "snip":
                    self._capture = None
                if action != "preview":
                    self.busy = False
                reply(dict(type="compose_result", id=msg.get("id", "preview"),
                           ok=ok, message=message, **extra))

        target = msg["target"]
        if self.busy:
            return reply(dict(type="compose_result", id=msg.get("id", "preview"),
                              ok=False, message="请等待前一条输入完成"))
        if info["blocked"] or target != info["token"] or self.failed or (
                self.anchor and self.anchor != target):
            self._clear()
            return done(False, info["blocked"] or "目标已改变，请先核对已输入的内容")
        try:
            if action == "snip":
                if self.live.dirty:
                    return done(False, "先结束实时输入，再截图")
                self.busy = True
                self.hud.on_preview_text("")

                def cancel():
                    dismissed = _dismiss_snip()
                    done(False, "截图已取消" if dismissed else
                         "已停止等待。若电脑仍在截图，请按 Esc", cancelled=True)

                # A timer from a cancelled request must never paste a later
                # capture or release busy on the next request.
                capture = self._capture = (msg["id"], cancel)
                return _snip(target, lambda: self._capture is capture and active(), done)
            text = msg["text"]
            if action == "preview":
                if msg["live"] and _line(text):
                    self.hud.on_preview_text("")
                    if text or self.live.state != IDLE:
                        self.anchor = target
                        if not self.live.update(text):
                            raise RuntimeError("live input interrupted")
                else:
                    if not self.live.discard():
                        raise RuntimeError("live preview could not be removed")
                    self.anchor = None
                    self.hud.on_preview_text(text)
                return

            self.busy = True
            text, _ = self.corrector.correct(text)
            self.hud.on_preview_text("")
            if self.live.state != IDLE:
                if msg["live"] and _line(text):
                    # Finish in place, including last-moment IME changes. Never paste twice.
                    if not self.live.update(text):
                        raise RuntimeError("live commit interrupted")
                    self.live.reset()
                    text = ""
                elif not self.live.discard():
                    raise RuntimeError("preview changed")
                self.anchor = None

            if not (text or msg["images"] or msg["submit"]):
                return done(True, "已完成实时输入")
            ai_input.deliver(target, text, msg["images"], msg["submit"], active, done)
        except Exception as exc:
            logger.warning("Composer operation interrupted (%s)", type(exc).__name__)
            self._clear()
            done(False, "输入已中断，草稿已保留，请先核对电脑上的内容")
