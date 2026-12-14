// About: How Cycleur works (/about, src/app/about/route.js), on Cloud Run only. It opens in the same tab, as Contact does
// (its X goes back to the map); the map is not running behind it. warmAbout(), on a link's hover or focus, has the browser
// fetch the page's bundle (about 1 MB compressed) at idle priority, once, so the page opens at once.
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
