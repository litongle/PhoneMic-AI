"""Simulated paired video and pointer tests. Never capture or control a real desktop."""

from pathlib import Path

import pytest

pytest.importorskip("playwright")
FRAGMENT = Path(__file__).parents[1] / "phonemic/resources/desktop.html"


@pytest.fixture
def phone(page):
    return mount_phone(page)


def mount_phone(page):
    page.set_default_timeout(3000)
    page.set_viewport_size({"width": 390, "height": 780})
    page.set_content(
        """<!doctype html>
       <style>
       body { margin:0 } #app { display:flex; flex-direction:column; height:100dvh }
       #chat-list { flex:1; display:flex } #bottom-bar {height:60px}
       </style>
       <div id="app"><div id="pm-toolbox-header">PhoneMic</div>
       <div id="chat-list">old record</div><div id="bottom-bar"></div></div>
    """
        + FRAGMENT.read_text(encoding="utf-8")
    )
    page.evaluate("""() => {
        window.sent=[]; window.files=[]; window.flags=[];
        window.viewer=mountDesktop({
            send(f){ sent.push(f); return true; },
            input(){ flags.push("input"); }, home(){ flags.push("home"); },
            tools(){ flags.push("tools"); }, full(f){ flags.push(f); },
            async attach(f){ files.push(f); return true; }
        });
        window.state=(state='active',source='main')=>viewer.handle({
            type:'desktop_state',state,source,
            sources:[{kind:'monitor',id:'main',label:'主屏幕'},
                     {kind:'window',id:'ai',label:'Codex · 测试'}]
        });
        window.frame=async (source='main',seq=1,rect=[0,0,1,1],image=true,scene=7) => {
            const canvas=document.createElement('canvas');
            canvas.width=960; canvas.height=540;
            const ctx=canvas.getContext('2d');
            ctx.fillStyle='#fafafa'; ctx.fillRect(0,0,960,540);
            ctx.fillStyle='#123abc';ctx.fillRect(40,10,250,300);
            const blob=await new Promise(r=>canvas.toBlob(r,'image/jpeg'));
            viewer.handle({type:'desktop_frame',source,seq,scene,stamp:seq*8,w:1920,h:1080,rect,rtt:12,
                kind:source==='main'?'monitor':'window',
                jpeg:image?new Uint8Array(await blob.arrayBuffer()):undefined});
        };
        window.touch=(action,x,y,id=1)=>{
            const canvas=document.querySelector('#dv-canvas'),box=canvas.getBoundingClientRect();
            canvas.dispatchEvent(new PointerEvent('pointer'+action, {
                pointerId:id,pointerType:'touch',isPrimary:id===1,bubbles:true,
                clientX:box.left+box.width*x,clientY:box.top+box.height*y,
                button:0,buttons:action==='up'?0:1
            }));
        };
        viewer.connected(true);viewer.show();state("idle");
    }""")
    return page


def start(phone):
    phone.locator("#dv-start").click()
    phone.evaluate("state(); frame()")
    phone.wait_for_function("sent.some(f=>f.action==='ack' && f.seq===1)")


def enable_direct(phone):
    """The original touch-at-point mode is still available as an explicit choice."""
    phone.locator("#dv-more").click()
    phone.locator("#dv-mode-touch").click()
    phone.locator("#dv-close").click()
    phone.locator("#dv-control").click()


def mouse(phone):
    start(phone)
    phone.locator("#dv-control").click()
    phone.evaluate("""() => {
      window.moves=()=>sent.filter(f=>f.action==='pointer');
      window.pad=(name,action,x=0,y=0,id=11)=>{
        const el=document.getElementById('dv-'+name),rect=el.getBoundingClientRect();
        el.dispatchEvent(new PointerEvent('pointer'+action,{
            pointerId:id,pointerType:'touch',button:0,clientX:rect.left+18+x,
            clientY:rect.top+20+y,bubbles:true,cancelable:true
        }));
      };
    }""")


def test_floating_default_tap_clicks_cursor_and_swipe_only_moves(phone):
    mouse(phone)
    assert phone.locator("#dv-pad").is_visible()
    assert phone.locator("#dv-pointer").is_visible()
    phone.evaluate("touch('down',.25,.5);touch('up',.25,.5)")
    first = phone.evaluate("moves()[0]")
    assert first["kind"] == "click"
    assert (first["x"], first["y"]) == pytest.approx((0.5, 0.5), abs=0.005)
    phone.evaluate("touch('down',.2,.5);touch('move',.35,.5);touch('up',.35,.5)")
    events = phone.evaluate("moves()")
    assert events[1:] and all(e["kind"] == "move" for e in events[1:])
    last = events[-1]
    assert 0.6 < last["x"] < 0.8
    phone.evaluate("touch('down',.88,.5);touch('up',.88,.5)")
    assert phone.evaluate("moves().at(-1).kind") == "click"
    assert phone.evaluate("moves().at(-1).x") == pytest.approx(last["x"])
    assert phone.evaluate("moves().every(f=>f.source==='main' && f.scene===7)")


