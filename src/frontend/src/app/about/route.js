// Serves the About page ("How Cycleur works"), a slide deck that the promo project's scrolly/export-app.sh writes into
// deck.js and public/about. The close button back to the map is added here because every export overwrites deck.js.
// Cloud Run only: with LIVE_SCORES=off (the GKE deployment) it returns 404, checked per request like /api/config.
import { DECK_HTML } from './deck';

const BACK = '<a href="/app" aria-label="Back to Cycleur" title="Back to Cycleur" style="position:fixed;top:18px;right:18px;z-index:2147483647;'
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
