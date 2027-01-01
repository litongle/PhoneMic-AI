"""Synthetic displays only. No screen reads or SendInput calls."""

from dataclasses import replace

import pytest
from PySide6.QtGui import QColor, QImage

from phonemic.gui import desktop_source as ds


class FakeDesktop:
    def __init__(self):
        self.ok = True
        self.foreground = 11
        self.desktop = [
            ds._Item("monitor", "primary", (0, 0, 640, 480), label="主屏"),
            ds._Item("monitor", "left", (-400, 0, 0, 500), label="屏幕 2"),
        ]
        self.editor = ds._Item("window", 11, (100, 100, 500, 300), 123, "Code · 编辑器", "code")
        self.panel = ds._Item("window", 12, (0, 0, 210, 210), 124, "微信", "weixin")
        self.windows = [self.panel, self.editor]
        self.cursor = (200, 150)
        self.actions = []
        self.crops = []
        self.after_capture = lambda: None

    def monitors(self):
        return list(self.desktop)

    def layers(self, labels=False):
        return list(self.windows)

    def activate(self, item):
        self.foreground = item.native
        self.windows = [
            replace(item, iconic=False),
            *(i for i in self.windows if i.key != item.key),
        ]

    def hit(self, point):
        return next(
            (i.key for i in self.windows if not i.iconic and ds._contains(i.box, point)), None
        )

    def grab(self, region):
        self.crops.append(region)
        left, top, right, bottom = region
        image = QImage(right - left, bottom - top, QImage.Format.Format_RGB32)
        image.fill(QColor("white"))
        self.after_capture()
        return image

    def move(self, point):
        self.cursor = point
        self.actions.append(("move", point))

    def button(self, kind, delta=0):
        self.actions.append((kind, delta))


FULL = (0, 0, 1, 1)


@pytest.fixture
def pc(monkeypatch):
    fake = FakeDesktop()
    monkeypatch.setattr(ds, "_Windows", lambda: fake)
    monkeypatch.setattr(ds, "desktop_available", lambda: fake.ok)
    fake.stream = ds.DesktopSource()
    fake.items = fake.stream.sources()
    return fake


def select(pc, idx=0):
    pc.stream.select(pc.items[idx]["id"])
    return pc.stream


def test_touchpad_feedback_needs_visible_frame_and_stops_on_lock(pc):
    stream = select(pc)
    assert stream.cursor_sample() == (0, None)
    frame = stream.capture(FULL, 640, 81)
    pc.cursor = (320, 240)
    assert stream.cursor_sample() == (frame["scene"], [0.5, 0.5])
    pc.cursor = (720, 400)
    assert stream.cursor_sample()[1] is None
    pc.ok = False
    with pytest.raises(RuntimeError):
        stream.cursor_sample()


def test_sources_prioritize_code_and_do_not_disclose_handles(pc):
    assert [i["label"] for i in pc.items] == ["主屏", "屏幕 2", "Code · 编辑器", "微信"]
    assert all(i["kind"] in ("monitor", "window") and "native" not in i for i in pc.items)
    assert pc.items == pc.stream.sources()
    assert pc.items[0]["id"] != ds.DesktopSource().sources()[0]["id"]
    with pytest.raises(ValueError):
        pc.stream.select("11")


def test_hd_crop_before_resize_and_cursor_and_decodable_jpeg(pc):
    stream = select(pc, 1)
    pc.cursor = (-300, 100)
    frame = stream.capture((0.25, 0.20, 0.50, 0.40), 100, 85)
    assert pc.crops == [(-300, 100, -100, 300)]
    assert (frame["w"], frame["h"], frame["source"]) == (400, 500, pc.items[1]["id"])
    assert frame["cursor"] == pytest.approx([0.25, 0.2], abs=0.003)
    assert frame["rect"] == pytest.approx([0.25, 0.2, 0.5, 0.4])
    image = QImage.fromData(frame["jpeg"])
    assert (image.width(), image.height()) == (100, 100)
    stream.pointer("click", 0.4, 0.3)
    assert pc.actions == [("move", (-240, 150)), ("click", 0)]


