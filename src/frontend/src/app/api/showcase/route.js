import { proxyApi } from '@/lib/api-proxy.mjs';
export const dynamic = 'force-dynamic';
export const runtime = 'nodejs';
// Whether presentation mode is on (see the API's showcase.py)
export async function GET(request) { return proxyApi('/showcase', request); }