def test_pointer_gestures_reject_hold_jitter_pinch_and_cancel(phone):
    mouse(phone)
    phone.evaluate("touch('down',.7,.5)")
    phone.wait_for_timeout(400)
    phone.evaluate("""() => {
        touch('up',.7,.5);
        touch('down',.4,.5);touch('cancel',.4,.5);
        touch('down',.4,.5);touch('move',.52,.5);touch('move',.4,.5);touch('up',.4,.5);
        touch('down',.4,.5);touch('down',.6,.5,2);touch('move',.3,.5);
        touch('up',.3,.5);touch('up',.6,.5,2);
    }""")
    assert phone.evaluate("moves().every(f=>f.kind==='move')")
    phone.locator("#dv-more").click()
    phone.locator("#dv-tap-click").uncheck()
    phone.locator("#dv-close").click()
    phone.evaluate("touch('down',.44,.5);touch('up',.44,.5)")
    assert phone.evaluate("moves().every(f=>f.kind==='move')")
    phone.locator("#dv-left").click()
    assert phone.evaluate("moves().at(-1).kind") == "click"


def test_floating_buttons_use_same_point_without_moving_to_finger(phone):
    mouse(phone)
    phone.evaluate(
        "point={type:'desktop_cursor',source:'main',scene:7,cursor:[.33,.42]};viewer.handle(point)"
    )
    phone.locator("#dv-left").click()
    phone.locator("#dv-right").click()
    phone.evaluate(
        "pad('scroll','down');pad('scroll','move',0,-32);pad('scroll','up',0,-32)"
    )
    events = phone.evaluate("moves()")
    assert [e["kind"] for e in events] == ["click", "right", "wheel"]
    assert all((f["x"], f["y"]) == pytest.approx((0.33, 0.42)) for f in events)
    assert events[-1]["delta"] > 0


def test_dragging_left_releases_once_at_the_pointer_on_interrupt(phone):
    mouse(phone)
    phone.evaluate(
        "pad('left','down');pad('left','move',-28,0);window.dispatchEvent(new Event('blur'));pad('left','up',-28,0)"
    )
    events = phone.evaluate("moves()")
    assert [e["kind"] for e in events] == ["down", "move", "up"]
    assert events[-1]["x"] < events[0]["x"]
    assert events[-1]["x"] == pytest.approx(events[1]["x"])


def test_two_thumb_drag_and_return_to_view_do_not_click(phone):
    mouse(phone)
    phone.evaluate("""() => {
        pad('left','down');
        touch('down',.1,.5);touch('move',.22,.5);touch('up',.22,.5);
        touch('down',.5,.5);touch('move',.58,.5);touch('up',.58,.5);
        pad('left','up');
    }""")
    events = phone.evaluate("moves()")
    assert [e["kind"] for e in events] == ["down", "move", "move", "up"]
    assert events[-1]["x"] == pytest.approx(0.7, abs=0.002)
    phone.evaluate("pad('left','down');pad('left','move',-30,0)")
    phone.locator("#dv-view").click()
    phone.evaluate("pad('left','up',-30,0)")
    assert phone.evaluate("moves().slice(4).map(e=>e.kind)") == ["down", "move", "up"]
    assert phone.locator("#dv-pad").is_hidden()


def test_floating_cursor_clamps_and_reverses_at_viewport_edges(phone):
    mouse(phone)
    phone.evaluate("""() => {
        touch('down',.1,.5);touch('move',.93,.5);touch('move',.83,.5);touch('up',.83,.5);
        viewer.handle({type:'desktop_cursor',source:'main',scene:7,cursor:[.1,.9]});
        touch('down',.4,.5);touch('up',.4,.5);
    }""")
    move, reverse, click = phone.evaluate("moves()")
    assert 0.99 < move["x"] < 1
    assert reverse["x"] == pytest.approx(0.9, abs=0.002)
    assert click["x"] == reverse["x"]
    assert click["y"] == reverse["y"]
    phone.evaluate("""() => {
        touch('down',.4,.5);touch('down',.6,.5,2);
        touch('move',.3,.5);touch('move',.7,.5,2);
        touch('up',.3,.5);touch('up',.7,.5,2);
        touch('down',.1,.5);touch('move',.9,.5);touch('up',.9,.5);
    }""")
    # At 2× the rightmost visible pixel is three quarters of the desktop.
    assert 0.74 < phone.evaluate("moves().at(-1).x") <= 0.75


