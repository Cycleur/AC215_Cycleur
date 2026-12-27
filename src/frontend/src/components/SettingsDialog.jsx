'use client';
// The Settings dialog, laid out like Claude's: sections on the left under a search box, the chosen section's rows on the
// right. A search shows the matching rows from every section.
import { useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import Avatar, { displayName, useAvatarPicker } from './Avatar';
import { Icon } from './icons';
import { DEFAULT_MAP_COLOURS, MAP_COLOURS } from './mapStyle';
import DataService from '@/services/DataService';
import { track } from '@/lib/analytics';
import { choiceWords, erasureWords } from '@/lib/privacy.mjs';
import { usePrivacy } from './PrivacyProvider';
import NameEditor from './NameEditor';
import { ROUTE_KINDS, ROUTE_LABELS, ROUTE_LINES } from './palette';

const SECTIONS = [
    { id: 'account', name: 'Account', icon: 'account' },
    { id: 'appearance', name: 'Appearance', icon: 'palette' },
    { id: 'map', name: 'Map', icon: 'map' },
    { id: 'memory', name: 'Memory', icon: 'sparkle' },
    { id: 'data', name: 'Privacy & Data', icon: 'shield' },
];
const SCHEME_NAMES = [['aurora', 'Aurora'], ['viridis', 'Viridis'], ['custom', 'Custom']];
const STOP_NAMES = [['poor', 'Poor'], ['middle', 'Middle'], ['good', 'Good']];
const BASEMAP_NAMES = [['satellite', 'Satellite'], ['street', 'Map'], ['plain', 'Plain']];

export function Toggle({ checked, onChange, label, disabled }) {
    return <button type="button" role="switch" aria-checked={checked} aria-label={label} className="toggle" disabled={disabled} onClick={() => onChange(!checked)}><i aria-hidden="true" /></button>;
}

function Segmented({ options, value, onChange, label }) {
    const at = Math.max(0, options.findIndex(([id]) => id === value));
    return (
        <div className={options.length === 3 ? 'segmented small three' : 'segmented small'} role="group" aria-label={label} data-pos={at}>
            <span className="segmented-thumb" aria-hidden="true" />
            {options.map(([id, name]) => (
                <button key={id} type="button" className={value === id ? 'on' : ''} aria-pressed={value === id} onClick={() => onChange(id)}>{name}</button>
            ))}
        </div>
    );
}

function Row({ label, hint, block, children }) {
    return (
        <div className={block ? 'set-row block' : 'set-row'}>
            <div className="set-label"><span>{label}</span>{hint && <small>{hint}</small>}</div>
            {children && <div className="set-control">{children}</div>}
        </div>
    );
}

function Pick({ value, onChange, name, line, dashed }) {
    return (
        <label className="set-pick">
            <input type="color" value={value} onChange={e => onChange(e.target.value)} aria-label={`${name} colour`} />
            {line && <i className={dashed ? 'set-line dashed' : 'set-line'} style={{ '--c': value }} aria-hidden="true" />}
            <span>{name}</span>
        </label>
    );
}

// What the advisor keeps about how the rider rides: each entry can be deleted, or all of them
function Memory({ memories, loadError, onForget, onForgetAll }) {
    const [confirm, setConfirm] = useState(false);
    const [busy, setBusy] = useState(false);
    const [error, setError] = useState('');
    async function run(change) {
        setBusy(true); setError('');
        try { await change(); }
        catch (failure) { setError(failure.message || 'Could not delete that. Please try again.'); }
        finally { setBusy(false); setConfirm(false); }
    }
    return (
        <div className="set-memory">
            {memories.length ? (
                <>
                    <ul>
                        {memories.map(m => (
                            <li key={m.id}>
                                <span>{m.text}</span>
                                <button type="button" className="set-icon-button" disabled={busy} aria-label={`Forget: ${m.text}`}
                                    title="Forget this" onClick={() => run(() => onForget(m.id))}><Icon name="trash" size={15} /></button>
                            </li>
                        ))}
                    </ul>
                    <button type="button" className={confirm ? 'set-button danger armed' : 'set-button danger'} disabled={busy}
                        onClick={() => (confirm ? run(onForgetAll) : setConfirm(true))}>
                        {confirm ? 'Click again to forget everything' : 'Forget everything'}
                    </button>
                </>
            ) : <p className="set-empty">Nothing kept yet. Tell the advisor how you ride, then tap Remember.</p>}
            {(error || loadError) && <p className="set-error" role="alert">{error || loadError}</p>}
        </div>
    );
}

// Whether the last download or change worked, kept beside its own button
function useAction() {
    const [busy, setBusy] = useState(false);
    const [error, setError] = useState('');
    async function run(action, fallback) {
        setBusy(true); setError('');
        try { await action(); }
        catch (failure) { if (failure.name !== 'AbortError') setError(failure.message || fallback); }
        finally { setBusy(false); }
    }
    return { busy, error, run };
}

async function downloadData(uid) {
    const url = URL.createObjectURL(await DataService.ExportData(uid));
    const link = Object.assign(document.createElement('a'), { href: url, download: 'cycleur-my-data.json' });
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 60000);
    track('feature_use', { feature: 'data_export' });
}

