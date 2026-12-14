import { proxyApi } from '@/lib/api-proxy.mjs';
export const dynamic = 'force-dynamic';
export const runtime = 'nodejs';
// Presentation mode off: nothing is kept warm any more
export async function POST(request) { return proxyApi('/showcase/off', request); }
