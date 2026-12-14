// About and Contact: a plain page with the wordmark (back to the app) and the two links at the top, and the text below.
import Link from 'next/link';
import Wordmark from './Wordmark';
import InfoBackdrop from './InfoBackdrop';
import { Icon } from './icons';

export default function InfoPage({ current, title, lead, children }) {
    // Contact on a phone: over the home screen's landscape, moving, with no cards (data-art; About stays plain)
    const art = current === 'contact';
    return (
        <div className="info-page" data-art={art ? '' : undefined}>
            {art && <InfoBackdrop />}
            <header className="info-top">
                <Link href="/" className="info-brand" aria-label="Cycleur: back to the map"><Wordmark height={24} /></Link>
                <nav aria-label="About Cycleur">
                    <Link href="/contact" aria-current={current === 'contact' ? 'page' : undefined}>Contact</Link>
                    {/* phones: a plain way back to the app */}
                    <Link href="/" className="info-close" aria-label="Close" title="Close"><Icon name="close" size={20} /></Link>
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
