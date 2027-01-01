"""Exercise streaming over simulated local sessions, without reading a desktop."""

import asyncio
from types import SimpleNamespace as Obj

import pytest
from conftest import isolated_async

from phonemic.server.desktop import DesktopLink, check_lan, normalize_view


def test_only_direct_physical_lan(monkeypatch):
    from phonemic.server import desktop

    addrs = [Obj(family=2, address="192.168.1.10", netmask="255.255.255.0")]
    monkeypatch.setattr(desktop.psutil, "net_if_addrs", lambda: {"WLAN": addrs})
    monkeypatch.setattr(
        desktop.psutil, "net_if_stats", lambda: {"WLAN": Obj(isup=True)}
    )

    def ws(ip="192.168.1.12", **headers):
        return Obj(
            scope=dict(server=("192.168.1.10", 12001), client=(ip, 2000)),
            headers=headers,
        )

    assert check_lan(ws(), "lan")
    for remote in (
        "100.64.0.1",
        "192.168.2.1",
        "127.0.0.1",
        "8.8.8.8",
        "::1",
        "192.168.1.10",
    ):
        assert not check_lan(ws(remote), "lan")
    assert not check_lan(ws(), "cloudflare")
    assert not check_lan(ws(**{"cf-connecting-ip": "192.168.1.12"}), "lan")
    assert not check_lan(ws(**{"x-forwarded-for": "192.168.1.12"}), "lan")
    monkeypatch.setattr(desktop.psutil, "net_if_addrs", lambda: {"VPN virtual": addrs})
    assert not check_lan(ws(), "lan")


@pytest.mark.parametrize(
    "rect",
    [
        [0, 0, 1, 2],
        [-1, 0, 1, 1],
        [1, 1, 1, 1],
        [0, 0, 0, 0],
        [0, 0, 1, float("nan")],
        [],
        None,
    ],
)
def test_no_garbage_crop(rect):
    with pytest.raises(ValueError):
        normalize_view(rect)


class Source:
    scene = 1

    def __init__(self):
        self.current = "screen"
        self.calls = []
        self.closed = False
        self.unlocked = True

    def available(self):
        return self.unlocked

    def sources(self):
        return [
            dict(id="screen", kind="monitor", label="主屏幕"),
            dict(id="app", kind="window", label="目标"),
        ]

    def select(self, key):
        self.current = key

    def pick(self, x, y):
        self.current = "app"
        return "app"

    def capture(self, rect, width, quality, **kw):
        self.calls.append(("capture", rect, width, quality))
        return dict(
            source=self.current,
            w=1200,
            h=800,
            rect=list(rect),
            jpeg=b"mock jpeg",
            cursor=None,
            scene=self.scene,
        )

    def pointer(self, *args):
        self.calls.append(args)

    def close(self):
        self.closed = True


async def until(fn):
    async with asyncio.timeout(3):
        while not fn():
            await asyncio.sleep(0.01)


def setup_link():
    test = Obj(source=Source(), allowed=True, active=True, events=[], frames=[])

    async def send(frame):
        test.frames.append(frame)

    test.link = DesktopLink(
        "192.168.1.12",
        "192.168.1.10",
        lambda: test.active,
        lambda: test.allowed,
        send,
        lambda *args: test.events.append(args),
        source_factory=lambda: test.source,
    )
    return test


@isolated_async
async def test_no_capture_before_approval_and_stale_approval_ignored():
    t = setup_link()
    await t.link.handle({"action": "start"})
    assert t.link.pending and not t.source.calls
    decide = t.events[-1][1]["decide"]
    await t.link.handle({"action": "stop"})
    decide(True)
    await asyncio.sleep(0.05)
    assert not t.link.pending and not t.source.calls
    t.allowed = False
    await t.link.handle({"action": "start"})
    assert t.frames[-1]["state"] == "unavailable"
    assert not any("sources" in f for f in t.frames)
    t.link.close()


@isolated_async
async def test_stream_view_guard_control_and_revoke():
    t = setup_link()
    link = t.link
    await link.handle({"action": "start"})
    t.events[-1][1]["decide"](True)
    await until(lambda: any(f.get("jpeg") for f in t.frames))
    await asyncio.sleep(0.1)
    assert len([f for f in t.frames if f.get("jpeg")]) == 1
    await link.handle(
        {"action": "pick", "source": "screen", "x": 0.5, "y": 0.5, "scene": 1}
    )
    await until(
        lambda: any(f.get("source") == "app" and f.get("jpeg") for f in t.frames)
    )
    for key, x in [("screen", 0.1), ("app", float("nan")), ("app", 1.2), ("app", 0.5)]:
        await link.handle(
            dict(action="pointer", source=key, x=x, y=0.3, kind="click", scene=1)
        )
    t.source.scene = 2
    await link.handle(
        dict(action="pointer", source="app", x=0.1, y=0.1, kind="click", scene=1)
    )
    assert len([e for e in t.source.calls if e[0] == "click"]) == 1
    await link.handle(dict(action="view", rect=[0.1, 0.2, 0.45, 0.6], quality="hd"))
    await until(lambda: any(f.get("rect") == [0.1, 0.2, 0.45, 0.6] for f in t.frames))
    t.allowed = False
    await link.handle(dict(action="pointer", source="app", kind="down", x=0.1, y=0.1))
    await until(lambda: t.source.closed)
    assert not any(e[0] == "down" for e in t.source.calls)
    link.close()


@isolated_async
async def test_stop_while_frame_busy_and_lock_revokes():
    t = setup_link()
    await t.link.handle(dict(action="start"))
    t.events[-1][1]["decide"](True)
    await until(lambda: any(f.get("jpeg") for f in t.frames))
    t.source.unlocked = False
    await until(lambda: t.source.closed)
    assert t.frames[-1]["state"] in ("error", "stopped", "unavailable")
    t.link.close()


@isolated_async
async def test_touchpad_cursor_not_stalled_by_pending_video_and_stops_on_revoke():
    t = setup_link()
    t.source.cursor_sample = lambda: (t.source.scene, [0.25, 0.65])
    t.link.cursor_motion()
    assert not t.frames
    await t.link.handle(dict(action="start"))
    t.events[-1][1]["decide"](True)
    await until(lambda: any(f.get("jpeg") for f in t.frames))
    t.link.cursor_motion()
    await until(lambda: any(f["type"] == "desktop_cursor" for f in t.frames))
    assert t.frames[-1]["cursor"] == [0.25, 0.65]
    assert t.link.sent is not None
    t.allowed = False
    t.source.cursor_sample = lambda: (1, [0.9, 0.5])
    await until(lambda: t.source.closed)
    assert not any(f.get("cursor") == [0.9, 0.5] for f in t.frames)
    t.link.close()
