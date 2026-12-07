import { proxyApi } from '@/lib/api-proxy.mjs';
export const dynamic = 'force-dynamic';
export const runtime = 'nodejs';
// The rider's profile picture (api-service: api/routers/profile.py)
export async function GET(request) { return proxyApi('/users/me/avatar', request); }
export async function PUT(request) { return proxyApi('/users/me/avatar', request); }
export async function DELETE(request) { return proxyApi('/users/me/avatar', request); }
