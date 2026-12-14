// How long the account buttons wait for a Google sign-in before they come back. A sign-in that never settles (its popup
// tab left open or closed on a phone, a page that never answers) gives up with STUCK, so the person can try again or
// choose another way in; the sign-in itself is not cancelled and still signs them in if it finishes later.
export const SIGN_IN_WAIT_MS = 90000;     // the longest wait: time enough to pick an account and pass two-step checks
export const RETURN_GRACE_MS = 8000;      // after the page is shown again (back from the sign-in tab), a little longer
export const STUCK = 'cycleur/sign-in-stuck';

// Settles as `attempt` does, or rejects with {code: STUCK} once the wait runs out. Coming back to the page (it is shown
// again, or restored from the back-forward cache) shortens the wait to `grace`: a sign-in that is about to finish arrives
// within it, and one that will never finish no longer holds the buttons.
export function waitForSignIn(attempt, { doc = globalThis.document, view = globalThis.window, wait = SIGN_IN_WAIT_MS, grace = RETURN_GRACE_MS } = {}) {
    return new Promise((resolve, reject) => {
        let timer = setTimeout(stuck, wait);
        const back = () => {
            if (doc?.visibilityState && doc.visibilityState !== 'visible') return;
            clearTimeout(timer);
            timer = setTimeout(stuck, grace);
        };
        doc?.addEventListener?.('visibilitychange', back);
        view?.addEventListener?.('pageshow', back);
        function done() {
            clearTimeout(timer);
            doc?.removeEventListener?.('visibilitychange', back);
            view?.removeEventListener?.('pageshow', back);
        }
        function stuck() {
            done();
            reject(Object.assign(new Error('Google sign-in did not finish.'), { code: STUCK }));
        }
        Promise.resolve(attempt).then(value => { done(); resolve(value); }, error => { done(); reject(error); });
    });
}
