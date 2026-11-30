import { proxyApi } from '@/lib/api-proxy.mjs';
export const dynamic = 'force-dynamic';
export const runtime = 'nodejs';
// Keep all GPUs up for live scores; the API checks the password
export async function POST(request) { return proxyApi('/gpu/warm', request); }
