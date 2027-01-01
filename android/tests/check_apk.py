"""Exercise the actual signed APK's bundled HTML in headless Chromium.

This intentionally covers the APK assets, the pairing protocol and composer.
Android's native Activity, camera and URI permission prompts require a real device.
"""
import sys
import time
from unittest.mock import patch
from pathlib import Path
from urllib.parse import urlparse
from zipfile import ZipFile

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT))
from conftest import get_test_port, shutdown_server, wait_for_server_ready
from phonemic.server import api
from phonemic.tunnel.e2ee import SecureChannel
from test_composer_wire import Desktop
from test_desktop_wire import FakeScreen, exercise_floating_mouse


def import_status(page):
    # Playwright wait_for_function uses eval. The packaged page intentionally blocks it.
    return page.evaluate("""async () => {
        for (let i = 0; i < 100; i++) {
            if (['failed', 'ok'].includes(window._pmImport)) break;
            await new Promise(r => setTimeout(r, 40));
        }
        return window._pmImport;
    }""")


def check(browser, mode):
    desktop, host, port = Desktop(), "127.0.0.1", get_test_port()
    channel = SecureChannel(auth_method=mode)
    origin = f"http://{host}:{port}"
    url = channel.append_to_url(origin + "/")
    prefix = urlparse(url).path
    csp = ("default-src 'none'; base-uri 'none'; script-src 'self' 'unsafe-inline'; "
           "style-src 'unsafe-inline'; img-src data: blob:; "
           f"connect-src 'self' ws://{host}:{port}; form-action 'none'")
    page = browser.new_page(viewport={"width": 360, "height": 640}, is_mobile=True, has_touch=True)
    # Playwright's synthetic first response lacks a local network address. Grant
    # only this ephemeral browser context's test origin local-network access.
    page.context.grant_permissions(["local-network-access"], origin=origin)
    errors = []
    page.set_default_timeout(6000)
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)

    def local_client(route):
        request = urlparse(route.request.url)
        assert request.path.startswith(prefix) and request.netloc == f"{host}:{port}"
        name = request.path[len(prefix):]
        if name == "draft/example/0":
            return route.fulfill(content_type="image/png", body=(ROOT / "LOGO.png").read_bytes())
        if name == "draft/bad/0":
            return route.fulfill(content_type="image/png", body=b"not an image")
        asset = {"": "mobile.html", "api/lang.json": "lang.json"}.get(name, name)
        mime = {"mobile.html": "text/html", "lang.json": "application/json"}.get(asset, "application/javascript")
        with ZipFile(ROOT / "outputs" / "PhoneMic-Android.apk") as package:
            content = package.read("assets/" + asset)
        route.fulfill(body=content, content_type=mime + "; charset=utf-8", headers={"Content-Security-Policy": csp})

    api.set_secure_channel(channel)
    api.start_server(host, port, desktop)
    try:
        assert wait_for_server_ready(host, port, channel.secret_path)
        page.route("**/*", local_client)
        page.goto(url)
        if mode == "tofu":
            expect(page.locator("#approval-overlay")).to_be_visible()
            assert page.evaluate("window.importAndroidDraft('测试', 0, 'before')") is False
            assert page.locator("#approval-pin").inner_text() == str(desktop.approval["pin"])
            api.resolve_approval(desktop.approval["id"], True)
        expect(page.locator("#pm-to")).to_contain_text("Editor")
        assert page.evaluate("window.importAndroidDraft('不应写入', 1, 'bad')")
        assert import_status(page) == "failed"
        expect(page.locator("#pm-text")).to_have_value("")
        assert not desktop.deliveries
        assert page.evaluate("window.importAndroidDraft('图文草稿', 1, 'example')")
        assert import_status(page) == "ok"
        expect(page.locator("#pm-text")).to_have_value("图文草稿")
        assert page.evaluate("window.importAndroidDraft('测试'.repeat(6000), 0, 'long')")
        assert import_status(page) == "failed"
        expect(page.locator("#pm-text")).to_have_value("图文草稿")
        assert not desktop.deliveries
        page.locator("#pm-fill").click()
        expect(page.locator("#pm-text")).to_have_value("")
        assert len(desktop.deliveries) == 1
        cmd = desktop.deliveries[0]
        assert cmd["text"] == "图文草稿" and not cmd["submit"]
        assert len(cmd["images"]) == 1 and cmd["images"][0].startswith(b"\x89PNG")
        page.locator("#pm-reedit").click()
        expect(page.locator("#pm-text")).to_have_value("图文草稿")
        expect(page.locator("#pm-photos img")).to_have_count(0)
        desktop.target = "新会话"
        expect(page.locator("#pm-to")).to_contain_text("新会话")
        page.locator("#pm-snip").click()
        page.locator("#pm-cancel-snip").click()
        expect(page.locator("#pm-text")).to_be_editable()
        page.locator("#pm-text").fill("修改以后")
        page.locator("#pm-fill").click()
        expect(page.locator("#pm-text")).to_have_value("")
        assert len(desktop.cancellations) == 1
        assert len(desktop.deliveries) == 2
        assert desktop.deliveries[-1]["text"] == "修改以后"
        assert desktop.deliveries[-1]["target"] == "新会话"
        page.locator("#pm-history").click()
        expect(page.locator("#pm-records button")).to_have_count(2)
        page.locator("#pm-records button").last.click()
        expect(page.locator("#pm-text")).to_have_value("图文草稿")
        # Use a synthetic source only. Never expose the local machine to a test phone.
        from phonemic.gui import desktop_source
        source=FakeScreen()
        received=[]
        original=desktop.emit
        def events(name,payload=None):
            if name=="desktop_request":
                received.append(payload)
            original(name,payload)
        with patch.object(api,"check_lan",return_value=True), \
             patch.object(desktop_source,"DesktopSource",return_value=source), \
             patch.object(desktop,"emit",events):
            page.locator("#pm-legacy").click()
            page.locator("#dv-start").click()
            for _ in range(150):
                if received:
                    break
                time.sleep(.01)
            assert received and not source.calls
            received[0]["decide"](True)
            expect(page.locator("#pm-desktop")).to_have_attribute("data-active","yes")
            expect(page.locator("#dv-canvas")).to_be_visible()
            for _ in range(100):
                if page.evaluate("""() => {
                    const c=document.getElementById('dv-canvas');
                    return c.width>2 && c.getContext('2d').getImageData(c.width>>1,c.height>>1,1,1).data[2]>135;
                }"""):
                    break
                page.wait_for_timeout(30)
            else:
                raise AssertionError("missing desktop frame")
            page.locator("#dv-full").click()
            exercise_floating_mouse(page, source, touch=True)
            page.locator("#dv-input").click()
            expect(page.locator("#dv-pad")).to_be_hidden()
            expect(page.locator("#pm-text")).to_have_value("图文草稿")
            expect(page.locator("#pm-text")).to_be_visible()
            page.locator("#pm-legacy").click()
            expect(page.locator("#dv-pad")).to_be_visible()
            page.evaluate("phoneMicStopDesktop()")
            for _ in range(150):
                if source.closed:
                    break
                time.sleep(.01)
            assert source.closed
        assert not errors, errors
        print(f"APK bundled UI: {mode} pairing, sharing, synthetic desktop, floating mouse, fullscreen and AI drawer passed")
    finally:
        # Finish the WebSocket handshake before tearing down the browser's
        # network stack. A forced close can race Uvicorn shutdown on Windows.
        if api.request_client_rescan():
            desktop.disconnected.wait(2)
        page.close()
        shutdown_server()
        api.set_secure_channel(None)


if __name__ == "__main__":
    with sync_playwright() as browser_engine:
        chromium = browser_engine.chromium.launch()
        try:
            for auth in ["tofu", "url_fragment"]:
                check(chromium, auth)
        finally:
            chromium.close()
