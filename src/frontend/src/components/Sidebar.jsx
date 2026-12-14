'use client';
// The left sidebar, full height and solid white like a chat app's: start a new ride, open an earlier ride (each ride
// is one conversation), and at the bottom, under a thin line, the account and Settings. Collapsed, it narrows to a
// rail of icons. Each ride has a "⋯" button (on hover, on the open ride, and while its menu is open) whose menu can
// fork the ride or delete it. On a phone the "⋯" shows on the open ride only, and a finger held on any ride opens its
// menu, as on iOS.
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import Link from 'next/link';
import { useAuth } from './AuthProvider';
import AccountMenu from './AccountMenu';
import Avatar, { displayName } from './Avatar';
import { Icon } from './icons';
import LegalDialog from './LegalDialog';
import SettingsDialog from './SettingsDialog';
import Wordmark from './Wordmark';
import { MAP_ATTRIBUTION } from './mapStyle';

const MENU_W = 196;
const HOLD_MS = 450;        // a finger held this long on a ride opens its menu (phone)
const HOLD_SLOP_PX = 8;     // ... unless it moved this far first (a scroll)

// The menu of one ride, below its "⋯" button (above it near the bottom of the window)
function RideMenu({ anchor, onFork, onDelete, onClose }) {
    const box = useRef(null);
    const [place, setPlace] = useState(null);
    useLayoutEffect(() => {
        const rect = anchor.getBoundingClientRect();
        const height = box.current?.offsetHeight || 90, width = box.current?.offsetWidth || MENU_W;
        const below = rect.bottom + 4 + height < window.innerHeight - 8;
        setPlace({ left: Math.max(8, Math.min(rect.left - 6, window.innerWidth - width - 8)), top: below ? rect.bottom + 4 : rect.top - height - 4, origin: below ? 'top left' : 'bottom left' });
    }, [anchor]);
    useEffect(() => {
        box.current?.querySelector('button')?.focus({ preventScroll: true });
        const away = e => { if (!box.current?.contains(e.target) && !anchor.contains(e.target)) onClose(); };
        const key = e => {
            if (e.key === 'Escape') { onClose(); anchor.focus(); return; }
            if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp') return;
            e.preventDefault();
            const items = [...box.current.querySelectorAll('button')];
            const i = items.indexOf(document.activeElement);
            items[(i + (e.key === 'ArrowDown' ? 1 : -1) + items.length) % items.length]?.focus();
        };
        const scrolled = () => onClose();
        document.addEventListener('pointerdown', away);
        document.addEventListener('keydown', key);
        window.addEventListener('resize', scrolled);
        return () => { document.removeEventListener('pointerdown', away); document.removeEventListener('keydown', key); window.removeEventListener('resize', scrolled); };
    }, [anchor, onClose]);
    return createPortal(
        <div className="ride-menu" role="menu" ref={box} style={place ? { left: place.left, top: place.top, transformOrigin: place.origin } : { visibility: 'hidden' }}>
            <button type="button" role="menuitem" onClick={onFork} title="A new ride with this ride's start, destination and routes">
                <Icon name="fork" size={17} /><span>Fork</span>
            </button>
            <hr />
            <button type="button" role="menuitem" className="danger" onClick={onDelete}><Icon name="trash" size={17} /><span>Delete</span></button>
        </div>,
        document.body,
    );
}

// Asked before a ride is deleted for good
function ConfirmDelete({ ride, onCancel, onConfirm }) {
    const [busy, setBusy] = useState(false);
    const box = useRef(null);
    useEffect(() => {
        const previous = document.activeElement;
        box.current?.querySelector('.cd-confirm')?.focus();
        const key = e => { if (e.key === 'Escape' && !busy) onCancel(); };
        document.addEventListener('keydown', key);
        return () => { document.removeEventListener('keydown', key); previous?.focus?.(); };
    }, [onCancel, busy]);
    return createPortal(
        <div className="dialog-backdrop" onPointerDown={e => { if (e.target === e.currentTarget && !busy) onCancel(); }}>
            <section className="confirm-dialog" role="alertdialog" aria-modal="true" aria-labelledby="cd-title" aria-describedby="cd-text" ref={box}>
                <h2 id="cd-title">Delete ride?</h2>
                <p id="cd-text">“{ride.text}” and its conversation will be deleted permanently. This cannot be undone.</p>
                <div className="cd-actions">
                    <button type="button" onClick={onCancel} disabled={busy}>Cancel</button>
                    <button type="button" className="cd-confirm" disabled={busy}
                        onClick={async () => { setBusy(true); try { await onConfirm(); } finally { setBusy(false); } }}>{busy ? 'Deleting…' : 'Delete'}</button>
                </div>
            </section>
        </div>,
        document.body,
    );
}

