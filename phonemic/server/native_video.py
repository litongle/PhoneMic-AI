"""PhoneMic video v1. One encrypted, one-use, downstream-only HTTP stream.

The paired signalling channel delivers a fresh ticket and a separate per-stream
AES-GCM key. A packet is PMV1 | ciphertext length (u32) | counter (u64) | ciphertext.
All integers are big endian. The header is authenticated. The encrypted body is
a u32 metadata length, UTF-8 JSON, then an Annex B access unit, PNG, or no pixels.
"""

from __future__ import annotations

import asyncio
import base64
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction
import hmac
import json
import logging
import secrets
import struct
import time

from PySide6.QtCore import QBuffer, QIODevice, Qt
from PySide6.QtGui import QImage
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

log = logging.getLogger(__name__)
RECORD_LIMIT = 12 * 1024 * 1024
VIDEO_PATH = "/api/desktop-video"
# Maximum source edge, target Hz, bit rate. Respect the phone's advertised decode limits.
PRESETS = {
    "auto": (1920, 30, 14_000_000),
    "smooth": (1920, 45, 18_000_000),
    "hd": (2560, 25, 22_000_000),
    "save": (1152, 18, 4_000_000),
}
_ENCODERS = ("h264_nvenc", "h264_qsv", "libx264")
_LABELS = {"h264_nvenc": "NVENC", "h264_qsv": "Quick Sync", "libx264": "x264"}


def pack_record(key: bytes, counter: int, meta: dict, payload: bytes) -> bytes:
    encoded = json.dumps(
        meta, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    ).encode()
    size = 4 + len(encoded) + len(payload) + 16
    if size > RECORD_LIMIT or len(encoded) > 8192:
        raise ValueError("Video frame exceeds limit")
    header = struct.pack(">4sIQ", b"PMV1", size, counter)
    plaintext = struct.pack(">I", len(encoded)) + encoded + payload
    return header + AESGCM(key).encrypt(header[:4] + header[8:], plaintext, header)


def png(image):
    output = QBuffer()
    if not output.open(QIODevice.OpenModeFlag.WriteOnly) or not image.save(
        output, "PNG", 85
    ):
        raise ValueError("PNG encoding failed")
    return bytes(output.data())


class VideoEncoder:
    """Per-share low-delay encoder. Keep one codec context and one reference image."""

    def __init__(self, candidates=_ENCODERS, max_size=(2560, 1440)):
        self.candidates = list(candidates)
        self.max_size = max_size
        self.previous = self.context = self.config = None
        self.changed_at = 0.0
        self.sharp = False
        self.count = 0

    def _configure(self, name, w, h, quality):
        import av

        _, fps, rate = PRESETS[quality]
        enc = av.CodecContext.create(name, "w")
        enc.width, enc.height = w, h
        enc.pix_fmt = "yuv420p" if name == "libx264" else "nv12"
        enc.time_base, enc.framerate = Fraction(1, fps), Fraction(fps)
        enc.max_b_frames = 0
        enc.gop_size = fps * 3
        enc.bit_rate = rate
        if name == "h264_nvenc":
            enc.options = {
                "delay": "0",
                "zerolatency": "1",
                "preset": "p3",
                "tune": "ull",
                "profile": "main",
                "rc": "cbr",
                "rc-lookahead": "0",
                "forced-idr": "1",
            }
        elif name == "h264_qsv":
            enc.options = {
                "async_depth": "1",
                "preset": "veryfast",
                "look_ahead": "0",
                "forced_idr": "1",
            }
        else:
            enc.options = {
                "preset": "ultrafast",
                "tune": "zerolatency",
                "crf": "20" if quality == "save" else "16",
            }
        enc.open()
        self.count = 0
        self.context = enc

    def _avc(self, image, quality):
        from phonemic.server.desktop_rtc import _frame

        while self.candidates:
            name = self.candidates[0]
            try:
                if self.context is None:
                    self._configure(name, *self.config[:2], quality)
                frame = _frame(image).reformat(format=self.context.pix_fmt)
                frame.pts = self.count
                packets = self.context.encode(frame)
                if len(packets) != 1 or (not self.count and not packets[0].is_keyframe):
                    raise RuntimeError("Encoder buffered a frame")
                self.count += 1
                packet = packets[0]
                return {
                    "format": "h264",
                    "encoder": _LABELS[name],
                    "key": packet.is_keyframe,
                }, bytes(packet)
            except Exception as exc:
                log.info("Video encoder unavailable (%s, %s)", name, type(exc).__name__)
                self.context = None
                self.candidates.pop(0)
        raise RuntimeError("No low-latency H.264 encoder")

    def encode(self, image, quality, now, snapshot):
        # At rest transmit a pixel-exact frame once, including fine colored text.
        # Cursor updates on a static desktop require only metadata.
        new_pixels = image != self.previous
        if new_pixels:
            self.previous, self.changed_at, self.sharp = image, now, False
        if snapshot or (
            not self.sharp
            and quality in ("auto", "hd")
            and now - self.changed_at >= 0.22
        ):
            self.sharp = True
            data = png(image)
            if len(data) <= RECORD_LIMIT - 9000:
                return {
                    "format": "png",
                    "vw": image.width(),
                    "vh": image.height(),
                }, data
        if not new_pixels and not snapshot:
            return {"format": "same"}, b""
        maxw, maxh = self.max_size
        if image.width() > maxw or image.height() > maxh:
            image = image.scaled(
                maxw, maxh, Qt.KeepAspectRatio, Qt.SmoothTransformation
            )
        w, h = image.width() & ~1, image.height() & ~1
        if w < 48 or h < 48:
            return {"format": "png", "vw": image.width(), "vh": image.height()}, png(
                image
            )
        if self.config != (w, h, quality):
            self.context = None
            self.config = w, h, quality
        meta, packet = self._avc(image, quality)
        return meta | dict(vw=w, vh=h), packet

    def close(self):
        self.previous = self.context = self.config = None


