// About: How Cycleur works, the slide page made with the promo (the parts of the film played step by step). Its HTML is
// deck.js and its files are in public/about, both written by the promo project's scrolly/export-app.sh; staticFile() there
// is /about/…, and the home landscape it shows is the app's own (/home-landscape.mp4, .jpg). It opens in the app's own tab
// (Home's About, Help › About Cycleur), as Contact does, so a round X is added at its top right, back to the map (BACK:
// here, not in deck.js, which the promo project writes again on every export). Cloud Run only: where LIVE_SCORES=off (the GKE
// deployment, k8s/base/frontend.yaml) there is no About, read from the server's environment on every request like
// /api/config.
import { DECK_HTML } from './deck';

const BACK = '<a href="/" aria-label="Back to Cycleur" title="Back to Cycleur" style="position:fixed;top:18px;right:18px;z-index:2147483647;'
    + 'width:40px;height:40px;border-radius:50%;display:grid;place-items:center;background:rgba(255,255,255,0.92);color:#1d1d1f;'
    + 'box-shadow:0 0 0 0.5px rgba(0,0,0,0.08),0 2px 10px rgba(0,0,0,0.12);-webkit-tap-highlight-color:transparent">'
    + '<svg width="18" height="18" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" aria-hidden="true">'
    + '<path d="M5 5l10 10M15 5L5 15"/></svg></a>';
const PAGE = DECK_HTML.replace('</body>', `${BACK}</body>`);

export const dynamic = 'force-dynamic';
export const runtime = 'nodejs';
export function GET() {
    if (process.env.LIVE_SCORES === 'off') return new Response('Not found', { status: 404, headers: { 'Content-Type': 'text/plain' } });
    return new Response(PAGE, { headers: { 'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'no-cache' } });
}
