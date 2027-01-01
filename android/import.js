// Native code invokes this once after an explicit tap. Draft URLs resolve to streams
// in LocalClient, not network requests. No Android URI or JS bridge is exposed.
window.importAndroidDraft = (text, count, id) => {
    if (!window.phoneMicShareReady?.()) return false;
    window._pmImport = id;
    (async () => {
        try {
            const files = [];
            for (let i = 0; i < count; i++) {
                const response = await fetch('draft/' + id + '/' + i);
                if (!response.ok) throw Error('Photo unavailable');
                const bytes = await response.blob();
                if (!bytes.size) throw Error('Empty photo');
                files.push(new File([bytes], 'share-' + i + '.' + bytes.type.slice(6), {type: bytes.type}));
            }
            if (window._pmImport !== id) return;
            const accepted = await window.phoneMicShareAsync(text, files);
            if (window._pmImport === id) window._pmImport = accepted === true ? 'ok' : 'failed';
        } catch {
            if (window._pmImport === id) window._pmImport = 'failed';
        }
    })();
    return true;
};