class NativePipe:
    """Bounded, session-owned native lane. Congestion drops input *before* encoding."""

    def __init__(self, host, peer, valid, max_size=(1920, 1080)):
        self.host, self.peer, self.valid = host, peer, valid
        self.id = secrets.token_hex(12)
        self._ticket = secrets.token_urlsafe(32)
        self._key = AESGCM.generate_key(bit_length=256)
        self._records = asyncio.Queue(maxsize=2)
        self._encoder = VideoEncoder(max_size=max_size)
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="pm-avc")
        self._counter = 0
        self._unacked = {}
        self._issued = time.monotonic()
        self._bound = None
        self._last = None
        self.closed = False
        self.rtt = 0
        self.snapshot = False
        self._scene = None

    def offer(self):
        return dict(
            type="desktop_native",
            action="offer",
            id=self.id,
            ticket=self._ticket,
            key=base64.b64encode(self._key).decode(),
        )

    @property
    def connected(self):
        return self._bound is not None and not self.closed

    @property
    def congested(self):
        return self._records.full() or len(self._unacked) >= 3

    @property
    def expired(self):
        if self.closed:
            return True
        now = time.monotonic()
        if self._bound is None:
            return now - self._issued > 4
        if self._unacked:
            return now - next(iter(self._unacked.values())) > (3 if self._last else 6)
        return False

    def claim(self, host, peer, ticket):
        if (
            self.connected
            or self.expired
            or not self.valid()
            or not self._ticket
            or host != self.host
            or peer != self.peer
            or not isinstance(ticket, str)
            or not ticket.isascii()
            or not hmac.compare_digest(self._ticket, ticket)
        ):
            return False
        self._ticket = None
        self._bound = time.monotonic()
        return True

    def ack(self, seq):
        if type(seq) is not int or seq not in self._unacked:
            return
        self._last = time.monotonic()
        self.rtt = max(1, round((self._last - self._unacked[seq]) * 1000))
        for n in tuple(self._unacked):
            if n <= seq:
                self._unacked.pop(n)

    def _record(self, image, meta, quality, counter, snapshot):
        if self.closed:
            return None
        start = time.monotonic()
        scene = (meta["source"], tuple(meta.get("rect", ())), quality)
        if scene != self._scene:
            self._encoder.close()
            self._scene = scene
        info, data = self._encoder.encode(image, quality, start, snapshot)
        if snapshot and info["format"] == "png":
            info["snapshot"] = True
        info.update(meta)
        info["encodeMs"] = round((time.monotonic() - start) * 1000, 1)
        return pack_record(self._key, counter, info, data)

    async def submit(self, image: QImage, meta, quality):
        if not self.connected or not self.valid() or self.congested:
            return False
        self._counter += 1
        snapshot, self.snapshot = self.snapshot, False
        loop = asyncio.get_running_loop()
        data = await loop.run_in_executor(
            self._pool, self._record, image, meta, quality, self._counter, snapshot
        )
        if data is None or not self.connected or not self.valid():
            return False
        self._unacked[meta["seq"]] = time.monotonic()
        self._records.put_nowait(data)
        return True

    async def records(self):
        try:
            while self.connected and self.valid():
                data = await self._records.get()
                if data is None or not self.valid() or self.closed:
                    break
                yield data
        finally:
            self.close()

    def close(self):
        if self.closed:
            return
        self.closed = True
        self._ticket = None
        self._unacked.clear()
        while not self._records.empty():
            self._records.get_nowait()
        self._records.put_nowait(None)
        self._pool.submit(self._encoder.close)
        self._pool.shutdown(wait=False)
