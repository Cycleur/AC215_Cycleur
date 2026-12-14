import { proxyApi } from '@/lib/api-proxy.mjs';
export const dynamic = 'force-dynamic';
export const runtime = 'nodejs';
// Presentation mode on: the API warms every service but the GPUs, and keeps them warm for 3 hours
export async function POST(request) { return proxyApi('/showcase/on', request); }