def test_floating_taps_cancel_on_scene_change_and_blocked_windows(phone):
    mouse(phone)
    phone.evaluate("pad('right','down');frame('main',2,[0,0,1,1],true,8)")
    phone.wait_for_function("sent.some(f=>f.action==='ack' && f.seq===2)")
    phone.evaluate(
        "pad('right','up');touch('down',.48,.5);frame('main',3,[0,0,1,1],true,9)"
    )
    phone.wait_for_function("sent.some(f=>f.action==='ack' && f.seq===3)")
    phone.evaluate("""() => {
        touch('up',.48,.5);
        pad('left','down');pad('left','move',20);
        viewer.handle({type:'desktop_frame',source:'main',seq:4,scene:9,
            kind:'monitor',w:1920,h:1080,rect:[0,0,1,1],blocked:true,format:'same'});
        pad('left','up',20);
    }""")
    assert phone.evaluate("moves().map(e=>e.kind)") == ["down", "move", "up"]
    assert phone.locator("#dv-control").is_disabled()
    assert phone.locator("#dv-pad").is_hidden()


def test_saved_mouse_settings_change_speed_and_restore_direct_mode(page):
    page.route(
        "https://phone.test/",
        lambda route: route.fulfill(body="<html></html>", content_type="text/html"),
    )
    page.goto("https://phone.test/")
    mount_phone(page)
    mouse(page)
    page.locator("#dv-more").click()
    page.locator("#dv-speed").press("Home")
    page.locator("#dv-tap-click").uncheck()
    assert page.locator("#dv-speed-label").inner_text() == "0.4×"
    page.locator("#dv-close").click()
    page.reload()
    mount_phone(page)
    mouse(page)
    page.evaluate("""() => {
        touch('down',.3,.5);touch('move',.55,.5);touch('up',.55,.5);
        touch('down',.4,.5);touch('up',.4,.5);
    }""")
    assert page.evaluate("moves().map(e=>e.kind)") == ["move"]
    assert page.evaluate("moves()[0].x") == pytest.approx(0.6, abs=0.002)
    page.locator("#dv-more").click()
    page.locator("#dv-mode-touch").click()
    page.reload()
    mount_phone(page)
    mouse(page)
    assert page.locator("#dv-pad").is_hidden()
    assert page.locator("#dv-wheel").is_visible()
    page.evaluate("touch('down',.23,.5);touch('up',.23,.5)")
    assert page.evaluate("moves()[0].x") == pytest.approx(0.23, abs=0.002)


def test_drag_grip_repositions_without_remote_input_and_survives_rotation(phone):
    mouse(phone)
    original = phone.locator("#dv-pad").bounding_box()
    phone.evaluate("pad('grip','down');pad('grip','move',-220,-140);pad('grip','up')")
    after = phone.locator("#dv-pad").bounding_box()
    assert after["x"] < original["x"] and after["y"] < original["y"]
    phone.locator("#dv-grip").click()
    assert phone.locator("#dv-left").is_hidden()
    phone.locator("#dv-grip").click()
    phone.locator("#dv-full").click()
    phone.set_viewport_size({"width": 844, "height": 390})
    phone.wait_for_function("""() => {
      const b=document.querySelector('#dv-pad').getBoundingClientRect(),s=document.querySelector('#dv-stage').getBoundingClientRect();
      return b.width>100 && b.left>=s.left && b.top>=s.top && b.right<=s.right && b.bottom<=s.bottom;
    }""")
    assert phone.evaluate("moves().length") == 0
    phone.locator("#dv-crop").click()
    assert phone.locator("#dv-pad").is_hidden()
    phone.locator("#dv-cancel").click()
    assert phone.locator("#dv-pad").is_visible()


def test_consent_unavailable_and_late_frames(phone):
    assert not phone.evaluate("sent.some(f=>f.action==='start')")
    phone.evaluate("state('unavailable')")
    assert (
        not phone.locator("#dv-start").is_visible()
        or phone.locator("#dv-start").is_disabled()
    )
    phone.evaluate("state('idle')")
    start(phone)
    phone.evaluate("frame('main',2,[0,0,1,1],false)")
    phone.wait_for_function("sent.some(f=>f.action==='ack'&&f.seq===2&&f.stamp===16)")
    phone.locator("#dv-records").click()
    assert phone.locator("#chat-list").is_visible()
    assert not phone.evaluate("viewer.isActive()")
    assert phone.evaluate("sent.some(f=>f.action==='stop')")
    phone.evaluate("state(); frame('main',3)")
    assert not phone.evaluate("viewer.isActive()")
    phone.evaluate("viewer.hide()")
    assert phone.locator("#pm-desktop").is_hidden()
    assert phone.locator("#chat-list").is_visible()


