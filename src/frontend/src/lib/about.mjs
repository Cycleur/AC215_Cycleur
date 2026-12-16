// The About page (/about, served by src/app/about/route.js on Cloud Run only), opened in the same tab.
// warmAbout() prefetches its 1 MB bundle once, on a link's hover or focus, so the page opens instantly.
export const ABOUT_HREF = '/about';
const BUNDLE = '/about/bundle.js';

let warmed = false;
export function warmAbout() {
    if (warmed || typeof document === 'undefined') return;
    warmed = true;
    const link = document.createElement('link');
    link.rel = 'prefetch';
    link.href = BUNDLE;
    document.head.appendChild(link);
}