export default function Sidebar({
    open, onToggle, rides, currentId, onRestore, onPrefetch, onNewRide, basemap, setBasemap, labels, setLabels, theme, setTheme, scheme, setScheme, gradient,
    mapColours, setMapColours, routeColours, setRouteColours, onClearRides, onDeleteRide, onForkRide, onHome, memories = [], memoryError, onForget, onForgetAll,
    trafficColours = true, setTrafficColours, mobile = false, mapDisplay = null, settingsRequest = 0, onTour = null,
}) {
    const { user, openAccount, logout } = useAuth();
    const [settings, setSettings] = useState(false);     // false, or the section it opens at
    // The map's layers button on a phone opens Settings at Map display (each press a new number)
    const [seenRequest, setSeenRequest] = useState(settingsRequest);
    if (seenRequest !== settingsRequest) { setSeenRequest(settingsRequest); setSettings('map'); }
    const [account, setAccount] = useState(false);
    const [legal, setLegal] = useState(null);
    const [menu, setMenu] = useState(null);              // {ride, anchor}: the ride whose "⋯" menu is open
    const [confirm, setConfirm] = useState(null);        // the ride asked about before deleting
    const [deletingId, setDeletingId] = useState(null);
    const accountButton = useRef(null);
    const closeMenu = useCallback(() => setMenu(null), []);
    const closeAccount = useCallback(() => setAccount(false), []);
    const closeSettings = useCallback(() => setSettings(false), []);
    const closeLegal = useCallback(() => setLegal(null), []);
    const cancelDelete = useCallback(() => setConfirm(null), []);

    // A finger held on a ride (phone): its menu opens under it, and the click that ends the touch does not open the ride
    const hold = useRef(null);
    const [pressing, setPressing] = useState(null);
    const holdStart = (ride, event) => {
        if (!mobile || event.pointerType === 'mouse') return;
        clearTimeout(hold.current?.timer);
        const anchor = event.currentTarget, h = { x: event.clientX, y: event.clientY, fired: false };
        h.timer = setTimeout(() => {
            h.fired = true;
            setPressing(null);
            navigator.vibrate?.(10);
            setMenu({ ride, anchor });
        }, HOLD_MS);
        hold.current = h;
        setPressing(ride.id);
    };
    const holdMove = event => {
        const h = hold.current;
        if (!h || h.fired || Math.hypot(event.clientX - h.x, event.clientY - h.y) <= HOLD_SLOP_PX) return;
        clearTimeout(h.timer);
        hold.current = null;
        setPressing(null);
    };
    const holdEnd = () => {
        const h = hold.current;
        if (h && !h.fired) { clearTimeout(h.timer); hold.current = null; }
        setPressing(null);
    };
    const openRide = ride => {
        if (hold.current?.fired) { hold.current = null; return; }
        onRestore(ride);
    };

    // The menu belongs to a place in the list: scrolling the list closes it
    const list = useRef(null);
    const drawer = useRef(null);
    useEffect(() => {
        if (!mobile || !open) return undefined;
        const previous = document.activeElement;
        const items = () => [...drawer.current.querySelectorAll('button:not(:disabled)')];
        // the focus goes into the drawer itself, not onto its first button: a tap that opened it shows no focus ring
        // (iOS draws the keyboard's ring on a button focused this way); Tab still steps through its buttons
        drawer.current?.focus({ preventScroll: true });
        const key = e => {
            if (document.querySelector('.dialog-backdrop, .account-card, .ride-menu')) return;
            if (e.key === 'Escape') { e.preventDefault(); onToggle(); }
            if (e.key !== 'Tab') return;
            const buttons = items(), first = buttons[0], last = buttons[buttons.length - 1];
            if (document.activeElement === drawer.current) { e.preventDefault(); (e.shiftKey ? last : first)?.focus(); }
            else if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last?.focus(); }
            else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first?.focus(); }
        };
        document.addEventListener('keydown', key);
        return () => { document.removeEventListener('keydown', key); previous?.focus?.({ preventScroll: true }); };
    }, [mobile, open]); // eslint-disable-line react-hooks/exhaustive-deps
    useEffect(() => {
        const el = list.current;
        if (!menu || !el) return undefined;
        el.addEventListener('scroll', closeMenu, { passive: true });
        return () => el.removeEventListener('scroll', closeMenu);
    }, [menu, closeMenu]);

    return (
        <nav ref={drawer} id="sidebar" className="sidebar" aria-label="Rides" tabIndex={mobile ? -1 : undefined} inert={mobile && !open || undefined}>
            <div className="side-top">
                <button type="button" className="side-brand" onClick={onHome} aria-label="Cycleur home" title="Home">
                    <Wordmark height={21} />
                </button>
                <button type="button" className="side-icon" onClick={onToggle} aria-expanded={open} aria-controls="sidebar"
                    aria-label={open ? 'Collapse sidebar' : 'Expand sidebar'} title={open ? 'Collapse sidebar' : 'Expand sidebar'}>
                    <Icon name="sidebar" />
                </button>
            </div>
            {/* The wheel rolls as the sidebar opens and closes */}
            <button type="button" className="side-item side-new" onClick={onNewRide} title="New ride">
                <Icon name="wheel" /><span>New ride</span>
            </button>
            <div className="side-rides" ref={list}>
                {rides.length > 0 && <h3>Rides</h3>}
                <ul>
                    {rides.map(ride => {
                        const current = ride.id === currentId, opened = menu?.ride.id === ride.id;
                        return (
                            <li key={ride.id} className="side-ride-row" data-current={current || undefined} data-menu={opened || undefined}>
                                <button type="button" className={current ? 'side-ride on' : 'side-ride'} aria-current={current || undefined}
                                    disabled={deletingId === ride.id} onClick={() => openRide(ride)} title={ride.text}
                                    data-pressing={pressing === ride.id || undefined}
                                    onPointerDown={e => holdStart(ride, e)} onPointerMove={holdMove} onPointerUp={holdEnd} onPointerCancel={holdEnd}
                                    onContextMenu={e => { if (mobile) e.preventDefault(); }}
                                    onPointerEnter={() => onPrefetch?.(ride)} onPointerLeave={() => onPrefetch?.(null)} onFocus={() => onPrefetch?.(ride)}>
                                    <span>{ride.text}</span>
                                </button>
                                <button type="button" className="side-more" aria-label={`More options for ${ride.text}`} aria-haspopup="menu" aria-expanded={opened}
                                    disabled={deletingId === ride.id} title="More"
                                    onClick={e => { const anchor = e.currentTarget; setMenu(m => (m?.ride.id === ride.id ? null : { ride, anchor })); }}>
                                    <Icon name="more" size={18} />
                                </button>
                            </li>
                        );
                    })}
                </ul>
            </div>
            <div className="side-bottom">
                {user?.isAnonymous && <p className="side-auth-hint">Keep access to your guest rides. <button type="button" onClick={openAccount}>Sign in to continue across devices.</button></p>}
                <hr className="side-divider" />
                <button type="button" ref={accountButton} className="side-item side-account" aria-haspopup="dialog" aria-expanded={account}
                    onClick={() => setAccount(a => !a)} title={user?.isAnonymous ? 'Guest account' : user?.email || 'Account'} aria-label="Account">
                    <Avatar user={user} size={24} /><span>{displayName(user)}</span><Icon name="chevronUpDown" size={16} />
                </button>
                <button type="button" className="side-item" aria-haspopup="dialog" aria-expanded={!!settings} onClick={() => setSettings(true)} title="Settings">
                    <Icon name="gear" /><span>Settings</span>
                </button>
                {/* the phone has no Help button on the map: the tour is started from here */}
                {mobile && onTour && (
                    <button type="button" className="side-item side-tour" onClick={onTour} title="Take The Tour">
                        <Icon name="help" /><span>Take The Tour</span>
                    </button>
                )}
                {/* the phone has no Help menu: Contact is here too, under the tour */}
                {mobile && (
                    <Link href="/contact" className="side-item side-contact" title="Contact">
                        <Icon name="mail" /><span>Contact</span>
                    </Link>
                )}
                {/* the phone keeps the map's credits here, at the bottom, instead of on the map (where the ride card covered them) */}
                {mobile && (basemap === 'street'
                    ? <p className="side-credits" dangerouslySetInnerHTML={{ __html: `Map: ${MAP_ATTRIBUTION}` }} />
                    : <p className="side-credits">Map: Imagery © Esri</p>)}
            </div>

            {menu && (
                <RideMenu anchor={menu.anchor} onClose={closeMenu}
                    onFork={() => { const { ride } = menu; setMenu(null); onForkRide?.(ride); }}
                    onDelete={() => { setConfirm(menu.ride); setMenu(null); }} />
            )}
            {confirm && (
                <ConfirmDelete ride={confirm} onCancel={cancelDelete} onConfirm={async () => {
                    setDeletingId(confirm.id);
                    try { await onDeleteRide(confirm.id); } finally { setDeletingId(null); setConfirm(null); }
                }} />
            )}
            {account && (
                <AccountMenu user={user} anchorRef={accountButton} onClose={closeAccount}
                    onManage={() => { setAccount(false); openAccount('manage'); }}
                    onAddAccount={() => { setAccount(false); openAccount('switch'); }}
                    onSignIn={() => { setAccount(false); openAccount(); }}
                    onSignOut={async () => { setAccount(false); await logout(); }}
                    onLegal={which => { setAccount(false); setLegal(which); }} />
            )}
            {settings && (
                <SettingsDialog onClose={closeSettings} user={user} mapDisplay={mapDisplay} initialSection={typeof settings === 'string' ? settings : 'account'}
                    onManage={() => { setSettings(false); openAccount(user?.isAnonymous ? undefined : 'manage'); }}
                    onSignOut={async () => { setSettings(false); await logout(); }} onLegal={setLegal}
                    memory={{ memories, loadError: memoryError, onForget, onForgetAll }}
                    trafficColours={trafficColours} setTrafficColours={setTrafficColours} basemap={basemap} setBasemap={setBasemap} labels={labels} setLabels={setLabels}
                    theme={theme} setTheme={setTheme} scheme={scheme} setScheme={setScheme} gradient={gradient} mapColours={mapColours} setMapColours={setMapColours}
                    routeColours={routeColours} setRouteColours={setRouteColours} rideCount={rides.length} onClear={onClearRides} />
            )}
            {legal && <LegalDialog which={legal} onClose={closeLegal} />}
        </nav>
    );
}
