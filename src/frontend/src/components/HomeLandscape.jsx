'use client';
// The home screen background: a looping video (rendered by tools/landscape-video) of a landscape with a scanning light
// every 6.2 s. A video costs the browser almost nothing, while drawing it live kept the GPU busy. With reduced motion or
// no autoplay (iOS Low Power Mode) the first frame stays as a still. The dark theme plays a night grade with the same
// frames and timing, so the box still catches the light on cue.
import { useEffect, useRef, useSyncExternalStore } from 'react';
import usePhone from '@/hooks/usePhone';

const FILES = {
    light: { src: '/home-landscape.mp4', poster: '/home-landscape.jpg' },
    dark: { src: '/home-landscape-dark.mp4', poster: '/home-landscape-dark.jpg' },
};

// The theme on <html>, set by app/layout.jsx and page.jsx. It is unknown on the server, so the video gets no file until
// the page runs and a dark page never fetches the light video first.
function subscribeTheme(onChange) {
    const watch = new MutationObserver(onChange);
    watch.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] });
    return () => watch.disconnect();
}
const themeNow = () => (document.documentElement.dataset.theme === 'dark' ? 'dark' : 'light');

// videoRef: optional, lets the home screen follow the video's clock (to catch the light in the message box)
export default function HomeLandscape({ running, videoRef: outerRef }) {
    const ownRef = useRef(null);
    const videoRef = outerRef || ownRef;
    const theme = useSyncExternalStore(subscribeTheme, themeNow, () => null);
    const phone = usePhone();
    const files = theme ? FILES[theme] : null;

    useEffect(() => {
        const video = videoRef.current;
        if (!video) return undefined;
        const reduce = matchMedia('(prefers-reduced-motion: reduce)');
        const sync = () => {
            if (running && !phone && !reduce.matches) {
                video.muted = true;                     // autoplay is only allowed without sound
                video.play().catch(() => {});           // refused: the poster stays
            } else {
                video.pause();
            }
        };
        sync();
        reduce.addEventListener('change', sync);
        return () => reduce.removeEventListener('change', sync);
    }, [running, videoRef, files, phone]);     // a new file (the theme changed) starts paused: play it again

    return (
        <div className="home-art" aria-hidden="true">
            {phone ? <img src={files?.poster || FILES.light.poster} alt="" /> :
                <video ref={videoRef} src={files?.src} poster={files?.poster} muted loop playsInline preload="auto"
                    disablePictureInPicture tabIndex={-1} />}
        </div>
    );
}
