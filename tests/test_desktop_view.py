"""Simulated paired video and pointer tests. Never capture or control a real desktop."""

from pathlib import Path

import pytest

pytest.importorskip("playwright")
FRAGMENT = Path(__file__).parents[1] / "phonemic/resources/desktop.html"


@pytest.fixture
def phone(page):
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
    phone.locator("#dv-control").click()
    phone.evaluate("touch('down',.5,.5);touch('move',.65,.5);touch('cancel',.65,.5)")
    kinds = phone.evaluate("sent.filter(f=>f.action==='pointer').map(f=>f.kind)")
    assert kinds[0] == "down" and kinds[-1] == "up"
    assert phone.evaluate("sent.filter(f=>f.action==='pointer').every(f=>f.scene===7)")
    phone.evaluate("viewer.connected(false)")
    assert not phone.evaluate("viewer.isActive()")
    assert phone.locator("#dv-canvas").is_hidden()


def test_scene_change_does_not_click_through(phone):
    start(phone)
    phone.locator("#dv-control").click()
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
    phone.locator("#dv-control").click()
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
