"""Real mobile HTML + paired WebSocket + MessagePack. Only PC side effects are mocked."""
import sys
from threading import Event

import pytest
from playwright.sync_api import expect

from conftest import get_test_port, shutdown_server, wait_for_server_ready
from phonemic.server import api
from phonemic.tunnel.e2ee import SecureChannel

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows input page")


class Desktop:
    def __init__(self):
        self.target = "first"
        self.deliveries = []
        self.previews = []
        self.snip = None
        self.cancellations = []
        self.disconnected = Event()
        self.pin_seen = False

    def emit(self, event, payload=None):
        if event == "disconnect":
            self.disconnected.set()
        if event == "approval_snapshot" and payload.get("items"):
            self.approval = payload["items"][0]
        if event != "compose":
            return
        command, active, reply = payload
        assert active()
        action = command["action"]
        if action == "status":
            reply(dict(type="compose_target", token=self.target, app="Editor", title=self.target, blocked=""))
        if action == "snip":
            self.snip = command["id"],reply
        if action == "cancel_snip" and self.snip and self.snip[0] == command["id"]:
            self.cancellations.append(command["id"])
            self.snip[1](dict(type="compose_result",id=command["id"],ok=False,
                              cancelled=True,message="截图已取消"))
            self.snip = None
        if action == "preview":
            self.previews.append(command)
        if action == "deliver":
            self.deliveries.append(command)
            reply(dict(type="compose_result", id=command["id"], ok=True, message="完成"))


@pytest.fixture
def paired(page, tmp_path):
    desktop = Desktop()
    port = get_test_port()
    host = "127.0.0.1"
    sc = SecureChannel(auth_method="tofu")
    api.set_bridge(desktop)
    api.set_secure_channel(sc)
    api.start_server(host, port, desktop)
    errors = []
    page.on('pageerror', lambda e: errors.append(str(e)))
    try:
        assert wait_for_server_ready(host, port)
        page.set_default_timeout(6000)
        page.set_viewport_size({"width":390,"height":844})
        page.goto(f"http://{host}:{port}/")
        expect(page.locator("#approval-overlay")).to_be_visible()
        expect(page.locator("#pm-composer")).to_be_hidden()
        assert page.locator("#approval-pin").inner_text() == str(desktop.approval["pin"])
        api.resolve_approval(desktop.approval["id"], True)
        expect(page.locator("#pm-to")).to_contain_text("Editor")
        yield desktop
        assert not errors
    finally:
        page.close()
        # Let the WebSocket close handshake finish before asking Uvicorn to
        # stop. Otherwise both endpoints may send close at the same time.
        desktop.disconnected.wait(2)
        shutdown_server()
        api.set_secure_channel(None)


def test_cross_device_writing(page, paired, tmp_path, monkeypatch):
    apk = tmp_path / "PhoneMic-Android.apk"
    apk.write_bytes(b"stand-in")
    monkeypatch.setattr(api, "_android_apk", lambda: apk)
    page.locator("#pm-text").fill("说话同步")
    page.wait_for_timeout(180)
    assert paired.previews[-1]["text"] == "说话同步"
    paired.target = "second"
    expect(page.locator("#pm-to")).to_contain_text("second")
    assert not paired.deliveries
    page.locator("#pm-fill").click()
    expect(page.locator("#pm-text")).to_have_value("")
    assert paired.deliveries[0]["target"] == "second"
    assert paired.deliveries[0]["submit"] is False
    page.locator("#pm-legacy").click()
    expect(page.locator("#input-box")).to_be_visible()
    with page.expect_download() as saved:
        page.locator("#get-android").click()
    assert saved.value.path().read_bytes() == apk.read_bytes()
    page.locator("#input-box").fill("保留旧草稿")
    page.locator("#return-to-composer").click()
    expect(page.locator("#pm-text")).to_be_hidden()
    page.locator("#input-box").fill("")
    page.locator("#return-to-composer").click()
    expect(page.locator("#pm-text")).to_be_visible()


def test_cancel_round_trip_and_new_input(page, paired):
    page.locator("#pm-text").fill("没有丢失")
    page.locator("#pm-snip").click()
    page.locator("#pm-cancel-snip").click()
    expect(page.locator("#pm-text")).to_be_editable()
    page.locator("#pm-fill").click()
    expect(page.locator("#pm-text")).to_have_value("")
    assert paired.cancellations and paired.deliveries[0]["text"] == "没有丢失"
    page.locator("#pm-reedit").click()
    expect(page.locator("#pm-text")).to_have_value("没有丢失")
    assert len(paired.deliveries) == 1


def test_multiframe_images_and_explicit_submit(page, paired):
    assert page.evaluate("""async () => {
        const c = document.createElement('canvas'); c.width = 400; c.height = 400;
        const ctx = c.getContext('2d'), d = ctx.createImageData(400,400);
        for(let i=0;i<d.data.length;i++) d.data[i]=i%4===3?255:Math.random()*255;
        ctx.putImageData(d,0,0);
        const img = await new Promise(resolve=>c.toBlob(resolve));
        const file = new File([img],"无标题.png",{type:"image/png"});
        return phoneMicShare("测试中文\\n截图", [file,file]);
    }""")
    page.locator("#pm-send").click()
    assert not paired.deliveries
    page.locator("#pm-confirm").click()
    expect(page.locator("#pm-text")).to_have_value("")
    assert len(paired.deliveries) == 1
    command = paired.deliveries[0]
    assert command["text"] == "测试中文\n截图" and command["submit"]
    a,b = command["images"]
    assert a == b and len(a)>131072 and a.startswith(b"\x89PNG")
