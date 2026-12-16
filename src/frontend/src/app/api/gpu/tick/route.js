import { proxyApi } from '@/lib/api-proxy.mjs';
export const dynamic = 'force-dynamic';
export const runtime = 'nodejs';
// Cloud Scheduler calls this every minute so the API can turn idle GPUs off. Public on purpose, since it can only turn them off
export async function POST(request) { return proxyApi('/gpu/tick', new Request(request, { body: '{}' })); }
