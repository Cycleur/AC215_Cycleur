import { proxyApi } from '@/lib/api-proxy.mjs';
export const dynamic = 'force-dynamic';
export const runtime = 'nodejs';
export async function GET(request, { params }) {
    const { ride_id } = await params;
    if (!/^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$/.test(ride_id)) return Response.json({ detail: 'Invalid ride ID.' }, { status: 422 });
    return proxyApi('/rides/' + ride_id + '/versions', request);
}
