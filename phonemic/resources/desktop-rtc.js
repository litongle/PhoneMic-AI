/* Receive-only smooth mode. No devices, external ICE servers, audio or recording. */
window.phoneMicVideo = function (send, active) {
    'use strict';
    let link = null;
    const supported = typeof RTCPeerConnection === 'function' &&
        typeof createImageBitmap === 'function' && 'srcObject' in HTMLVideoElement.prototype;
    const signal = (id,op,sdp) => send({action:'rtc',id,op,sdp:sdp || ''});

    function close(failed=false) {
        const current = link;
        if (!current) return;
        link = null;
        clearTimeout(current.timer);
        current.video.pause();
        current.video.srcObject = null;
        current.peer.close();
        if (failed && active()) signal(current.id,'failed');
    }
    async function negotiate(data) {
        if (data.action === 'close') {
            if (link?.id===data.id) close();
            return;
        }
        if (data.action !== 'offer' || !active()) return;
        close();
        const id = data.id;
        if (!supported || !id || !data.sdp) return signal(id,'failed');
        let peer;
        try {
            peer = new RTCPeerConnection({iceServers:[],bundlePolicy:'max-bundle'});
            const video = document.createElement('video');
            video.autoplay = true;
            video.playsInline = true;
            video.muted = true;
            const current = link = {id,video,peer,ready:false};
            const fail = () => { if (link===current) close(true); };
            const watch = () => {
                clearTimeout(current.timer);
                current.timer=setTimeout(fail,3500);
            };
            current.timer = setTimeout(fail,8500);
            peer.onconnectionstatechange = () => {
                if (peer.connectionState==='failed') fail();
            };
            peer.ontrack = e => {
                if (link!==current || e.track.kind!=='video') return;
                video.onloadeddata=() => {
                    if (link!==current || !active()) return;
                    current.ready=true;
                    signal(id,'ready');
                    watch();
                };
                e.track.onended=fail;
                video.srcObject = new MediaStream([e.track]);
                video.play().catch(fail);
            };
            await peer.setRemoteDescription({type:'offer',sdp:data.sdp});
            if (link!==current) return;
            const answer = await peer.createAnswer();
            await peer.setLocalDescription(answer);
            if (peer.iceGatheringState!=='complete') {
                await new Promise(resolve=>{
                    const timer = setTimeout(resolve,1600);
                    peer.onicegatheringstatechange = () => {
                        if (peer.iceGatheringState==='complete') {
                            clearTimeout(timer);
                            resolve();
                        }
                    };
                });
            }
            if (link!==current || !active()) return;
            signal(id,'answer',peer.localDescription.sdp);
            if (typeof video.requestVideoFrameCallback==='function') {
                const updated = () => {
                    if (link!==current) return;
                    if (current.ready) watch();
                    video.requestVideoFrameCallback(updated);
                };
                video.requestVideoFrameCallback(updated);
            } else video.ontimeupdate=() => { if (link===current && current.ready) watch(); };
        } catch (_) {
            if (link?.id===id) close(true);
            else if (!peer) signal(id,'failed');
        }
    }
    async function frame(data,render) {
        if (!data.rtc) {
            if (link?.ready && data.jpeg) close();
            render(data);
            return;
        }
        const current=link;
        if (current?.ready && current.id===data.rtc && active()) {
            try {
                const bitmap=await createImageBitmap(current.video);
                if (link===current && active()) {
                    render({...data,bitmap});
                    return;
                }
                bitmap.close();
            } catch (_) {
                if (link===current) close(true);
            }
        }
        if (active()) send({action:'ack',seq:data.seq,stamp:data.stamp});
    }
    return {supported,negotiate,frame,close};
};
