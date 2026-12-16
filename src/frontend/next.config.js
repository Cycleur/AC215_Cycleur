/** @type {import('next').NextConfig} */
// devIndicators: false hides the Next.js badge during local development.
// Firebase's sign-in helper pages under /__/auth are proxied to the project's firebaseapp.com, so Google sign-in stays on
// the app's own domain even in browsers that block third-party storage. lib/firebase.js sets authDomain to match.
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
