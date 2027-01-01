/* Paired PhoneMic WebSocket only. Images share the same ordered stream as text. */
window.attachComposer = function (client, statusEvent, closeEvent, legacyUI) {
    'use strict';
    const oldUI = document.getElementById('app');
    let view, viewer, video, pending, timer, generation = 0, classic = false, drawer = false;
    const back = document.createElement('button');
    back.id = 'return-to-composer';
    back.textContent = '返回 AI 输入';
    back.style.cssText = 'margin:8px auto;padding:10px 22px;min-height:42px;color:white;background:#2153dc;border:0;border-radius:24px;font:500 15px system-ui;flex:none';
    back.hidden = true;
    const bar = document.createElement('div');
    bar.id = 'pm-toolbox-header';
    bar.style.cssText = 'display:flex;align-items:center;justify-content:center;gap:8px;flex-wrap:wrap';
    bar.append(back);
    oldUI.insertBefore(bar, document.getElementById('chat-list'));
    const apk = back.cloneNode(false);
    apk.id = 'get-android';
    apk.textContent = '下载安卓 App';
    apk.style.background = '#31524a';
    bar.append(apk);
    apk.onclick = () => {
        if (apk.disabled || !client.getConnected()) return;
        apk.disabled = true;
        apk.textContent = '正在接收…';
        send('apk',{});
    };
    client.on('compose_apk', ({content}) => {
        if (!apk.disabled || apk.hidden) return;
        apk.disabled = false;
        if (!content?.length) {
            apk.textContent = '请从电脑获取 APK';
            return;
        }
        const link = document.createElement('a');
        link.href = URL.createObjectURL(new Blob([content],{type:'application/vnd.android.package-archive'}));
        link.download = 'PhoneMic-Android.apk';
        link.click();
        setTimeout(() => URL.revokeObjectURL(link.href),60000);
        apk.textContent = '重新下载 APK';
    });

    function openDrawer(focus = true) {
        if (!classic || !viewer || !viewer.isActive() ||
            document.body.classList.contains('file-transferring')) return false;
        if (document.getElementById('input-box').value) {
            back.textContent = '请先处理工具箱中的草稿';
            return false;
        }
        legacyUI?.hideAccessoryPanel();
        drawer = true;
        viewer.setDrawer(true);
        view.show(true);
        refresh();
        if (focus) document.getElementById('pm-text').focus();
        return true;
    }
    function mountViewer() {
        if (!window.mountDesktop || viewer) return;
        const native=window.phoneMicNative;
        let requesting=false, serial=0;
        function stopMedia() {
            serial++;
            requesting=false;
            native?.close();
            video?.close();
        }
        function command(frame) {
            if (!client.getConnected()) return false;
            if (frame.action === 'start') {
                requesting=true;
                serial++;
                frame.rtc = !!video?.supported;
                frame.device=!!native?.available;
                frame.native=frame.device && frame.native!==false;
            }
            if (frame.action === 'stop') stopMedia();
            return client.sendFrame({...frame,type:'desktop'});
        }
        client.on('desktop_identity', async data=>{
            if (!requesting || !native?.available || document.hidden) return;
            const ticket=serial;
            const proof=await native.sign(client.secure.desktopBinding(),data.challenge);
            if (requesting && serial===ticket && !document.hidden) command({action:'identity',...proof});
        });
        client.on('desktop_native', data=>{
            if (data.action==='close') {
                native?.close();
                viewer.handle({type:'native_closed'});
                return;
            }
            if (!viewer.isActive() || !native?.available || document.hidden || !requesting) return;
            video?.close();
            native.start(data,frame=>{
                if (viewer.isActive() && !document.hidden) return viewer.handle(frame);
            },id=>command({action:'native',op:'failed',id}));
        });
        client.on(closeEvent,stopMedia);
        viewer = window.mountDesktop({
            send:command, home:composer,
            input:()=>openDrawer(),
            attach:async file => {
                if (!view || !window.phoneMicShareReady() || !openDrawer(false)) return false;
                return await view.importShare('',[file]);
            },
            full:value=> {
                if (value) legacyUI?.hideAccessoryPanel();
                document.body.classList.toggle('pm-immersive',value);
            },
            tools:()=> {
                if (!window._accessoryPanel?.isVisible) legacyUI?.showAccessoryPanel();
                window._activatePanel?.('touchpad');
            }
        });
        video = window.phoneMicVideo?.(command,()=>viewer.isActive() && client.getConnected());
        client.on('desktop_state', frame=>{
            if (!['active','pending'].includes(frame.state) && frame.state!=='idle') stopMedia();
            if (frame.state!=='active') video?.close();
            viewer.handle(frame);
        });
        client.on('desktop_rtc', frame=>video?.negotiate(frame));
        client.on('desktop_cursor', frame=>viewer.handle(frame));
        client.on('desktop_frame', frame=>{
            if (video) video.frame(frame, data=>viewer.handle(data));
            else viewer.handle(frame);
        });
        window.phoneMicStopDesktop = () => {
            if (!classic) return;
            video?.close();
            viewer.hide();
            viewer.show();
        };
    }
    function composer() {
        if (document.body.classList.contains('file-transferring')) return false;
        if (classic && document.getElementById('input-box').value) {
            back.textContent = '请先处理工具箱中的草稿';
            return false;
        }
        if (classic) viewer?.hide();
        if (drawer) viewer?.setDrawer(false);
        drawer = classic = false;
        video?.close();
        oldUI.style.display = 'none';
        back.hidden = true;
        view.show();
        refresh();
        return true;
    }
    back.onclick = composer;
    function legacy() {
        if (drawer) {
            drawer = false;
            viewer?.setDrawer(false);
            window._adjustViewport?.();
            return;
        }
        classic = true;
        back.textContent = '返回 AI 输入';
        oldUI.style.display = '';
        back.hidden = false;
        apk.hidden = /; wv\)/.test(navigator.userAgent);
        viewer?.show();
        window._adjustViewport?.();
        refresh();
    }
    function send(action, data) {
        return client.sendFrame({type:'compose', action, ...data});
    }
    function refresh() {
        if (view && (!classic || drawer || viewer?.isActive()) && client.getConnected() && !document.hidden) {
            send('status', {});
        }
    }
    function release() {
        clearTimeout(timer);
        pending = null;
    }
    function finish(reply) {
        if (pending === reply.id) release();
        view?.result(reply);
    }
    function disconnected() {
        generation++;
        video?.close();
        viewer?.connected(false);
        apk.disabled = false;
        apk.textContent = '下载安卓 App';
        release();
        view?.status({connected:false, app:'', token:'', blocked:''});
    }
    async function deliver({id, images, ...fields}, session) {
        // Never resume part of a batch on another socket, including after a short reconnect.
        const active = () => pending === id && generation === session && client.getConnected();
        const check = (action,data) => {
            if (!active() || !send(action,{id,...data})) throw new Error('offline');
        };
        check('start', {...fields, sizes:images.map(img => img.byteLength)});
        const step = 128 * 1024;
        for (let index = 0; index < images.length; index++) {
            const img = images[index];
            for (let offset = 0; offset < img.length; offset += step) {
                while (active() && client.bufferedAmount() > 1024 * 1024)
                    await new Promise(resolve => setTimeout(resolve,20));
                check('part', {index,offset,chunk:img.subarray(offset,offset+step)});
                if (offset % (4 * step) === 0)
                    await new Promise(resolve => setTimeout(resolve,0));
            }
        }
        check('finish', {});
    }
    function post(action, data) {
        if (!client.getConnected()) return false;
        if (action === 'cancel_snip' && pending === data.id) {
            release();
            return send(action,data);
        }
        if (action === 'preview' || action === 'cancel' || action === 'release') return send(action,data);
        if (pending || !['snip','deliver'].includes(action)) return false;
        const id = pending = data.id;
        const fail = () => {
            if (pending !== id) return;
            if (action === 'snip' && client.getConnected()) {
                try { send('cancel_snip',{id}); } catch (_) {}
            }
            finish({id,ok:false,message:'未收到完成回执，请先核对电脑。草稿已保留。'});
        };
        timer = setTimeout(fail, action === 'snip' ? 40000 : 90000);
        if (action === 'deliver') deliver(data, generation).catch(fail);
        else if (!send(action,data)) fail();
        return true;
    }
    client.on(closeEvent,disconnected);
    client.on(statusEvent,({connected,message}) => {
        if (!connected) {
            disconnected();
            if (message && view && !classic)
                view.status({connected:false, app:'', token:'', blocked:'', reason:message});
            return;
        }
        if (!view) {
            view = window.mountComposer({post,legacy,composer});
            mountViewer();
            document.title = 'PhoneMic · AI 输入';
            composer();
        } else send('status',{});
        viewer?.connected(true);
    });
    client.on('compose_target', info => view?.status({...info,connected:true}));
    client.on('compose_result', finish);
    // Refresh the paired phone's display without moving focus on the desktop.
    setInterval(refresh,400);
    document.addEventListener('visibilitychange',refresh);
    // Preserve the built-in pairing prompt when the PC changes its identity.
    const approval = document.getElementById('approval-overlay');
    new MutationObserver(() => {
        if (view && !classic)
            oldUI.style.display = approval.classList.contains('visible') ? '' : 'none';
    }).observe(approval, {attributes:true,attributeFilter:['class']});
};
