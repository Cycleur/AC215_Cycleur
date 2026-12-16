// What this deployment offers, read from the environment per request rather than at build time, so one image serves
// both Cloud Run and GKE. LIVE_SCORES=off (GKE, k8s/base/frontend.yaml) means precomputed scores only.
export const dynamic = 'force-dynamic';
export const runtime = 'nodejs';
export function GET() {
    return Response.json({ live_scores: process.env.LIVE_SCORES !== 'off' }, { headers: { 'Cache-Control': 'no-store' } });
}
