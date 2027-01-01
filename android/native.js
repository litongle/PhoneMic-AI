/* This adapter is bundled in the APK only. No general-purpose Android JS interface. */
(() => {
    'use strict';
    let port=null, op=0, waiting=null, stream='', onVideo=null, onFailure=null, lastPosition='';
    let frames=Promise.resolve();
    const send=message=>{
        try { port.postMessage(JSON.stringify(message)); return true; }
        catch (_) { return false; }
    };
    const b64=bytes=>btoa(String.fromCharCode(...bytes));
    function close() {
        if (stream) send({action:'stop'});
        stream=lastPosition='';
        if (waiting) waiting({});
    }
    function failed() {
        if (!stream) return;
        const id=stream;
        close();
        onFailure?.(id);
    }
    async function frame(data) {
        const id=stream;
        if (!id || data.native!==id) return;
        if (data.format==='png') {
            if (data.still!=='video-still/'+id+'-'+data.seq) return failed();
            try {
                const reply=await fetch(data.still,{cache:'no-store'});
                if (!reply.ok) throw Error();
                data.jpeg=new Uint8Array(await reply.arrayBuffer());
            } catch (_) {
                if (stream===id) failed();
                return;
            }
        }
        if (stream===id) await onVideo?.(data);
    }
    window.addEventListener('message',event=>{
        if (event.data!=='phonemic-native-2.1' || event.ports?.length!==1 || port) return;
        port=event.ports[0];
        port.onmessage=event=>{
            let data;
            try { data=JSON.parse(event.data); } catch (_) { return; }
            if (data.action==='identity' && data.request===op) {
                waiting?.(data.public && data.signature ?
                    {public:data.public,signature:data.signature} : {});
            }
            if (data.action==='failed' && data.id===stream) failed();
            if (data.action==='frame' && data.frame) {
                // The PNG still is fetched from the APK's private memory. Do not
                // let the next cursor-only record overtake its async decode.
                const id=stream;
                frames=frames.then(()=>frame(data.frame)).catch(()=>{ if (stream===id) failed(); });
            }
        };
        port.start();
    });
    window.phoneMicNative = {
        get available(){ return !!port; },
        close, failed,
        sign(binding,challenge) {
            if (!port || binding?.length!==48 || challenge?.length!==32) return Promise.resolve({});
            if (waiting) waiting({});
            return new Promise(resolve=>{
                const timeout=setTimeout(()=>waiting?.({}),4500);
                waiting=answer=>{clearTimeout(timeout);waiting=null;resolve(answer);};
                if (!send({action:'identity',request:++op,binding:b64(binding),challenge:b64(challenge)}))
                    waiting({});
            });
        },
        start(data,display,fallback) {
            close();
            onVideo=display;
            onFailure=fallback;
            stream=data.id;
            frames=Promise.resolve();
            lastPosition='';
            if (!send({action:'open',id:stream,key:data.key,ticket:data.ticket})) failed();
        },
        position(id, box) {
            if (id!==stream) return;
            const key=[box.x,box.y,box.width,box.height,innerWidth,innerHeight].join('/');
            if (key===lastPosition) return;
            lastPosition=key;
            send({action:'position',id,...box});
        }
    };
})();
