// What this deployment offers, read from the frontend server's environment on every request (not at build time, so one
// image serves Cloud Run and GKE). LIVE_SCORES=off (the GKE deployment, k8s/base/frontend.yaml): precomputed scores only.
export const dynamic = 'force-dynamic';
export const runtime = 'nodejs';
export function GET() {
    return Response.json({ live_scores: process.env.LIVE_SCORES !== 'off' }, { headers: { 'Cache-Control': 'no-store' } });
}
