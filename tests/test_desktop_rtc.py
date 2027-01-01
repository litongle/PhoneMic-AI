"""Loopback only. Both endpoints use synthetic frames and no ICE servers."""
import asyncio
import re
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from conftest import isolated_async
pytest.importorskip("aiortc")
from aiortc import RTCConfiguration, RTCPeerConnection, RTCSessionDescription
from PySide6.QtGui import QImage

from phonemic.server import desktop_rtc as rtc

LOCAL = "127.0.0.1"


def _image(width=161, height=91):
    image = QImage(width, height, QImage.Format_RGB32)
    image.fill(0xff132ad6)
    return image


@isolated_async
async def test_one_slot_sender_drops_obsolete_frames():
    track = rtc._LatestTrack(lambda: True)
    track.put(_image(100, 108))
    track.put(_image(114, 120))
    frame = await track.recv()
    assert (frame.width, frame.height) == (114, 120)
    assert bytes(frame.planes[0])[:4] == b"\xd6\x2a\x13\xff"
    track.stop()


@isolated_async
async def test_loopback_receive_only_and_invalidate():
    sent = asyncio.Queue()
    active = True
    video = rtc.MediaSession(LOCAL, LOCAL, sent.put, lambda: active)
    client = RTCPeerConnection(RTCConfiguration(iceServers=[]))
    try:
        async with asyncio.timeout(10):
            offer = await sent.get()
            assert offer["action"] == "offer" and offer["id"] == video.id
            assert "m=audio" not in offer["sdp"] and "a=sendonly" in offer["sdp"]
            assert re.findall(r"^a=candidate:.*? (\S+) \d+ typ", offer["sdp"], re.M) == [LOCAL]
            await client.setRemoteDescription(RTCSessionDescription(offer["sdp"], "offer"))
            transport = client.getTransceivers()[0].sender.transport.transport
            rtc._bind_local(transport, LOCAL, LOCAL)
            await client.setLocalDescription(await client.createAnswer())
            answer = client.localDescription.sdp
            # Chrome may substitute mDNS host names. Do not consult any DNS server.
            disguised = re.sub(r"(?m)^(a=candidate:.*? )127[.]0[.]0[.]1 ",
                               r"\1c0b51e5a-856b-4c31-9978-a89b39b59c3e.local ", answer)
            assert ".local" not in rtc._answer(disguised, LOCAL)
            for malformed in (answer.replace(LOCAL, "198.51.100.1"),
                              answer.replace("typ host", "typ relay"),
                              answer.replace("a=recvonly", "a=sendrecv")):
                with pytest.raises(ValueError):
                    rtc._answer(malformed, LOCAL)
            video.receive(dict(id=video.id, op="answer", sdp=disguised))
            while not video.connected:
                await asyncio.sleep(.015)
            assert not video.displaying
            receiver = client.getReceivers()[0].track
            frame = asyncio.create_task(receiver.recv())
            while not frame.done():
                video.push(_image())
                await asyncio.sleep(.04)
            decoded = await frame
            assert (decoded.width, decoded.height) == (160, 90)
            video.receive(dict(id=video.id, op="ready"))
            assert video.displaying
            active = False
            video.push(_image())
            assert not video.connected and not video.displaying
    finally:
        video.stop()
        await client.close()
        await video.wait_closed()
    assert sent.empty()


@isolated_async
@pytest.mark.parametrize("bad", ["timeout", "failed", "answer"])
async def test_falls_back_on_timeout_and_bad_answers(monkeypatch, bad):
    sent = asyncio.Queue()
    monkeypatch.setattr(rtc, "_TIMEOUT", .5)
    video = rtc.MediaSession(LOCAL, LOCAL, sent.put, lambda: True)
    async with asyncio.timeout(4):
        assert (await sent.get())["action"] == "offer"
        video.receive(dict(id="not-this-session", op="failed"))
        video.receive(dict(id=video.id, op=bad, sdp="bad answer"))
        assert (await sent.get())["action"] == "close"
        await video.wait_closed()
    assert not video.connected and not video.displaying


@isolated_async
async def test_no_offer_when_invalid():
    send = AsyncMock()
    video = rtc.MediaSession(LOCAL, LOCAL, send, lambda: False)
    await video.wait_closed()
    send.assert_not_awaited()


@isolated_async
async def test_multi_adapter_filters_and_revoked_packet():
    connection = SimpleNamespace(stun_server=None, turn_server=None, local_candidates=[],
                                 get_component_candidates=AsyncMock(), request_received=Mock())
    transport = SimpleNamespace(iceGatherer=SimpleNamespace(_connection=connection), _send=AsyncMock())
    gather, request, send = connection.get_component_candidates, connection.request_received, transport._send
    active = True
    rtc._bind_local(transport, "192.168.1.3", "192.168.1.4", lambda: active)
    await connection.get_component_candidates(1, ["10.0.0.2", "192.168.1.3", "100.64.0.1", "fe80::1"])
    gather.assert_awaited_once_with(1, ["192.168.1.3"], 5)
    connection.request_received(None, ("192.168.1.5", 4000), None)
    request.assert_not_called()
    connection.request_received(None, ("192.168.1.4", 4000), None)
    request.assert_called_once()
    await transport._send(b"allowed")
    active = False
    await transport._send(b"revoked")
    send.assert_awaited_once_with(b"allowed")


@isolated_async
async def test_chromium_phone_viewer_decodes_local_synthetic_frame():
    playwright = pytest.importorskip("playwright.async_api")
    async with playwright.async_playwright() as engine:
        browser = await engine.chromium.launch(args=["--allow-loopback-in-peer-connection"])
        page = await browser.new_page()
        # No HTTP listener or external navigation. Browser signalling crosses
        # an in-process Playwright binding; only the media uses localhost UDP.
        await page.route("**/*", lambda route: route.fulfill(body="<body></body>", content_type="text/html"))
        await page.goto("http://127.0.0.1:12345")
        sent = asyncio.Queue()
        video = rtc.MediaSession(LOCAL, LOCAL, sent.put, lambda: True)
        try:
            await page.expose_function("signal", video.receive)
            script = Path(__file__).resolve().parents[1] / "phonemic/resources/desktop-rtc.js"
            await page.add_script_tag(path=str(script))
            await page.evaluate("window.v=phoneMicVideo(msg=>{signal(msg);return true;},()=>true)")
            async with asyncio.timeout(12):
                await page.evaluate("data=>v.negotiate(data)", await sent.get())
                while not video.displaying:
                    assert sent.empty(), "Chromium video negotiation fell back unexpectedly"
                    if video.connected:
                        video.push(_image(160, 90))
                    await asyncio.sleep(.045)
                pixels = await page.evaluate("""async id => {
                    const canvas = new OffscreenCanvas(160,90).getContext('2d');
                    await v.frame({rtc:id}, f => {canvas.drawImage(f.bitmap,0,0);f.bitmap.close()});
                    return Array.from(canvas.getImageData(12,12,1,1).data);
                }""", video.id)
                assert pixels == pytest.approx([19,42,214,255], abs=10)
        finally:
            video.stop()
            await video.wait_closed()
            await browser.close()