def test_scene_matches_hit_targets_not_cursor_title_quality_or_hidden_windows(pc):
    stream = select(pc)
    first = stream.capture(FULL, 640, 80)
    epoch = first["scene"]
    assert type(epoch) is int and epoch > 0 and stream.scene == epoch
    pc.cursor = (3, 41)
    pc.windows[0] = replace(pc.panel, label="另一个标题")
    pc.windows.extend(
        [
            ds._Item("window", 200, (20, 15, 50, 50), 234),
            ds._Item("window", 211, (-400, 0, -20, 20), 333),
        ]
    )
    stream.sources()
    assert stream.capture(FULL, 320, 40, raw=True)["scene"] == epoch
    pc.windows[0] = replace(pc.panel, native=42)
    assert stream.capture(FULL, 640, 80)["scene"] == epoch + 1
    pc.windows[0] = replace(pc.windows[0], blocked=True)
    assert stream.capture(FULL, 640, 80)["scene"] == epoch + 2
    assert stream.capture((0.1, 0.1, 0.5, 0.5), 640, 80)["scene"] == epoch + 3
    assert stream.capture((0.1, 0.1, 0.5, 0.5), 640, 80)["scene"] == epoch + 3
    stream.select(pc.items[1]["id"])
    assert stream.capture(FULL, 640, 80)["scene"] == epoch + 4


def test_scene_detects_stacking_geometry_and_foreground_changes(pc):
    stream = select(pc)
    first = stream.capture(FULL, 640, 80)["scene"]
    pc.windows.reverse()
    assert stream.capture(FULL, 640, 80)["scene"] == first + 1
    stream.select(pc.items[2]["id"])
    assert stream.capture(FULL, 640, 80)["scene"] == first + 2
    pc.windows[0] = replace(pc.windows[0], box=(130, 100, 530, 300))
    assert stream.capture(FULL, 640, 80)["scene"] == first + 3
    pc.foreground = 12
    assert stream.capture(FULL, 640, 80)["scene"] == first + 4


def test_new_window_during_capture_drops_untrusted_scene(pc):
    stream = select(pc)
    pc.after_capture = lambda: pc.windows.reverse()
    with pytest.raises(ds.DesktopFrameChanged):
        stream.capture(FULL, 640, 80)
    with pytest.raises(RuntimeError):
        stream.pointer("click", 0.3, 0.4)
    assert not pc.actions


def test_focused_capture_masks_other_windows_and_protects_clicks(pc):
    stream = select(pc, 2)
    assert pc.foreground == 11
    pc.windows = [pc.panel, pc.editor]
    frame = stream.capture(FULL, 800, 80, raw=True)
    assert frame["warning"] and "jpeg" not in frame
    assert frame["image"].pixelColor(10, 10).red() < 100
    assert frame["image"].pixelColor(200, 110).red() == 255
    with pytest.raises(RuntimeError):
        stream.pointer("click", 0.02, 0.04)
    assert pc.actions == []
    stream.pointer("click", 0.7, 0.4)
    assert pc.actions[0] == ("move", (380, 180))


def test_monitor_hides_protected_windows_and_rejects_interaction(pc):
    pc.windows[0] = replace(pc.panel, blocked=True)
    stream = select(pc)
    assert "微信" not in [item["label"] for item in stream.sources()]
    frame = stream.capture(FULL, 640, 80, raw=True)
    assert frame["image"].pixelColor(10, 10).red() < 100
    with pytest.raises(RuntimeError):
        stream.pointer("click", 0.1, 0.1)
    assert pc.actions == []


def test_pick_brings_up_app_without_pointer_click(pc):
    stream = select(pc)
    stream.capture(FULL, 640, 80)
    assert stream.pick(0.1, 0.1) == pc.items[3]["id"]
    assert pc.foreground == 12 and pc.actions == []
    with pytest.raises(RuntimeError):
        stream.pointer("down", 0.5, 0.5)
    frame = stream.capture(FULL, 800, 80)
    assert (frame["w"], frame["h"]) == (210, 210)


def test_disconnected_screen_or_reused_window_does_not_switch_target(pc):
    stream = select(pc, 2)
    pc.windows[0] = replace(pc.editor, pid=888)
    with pytest.raises(RuntimeError):
        stream.capture(FULL, 640, 80)
    with pytest.raises(RuntimeError):
        stream.select(pc.items[2]["id"])
    assert not pc.crops


def test_geometry_change_mid_capture_drops_pixels(pc):
    stream = select(pc, 2)
    pc.after_capture = lambda: pc.windows.__setitem__(
        0, replace(pc.editor, box=(150, 120, 600, 400))
    )
    with pytest.raises(ds.DesktopFrameChanged):
        stream.capture(FULL, 640, 80)


def test_lock_mid_capture_drops_pixels(pc):
    stream = select(pc)
    pc.after_capture = lambda: setattr(pc, "ok", False)
    with pytest.raises(RuntimeError):
        stream.capture(FULL, 640, 80)
    assert not stream.available()
    with pytest.raises(RuntimeError):
        stream.sources()
    assert len(pc.crops) == 1


