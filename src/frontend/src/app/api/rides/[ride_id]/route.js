import { proxyApi } from '@/lib/api-proxy.mjs';
export const dynamic = 'force-dynamic';
export const runtime = 'nodejs';
async function forward(request, context) {
    const { ride_id } = await context.params;
    if (!/^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$/.test(ride_id)) return Response.json({ detail: 'Invalid ride ID.' }, { status: 422 });
    const version = new URL(request.url).searchParams.get('version_id');
    return proxyApi('/rides/' + ride_id + (version ? '?version_id=' + encodeURIComponent(version) : ''), request);
}
export const GET = forward;
export const PUT = forward;
export const DELETE = forward;
