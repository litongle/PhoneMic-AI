"""Synthetic desktop over the real encrypted browser connection, including the AI drawer."""

import sys
import time

import pytest
from PySide6.QtGui import QImage
from playwright.sync_api import expect

from phonemic.server import api
from phonemic.gui import desktop_source
import test_composer_wire as wire
from test_desktop_link import Source

paired = wire.paired
Desktop = wire.Desktop

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows desktop")


class FakeScreen(Source):
    def __init__(self):
        super().__init__()
        image = QImage(800, 480, QImage.Format.Format_RGB32)
        image.fill(0xFF2473BF)
        self.raw = image
        self.image = desktop_source._encode(image, 80)

    def capture(self, *args, **kw):
        data = super().capture(*args, **kw)
        if kw.get("raw"):
            data.pop("jpeg")
            return data | dict(image=self.raw)
        return data | dict(jpeg=self.image)


@pytest.fixture
def simulated(page, paired, monkeypatch):
    old = Desktop.emit
    fake = FakeScreen()
    paired.screen = fake
    paired.bid = None
    paired.raw_events = []

    def receive(self, event, payload=None):
        self.raw_events.append(event)
        if event == "desktop_request":
            self.bid = payload
        old(self, event, payload)

    monkeypatch.setattr(Desktop, "emit", receive)
    monkeypatch.setattr(desktop_source, "DesktopSource", lambda: fake)
    return paired


def test_external_refused_by_server_even_without_client_guard(page, simulated):
    page.locator("#pm-legacy").click()
    expect(page.locator("#pm-desktop")).to_be_visible()
    # Localhost is intentionally not a physical LAN peer.
    page.wait_for_function(
        "!document.querySelector('#dv-start').offsetWidth || document.querySelector('#dv-start').disabled"
    )
    assert not simulated.bid and not simulated.screen.calls


def exercise_floating_mouse(page, source, *, touch=False):
    """Use the live encrypted connection and a synthetic receiver, including in the APK."""
    page.locator("#dv-control").click()
    expect(page.locator("#dv-pad")).to_be_visible()
    expect(page.locator("#dv-pointer")).to_be_visible()
    canvas = page.locator("#dv-canvas")
    box = canvas.bounding_box()
    center_x = box["x"] + box["width"] / 2
    center_y = box["y"] + box["height"] / 2

    def wait_for(kind):
        for _ in range(150):
            events = [call for call in source.calls if call[0] != "capture"]
            if events and events[-1][0] == kind:
                return events
            page.wait_for_timeout(10)
        raise AssertionError((kind, events))

    page.mouse.move(center_x - 22, center_y)
    page.mouse.down()
    page.mouse.move(center_x + 18, center_y)
    page.mouse.up()
    events = wait_for("move")
    assert all(event[0] == "move" for event in events)
    target = events[-1][1:3]
    assert target[0] > 0.51
    # The finger taps left of center, the actual click must be on the right.
    click = page.touchscreen.tap if touch else page.mouse.click
    click(center_x - 55, center_y)
    events = wait_for("click")
    assert events[-1][1:3] == pytest.approx(target)
    if touch:
        page.locator("#dv-right").tap()
    else:
        page.locator("#dv-right").click()
    events = wait_for("right")
    assert [event[0] for event in events if event[0] != "move"] == ["click", "right"]
    assert events[-1][1:3] == pytest.approx(target)