def test_nonmatching_monitor_clicks_are_dropped(pc):
    stream = select(pc)
    stream.capture(FULL, 640, 80)
    pc.windows.reverse()
    with pytest.raises(RuntimeError):
        stream.pointer("click", 0.25, 0.25)
    assert not pc.actions


def test_drag_disconnect_releases_once_and_prevents_further_input(pc):
    stream = select(pc)
    stream.capture(FULL, 640, 80)
    stream.pointer("down", 0.5, 0.5)
    stream.pointer("move", 0.55, 0.5)
    stream.close()
    stream.close()
    assert pc.actions.count(("up", 0)) == 1
    assert not stream.available()
    with pytest.raises(RuntimeError):
        stream.pointer("click", 0.1, 0.1)


@pytest.mark.parametrize(
    "rect",
    [
        (False, 0, 1, 1),
        (),
        (0, 0, 0, 1),
        (0, 0, 2, 1),
        (0.6, 0, 0.5, 0.5),
        (0, 0, 0.5, float("nan")),
    ],
)
def test_bad_crop_never_hits_desktop(pc, rect):
    stream = select(pc)
    with pytest.raises(ValueError):
        stream.capture(rect, 640, 80)
    assert not pc.crops


@pytest.mark.parametrize("xy", [(True, 0), (-0.1, 0.1), (0.5, 1.01), (float("nan"), 0.5)])
def test_bad_pointer_does_not_inject(pc, xy):
    stream = select(pc)
    stream.capture(FULL, 640, 80)
    with pytest.raises(ValueError):
        stream.pointer("click", *xy)
    assert not pc.actions


def test_hidden_pairing_window_does_not_cover_app_in_front(pc):
    pc.windows[1] = replace(pc.editor, blocked=True)
    stream = select(pc)
    frame = stream.capture(FULL, 640, 80, raw=True)
    assert frame["image"].pixelColor(120, 120).red() == 255
    assert frame["image"].pixelColor(250, 120).red() < 100
    stream.pointer("click", 0.2, 0.25)
    assert pc.actions[-1] == ("click", 0)


def test_drag_keeps_initial_physical_origin_until_release(pc):
    stream = select(pc, 2)
    stream.capture(FULL, 640, 80)
    assert not stream.dragging
    stream.pointer("down", 0.5, 0.1)
    assert stream.dragging
    stream.pointer("move", 0.6, 0.1)
    pc.windows[0] = replace(pc.editor, box=(140, 100, 540, 300))
    stream.capture(FULL, 640, 80)
    stream.pointer("up", 0.7, 0.1)
    assert not stream.dragging
    assert pc.actions[-2:] == [("move", (380, 120)), ("up", 0)]


def test_drag_refuses_protected_or_outside_targets_and_releases(pc):
    stream = select(pc)
    stream.capture((0.1, 0.1, 0.6, 0.6), 640, 80)
    stream.pointer("down", 0.5, 0.5)
    with pytest.raises(RuntimeError):
        stream.pointer("move", 0.95, 0.5)
    assert not stream.dragging and pc.actions[-1] == ("up", 0)
    stream.pointer("down", 0.5, 0.5)
    pc.windows[0] = replace(pc.panel, blocked=True)
    with pytest.raises(RuntimeError):
        stream.pointer("move", 0.2, 0.2)
    assert not stream.dragging and pc.actions[-1] == ("up", 0)


def test_click_cannot_leave_zoomed_region_or_use_stale_view(pc):
    stream = select(pc)
    stream.capture((0.2, 0.2, 0.3, 0.3), 640, 80)
    with pytest.raises(RuntimeError):
        stream.pointer("click", 0.75, 0.4)
    assert not pc.actions


def test_select_disabled_or_minimized_window(pc):
    pc.windows[1] = replace(pc.editor, iconic=True)
    stream = select(pc, 2)
    assert pc.foreground == pc.editor.native
    stream.capture(FULL, 640, 80)
    pc.windows[0] = replace(pc.editor, iconic=True)
    with pytest.raises(RuntimeError):
        stream.capture(FULL, 640, 80)


