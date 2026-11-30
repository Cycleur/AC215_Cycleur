// One cancellation scope for every request made by the current account.
let scope = new AbortController();
export function resetAuthSession() {
    scope.abort();
    scope = new AbortController();
}
export async function sessionFetch(user, input, options = {}) {
    const session = scope;
    const signal = options.signal ? AbortSignal.any([session.signal, options.signal]) : session.signal;
    if (!user) throw new Error('Sign in or continue as a guest.');
    const token = await user.getIdToken();
    signal.throwIfAborted();
    const headers = new Headers(options.headers);
    headers.set('Authorization', `Bearer ${token}`);
    const response = await fetch(input, { ...options, headers, signal, cache: 'no-store' });
    signal.throwIfAborted();
    return response;
}