def test_pair_approve_frame_draft_and_stop(page, simulated, monkeypatch):
    monkeypatch.setattr(api, "check_lan", lambda *a: True)
    page.locator("#pm-text").fill("未提交的草稿")
    page.locator("#pm-legacy").click()
    page.locator("#dv-start").click()
    for _ in range(100):
        if simulated.bid:
            break
        time.sleep(0.01)
    assert simulated.bid and not simulated.screen.calls
    simulated.bid["decide"](True)
    page.wait_for_function(
        "document.querySelector('#pm-desktop').dataset.active==='yes'"
    )
    page.wait_for_function("""() => {
        let c=document.querySelector('#dv-canvas');
        return c && c.width>2 && c.getContext('2d').getImageData(c.width>>1,c.height>>1,1,1).data[2]>135;
    }""")
    exercise_floating_mouse(page, simulated.screen)
    page.locator("#dv-input").click()
    expect(page.locator("#dv-pad")).to_be_hidden()
    expect(page.locator("#pm-text")).to_have_value("未提交的草稿")
    expect(page.locator("#pm-text")).to_be_visible()
    page.locator("#pm-text").fill("一边看一边写")
    page.locator("#pm-fill").click()
    expect(page.locator("#pm-text")).to_have_value("")
    assert simulated.deliveries[-1]["text"] == "一边看一边写"
    page.evaluate("window.phoneMicStopDesktop()")
    for _ in range(100):
        if simulated.screen.closed:
            break
        time.sleep(0.01)
    assert simulated.screen.closed


def test_approval_denied_keeps_original_input_available(page, simulated, monkeypatch):
    monkeypatch.setattr(api, "check_lan", lambda *a: True)
    page.locator("#pm-legacy").click()
    page.locator("#dv-start").click()
    for _ in range(120):
        if simulated.bid:
            break
        time.sleep(0.01)
    assert simulated.bid
    page.locator("#input-box").fill("待确认不应转发按键")
    page.wait_for_timeout(100)
    assert not any(
        k in ("preview", "key", "send", "mouse") for k in simulated.raw_events
    )
    simulated.bid["decide"](False)
    expect(page.locator("#dv-start")).to_be_visible()
    assert not simulated.screen.calls
    page.locator("#input-box").fill("")
    page.locator("#return-to-composer").click()
    page.locator("#pm-text").fill("输入仍然可用")
    page.locator("#pm-fill").click()
    expect(page.locator("#pm-text")).to_have_value("")
    assert simulated.deliveries[-1]["text"] == "输入仍然可用"


def test_window_click_zoom_crop_to_shared_draft(page, simulated, monkeypatch):
    monkeypatch.setattr(api, "check_lan", lambda *a: True)
    page.locator("#pm-text").fill("请看图")
    page.locator("#pm-legacy").click()
    page.locator("#dv-start").click()
    for _ in range(120):
        if simulated.bid:
            break
        time.sleep(0.01)
    assert simulated.bid
    simulated.bid["decide"](True)
    page.wait_for_function(
        "document.querySelector('#dv-stats').textContent.includes('ms')"
    )
    page.locator("#dv-sources button").last.click()
    expect(page.locator("#dv-sources button").last).to_have_attribute(
        "aria-pressed", "true"
    )
    page.wait_for_function(
        "document.querySelector('#dv-stats').textContent.includes('ms')"
    )
    page.locator("#dv-more").click()
    page.locator("#dv-in").click()
    page.locator("#dv-close").click()
    for _ in range(120):
        if any(
            c[0] == "capture" and min(c[1][2:]) < 0.95 for c in simulated.screen.calls
        ):
            break
        time.sleep(0.02)
    assert any(
        c[0] == "capture" and min(c[1][2:]) < 0.95 for c in simulated.screen.calls
    )
    page.locator("#dv-crop").click()
    rect = page.locator("#dv-canvas").bounding_box()
    page.mouse.move(rect["x"] + rect["width"] * 0.30, rect["y"] + rect["height"] * 0.44)
    page.mouse.down()
    page.mouse.move(
        rect["x"] + rect["width"] * 0.68, rect["y"] + rect["height"] * 0.54, steps=4
    )
    page.mouse.up()
    page.locator("#dv-attach").click()
    expect(page.locator("#pm-photos img")).to_have_count(1)
    expect(page.locator("#pm-text")).to_have_value("请看图")
    assert not simulated.deliveries
    page.locator("#pm-fill").click()
    expect(page.locator("#pm-text")).to_have_value("")
    action = simulated.deliveries[-1]
    assert action["images"][0].startswith(b"\x89PNG") and not action["submit"]
    page.locator("#pm-legacy").click()
    page.locator("#dv-stop").click()
