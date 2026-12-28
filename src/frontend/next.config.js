/** @type {import('next').NextConfig} */
// devIndicators: false hides the Next.js badge during local development.
// Firebase's sign-in helper pages under /__/auth are proxied to the project's firebaseapp.com, so Google sign-in stays on
// the app's own domain even in browsers that block third-party storage. lib/firebase.js sets authDomain to match.
const FIREBASE_HELPER = 'https://organic-victory-508017-v9.firebaseapp.com';

// The marketing site (public/site, put there by scripts/import-site.mjs) is the home page; the app itself is at /app.
const SITE = { '/': 'index', '/roadmap': 'roadmap', '/faq': 'faq', '/our-story': 'about', '/terms': 'terms' };

module.exports = {
    reactStrictMode: false,
    devIndicators: false,
    async headers() {
        // the site's clips and pictures: kept for a day, or every visit would ask for them again. The files in hero carry the
        // version in their address (?v=), so a new one is asked for at once
        return [{ source: '/site/:kind(images|videos|hero)/:file*', headers: [{ key: 'Cache-Control', value: 'public, max-age=86400' }] }];
    },
    async rewrites() {
        return [
            ...Object.entries(SITE).map(([source, page]) => ({ source, destination: `/site/${page}.html` })),
            { source: '/__/auth/:path*', destination: `${FIREBASE_HELPER}/__/auth/:path*` },
            { source: '/__/firebase/init.json', destination: `${FIREBASE_HELPER}/__/firebase/init.json` },
        ];
    },
};