def test_view_does_not_click_and_control_releases_drag(phone):
    start(phone)
    phone.evaluate("touch('down',.5,.5); touch('up',.5,.5)")
    pick = phone.evaluate("sent.find(f=>f.action==='pick')")
    assert (
        pick["source"] == "main"
        and pick["scene"] == 7
        and pick["x"] == pytest.approx(0.5, abs=0.01)
    )
    assert not phone.evaluate("sent.some(f=>f.action==='pointer')")
    phone.evaluate("state('active','ai'); frame('ai',2)")
    phone.wait_for_function("sent.some(f=>f.action==='ack' && f.seq===2)")
    enable_direct(phone)
    phone.evaluate("touch('down',.5,.5);touch('move',.65,.5);touch('cancel',.65,.5)")
    kinds = phone.evaluate("sent.filter(f=>f.action==='pointer').map(f=>f.kind)")
    assert kinds[0] == "down" and kinds[-1] == "up"
    assert phone.evaluate("sent.filter(f=>f.action==='pointer').every(f=>f.scene===7)")
    phone.evaluate("viewer.connected(false)")
    assert not phone.evaluate("viewer.isActive()")
    assert phone.locator("#dv-canvas").is_hidden()


def test_scene_change_does_not_click_through(phone):
    start(phone)
    enable_direct(phone)
    phone.evaluate("touch('down',.5,.5);frame('main',2,[0,0,1,1],true,8)")
    phone.wait_for_function("sent.some(f=>f.action==='ack' && f.seq===2)")
    phone.evaluate("touch('up',.5,.5);touch('down',.5,.5);touch('move',.65,.5)")
    phone.evaluate("frame('main',3,[0,0,1,1],true,9)")
    phone.wait_for_function("sent.some(f=>f.action==='ack' && f.seq===3)")
    assert phone.evaluate(
        "sent.filter(f=>f.action==='pointer').every(f=>f.scene===8 && f.kind!=='click')"
    )
    phone.evaluate("touch('up',.65,.5)")
    assert phone.evaluate("sent.filter(f=>f.action==='pointer').at(-1).kind==='up'")
    assert phone.evaluate("!sent.some(f=>f.action==='pointer' && f.kind==='click')")


def test_mobile_sends_click_on_release_without_double_click_timer(phone):
    start(phone)
    phone.locator("#dv-control").click()
    events = phone.evaluate("""() => {
        touch('down',.4,.5);touch('up',.4,.5);
        const first=sent.filter(f=>f.action==='pointer').map(f=>f.kind);
        touch('down',.4,.5);touch('up',.4,.5);
        return [first,sent.filter(f=>f.action==='pointer').map(f=>f.kind)];
    }""")
    assert events == [["click"], ["click", "click"]]


def test_cursor_updates_use_only_the_displayed_source_and_scene(phone):
    start(phone)
    phone.evaluate("""() => {
      window.point=(source,scene)=>viewer.handle({type:'desktop_cursor',source,scene,cursor:[.6,.5]});
      point('foreign',7);point('main',9);
    }""")
    assert phone.locator("#dv-pointer").is_hidden()
    phone.evaluate("point('main',7)")
    assert phone.locator("#dv-pointer").is_visible()


def test_video_transparency_never_reveals_old_controls(phone):
    start(phone)
    phone.evaluate(
        "document.body.classList.add('pm-immersive');document.documentElement.classList.add('pm-avc')"
    )
    assert phone.locator("#pm-toolbox-header").is_hidden()
    assert phone.locator("#bottom-bar").is_hidden()
    phone.evaluate("document.body.classList.remove('pm-immersive')")
    assert phone.locator("#bottom-bar").is_visible()


def test_native_metadata_and_snapshot_fallback(phone):
    start(phone)
    phone.evaluate("""() => {
        viewer.handle({type:'desktop_frame',source:'main',seq:2,stamp:2,scene:3,
          kind:'monitor',w:1920,h:1080,rect:[0,0,1,1],native:'t1',format:'h264',
          encoder:'NVENC', vw:1920,vh:1080,rtt:18});
    }""")
    assert phone.evaluate("sent.some(f=>f.action==='ack'&&f.native==='t1'&&f.seq===2)")
    phone.locator("#dv-more").click()
    assert "NVENC" in phone.locator("#dv-diagnostics").inner_text()
    phone.locator("#dv-close").click()
    phone.locator("#dv-crop").click()
    assert phone.evaluate(
        "sent.some(f=>f.action==='native'&&f.op==='snapshot'&&f.id==='t1')"
    )


