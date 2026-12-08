import { proxyApi } from '@/lib/api-proxy.mjs';
export const dynamic = 'force-dynamic';
export const runtime = 'nodejs';
// The photos taken just before and after one Mapillary photo, to step along the street (api-service routers/street_photos.py)
export async function GET(request, context) {
    const { image_id: id } = await context.params;
    if (!/^[0-9]{1,20}$/.test(id)) return Response.json({ detail: 'Invalid photo ID.' }, { status: 422 });
    const around = Number(new URL(request.url).searchParams.get('around'));
    const query = Number.isInteger(around) && around >= 1 && around <= 30 ? `?around=${around}` : '';
    return proxyApi(`/street-photos/${id}/sequence${query}`, request);
}
