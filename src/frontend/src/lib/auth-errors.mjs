const CONFLICTS = ['auth/credential-already-in-use', 'auth/email-already-in-use', 'auth/account-exists-with-different-credential'];
export function messageFor(error, guest) {
    if (CONFLICTS.includes(error.code) && !guest) return 'An account already uses this email. Sign in using its existing method, or reset your password.';
    if (CONFLICTS.includes(error.code)) return 'That credential belongs to an existing account. Your guest account is unchanged. Sign in to the existing account below to switch; guest rides will not be transferred.';
    return ({ 'auth/invalid-credential': 'Email or password is incorrect.', 'auth/invalid-email': 'Enter a valid email address.',
        'auth/weak-password': 'Use a password with at least 6 characters.', 'auth/popup-closed-by-user': 'Google sign-in was closed.',
        'auth/popup-blocked': 'Allow popups for Google sign-in.', 'auth/too-many-requests': 'Too many attempts. Please try again later.',
        'cycleur/sign-in-stuck': 'Google sign-in did not finish. You can try again.',
        'auth/requires-recent-login': 'Please confirm your sign-in again before deleting your account.',
        'auth/user-mismatch': 'Choose the Google account you are currently signed in with.',
        'auth/network-request-failed': 'Check your connection and try again.',
        'auth/unauthorized-domain': 'This domain must be authorized in Firebase Authentication.' })[error.code] || 'Could not complete that action. Please try again.';
}