def test_pinch_zoom_preserves_coordinates_and_avoids_stray_clicks(phone):
    start(phone)
    enable_direct(phone)
    phone.evaluate("""() => {
      touch('down',.4,.5);touch('down',.6,.5,2);
      touch('move',.3,.5);touch('move',.7,.5,2);touch('up',.3,.5);touch('up',.7,.5,2);
    }""")
    phone.wait_for_function("sent.some(f=>f.action==='view'&&f.rect[2]<.6)")
    assert not phone.evaluate("sent.some(f=>f.action==='pointer')")
    phone.evaluate("frame('main',2,sent.filter(f=>f.action==='view').at(-1).rect)")
    phone.wait_for_function("sent.some(f=>f.action==='ack'&&f.seq===2)")
    phone.evaluate("touch('down',.75,.5);touch('up',.75,.5)")
    phone.wait_for_function("sent.some(f=>f.kind==='click')")
    click = phone.evaluate("sent.find(f=>f.kind==='click')")
    assert click["x"] == pytest.approx(0.625, abs=0.01)
    assert click["y"] == pytest.approx(0.5, abs=0.01)
    phone.locator("#dv-fit").click()
    phone.wait_for_function("sent.filter(f=>f.action==='view').at(-1).rect[2]===1")


def test_local_crop_and_fullscreen(phone):
    start(phone)
    phone.locator("#dv-full").click()
    assert phone.evaluate("flags.at(-1)") is True
    phone.locator("#dv-crop").click()
    phone.evaluate("touch('down',.35,.47); touch('move',.65,.54); touch('up',.65,.54)")
    phone.locator("#dv-attach").click()
    phone.wait_for_function("files.length===1")
    assert phone.evaluate("files[0].type==='image/png' && files[0].size>0")
    assert phone.evaluate("sent.some(f=>f.action==='view' && f.refresh)")
    assert not phone.evaluate("sent.some(f=>f.action==='pointer'||f.action==='pick')")
    phone.evaluate("viewer.hide()")
    assert phone.evaluate("flags.includes(false)")


def test_android_still_finishes_before_following_cursor_update(page):
    assets = Path(__file__).parents[1] / "android" / "native.js"
    page.set_content("<!doctype html><body></body>")
    page.add_script_tag(path=str(assets))
    frames = page.evaluate("""async () => {
        const channel=new MessageChannel();
        const pause=ms=>new Promise(resolve=>setTimeout(resolve,ms));
        window.dispatchEvent(new MessageEvent('message',{data:'phonemic-native-2.1',ports:[channel.port1]}));
        const history=[];
        window.fetch=async()=>{await pause(55);return new Response(new Uint8Array([1,2,3]));};
        phoneMicNative.start({id:'test'},async f=>{
            if (f.format==='png') await pause(35);
            history.push(f.seq);
        },()=>history.push('error'));
        for(const data of [{format:'png',seq:5,still:'video-still/test-5'}, {format:'same',seq:6}])
            channel.port2.postMessage(JSON.stringify({action:'frame',frame:{native:'test',...data}}));
        for(let i=0;i<100 && history.length<2;i++) await pause(20);
        phoneMicNative.close();
        return history;
    }""")
    assert frames == [5, 6]


def test_active_source_switch_stops_old_clicks_and_waits_for_frame(phone):
    start(phone)
    phone.locator("#dv-sources button").last.click()
    assert phone.evaluate("sent.some(f=>f.action==='select' && f.source==='ai')")
    phone.evaluate("frame('main',2)")
    phone.wait_for_function("sent.some(f=>f.action==='ack'&&f.seq===2)")
    phone.evaluate("touch('down',.5,.5);touch('up',.5,.5)")
    assert not phone.evaluate("sent.some(f=>f.action==='pick'||f.action==='pointer')")
    phone.evaluate("state('active','ai');frame('ai',3)")
    phone.wait_for_function("sent.some(f=>f.action==='ack'&&f.seq===3)")
    phone.locator("#dv-control").click()
    phone.evaluate("touch('down',.5,.5);touch('up',.5,.5)")
    phone.wait_for_function("sent.some(f=>f.kind==='click'&&f.source==='ai')")
