"""One bounded draft upload per authenticated connection, never persisted to disk."""
import re
import time
from collections import deque

_MIB = 1024 * 1024
_ID = re.compile(r"[a-zA-Z0-9_-]{1,64}")


def _check(condition):
    if not condition:
        raise ValueError("图文数据不完整或超过限制，请检查草稿")


class ComposerInbox:
    def __init__(self):
        self.recent = deque(maxlen=256)
        self.pending = None
        self.busy = False
        self.operation = None

    def receive(self, frame):
        try:
            return self._receive(frame)
        except ValueError:
            self.pending = None
            raise

    def _receive(self, f):
        action = f.get("action")
        if action in ("status", "release"):
            return {"action": action}
        if action == "cancel":
            self.pending = None
            return {"action": action, "target": f.get("target")}
        target = f.get("target")
        if action in ("preview", "snip", "start"):
            _check(isinstance(target, str) and 0 < len(target) <= 128)
        if action in ("preview", "start"):
            text, live = f.get("text"), f.get("live")
            _check(isinstance(text, str) and len(text) <= 12000 and "\0" not in text)
            _check(type(live) is bool)
            if action == "preview":
                return dict(action=action, text=text, live=live, target=target)
        key = f.get("id")
        _check(isinstance(key, str) and _ID.fullmatch(key))
        if action == "cancel_snip":
            # The original snip callback owns busy. A later cancel cannot
            # release another capture or interfere with a draft upload.
            return dict(action=action, id=key)
        if self.busy:
            raise ValueError("上一条输入还在处理中")
        if action in ("snip", "start"):
            _check(key not in self.recent)
            self.recent.append(key)
            self.pending = None
            if action == "snip":
                return dict(action="snip", target=target, id=key)
            sizes = f.get("sizes")
            _check(isinstance(sizes, list) and len(sizes) <= 4)
            _check(all(type(n) is int and 0 < n <= 6 * _MIB for n in sizes))
            _check(sum(sizes) <= 16 * _MIB and type(f.get("submit")) is bool)
            _check(sizes or text or f["submit"])
            msg = dict(action="deliver", id=key, text=text, live=live,
                       target=target, submit=f["submit"], images=[])
            self.pending = (time.monotonic() + 75, msg, sizes, bytearray())
            return None

        _check(self.pending is not None)
        deadline, msg, sizes, buffer = self.pending
        _check(time.monotonic() < deadline and msg["id"] == key)
        i = len(msg["images"])
        if action == "finish":
            _check(i == len(sizes) and not buffer)
            self.pending = None
            return msg
        _check(action == "part" and i < len(sizes))
        _check(f.get("index") == i and f.get("offset") == len(buffer))
        chunk = f.get("chunk")
        _check(isinstance(chunk, bytes) and 0 < len(chunk) <= 256 * 1024)
        _check(len(buffer) + len(chunk) <= sizes[i])
        buffer.extend(chunk)
        if len(buffer) == sizes[i]:
            msg["images"].append(bytes(buffer))
            buffer.clear()
        return None
