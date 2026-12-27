import { GoogleAuth } from 'google-auth-library';

const auth = new GoogleAuth();

// Cloud Run uses a separate service token; HTTP and GKE ingress carry only Firebase identity.
export async function apiHeaders(base, request) {
    const headers = {};
    const userToken = request?.headers.get('authorization');
    if (userToken) headers.authorization = userToken;
    const audience = process.env.API_SERVICE_AUDIENCE || (new URL(base).hostname.endsWith('.run.app') ? base : null);
    if (new URL(base).protocol === 'https:' && audience) {
        const client = await auth.getIdTokenClient(audience);
        headers['X-Serverless-Authorization'] = (await client.getRequestHeaders()).get('authorization');
    }
    return headers;
}

// Next.js route handlers supply fixed API paths; browser input never chooses the upstream host.
export async function proxyApi(path, request) {
    let body;
    if (request && !['GET', 'DELETE'].includes(request.method)) {
        try { body = await request.json(); }
        catch { return Response.json({ detail: 'Send valid JSON.' }, { status: 400 }); }
    }
    const base = (process.env.API_SERVICE_URL || 'http://localhost:9000').replace(/\/+$/, '');
    const timeout = AbortSignal.timeout(900000);
    const signal = request?.signal ? AbortSignal.any([timeout, request.signal]) : timeout; // Full-region inference can take several minutes.
    try {
        const upstream = await fetch(`${base}${path}`, {
            method: request?.method || 'GET',
            headers: { ...(await apiHeaders(base, request)), 'Content-Type': 'application/json' },
            body: body === undefined ? undefined : JSON.stringify(body),
            cache: 'no-store', signal,
        });
        return Response.json(await upstream.json(), {
            status: upstream.status, headers: { 'Cache-Control': 'no-store' },
        });
    } catch {
        return Response.json({ detail: signal.aborted ? 'The API request timed out.' : 'The API service is unavailable.' },
            { status: signal.aborted ? 504 : 502 });
    }
}

// Like proxyApi for a POST whose answer is a stream of newline-delimited JSON events: the stream is passed through
// without buffering, so the browser sees each event as soon as the API sends it. Errors before the stream starts
// (bad input, unknown region) are forwarded as ordinary JSON responses.
export async function proxyApiStream(path, request) {
    let body;
    try { body = await request.json(); }
    catch { return Response.json({ detail: 'Send valid JSON.' }, { status: 400 }); }
    const base = (process.env.API_SERVICE_URL || 'http://localhost:9000').replace(/\/+$/, '');
    const timeout = AbortSignal.timeout(900000);
    const signal = request?.signal ? AbortSignal.any([timeout, request.signal]) : timeout;
    try {
        const upstream = await fetch(`${base}${path}`, {
            method: 'POST',
            headers: { ...(await apiHeaders(base, request)), 'Content-Type': 'application/json' },
            body: JSON.stringify(body),
            cache: 'no-store', signal,
        });
        if (!upstream.ok || !upstream.body) {
            const detail = await upstream.json().catch(() => ({ detail: 'The API request failed.' }));
            return Response.json(detail, { status: upstream.status, headers: { 'Cache-Control': 'no-store' } });
        }
        return new Response(upstream.body, {
            status: 200, headers: { 'Content-Type': 'application/x-ndjson', 'Cache-Control': 'no-store', 'X-Accel-Buffering': 'no' },
        });
    } catch {
        return Response.json({ detail: signal.aborted ? 'The API request timed out.' : 'The API service is unavailable.' },
            { status: signal.aborted ? 504 : 502 });
    }
}

// A GET whose answer is a file: passed through as it arrives, with the API's file name. Errors stay ordinary JSON responses.
export async function proxyApiDownload(path, request) {
    const base = (process.env.API_SERVICE_URL || 'http://localhost:9000').replace(/\/+$/, '');
    const timeout = AbortSignal.timeout(300000);
    const signal = request?.signal ? AbortSignal.any([timeout, request.signal]) : timeout;
    try {
        const upstream = await fetch(`${base}${path}`, { headers: await apiHeaders(base, request), cache: 'no-store', signal });
        if (!upstream.ok || !upstream.body) {
            const detail = await upstream.json().catch(() => ({ detail: 'The API request failed.' }));
            return Response.json(detail, { status: upstream.ok ? 502 : upstream.status, headers: { 'Cache-Control': 'no-store' } });
        }
        return new Response(upstream.body, { status: 200, headers: {
            'Content-Type': 'application/json', 'Cache-Control': 'no-store',
            'Content-Disposition': upstream.headers.get('content-disposition') || 'attachment',
        } });
    } catch {
        return Response.json({ detail: signal.aborted ? 'The API request timed out.' : 'The API service is unavailable.' },
            { status: signal.aborted ? 504 : 502 });
    }
}
