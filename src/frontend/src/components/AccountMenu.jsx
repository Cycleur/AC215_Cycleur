'use client';
// The account card, opening upward from the account row at the bottom of the sidebar, in the manner of Google's
// account menu: a large picture with the name and email and Manage account, then Privacy and Terms, then Add account
// and Sign out. A guest gets a way to sign in instead.
import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import Avatar, { displayName, useAvatarPicker } from './Avatar';
import { Icon, Spinner } from './icons';

// below: open downward from a button at the top right of the screen (the home screen's picture), its right edge lined up with
// the button's, as Google's account card does; otherwise upward from the account row.
export default function AccountMenu({ user, anchorRef, onClose, onManage, onAddAccount, onSignIn, onSignOut, onLegal, below = false }) {
    const box = useRef(null);
    const [place, setPlace] = useState(null);
    const [busy, setBusy] = useState(false);
    const guest = !!user?.isAnonymous;
    const picture = useAvatarPicker(user);

    // Above the account row, its left edge lined up with the row; kept inside the window
    useLayoutEffect(() => {
        const measure = () => {
            const rect = anchorRef.current?.getBoundingClientRect();
            if (!rect) return;
            const width = Math.min(340, window.innerWidth - 16);
            if (below) setPlace({ right: Math.max(8, window.innerWidth - rect.right), top: rect.bottom + 8, width });
            else setPlace({ left: Math.max(8, Math.min(rect.left, window.innerWidth - width - 8)), bottom: window.innerHeight - rect.top + 8, width });
        };
        measure();
        window.addEventListener('resize', measure);
        return () => window.removeEventListener('resize', measure);
    }, [anchorRef, below]);

    useEffect(() => {
        box.current?.querySelector('button')?.focus({ preventScroll: true });
        const anchor = anchorRef.current;   // the account row, which opens and closes the card itself
        const away = e => { if (!box.current?.contains(e.target) && !anchor?.contains(e.target)) onClose(); };
        const key = e => { if (e.key === 'Escape') { onClose(); anchor?.focus(); } };
        document.addEventListener('pointerdown', away);
        document.addEventListener('keydown', key);
        return () => { document.removeEventListener('pointerdown', away); document.removeEventListener('keydown', key); };
    }, [anchorRef, onClose]);

    async function signOut() {
        setBusy(true);
        try { await onSignOut(); } finally { setBusy(false); }
    }

    if (!place) return null;
    return createPortal(
        <section className={below ? 'account-card below' : 'account-card'} ref={box} role="dialog" aria-label="Account" style={place}>
            <div className="ac-head">
                {/* Like Google's account card: the picture is the button that changes it */}
                <button type="button" className="ac-photo" onClick={picture.pick} disabled={picture.busy}
                    aria-label={picture.custom ? 'Change your picture' : 'Choose a picture'} title={picture.custom ? 'Change your picture' : 'Choose a picture'}>
                    <Avatar user={user} size={72} />
                    <span className="ac-camera" aria-hidden="true">{picture.busy ? <Spinner /> : <Icon name="camera" size={14} />}</span>
                </button>
                {picture.field}
                <div className="ac-who">
                    <b>{displayName(user)}</b>
                    {guest ? <span>Rides stay with this guest account</span> : <span>{user?.email}</span>}
                    {!guest && user && !user.emailVerified && <small className="ac-warn">Email not verified</small>}
                    {picture.error && <small className="ac-warn" role="alert">{picture.error}</small>}
                    {guest
                        ? <button type="button" className="ac-manage" onClick={onSignIn}>Sign in or create account</button>
                        : <button type="button" className="ac-manage" onClick={onManage}>Manage account</button>}
                </div>
            </div>
            <div className="ac-links">
                <button type="button" onClick={() => onLegal('privacy')}><Icon name="shield" size={18} /><span>Privacy</span></button>
                <button type="button" onClick={() => onLegal('terms')}><Icon name="doc" size={18} /><span>Terms of Service</span></button>
            </div>
            <div className="ac-foot">
                {!guest && <button type="button" onClick={onAddAccount}><Icon name="addPerson" size={17} />Add account</button>}
                <button type="button" onClick={signOut} disabled={busy}><Icon name="signOut" size={17} />{guest ? 'Sign out of guest' : 'Sign out'}</button>
            </div>
        </section>,
        document.body,
    );
}
