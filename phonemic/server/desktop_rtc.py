"""One send-only video track for the already approved local desktop session.

Signalling stays on PhoneMic's paired socket. No STUN/TURN servers, mDNS
lookups, recording, microphone track, or additional control channel.
"""
import asyncio
import logging
import re
import secrets
import time
from fractions import Fraction
from ipaddress import IPv4Address

try:
    from aiortc import RTCConfiguration, RTCPeerConnection, RTCSessionDescription, VideoStreamTrack
    from aiortc.mediastreams import MediaStreamError
    from aiortc.sdp import SessionDescription
    from av import VideoFrame
except (ImportError, OSError):  # optional codecs unavailable: retain JPEG
    VideoStreamTrack = object

_TIMEOUT = 10
_MDNS = re.compile(r"[A-Za-z0-9-]{1,63}\.local\.?", re.I)
_CLOCK = Fraction(1, 90000)
logger = logging.getLogger(__name__)


def _bind_local(transport, host, peer, valid=lambda: True):
    """Restrict gathering and peer-reflexive checks on this ICE instance only.

    aiortc 1.18 has no public per-interface option. Pin the underlying aioice
    connection before gathering. If unavailable fail back to JPEG, never
    monkey-patch globals or gather from unrelated interfaces.
    """
    connection = transport.iceGatherer._connection
    if connection.stun_server or connection.turn_server or connection.local_candidates:
        raise ValueError("Expected new local-only ICE transport")
    gather = connection.get_component_candidates
    request = connection.request_received
    send = transport._send

    async def on_interface(component, addresses, timeout=5):
        return await gather(component, [host], timeout)

    def on_peer(message, addr, protocol):
        if addr[0] == peer and valid():
            request(message, addr, protocol)

    async def while_approved(packet):
        # The encoder runs off-thread. Revocation may race a frame which had
        # already left the one-slot queue before stop() discarded the rest.
        if valid():
            await send(packet)

    connection.get_component_candidates = on_interface
    connection.request_received = on_peer
    transport._send = while_approved


def _answer(sdp, peer):
    """Discard unpaired addresses and pin obfuscated host candidates to the TCP peer."""
    if not isinstance(sdp, str) or not (0 < len(sdp) <= 65536):
        raise ValueError("Invalid answer")
    description = SessionDescription.parse(sdp)
    if len(description.media) != 1:
        raise ValueError("Expected exactly one video track")
    media = description.media[0]
    if (media.kind != "video" or media.direction != "recvonly"
            or not media.rtcp_mux or not media.port):
        raise ValueError("Expected a receive-only video answer")
    candidates = []
    for candidate in media.ice_candidates:
        if (candidate.protocol.lower() != "udp" or candidate.component != 1
                or candidate.type != "host" or candidate.port < 1024
                or (candidate.ip != peer and not _MDNS.fullmatch(candidate.ip))):
            continue
        candidate.ip = peer
        candidate.relatedAddress = candidate.relatedPort = candidate.tcpType = None
        candidates.append(candidate)
    if not 1 <= len(candidates) <= 16:
        raise ValueError("No usable local host candidate")
    media.ice_candidates = candidates
    media.ice_candidates_complete = True
    media.host = peer
    if media.rtcp_host:
        media.rtcp_host = peer
    return str(description)


def _frame(image):
    """Detached Windows QImage RGB32 is BGRA in memory. Respect PyAV stride."""
    w, h = image.width() & ~1, image.height() & ~1
    if w < 2 or h < 2 or image.depth() != 32:
        raise ValueError("Invalid screen image")
    frame = VideoFrame(w, h, "bgra")
    plane = frame.planes[0]
    source = image.constBits()
    stride = image.bytesPerLine()
    if plane.line_size == stride:
        plane.update(source[:plane.buffer_size])
    else:
        pixels = memoryview(plane)
        for y in range(h):
            start, offset = y * stride, y * plane.line_size
            pixels[offset:offset+w*4] = source[start:start+w*4]
    return frame


