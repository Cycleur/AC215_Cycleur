import { proxyApi } from '@/lib/api-proxy.mjs';
export const dynamic = 'force-dynamic';
export const runtime = 'nodejs';
export async function PUT(request) { return proxyApi('/users/me', request); }

export async function DELETE(request) { return proxyApi('/users/me', request); }
