import { proxyApi } from '@/lib/api-proxy.mjs';
export const dynamic = 'force-dynamic';
export const runtime = 'nodejs';
// PUT takes the turn whose answer proposed the habit; DELETE takes a remembered entry
async function forward(request, context) {
    const { memory_id } = await context.params;
    if (!/^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$/.test(memory_id)) return Response.json({ detail: 'Invalid memory ID.' }, { status: 422 });
    return proxyApi('/users/me/memories/' + memory_id, request);
}
export const PUT = forward;
export const DELETE = forward;
