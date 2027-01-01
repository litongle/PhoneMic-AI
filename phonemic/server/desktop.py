"""One explicitly approved LAN-only desktop stream per authenticated connection."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from ipaddress import IPv4Address, IPv4Network
import math
import re
import secrets
import socket
import time

import psutil

from phonemic.utils.network import _is_virtual_interface
from phonemic.server.desktop_trust import verify_device
from phonemic.server.native_video import NativePipe, PRESETS, png

_PRIVATE = tuple(map(IPv4Network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))
_PROXY = ("forwarded", "via", "cf-ray", "cf-connecting-ip", "x-real-ip")
FULL = (0.0, 0.0, 1.0, 1.0)
# Maximum width, JPEG quality, frame rate. HD always resamples from original pixels.
PROFILES = {
    "auto": (1920, 88, 24),
    "hd": (2560, 94, 18),
    "smooth": (1920, 81, 30),
    "save": (1024, 72, 12),
}


def check_lan(ws, mode):
    """Use the TCP socket and adapter netmask. Never trust forwarded address headers."""
    if mode != "lan":
        return False
    try:
        if any(
            k.lower() in _PROXY or k.lower().startswith("x-forwarded-")
            for k in ws.headers
        ):
            return False
        local = IPv4Address(ws.scope["server"][0])
        peer = IPv4Address(ws.scope["client"][0])
        if local == peer or not any(
            local in subnet and peer in subnet for subnet in _PRIVATE
        ):
            return False
        stats = psutil.net_if_stats()
        for name, addrs in psutil.net_if_addrs().items():
            if (
                not stats.get(name)
                or not stats[name].isup
                or _is_virtual_interface(name)
                or re.search(
                    r"vpn|proxy|sing.box|singbox|clash|tailscale|tun|隧道|代理",
                    name,
                    re.I,
                )
            ):
                continue
            for addr in addrs:
                if (
                    addr.family != socket.AF_INET
                    or addr.address != str(local)
                    or not addr.netmask
                ):
                    continue
                subnet = IPv4Network(f"{local}/{addr.netmask}", strict=False)
                if (
                    subnet.prefixlen >= 8
                    and peer in subnet
                    and peer not in (subnet.network_address, subnet.broadcast_address)
                ):
                    return True
    except (KeyError, OSError, TypeError, ValueError, AttributeError, psutil.Error):
        return False
    return False


def _coord(v):
    if type(v) not in (int, float) or not math.isfinite(v) or not 0 <= v <= 1:
        raise ValueError("无效的桌面坐标")
    return float(v)


def normalize_view(rect):
    if not isinstance(rect, (list, tuple)) or len(rect) != 4:
        raise ValueError("无效的取景区域")
    x, y, w, h = map(_coord, rect)
    if min(w, h) < 0.01 or x + w > 1.00001 or y + h > 1.00001:
        raise ValueError("取景区域超出画面")
    return x, y, min(1 - x, w), min(1 - y, h)


def make_source():
    from phonemic.gui.desktop_source import DesktopSource

    return DesktopSource()


class DesktopLink:
    """Lives on the server loop. All Win32 operations are serialized on one worker."""

    def __init__(
        self,
        peer,
        host,
        active,
        allowed,
        send,
        emit,
        *,
        source_factory=make_source,
        binding=b"",
    ):
        self.peer, self.host = peer, host
        self.valid, self.allowed, self.send, self.emit = active, allowed, send, emit
        self.factory = source_factory
        self.loop = asyncio.get_running_loop()
        self.pool = None
        self.closed = self.pending = self.sharing = False
        self.generation = 0
        self.stream = self.timeout = self.device = None
        self.sources, self.source = [], ""
        self.quality, self.rect = "auto", FULL
        self.seq = self.rev = self.rtt = 0
        self.sent = None
        self.last_image = None
        self.rtc = None
        self.want_rtc = False
        self.video_scene = None
        self.retry_video_at = 0.0
        self.refresh_time = 0
        self.approval_time = -100.0
        self.binding = binding
        self.challenge = None
        self.remembered = False
        self.native = None
        self.native_size = None
        self.last_input = 0.0
        self._movement = self._waiting_move = None
        self._cursor_task = None
        self._refresh = asyncio.Event()

    def valid_for(self, gen):
        return not self.closed and self.valid() and self.generation == gen

    async def state(self, status, message="", **extra):
        if self.valid() and not self.closed:
            await self.send(
                dict(type="desktop_state", state=status, message=message, **extra)
            )

    def _call_from_ui(self, gen, callback, *args):
        if not self.loop.is_closed():

            def execute():
                if self.valid_for(gen):
                    self.loop.create_task(callback(gen, *args))

            self.loop.call_soon_threadsafe(execute)

    def _clear(self):
        showing = self.sharing or self.pending
        self.generation += 1
        self.sharing = self.pending = False
        self.challenge = None
        self.remembered = False
        self._end_native()
        self.native_size = None
        self._waiting_move = None
        if self._cursor_task:
            self._cursor_task.cancel()
            self._cursor_task = None
        self._refresh.set()
        if self.timeout:
            self.timeout.cancel()
            self.timeout = None
        if self.stream and self.stream is not asyncio.current_task():
            self.stream.cancel()
        self.stream = None
        self._drop_rtc()
        if self.pool:
            if self.device:
                self.pool.submit(self.device.close)
            self.pool.shutdown(wait=False)
        self.pool = self.device = None
        self.sent = self.last_image = None
        self.sources, self.source, self.rect = [], "", FULL
        if showing:
            self.emit("desktop_reset", None)

    def close(self):
        if not self.closed:
            self.closed = True
            self._clear()

    async def stop(self, gen, message="共享已结束", status="stopped"):
        if self.valid_for(gen):
            self._clear()
            await self.state(status, message)

    async def _call(self, method, *args, scene=None, **kw):
        gen, device = self.generation, self.device
        if self.pool is None:
            raise RuntimeError("桌面共享已结束")

        def checked():
            if not self.valid_for(gen) or not self.sharing or not self.allowed():
                raise RuntimeError("桌面共享已结束")
            dragging = args and args[0] == "move" and getattr(device, "dragging", False)
            if scene is not None and scene != device.scene and not dragging:
                raise ValueError("窗口位置已变化，请在新画面上点按")
            return method(*args, **kw)

        return await self.loop.run_in_executor(self.pool, checked)

    async def _prompt(self, gen, proof=None):
        if not self.valid_for(gen) or not self.pending:
            return
        device = None
        if self.challenge is not None:
            nonce, self.challenge = self.challenge, None
            if proof:
                device = verify_device(proof, nonce, self.binding)
        if not self.allowed():
            return await self.stop(gen, "仅限同一局域网使用桌面共享", "unavailable")
        if self.timeout:
            self.timeout.cancel()
        self.timeout = self.loop.call_later(
            32, self._call_from_ui, gen, self.stop, "共享请求已超时"
        )
        message = (
            "核对设备码 " + device.code + "，已记住的手机会直接连接"
            if device
            else "请在电脑上允许此次桌面共享"
        )
        await self.state("pending", message)
        if self.valid_for(gen) and self.pending:
            self.emit(
                "desktop_request",
                dict(
                    peer=self.peer,
                    device=device,
                    active=lambda: self.valid_for(gen) and self.pending,
                    decide=lambda yes, remember=False: self._call_from_ui(
                        gen,
                        self._approve,
                        yes is True,
                        device is not None and remember is True,
                    ),
                    stop=lambda: self._call_from_ui(gen, self.stop, "电脑已停止共享"),
                ),
            )

    async def _approve(self, gen, allow, remembered=False):
        if not self.valid_for(gen) or not self.pending:
            return
        if not allow or not self.allowed():
            return await self.stop(gen, "电脑未允许共享")
        self.timeout.cancel()
        self.pending = False
        self.sharing = True
        self.remembered = remembered
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="pm-screen")
        try:
            device = await self._call(self.factory)
            if not self.valid_for(gen):
                device.close()
                return
            self.device = device
            if not await self._call(device.available):
                raise RuntimeError()
            available = await self._call(device.sources)
            if not available:
                raise RuntimeError()
            current = available[0]["id"]
            await self._call(device.select, current)
            if not self.valid_for(gen) or not self.allowed():
                return await self.stop(gen)
            self.sources, self.source = available, current
            self._invalidate()
            await self._announce()
            if self.native_size and self.valid_for(gen) and self.allowed():
                await self._offer_native(gen)
            if self.valid_for(gen):
                self.stream = self.loop.create_task(self._pump(gen))
        except Exception:
            await self.stop(gen, "无法启动共享，请解锁电脑并确认屏幕可用", "error")

    def _invalidate(self):
        self.rev += 1
        self._refresh.set()
        self.sent = self.last_image = None
        self._drop_rtc()

    def _end_native(self):
        if self.native:
            self.native.close()
            self.native = None

    async def _offer_native(self, gen):
        self._end_native()
        self.native = NativePipe(
            self.host,
            self.peer,
            lambda: self.valid_for(gen) and self.sharing and self.allowed(),
            self.native_size,
        )
        await self.send(self.native.offer())

    async def _fallback(self):
        if self.native:
            token = self.native.id
            self._end_native()
            self._invalidate()
            await self.send(dict(type="desktop_native", action="close", id=token))

    def _wake(self):
        self.last_input = time.monotonic()
        self._refresh.set()

    def cursor_motion(self):
        # The legacy trackpad and joystick send relative motion. Mirror the
        # resulting absolute position even when the decoder still owes a frame.
        if (
            self.sharing
            and self.source
            and self.device
            and self.valid()
            and self.allowed()
        ):
            self._wake()
            if self._cursor_task is None or self._cursor_task.done():
                self._cursor_task = self.loop.create_task(
                    self._cursor_updates(self.generation)
                )

    async def _cursor_updates(self, gen):
        previous = None
        while (
            self.valid_for(gen)
            and self.sharing
            and self.allowed()
            and time.monotonic() - self.last_input < 0.35
        ):
            rev = self.rev
            try:
                scene, pos = await self._call(self.device.cursor_sample)
                if (
                    rev == self.rev
                    and self.valid_for(gen)
                    and self.allowed()
                    and previous != (scene, pos)
                ):
                    await self.send(
                        dict(
                            type="desktop_cursor",
                            source=self.source,
                            scene=scene,
                            cursor=pos,
                        )
                    )
                    previous = scene, pos
                await asyncio.sleep(0.014)
            except Exception:
                return

    async def _moves(self, gen):
        # Merge move events accumulated during a readback. Never queue a stale
        # movement after an up/click, and recheck scene/authorization on the worker.
        try:
            while self._waiting_move and self.valid_for(gen) and self.sharing:
                x, y, scene, rev = self._waiting_move
                self._waiting_move = None
                if rev != self.rev:
                    continue
                try:
                    await self._call(self.device.pointer, "move", x, y, 0, scene=scene)
                    self._wake()
                except Exception:
                    self._waiting_move = None
        finally:
            self._movement = None

    def _drop_rtc(self):
        self.video_scene = None
        if self.rtc:
            self.rtc.stop()
            self.rtc = None

    async def _announce(self, message=""):
        if self.sharing and self.allowed():
            await self.state(
                "active",
                message,
                source=self.source,
                sources=self.sources,
                remembered=self.remembered,
            )

    async def handle(self, cmd):
        if self.closed or not self.valid():
            return
        action = cmd.get("action")
        gen = self.generation
        if action == "stop":
            return await self.stop(gen)
        if not self.allowed():
            return await self.stop(gen, "仅限同一局域网使用桌面共享", "unavailable")
        if action == "info":
            if self.sharing and self.source:
                return await self._announce()
            return await self.state(
                "pending" if self.pending or self.sharing else "idle"
            )
        if action == "identity":
            if self.pending and self.challenge is not None:
                await self._prompt(gen, cmd)
            return
        if action == "start":
            if self.pending or self.sharing:
                return
            if time.monotonic() - self.approval_time < 1:
                return await self.state("stopped", "请稍后再试")
            self.approval_time = time.monotonic()
            self.want_rtc = cmd.get("rtc") is True
            if cmd.get("native") is True:

                def limit(k, default, upper):
                    value = cmd.get(k)
                    return (
                        min(value, upper)
                        if type(value) is int and value >= 320
                        else default
                    )

                self.native_size = (
                    limit("maxW", 1920, 2560),
                    limit("maxH", 1080, 1600),
                )
            self.quality = (
                cmd.get("quality") if cmd.get("quality") in tuple(PROFILES) else "auto"
            )
            self.pending = True
            if cmd.get("device") is True and len(self.binding) == 48:
                self.challenge = secrets.token_bytes(32)
                self.timeout = self.loop.call_later(
                    6, self._call_from_ui, gen, self._prompt
                )
                await self.state("pending", "正在核实这台手机…")
                return await self.send(
                    dict(type="desktop_identity", challenge=self.challenge)
                )
            return await self._prompt(gen)
        if not self.sharing or not self.source:
            return
        if action == "ack":
            if self.native and cmd.get("native") == self.native.id:
                self.native.ack(cmd.get("seq"))
                return
            if self.sent and self.sent[0] == cmd.get("seq"):
                self.rtt = max(1, round(1000 * (time.monotonic() - self.sent[1])))
                self.sent = None
            return
        if action == "native":
            if self.native and cmd.get("id") == self.native.id:
                if cmd.get("op") == "failed":
                    await self._fallback()
                elif cmd.get("op") == "snapshot":
                    self.native.snapshot = True
                    self._wake()
            return
        if action == "rtc":
            if self.rtc and cmd.get("id") == self.rtc.id:
                self.rtc.receive(cmd)
            return
        try:
            if action == "view":
                rect = normalize_view(cmd.get("rect", self.rect))
                quality = cmd.get("quality", self.quality)
                if quality not in tuple(PROFILES):
                    return
                if (quality, rect) != (self.quality, self.rect):
                    self.quality, self.rect = quality, rect
                    self._invalidate()
                elif cmd.get("refresh") is True:
                    if self.native and self.native.connected:
                        self.native.snapshot = True
                    elif not self.rtc:
                        self._invalidate()
                    self._wake()
            elif action == "list":
                self.sources = await self._call(self.device.sources)
                await self._announce()
            elif action in ("select", "pick", "pointer"):
                if action != "pointer" and not await self._call(self.device.available):
                    return await self.stop(gen, "电脑已锁定")
                self._wake()
                key = cmd.get("source")
                if action == "select":
                    if not any(s["id"] == key for s in self.sources):
                        raise ValueError("窗口列表已变化，请刷新")
                    await self._call(self.device.select, key)
                else:
                    if key != self.source:
                        raise ValueError("画面已切换")
                    x, y = _coord(cmd.get("x")), _coord(cmd.get("y"))
                    scene = cmd.get("scene")
                    if type(scene) is not int and not (
                        action == "pointer" and cmd.get("kind") == "up"
                    ):
                        raise ValueError("请等待当前画面")
                    if action == "pointer":
                        kind = cmd.get("kind")
                        delta = cmd.get("delta", 0)
                        if kind not in (
                            "click",
                            "double",
                            "right",
                            "down",
                            "move",
                            "up",
                            "wheel",
                        ):
                            return
                        if type(delta) not in (int, float) or not -12 <= delta <= 12:
                            return
                        if kind == "move":
                            self._waiting_move = (x, y, scene, self.rev)
                            if self._movement is None:
                                self._movement = self.loop.create_task(self._moves(gen))
                            return
                        self._waiting_move = None
                        return await self._call(
                            self.device.pointer,
                            kind,
                            x,
                            y,
                            int(delta),
                            scene=None if kind == "up" else scene,
                        )
                    key = await self._call(self.device.pick, x, y, scene=scene)
                if self.valid_for(gen):
                    self.source, self.rect = key, FULL
                    self._invalidate()
                    self.sources = await self._call(self.device.sources)
                    await self._announce()
        except (ValueError, RuntimeError) as exc:
            if action in ("select", "pick"):
                self.last_image = None
            await self._announce(str(exc)[:90])
        except Exception:
            await self._announce("操作未完成，请确认窗口仍可用")

    async def _pump(self, gen):
        from phonemic.gui.desktop_source import DesktopFrameChanged, _encode

        unchanged = 0
        checked = 0.0
        previous = None
        last_change = 0.0
        sharp = False
        seen_rev = -1
        try:
            while self.valid_for(gen) and self.sharing:
                self._refresh.clear()
                now = time.monotonic()
                if not self.allowed():
                    return await self.stop(
                        gen, "网络已改变，桌面共享已停止", "unavailable"
                    )
                if now - checked > 0.4:
                    if not await self._call(self.device.available):
                        return await self.stop(gen, "请解锁电脑后重新开启共享")
                    checked = now
                if self.native and self.native.expired:
                    await self._fallback()
                lane = self.native if self.native and self.native.connected else None
                if lane:
                    if self.rtc:
                        self._drop_rtc()
                    self.sent = None
                    if lane.congested:
                        await asyncio.sleep(0.006)
                        continue
                elif self.sent:
                    if now - self.sent[1] > 8:
                        return await self.stop(gen, "画面接收超时，已停止共享")
                    await asyncio.sleep(0.004)
                    continue

                quality, rev = self.quality, self.rev
                if rev != seen_rev:
                    previous, unchanged, sharp = None, 0, False
                    seen_rev = rev
                width, q, fps = PROFILES[quality]
                if lane:
                    width, fps, _ = PRESETS[quality]
                    if quality == "auto" and lane.rtt > 200:
                        fps = 16
                elif quality == "auto":
                    if self.rtt > 210:
                        width, q, fps = 1280, 77, 12
                    elif self.rtt > 125:
                        width, q, fps = 1600, 84, 16
                rtc = None if self.native else self._rtc_track(gen)
                direct = bool(rtc and rtc.connected)
                try:
                    # Capture/guard on one worker; encoding must never block a click.
                    frame = await self._call(
                        self.device.capture, self.rect, width, q, raw=True
                    )
                except (RuntimeError, ValueError) as exc:
                    if self.rev != rev or isinstance(exc, DesktopFrameChanged):
                        await asyncio.sleep(0.015)
                        continue
                    return await self.stop(gen, str(exc)[:90], "error")
                if not self.valid_for(gen) or not self.allowed():
                    return await self.stop(gen)
                if rev != self.rev or self.source != frame["source"]:
                    await asyncio.sleep(0.01)
                    continue
                image = frame.pop("image", None)
                self.seq += 1
                kind = next(
                    (s["kind"] for s in self.sources if s["id"] == self.source),
                    "window",
                )
                frame.update(
                    type="desktop_frame",
                    seq=self.seq,
                    stamp=round(now * 1000),
                    rtt=lane.rtt if lane else self.rtt,
                    kind=kind,
                )
                if lane:
                    if lane is not self.native:
                        continue
                    try:
                        if image is None:
                            raise ValueError("missing native video pixels")
                        if image == previous:
                            unchanged += 1
                        else:
                            unchanged = 0
                        previous = image
                        frame["native"] = lane.id
                        await lane.submit(image, frame, quality)
                    except Exception:
                        if self.valid_for(gen) and self.native is lane:
                            await self._fallback()
                        continue
                else:
                    if direct:
                        if self.rtc is not rtc or not rtc.connected:
                            continue
                        if (
                            self.video_scene is not None
                            and frame["scene"] != self.video_scene
                        ):
                            self._drop_rtc()
                            previous = None
                            self.retry_video_at = time.monotonic() + 1.5
                            continue
                        self.video_scene = frame["scene"]
                        rtc.push(image)
                        if not rtc.displaying:
                            await asyncio.sleep(0.025)
                            continue
                        frame["rtc"] = rtc.id
                        previous = None
                        unchanged = 0
                    elif image is not None:
                        same = image == previous
                        if same:
                            unchanged += 1
                        else:
                            previous, last_change, unchanged, sharp = (
                                image,
                                now,
                                0,
                                False,
                            )
                        if (
                            same
                            and not sharp
                            and quality in ("hd", "auto")
                            and now - last_change >= 0.25
                        ):
                            # Keep a sharp, color-faithful resting frame without repeatedly
                            # encoding a multi-megabyte image on every cursor movement.
                            data = await asyncio.to_thread(png, image)
                            sharp = True
                            if len(data) < 3 * 1024 * 1024:
                                frame["jpeg"], frame["lossless"] = data, True
                        elif not same or (not sharp and now - self.refresh_time > 3):
                            frame["jpeg"] = await asyncio.to_thread(_encode, image, q)
                            self.refresh_time = now
                        frame["vw"], frame["vh"] = image.width(), image.height()
                    if not self.valid_for(gen) or not self.allowed():
                        return await self.stop(gen)
                    if rev != self.rev:
                        continue
                    self.sent = self.seq, time.monotonic()
                    await self.send(frame)

                if unchanged > 10 and now - self.last_input > 0.6:
                    fps = min(fps, 12)
                delay = max(0, 1 / fps - (time.monotonic() - now))
                if delay and not self._refresh.is_set():
                    try:
                        await asyncio.wait_for(self._refresh.wait(), delay)
                    except TimeoutError:
                        pass
                else:
                    await asyncio.sleep(0)
        except asyncio.CancelledError:
            pass
        except Exception:
            await self.stop(gen, "画面采集已停止，请重新开启", "error")

    def _rtc_track(self, gen):
        # In text/HD mode and at zoom, native-pixel crops take priority over video compression.
        if (
            self.want_rtc
            and self.rect == FULL
            and self.quality == "smooth"
            and time.monotonic() >= self.retry_video_at
        ):
            if self.rtc is None:
                from phonemic.server.desktop_rtc import MediaSession

                rev = self.rev
                self.rtc = MediaSession(
                    self.host,
                    self.peer,
                    self.send,
                    lambda: self.valid_for(gen) and self.rev == rev and self.allowed(),
                )
            return self.rtc
        return None
