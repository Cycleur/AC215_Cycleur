'use client';
// Behind Contact: the home screen's landscape, moving (the same looping video as the home screen on a computer;
// its night grade in the dark theme). With reduced motion, or where the browser will
// not autoplay (iOS Low Power Mode), its first frame stays as a still picture.
import { useEffect, useRef, useSyncExternalStore } from 'react';

const FILES = {
    light: { src: '/home-landscape.mp4', poster: '/home-landscape.jpg' },
    dark: { src: '/home-landscape-dark.mp4', poster: '/home-landscape-dark.jpg' },
};
function subscribeTheme(onChange) {
    const watch = new MutationObserver(onChange);
    watch.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] });
    return () => watch.disconnect();
}
const themeNow = () => (document.documentElement.dataset.theme === 'dark' ? 'dark' : 'light');

export default function InfoBackdrop() {
    const video = useRef(null);
    const theme = useSyncExternalStore(subscribeTheme, themeNow, () => null);
    const files = theme ? FILES[theme] : null;

    useEffect(() => {
        const v = video.current;
        if (!v) return undefined;
        const reduce = matchMedia('(prefers-reduced-motion: reduce)');
        const sync = () => {
            if (reduce.matches) v.pause();
            else {
                v.muted = true;                     // autoplay is only allowed without sound
                v.play().catch(() => {});           // refused: the poster stays
            }
        };
        sync();
        reduce.addEventListener('change', sync);
        return () => reduce.removeEventListener('change', sync);
    }, [files]);                             // a new file (the theme changed) starts paused: play it again

    if (!files) return null;
    return (
        <div className="info-art" aria-hidden="true">
            <video ref={video} src={files.src} poster={files.poster} muted loop playsInline preload="auto" disablePictureInPicture tabIndex={-1} />
        </div>
    );
}
