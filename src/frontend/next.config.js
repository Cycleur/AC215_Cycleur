/** @type {import('next').NextConfig} */
// devIndicators: false hides the Next.js badge in the corner during local development (it never shows in production)
// Firebase's sign-in helper pages are served from this site's own /__/auth, forwarded unchanged to the project's
// firebaseapp.com (Firebase's "proxy auth requests" option for browsers that block third-party storage). lib/firebase.js
// sets the authDomain to this site, so Google sign-in never leaves the site the app runs on, on Cloud Run or GKE.
const FIREBASE_HELPER = 'https://organic-victory-508017-v9.firebaseapp.com';

module.exports = {
    reactStrictMode: false,
    devIndicators: false,
    async rewrites() {
        return [
            { source: '/__/auth/:path*', destination: `${FIREBASE_HELPER}/__/auth/:path*` },
            { source: '/__/firebase/init.json', destination: `${FIREBASE_HELPER}/__/firebase/init.json` },
        ];
    },
};
