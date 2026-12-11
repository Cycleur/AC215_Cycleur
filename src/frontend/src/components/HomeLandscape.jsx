'use client';
// The home screen's background: a soft monochrome landscape, flying forever down a winding white river. Every 6.2 s a
// soft blue-to-orange light falls from the sky and sweeps out over the ground, following the hills, as if scanning
// the area around you.
//
// It is a pre-rendered, seamlessly looping video (tools/landscape-video renders it): playing a video costs the browser
// almost nothing, while drawing the landscape live kept the GPU busy. It plays only while the home screen is open. With
// reduced motion, or where the browser will not autoplay (iOS Low Power Mode), the first frame stays as a still picture.
//
// In the dark theme it plays a night grade of the same video (same frames and timing, so the box still catches the
// light on cue): the order of light and dark kept (the river brightest, the hills darker), only moved down into the
// app's dark greys, with the light softer and less coloured.
import { useEffect, useRef, useSyncExternalStore } from 'react';
import usePhone from '@/hooks/usePhone';

const FILES = {
    light: { src: '/home-landscape.mp4', poster: '/home-landscape.jpg' },
    dark: { src: '/home-landscape-dark.mp4', poster: '/home-landscape-dark.jpg' },
};

// The theme set on <html> (page.jsx, and app/layout.jsx before the first paint). Unknown while rendering on the server:
// the video then has no file until the page is running, so a dark page never fetches the light video first.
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
