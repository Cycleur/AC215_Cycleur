import { Figtree } from 'next/font/google';
import AuthProvider from '@/components/AuthProvider';
import PrivacyProvider from '@/components/PrivacyProvider';
import './global.css';

// Figtree is self-hosted: Next fetches it at build time, so the page never calls Google Fonts.
// global.css uses it as --font-figtree, with system fonts as the fallback while it loads.
const figtree = Figtree({ subsets: ['latin'], display: 'swap', variable: '--font-figtree' });

export const metadata = {
    title: 'Cycleur',
    description: 'Scenic cycling routes for the views you want',
    // Installed on an iPhone home screen: open full screen, with the app's own name and icon
    appleWebApp: { capable: true, title: 'Cycleur', statusBarStyle: 'black-translucent' },
    // Browser tab icons are the black mark on a transparent background; the home screen icon keeps its white tile
    icons: {
        icon: [{ url: '/favicon-48.png', sizes: '48x48', type: 'image/png' }, { url: '/favicon.png', sizes: '192x192', type: 'image/png' }],
        apple: '/apple-touch-icon.png',
    },
    // Older iOS only reads the apple- prefixed tag (Next.js writes mobile-web-app-capable)
    other: { 'apple-mobile-web-app-capable': 'yes' },
};

// viewportFit: 'cover' lets the page run under the notch and the home indicator; global.css keeps controls clear of them
export const viewport = {
    width: 'device-width',
    initialScale: 1,
    viewportFit: 'cover',
    themeColor: '#1b4332',
};

// Apply the saved dark theme to <html> before the first paint, so a dark page never flashes white. app/page.jsx keeps
// it in sync afterwards, so the attribute differing from the server HTML is expected.
const THEME_SCRIPT = "try{if(localStorage.getItem('cycleur-theme')==='dark')document.documentElement.dataset.theme='dark'}catch(e){}";

export default function RootLayout({ children }) {
    return (
        <html lang="en" className={figtree.variable} suppressHydrationWarning>
            <head><script dangerouslySetInnerHTML={{ __html: THEME_SCRIPT }} /></head>
            <body><AuthProvider><PrivacyProvider>{children}</PrivacyProvider></AuthProvider></body>
        </html>
    );
}
