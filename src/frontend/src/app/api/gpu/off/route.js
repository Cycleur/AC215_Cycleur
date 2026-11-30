import { proxyApi } from '@/lib/api-proxy.mjs';
export const dynamic = 'force-dynamic';
export const runtime = 'nodejs';
// Let the GPUs go back to 0 now; the API checks the password
export async function POST(request) { return proxyApi('/gpu/off', request); }