@pytest.mark.skipif(ds.sys.platform != "win32", reason="Win32 DIB memory layout")
def test_bgra_capture_owns_pixels_after_bitmap_cleanup(monkeypatch):
    # Substitute an in-memory 2x2 DIB instead of ever opening a desktop DC.
    values = [0x00FF0000, 0x0000FF00, 0x000000FF, 0x00FFFFFF]
    pixels = (ds.ctypes.c_uint32 * 4)(*values)
    order = []

    def dib(dc, header, usage, ptr, section, offset):
        assert (header._obj.width, header._obj.height, header._obj.depth) == (2, -2, 32)
        ptr._obj.value = ds.ctypes.addressof(pixels)
        return 4

    def free(bitmap):
        pixels[:] = [0] * 4
        order.append("free")

    monkeypatch.setattr(ds.win32gui, "GetDC", lambda h: 1)
    monkeypatch.setattr(ds.win32gui, "ReleaseDC", lambda h, dc: order.append("release"))
    monkeypatch.setattr(ds, "_make_dc", lambda dc: 2)
    monkeypatch.setattr(ds, "_dib", dib)
    monkeypatch.setattr(ds, "_select", lambda dc, bmp: order.append(bmp) or 3)
    monkeypatch.setattr(ds, "_blit", lambda *args: True)
    monkeypatch.setattr(ds, "_flush", lambda: True)
    monkeypatch.setattr(ds, "_delete", free)
    monkeypatch.setattr(ds, "_delete_dc", lambda dc: order.append("delete"))
    image = ds._grab_visible((8, 10, 10, 12))
    assert image.pixelColor(0, 0).name() == "#ff0000"
    assert image.pixelColor(1, 0).name() == "#00ff00"
    assert image.pixelColor(0, 1).name() == "#0000ff"
    assert image.pixelColor(1, 1).name() == "#ffffff"
    assert order == [4, 3, "free", "delete", "release"]


@pytest.mark.skipif(ds.sys.platform != "win32", reason="Windows foreground permissions")
def test_declined_foreground_request_is_never_faked(monkeypatch):
    monkeypatch.setattr(ds, "_dpi", lambda ctx: 1)
    monkeypatch.setattr(ds.win32gui, "GetForegroundWindow", lambda: 2)
    monkeypatch.setattr(ds.win32gui, "IsIconic", lambda h: False)
    monkeypatch.setattr(ds.win32gui, "SetForegroundWindow", lambda h: False)
    monkeypatch.setattr(ds.time, "sleep", lambda n: None)
    item = ds._Item("window", 1, (0, 0, 10, 20), 3, "编辑器")
    with pytest.raises(RuntimeError, match="未切换"):
        ds._Windows().activate(item)


@pytest.mark.skipif(ds.sys.platform != "win32", reason="Win32 in-memory GDI")
def test_native_bitmap_transfer_from_memory_only(monkeypatch):
    # Source is a newly allocated, synthetic GDI memory bitmap. No display DC.
    memory = ds._make_dc(None)
    data = ds._ptr()
    info = ds._DibInfo(ds.ctypes.sizeof(ds._DibInfo), 8, -4, 1, 32)
    bitmap = ds._dib(memory, ds.ctypes.byref(info), 0, ds.ctypes.byref(data), None, 0)
    assert bitmap and data.value
    old = ds._select(memory, bitmap)
    try:
        pixels = (ds.ctypes.c_uint32 * 32).from_address(data.value)
        for pos in range(32):
            pixels[pos] = 0x00FF0000 + pos
        monkeypatch.setattr(ds.win32gui, "GetDC", lambda handle: memory)
        monkeypatch.setattr(ds.win32gui, "ReleaseDC", lambda handle, dc: None)
        image = ds._grab_visible((0, 0, 8, 4))
    finally:
        ds._select(memory, old)
        ds._delete(bitmap)
        ds._delete_dc(memory)
    assert image.pixelColor(7, 3).name() == "#ff001f"
    assert QImage.fromData(ds._encode(image, 80)).width() == 8


@pytest.mark.skipif(ds.sys.platform != "win32", reason="Windows desktop guard")
@pytest.mark.parametrize(
    "active,error,expected",
    [
        ("Default", False, True),
        ("Winlogon", False, False),
        ("Default", True, False),
    ],
)
def test_locked_or_inaccessible_input_desktop_never_passes(monkeypatch, active, error, expected):
    from types import SimpleNamespace

    current = SimpleNamespace(CloseDesktop=lambda: None)
    own = SimpleNamespace(Detach=lambda: None)

    def open_desktop(*args):
        if error:
            raise PermissionError()
        return current

    monkeypatch.setattr(ds.win32service, "OpenInputDesktop", open_desktop)
    monkeypatch.setattr(ds.win32service, "GetThreadDesktop", lambda tid: own)
    monkeypatch.setattr(
        ds.win32service,
        "GetUserObjectInformation",
        lambda d, flag: active if d is current else "Default",
    )
    monkeypatch.setattr(ds.win32gui, "GetForegroundWindow", lambda: 0)
    assert ds.desktop_available() is expected
