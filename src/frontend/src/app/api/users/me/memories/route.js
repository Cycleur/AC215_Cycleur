import { proxyApi } from '@/lib/api-proxy.mjs';
export const dynamic = 'force-dynamic';
export const runtime = 'nodejs';
export async function GET(request) { return proxyApi('/users/me/memories', request); }

export async function DELETE(request) { return proxyApi('/users/me/memories', request); }
