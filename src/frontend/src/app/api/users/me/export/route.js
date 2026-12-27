import { proxyApiDownload } from '@/lib/api-proxy.mjs';
export const dynamic = 'force-dynamic';
export const runtime = 'nodejs';
// Everything stored about the signed-in rider, as one JSON file (api-service: api/routers/privacy.py)
export async function GET(request) { return proxyApiDownload('/users/me/export', request); }
