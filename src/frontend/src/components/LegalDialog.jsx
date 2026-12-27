'use client';
// Privacy and Terms of Service, opened from the account card and from Settings > Privacy & Data.
// The texts describe what the app does with data today; edit them here when that changes. A change to what analytics collect
// also needs a new POLICY_VERSION (lib/privacy.mjs and api/privacy_store.py), which asks every rider again.
import { useEffect, useRef } from 'react';
import { createPortal } from 'react-dom';
import { POLICY_VERSION } from '@/lib/privacy.mjs';
import { CONTACT_EMAIL } from '@/lib/contact.mjs';
import { Icon } from './icons';

const TEXTS = {
    privacy: {
        title: 'Privacy',
        version: POLICY_VERSION,
        full: '/privacy',
        sections: [
            ['Your account', 'Signing in uses Firebase Authentication, with your email and a password, your Google account, or a guest account kept in this browser.'],
            ['Rides and conversations', 'Each ride you plan (its start, destination, description, routes and the scores along them) and your conversation with the ride advisor are saved to your account, so you can open them again on any device where you sign in.'],
            ['Planning a ride', 'To plan routes, the start, the destination and your description are sent to the Cycleur service. Your description is read by a Google Gemini model to understand what you want; places you type are looked up to find them on the map.'],
            ['What our team can see', 'Authorized members of the Cycleur team can see your name and email, when you signed in and were last active, how you described your rides, and your questions to the ride advisor with its answers. They use this to run the service, help riders and fix problems. This does not depend on whether you allow usage analytics.'],
            ['Memory', 'The advisor only remembers how you ride when you tap Remember. You can see and delete what it keeps in Settings › Memory.'],
            ['On this device', 'Your appearance, map and colour settings stay in this browser.'],
            ['Usage analytics, only if you allow them', 'If you allow it, Google Analytics for Firebase records which pages and features you use, how long a page is open, whether planning a ride or asking the advisor worked and how long it took, and your thumbs up or down on an answer. It never receives your name, email, places, coordinates, routes, photos or conversations. Your activity is filed under a random ID that only our server can link to your account. Google also receives what any site you visit does, such as your browser type and IP address, and sets cookies in this browser. Before you allow it, nothing is loaded or sent. While you allow it, our server also records what your route and advisor requests cost (which kind, whether it worked, how long it took, and how much computing it used) under the same random ID, for 60 days.'],
            ['Changing your mind', 'Turn usage analytics off at any time in Settings › Privacy & Data. Collection stops at once, the analytics cookies are removed, and the random ID is deleted from your account. What was already collected under that ID is queued for deletion from our records and from Google Analytics, so you do not need to ask. Settings shows how that is going. The app works the same either way.'],
            ['Service logs', 'To keep the service running, our servers log each request: which part of the service was used, when, how long it took, whether it worked, and how much computing it needed. These logs do not contain your name, email, places, routes, questions or analytics ID, and are kept whether or not you allow analytics.'],
            ['Research', 'Cycleur does not use your data for research. That stays off until an institutional review approves it, and would then need your separate agreement.'],
            ['Your copy of your data', 'Download everything saved with your account in Settings › Privacy & Data.'],
            ['Correcting your data', `Change your name and picture in Settings › Account. To correct anything else, write to ${CONTACT_EMAIL}.`],
            ['Deleting your data', 'Delete one ride from its menu in the sidebar, or all rides or your whole account in Settings › Privacy & Data. Deleting the account also deletes your privacy choices and queues what was collected under your analytics ID for deletion from our records and from Google Analytics. We keep only a marker that the account was deleted. Copies of deleted data may remain in backups for up to 30 days.'],
        ],
    },
    terms: {
        title: 'Terms of Service',
        sections: [
            ['What Cycleur is', 'Cycleur suggests cycling routes that fit the views you describe. It is a student project and still changing.'],
            ['Routes are suggestions', 'Scenery scores come from a model reading aerial images, and traffic is a snapshot. Check the route, the road conditions and local rules before you ride, and always follow traffic laws.'],
            ['Your account', 'Keep your sign-in to yourself. You can delete your account and everything saved with it at any time.'],
            ['As is', 'The service is provided as is, without any warranty, and may be unavailable or change without notice.'],
        ],
    },
};

export default function LegalDialog({ which, onClose }) {
    const box = useRef(null);
    useEffect(() => {
        const previous = document.activeElement;
        box.current?.focus();
        const key = e => { if (e.key === 'Escape') { e.stopPropagation(); onClose(); } };
        document.addEventListener('keydown', key, true);
        return () => { document.removeEventListener('keydown', key, true); previous?.focus?.(); };
    }, [onClose]);
    const text = TEXTS[which];
    if (!text) return null;
    return createPortal(
        <div className="dialog-backdrop legal-backdrop" onPointerDown={e => { if (e.target === e.currentTarget) onClose(); }}>
            <section className="legal" role="dialog" aria-modal="true" aria-labelledby="legal-title" tabIndex={-1} ref={box}>
                <header>
                    <h2 id="legal-title">{text.title}</h2>
                    <button type="button" className="dialog-close" onClick={onClose} aria-label={`Close ${text.title}`}><Icon name="close" size={18} /></button>
                </header>
                <div className="legal-body">
                    {text.version && <p className="legal-version">Policy version {text.version}</p>}
                    {text.full && <p className="legal-version">This is a summary. <a href={text.full} target="_blank" rel="noreferrer">Read the full Privacy Policy</a></p>}
                    {text.sections.map(([heading, body]) => <div key={heading}><h3>{heading}</h3><p>{body}</p></div>)}
                </div>
            </section>
        </div>,
        document.body,
    );
}