class _LatestTrack(VideoStreamTrack):
    def __init__(self, valid):
        super().__init__()
        self.valid = valid
        self.frames = asyncio.Queue(maxsize=1)
        self.start = time.monotonic()
        self.pts = -1

    def put(self, image):
        if self.frames.full():
            self.frames.get_nowait()
        self.frames.put_nowait(image)

    def stop(self):
        super().stop()
        self.put(None)

    async def recv(self):
        image = await self.frames.get()
        if image is None or self.readyState != "live" or not self.valid():
            raise MediaStreamError
        frame = _frame(image)
        self.pts = max(self.pts + 1, int((time.monotonic() - self.start) * 90000))
        frame.pts, frame.time_base = self.pts, _CLOCK
        return frame


class MediaSession:
    def __init__(self, host, peer, send, valid):
        self.id = secrets.token_hex(12)
        self._host, self._peer = host, peer
        self._send, self._valid = send, valid
        self.connected = self.displaying = False
        self._timer = None
        self._track = None
        self._answer = asyncio.get_running_loop().create_future()
        self._ready = asyncio.Event()
        self._stopped = asyncio.Event()
        self._task = asyncio.create_task(self._run())

    def _live(self):
        return not self._stopped.is_set() and self._valid()

    def _watch(self):
        if self._live():
            self._timer = asyncio.get_running_loop().call_later(.4, self._watch)
        else:
            self.stop()

    def receive(self, cmd):
        if cmd.get("id") != self.id or not self._live():
            return
        if cmd.get("op") == "failed":
            self.stop()
        elif cmd.get("op") == "answer" and not self._answer.done():
            self._answer.set_result(cmd.get("sdp"))
        elif cmd.get("op") == "ready" and self.connected:
            self.displaying = True
            self._ready.set()

    def push(self, qimage):
        if not self._live():
            self.stop()
        elif self.connected:
            self._track.put(qimage)

    def stop(self):
        if self._stopped.is_set():
            return
        self.connected = self.displaying = False
        self._stopped.set()
        if self._timer:
            self._timer.cancel()
        if self._track:
            self._track.stop()
        if not self._answer.done():
            self._answer.set_result(None)
        self._ready.set()

    async def wait_closed(self):
        await self._task

    async def _run(self):
        pc = None
        offered = False
        try:
            if not self._live() or VideoStreamTrack is object:
                return
            self._watch()
            host, peer = str(IPv4Address(self._host)), str(IPv4Address(self._peer))
            pc = RTCPeerConnection(RTCConfiguration(iceServers=[]))
            self._track = _LatestTrack(self._live)
            self._track.on("ended", self.stop)
            tx = pc.addTransceiver(self._track, direction="sendonly")
            _bind_local(tx.sender.transport.transport, host, peer, self._live)

            @pc.on("connectionstatechange")
            def state():
                if pc.connectionState in ("failed", "closed", "disconnected"):
                    self.stop()
                elif pc.connectionState == "connected" and self._live():
                    self.connected = True

            async with asyncio.timeout(_TIMEOUT):
                await pc.setLocalDescription(await pc.createOffer())
                if not self._live():
                    return
                offer = pc.localDescription.sdp
                local = SessionDescription.parse(offer).media[0].ice_candidates
                if not local or any(c.type != "host" or c.ip != host or
                                    c.protocol.lower() != "udp" for c in local):
                    raise ValueError("Unexpected local ICE candidates")
                offered = True
                await self._send(dict(type="desktop_rtc", id=self.id, action="offer", sdp=offer))
                reply = await self._answer
                if not self._live():
                    return
                await pc.setRemoteDescription(RTCSessionDescription(_answer(reply, peer), "answer"))
                await self._ready.wait()
            await self._stopped.wait()
        except Exception as exc:
            logger.info("Desktop video fallback (%s)", type(exc).__name__)
        finally:
            self.stop()
            if pc:
                await pc.close()
            if offered and self._valid():
                try:
                    await self._send(dict(type="desktop_rtc", id=self.id, action="close", sdp=""))
                except Exception:
                    pass
