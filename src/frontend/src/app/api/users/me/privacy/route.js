import { proxyApi } from '@/lib/api-proxy.mjs';
export const dynamic = 'force-dynamic';
export const runtime = 'nodejs';
// The rider's analytics consent (api-service: api/routers/privacy.py)
export async function GET(request) { return proxyApi('/users/me/privacy', request); }
export async function PUT(request) { return proxyApi('/users/me/privacy', request); }
