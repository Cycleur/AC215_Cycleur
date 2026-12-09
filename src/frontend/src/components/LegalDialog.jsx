'use client';
// Privacy and Terms of Service, opened from the account card and from Settings > Data & privacy.
// The texts describe what the app does with data today; edit them here when that changes.
import { useEffect, useRef } from 'react';
import { createPortal } from 'react-dom';
import { Icon } from './icons';

const TEXTS = {
    privacy: {
        title: 'Privacy',
        sections: [
            ['Your account', 'Signing in uses Firebase Authentication, with your email and a password, your Google account, or a guest account kept in this browser.'],
            ['Rides and conversations', 'Each ride you plan (its start, destination, description, routes and the scores along them) and your conversation with the ride advisor are saved to your account, so you can open them again on any device where you sign in.'],
            ['Planning a ride', 'To plan routes, the start, the destination and your description are sent to the Cycleur service. Your description is read by a Google Gemini model to understand what you want; places you type are looked up to find them on the map.'],
            ['Memory', 'The advisor only remembers how you ride when you tap Remember. You can see and delete what it keeps in Settings › Memory.'],
            ['On this device', 'Your appearance, map and colour settings stay in this browser.'],
            ['Deleting your data', 'Delete one ride from its menu in the sidebar, all rides in Settings › Data & privacy, or your whole account in Manage account.'],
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
                    {text.sections.map(([heading, body]) => <div key={heading}><h3>{heading}</h3><p>{body}</p></div>)}
                </div>
            </section>
        </div>,
        document.body,
    );
}
