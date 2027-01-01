"""The video endpoint is a subordinate of a live desktop grant, never a second login."""

import asyncio
import base64
import json
import struct
from types import SimpleNamespace as Obj

import pytest
from conftest import isolated_async
from PySide6.QtGui import QImage
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.exceptions import InvalidTag
import av

from phonemic.server.native_video import (
    NativePipe,
    VideoEncoder,
    pack_record,
    RECORD_LIMIT,
)


def sample(x=0, w=640, h=360):
    image = QImage(w, h, QImage.Format.Format_RGB32)
    image.fill(0xFF124AB0 + x)
    return image


def unpack(key, data):
    magic, length, seq = struct.unpack(">4sIQ", data[:16])
    assert magic == b"PMV1"
    assert length == len(data) - 16 and length <= RECORD_LIMIT
    plain = AESGCM(key).decrypt(magic + data[8:16], data[16:], data[:16])
    size = int.from_bytes(plain[:4], "big")
    return seq, json.loads(plain[4 : 4 + size]), plain[4 + size :]


def test_record_payload_and_authenticated_header():
    key = AESGCM.generate_key(bit_length=256)
    data = pack_record(key, 133, {"source": "app", "scene": 3}, b"frame")
    assert unpack(key, data) == (133, {"source": "app", "scene": 3}, b"frame")
    with pytest.raises(InvalidTag):
        unpack(key, data[:15] + b"\x29" + data[16:])


def test_instant_encoder_fallback_native_and_idle_text():
    enc = VideoEncoder(candidates=("not-an-encoder", "libx264"))
    first = sample()
    meta, data = enc.encode(first, "auto", 1.0, False)
    assert (
        meta["format"] == "h264"
        and meta["key"]
        and data.startswith(b"\x00\x00\x00\x01")
    )
    decoder = av.CodecContext.create("h264", "r")
    decoder.thread_count = 1
    frames = decoder.decode(av.Packet(data))
    assert frames and frames[0].width == 640
    assert enc.encode(first, "auto", 1.1, False)[0]["format"] == "same"
    meta, data = enc.encode(first, "auto", 1.5, False)
    assert (
        meta["format"] == "png"
        and QImage.fromData(data).convertToFormat(first.format()) == first
    )
    assert enc.encode(first, "auto", 1.8, False)[0]["format"] == "same"
    assert enc.encode(sample(1), "auto", 2.0, False)[0]["format"] == "h264"
    forced, still = enc.encode(sample(2), "smooth", 2.1, True)
    assert forced["format"] == "png" and still.startswith(b"\x89PNG")
    changed, _ = enc.encode(sample(w=512, h=320), "smooth", 2.2, False)
    assert changed["key"] and changed["vw"] == 512 and changed["vh"] == 320


@isolated_async
async def test_ticket_and_stream_bind_both_socket_ends_and_current_grant():
    gate = Obj(granted=True)
    p = NativePipe("192.168.1.2", "192.168.1.5", lambda: gate.granted)
    descriptor = p.offer()
    ticket = descriptor["ticket"]

    def claim(host="192.168.1.2", peer="192.168.1.5", token=ticket):
        return p.claim(host, peer, token)

    assert not claim(host="192.168.1.4")
    assert not claim(peer="10.0.0.1")
    assert not claim(token="wrong")
    assert claim() and not claim()
    it = p.records()
    assert await p.submit(sample(), {"source": "A", "seq": 5, "scene": 1}, "auto")
    n, meta, content = unpack(base64.b64decode(descriptor["key"]), await anext(it))
    assert n == 1 and meta["seq"] == 5 and content
    gate.granted = False
    assert not await p.submit(sample(12), {"source": "A", "seq": 6, "scene": 1}, "auto")
    with pytest.raises(StopAsyncIteration):
        await asyncio.wait_for(anext(it), timeout=2)
    p.close()


@isolated_async
async def test_stop_discards_queued_frames():
    p = NativePipe("192.168.1.2", "192.168.1.5", lambda: True)
    assert p.claim("192.168.1.2", "192.168.1.5", p.offer()["ticket"])
    assert await p.submit(sample(), {"source": "A", "seq": 1, "scene": 1}, "auto")
    p.close()
    with pytest.raises(StopAsyncIteration):
        await asyncio.wait_for(anext(p.records()), timeout=1)


@isolated_async
async def test_lane_is_granted_only_after_approval_and_ack_is_bounded():
    from test_desktop_link import setup_link, until

    t = setup_link()
    old = t.source.capture

    def capture(*a, **kw):
        frame = old(*a, **kw)
        if kw.get("raw"):
            frame.pop("jpeg")
            frame["image"] = sample()
        return frame

    t.source.capture = capture
    await t.link.handle(dict(action="start", native=True))
    assert not any("ticket" in f for f in t.frames)
    t.events[-1][1]["decide"](True)
    await until(lambda: any("ticket" in f for f in t.frames))
    offer = next(f for f in t.frames if "ticket" in f)
    lane = t.link.native
    assert lane.claim(t.link.host, t.link.peer, offer["ticket"])
    it = lane.records()
    await until(lambda: lane.congested)
    _, meta, data = unpack(base64.b64decode(offer["key"]), await anext(it))
    assert meta["format"] == "h264" and data
    await t.link.handle(dict(action="ack", seq=meta["seq"], native=lane.id))
    assert lane.rtt > 0
    await t.link.handle(dict(action="native", id=lane.id, op="failed"))
    assert lane.closed
    await until(lambda: any(f.get("jpeg") for f in t.frames))
    t.link.close()
    await it.aclose()


@isolated_async
async def test_unauthorized_http_has_no_body():
    from starlette.requests import Request
    from phonemic.server import api

    req = Request(
        dict(type="http", method="GET", path="/api/desktop-video", headers=[])
    )
    resp = await api.desktop_video(req)
    assert resp.status_code == 404 and not resp.body
