import { proxyApi } from '@/lib/api-proxy.mjs';
export const dynamic = 'force-dynamic';
export const runtime = 'nodejs';
export async function GET(request) {
    const query = new URL(request.url).searchParams;
    const params = new URLSearchParams();
    for (const key of ['limit', 'after']) if (query.has(key)) params.set(key, query.get(key));
    return proxyApi('/rides?' + params.toString(), request);
}
export async function DELETE(request) { return proxyApi('/rides', request); }
