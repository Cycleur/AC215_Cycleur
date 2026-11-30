// Keep resends bounded across modal reopenings in this browser session.
const retry = new Map();
export const verificationRetryAt = user => retry.get(user?.uid) || 0;
export async function sendVerification(user, send) {
    if (verificationRetryAt(user) > Date.now()) return {
        notice: 'Please wait before requesting another verification email.', retryAt: verificationRetryAt(user),
    };
    retry.set(user.uid, Date.now() + 60_000);
    let notice;
    try {
        await send(user);
        notice = 'Verification email sent. Check your inbox.';
    } catch (error) {
        if (error.code === 'auth/too-many-requests') {
            retry.set(user.uid, Date.now() + 300_000);
            notice = 'Firebase temporarily limited verification emails. Your account is ready; try sending a verification email later.';
        } else notice = 'Your account is ready, but the verification email could not be sent. Please retry later.';
    }
    return { notice, retryAt: verificationRetryAt(user) };
}
