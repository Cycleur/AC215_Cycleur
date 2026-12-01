import { proxyApi } from '@/lib/api-proxy.mjs';
export const dynamic = 'force-dynamic';
export const runtime = 'nodejs';
// Called every minute by Cloud Scheduler: the API turns idle GPUs off. Public on purpose: it can only turn them off
export async function POST(request) { return proxyApi('/gpu/tick', new Request(request, { body: '{}' })); }
