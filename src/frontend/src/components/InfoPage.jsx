// Shared layout for the info pages: the wordmark (back to the app) and links at the top, the text below.
import Link from 'next/link';
import Wordmark from './Wordmark';
import InfoBackdrop from './InfoBackdrop';
import PageEngagement from './PageEngagement';
import { Icon } from './icons';

export default function InfoPage({ current, title, lead, children }) {
    // Contact on a phone: over the home screen's landscape, moving, with no cards (data-art; About stays plain)
    const art = current === 'contact';
    return (
        <div className="info-page" data-art={art ? '' : undefined}>
            <PageEngagement page={current} />
            {art && <InfoBackdrop />}
            <header className="info-top">
                <Link href="/app" className="info-brand" aria-label="Cycleur: back to the map"><Wordmark height={24} /></Link>
                <nav aria-label="About Cycleur">
                    <Link href="/contact" aria-current={current === 'contact' ? 'page' : undefined}>Contact</Link>
                    <Link href="/privacy" aria-current={current === 'privacy' ? 'page' : undefined}>Privacy</Link>
                    {/* phones: a plain way back to the app */}
                    <Link href="/app" className="info-close" aria-label="Close" title="Close"><Icon name="close" size={20} /></Link>
                </nav>
            </header>
            <main className="info-main">
                <h1>{title}</h1>
                {lead && <p className="info-lead">{lead}</p>}
                {children}
            </main>
        </div>
    );
}

// A place kept for a diagram that comes later
export function Figure({ caption }) {
    return (
        <figure className="info-figure">
            <div aria-hidden="true">Diagram to come</div>
            <figcaption>{caption}</figcaption>
        </figure>
    );
}
