import { proxyApi } from '@/lib/api-proxy.mjs';
export const dynamic = 'force-dynamic';
export const runtime = 'nodejs';
// Whether the GPUs are warm (see the API's gpu_warm.py)
export async function GET(request) { return proxyApi('/gpu', request); }