export default function SettingsDialog({
    onClose, user, onManage, onDelete, onSignOut, onLegal, theme, setTheme, basemap, setBasemap, labels, setLabels, trafficColours, setTrafficColours,
    mapColours, setMapColours, scheme, setScheme, gradient, routeColours, setRouteColours, memory, rideCount, onClear, mapDisplay = null, initialSection = 'account',
}) {
    const [section, setSection] = useState(initialSection);
    // On a phone the sections are a list and each opens as its own page, as in iOS Settings. Opened at a section, it
    // starts on that page.
    const [drilled, setDrilled] = useState(initialSection !== 'account');
    const [query, setQuery] = useState('');
    const [confirmClear, setConfirmClear] = useState(false);
    const sections = SECTIONS.map(s => s.id === 'map' && mapDisplay ? { ...s, name: 'Map display' } : s);
    const box = useRef(null);
    const picture = useAvatarPicker(user);
    const { privacy, off, analyticsOn, choose } = usePrivacy();
    const consent = useAction();
    useEffect(() => { track('feature_use', { feature: 'settings' }); }, []);
    const download = useAction();

    // Focus stays inside while it is open; Escape (or a click outside) closes it and focus goes back where it was
    useEffect(() => {
        const previous = document.activeElement;
        // The search field with a mouse; on a touch screen the close button, so the keyboard does not pop up
        const fine = window.matchMedia('(pointer: fine)').matches;
        box.current?.querySelector(fine ? 'input' : '.dialog-close')?.focus({ preventScroll: true });
        const key = e => {
            if (e.key === 'Escape') { onClose(); return; }
            if (e.key !== 'Tab') return;
            const items = [...box.current.querySelectorAll('button:not(:disabled), input:not(:disabled), textarea:not(:disabled)')];
            if (!items.length) return;
            const first = items[0], last = items[items.length - 1];
            if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
            else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
        };
        document.addEventListener('keydown', key);
        return () => { document.removeEventListener('keydown', key); previous?.focus?.(); };
    }, [onClose]);

    const routeValue = kind => routeColours?.[kind] || ROUTE_LINES.light[kind];
    const setRoute = (kind, value) => setRouteColours({ ...Object.fromEntries(ROUTE_KINDS.map(k => [k, routeValue(k)])), [kind]: value });
    const guest = !!user?.isAnonymous;

    // Every setting, as a row of a section; `words` are what a search also matches
    const rows = [
        ...(mapDisplay ? Object.entries({ routes: 'Routes', points: 'Ride points', areas: 'Coverage areas', photos: 'Street photos' }).map(([key, label]) => ({
            section: 'map', label, words: 'layers map display',
            render: () => <Toggle checked={mapDisplay.layers[key]} onChange={on => mapDisplay.onLayer(key, on)} label={label} />,
        })).concat([{
            section: 'map', label: 'Heatmap', words: 'cells scores map display', hint: 'Colours the places along your ride by how well they fit it. Off: only the routes show',
            render: () => <Toggle checked={mapDisplay.heat.on} disabled={!mapDisplay.heat.available} onChange={mapDisplay.heat.onChange} label="Heatmap" />,
        }]) : []),
        { section: 'account', label: 'Profile', words: 'name rename email picture photo avatar image', block: false,
            render: () => (
                <div className="set-profile">
                    <Avatar user={user} size={44} />
                    <div><b>{displayName(user)}</b><span>{guest ? 'Guest account in this browser' : user?.email}</span></div>
                </div>
            ),
            after: () => (<>
                {!guest && <NameEditor user={user} />}
                <div className="set-photo">
                    {picture.field}
                    <span>{picture.custom ? 'Your own picture, shown wherever you sign in.'
                        : user?.photoURL ? 'From your Google account. Choose your own to replace it.' : 'Your initials. Choose a picture to replace them.'}</span>
                    <div className="set-control">
                        {picture.custom && <button type="button" className="set-button" onClick={picture.remove} disabled={picture.busy}>Remove</button>}
                        <button type="button" className="set-button" onClick={picture.pick} disabled={picture.busy}>
                            {picture.busy ? 'Saving…' : picture.custom ? 'Change picture' : 'Choose picture'}
                        </button>
                    </div>
                    {picture.error && <p className="set-error" role="alert">{picture.error}</p>}
                </div>
            </>) },
        !guest && { section: 'account', label: 'Email', words: 'verify verified', hint: user?.emailVerified ? 'Verified' : 'Not verified yet' },
        { section: 'account', label: guest ? 'Keep your rides' : 'Manage account', words: 'password delete verify sign in',
            hint: guest ? 'Sign in or create an account to use your rides on other devices' : 'Verify your email, reset your password or delete your account',
            render: () => <button type="button" className="set-button" onClick={onManage}>{guest ? 'Sign in' : 'Manage'}</button> },
        { section: 'account', label: 'Sign out', words: 'log out leave',
            render: () => <button type="button" className="set-button" onClick={onSignOut}>{guest ? 'Sign out of guest' : 'Sign out'}</button> },

        { section: 'appearance', label: 'Theme', words: 'dark light mode', hint: 'For this browser',
            render: () => <Segmented label="Theme" options={[['light', 'Light'], ['dark', 'Dark']]} value={theme} onChange={setTheme} /> },
        { section: 'appearance', label: 'Heatmap colours', words: 'cells scale scores poor good match aurora viridis custom', hint: 'How well each place matches your ride',
            render: () => <Segmented label="Heatmap colours" options={SCHEME_NAMES} value={scheme.id} onChange={id => setScheme(current => ({ ...current, id }))} />,
            after: () => (
                <div className="set-scale">
                    <i style={{ background: gradient }} aria-hidden="true" />
                    {scheme.id === 'custom' ? (
                        <div className="set-picks three">
                            {STOP_NAMES.map(([key, name]) => (
                                <Pick key={key} name={`${name} match`} value={scheme.custom[key]}
                                    onChange={value => setScheme(current => ({ ...current, custom: { ...current.custom, [key]: value } }))} />
                            ))}
                        </div>
                    ) : <div className="set-ends"><span>Poor match</span><span>Good match</span></div>}
                </div>
            ) },
        { section: 'appearance', label: 'Route colours', words: 'lines shortest efficient balanced best match', hint: 'The route lines on the map and their cards',
            render: () => <button type="button" className="set-button" disabled={!routeColours} onClick={() => setRouteColours(null)}>Reset</button>,
            after: () => (
                <div className="set-picks two">
                    {ROUTE_KINDS.map(kind => <Pick key={kind} name={ROUTE_LABELS[kind]} value={routeValue(kind)} onChange={value => setRoute(kind, value)} line dashed={kind === 'shortest'} />)}
                </div>
            ) },

        { section: 'map', label: 'Map style', words: 'basemap satellite plain street imagery',
            render: () => <Segmented label="Map style" options={BASEMAP_NAMES} value={basemap} onChange={setBasemap} /> },
        { section: 'map', label: 'Place names', words: 'labels names text',
            render: () => <Toggle label="Place names" checked={labels} onChange={setLabels} /> },
        { section: 'map', label: 'Traffic colours', words: 'traffic jam slow', hint: 'Colour the chosen route by traffic when the advisor checks it',
            render: () => <Toggle label="Traffic colours" checked={trafficColours} onChange={setTrafficColours} /> },
        { section: 'map', label: 'Map colours', words: 'land parks water roads streets highways buildings palette', hint: 'For the Map style',
            render: () => <button type="button" className="set-button" onClick={() => setMapColours(DEFAULT_MAP_COLOURS)}>Reset</button>,
            after: () => (
                <div className="set-picks two">
                    {MAP_COLOURS.map(entry => (
                        <Pick key={entry.key} name={entry.name} value={mapColours[entry.key] || entry.value}
                            onChange={value => setMapColours(current => ({ ...current, [entry.key]: value }))} />
                    ))}
                </div>
            ) },

        { section: 'memory', label: 'What the advisor remembers', words: 'memory forget habits remember', hint: 'Used to tailor its advice to how you ride',
            after: () => <Memory {...memory} /> },

        { section: 'data', label: 'Usage analytics', words: 'consent google firebase tracking withdraw opt in opt out',
            hint: 'Optional. Google Analytics records which features you use, and we record how much computing your requests use, under a random ID. Never your places, routes, photos or conversations.',
            render: () => <Toggle label="Usage analytics" checked={analyticsOn} disabled={consent.busy || (!privacy && !off)}
                onChange={on => consent.run(() => choose(on), 'Could not save your choice. Please try again.')} />,
            after: () => (
                <div className="set-choice">
                    <p role="status">{choiceWords(privacy, off)} {!off && erasureWords(privacy)}</p>
                    {consent.error && <p className="set-error" role="alert">{consent.error}</p>}
                </div>
            ) },
        { section: 'data', label: 'Research participation', words: 'study irb institutional review consent',
            hint: 'Not available. It stays off until an institutional review approves the study, and then only if you choose to join.',
            render: () => <Toggle label="Research participation" checked={false} disabled onChange={() => {}} /> },
        { section: 'data', label: 'Download my data', words: 'export copy access json', hint: 'Your account, rides, conversations, memories and privacy choices, as a JSON file',
            render: () => <button type="button" className="set-button" disabled={download.busy}
                onClick={() => download.run(() => downloadData(user.uid), 'Could not prepare your data. Please try again.')}>{download.busy ? 'Preparing…' : 'Download'}</button>,
            after: () => download.error && <p className="set-error" role="alert">{download.error}</p> },
        { section: 'data', label: 'Clear rides and conversations', words: 'delete history clear', hint: 'Deletes every saved ride and its conversation. This cannot be undone.',
            render: () => (
                <button type="button" className={confirmClear ? 'set-button danger armed' : 'set-button danger'} disabled={!rideCount}
                    onClick={() => { if (confirmClear) { onClear(); setConfirmClear(false); } else setConfirmClear(true); }}>
                    {confirmClear ? 'Click again to delete' : 'Clear all'}
                </button>
            ) },
        { section: 'data', label: 'Delete account', words: 'remove erase close', hint: 'Deletes your account and everything saved with it. This cannot be undone.',
            render: () => <button type="button" className="set-button danger" onClick={onDelete}>Delete</button> },
        { section: 'data', label: 'Privacy policy', words: 'data policy', render: () => <button type="button" className="set-button" onClick={() => onLegal('privacy')}>Open</button> },
        { section: 'data', label: 'Terms of Service', words: 'terms legal', render: () => <button type="button" className="set-button" onClick={() => onLegal('terms')}>Open</button> },
    ].filter(Boolean);

    const q = query.trim().toLowerCase();
    const page = drilled ? 'section' : q ? 'search' : 'root';
    const sectionName = sections.find(s => s.id === section)?.name;
    const shown = q
        ? sections.map(s => ({ ...s, rows: rows.filter(r => r.section === s.id && `${r.label} ${r.words} ${s.name}`.toLowerCase().includes(q)) })).filter(s => s.rows.length)
        : sections.filter(s => s.id === section).map(s => ({ ...s, rows: rows.filter(r => r.section === s.id) }));

    return createPortal(
        <div className="dialog-backdrop" onPointerDown={e => { if (e.target === e.currentTarget) onClose(); }}>
            <section className="settings-dialog" role="dialog" aria-modal="true" aria-labelledby="settings-title" ref={box} data-page={page}>
                <header className="sd-head">
                    <button type="button" className="sd-back" onClick={() => setDrilled(false)} aria-label="All settings"><Icon name="chevronLeft" size={20} /></button>
                    <h2 id="settings-title"><span className="sd-title-all">Settings</span><span className="sd-title-page" aria-hidden="true">{sectionName}</span></h2>
                    <button type="button" className="dialog-close" onClick={onClose} aria-label="Close settings"><Icon name="close" size={18} /></button>
                </header>
                <div className="sd-body">
                    <nav className="sd-nav" aria-label="Settings sections">
                        <label className="sd-search">
                            <Icon name="search" size={16} />
                            <input type="search" placeholder="Search" value={query} onChange={e => setQuery(e.target.value)} aria-label="Search settings" />
                        </label>
                        <ul>
                            {sections.map(s => (
                                <li key={s.id}>
                                    <button type="button" className={!q && section === s.id ? 'on' : ''} aria-current={!q && section === s.id ? 'page' : undefined}
                                        onClick={() => { setSection(s.id); setQuery(''); setDrilled(true); }}>
                                        <Icon name={s.icon} size={18} /><span>{s.name}</span><i className="sd-go" aria-hidden="true"><Icon name="chevron" size={16} /></i>
                                    </button>
                                </li>
                            ))}
                        </ul>
                    </nav>
                    <div className="sd-content">
                        {shown.length ? shown.map(s => (
                            <div key={s.id} className="sd-section">
                                <h3>{s.name}</h3>
                                {s.rows.map(r => (
                                    <div key={r.label} className="sd-item">
                                        <Row label={r.label} hint={r.hint}>{r.render?.()}</Row>
                                        {r.after?.()}
                                    </div>
                                ))}
                            </div>
                        )) : <p className="set-empty">No settings match “{query}”.</p>}
                    </div>
                </div>
            </section>
        </div>,
        document.body,
    );
}
