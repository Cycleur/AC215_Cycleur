'use client';
// The left sidebar, full height and solid white like a chat app's: start a new ride, open an earlier ride (each ride
// is one conversation), and settings. Collapsed, it narrows to a rail of icons.
import { useEffect, useRef, useState } from 'react';
import { useAuth } from './AuthProvider';
import { Icon } from './icons';
import Wordmark from './Wordmark';
import { DEFAULT_MAP_COLOURS, MAP_COLOURS } from './mapStyle';
import DataService from '@/services/DataService';

function Switch({ checked, onChange, label, disabled }) {
    return (
        <button type="button" role="switch" aria-checked={checked} className="switch" disabled={disabled} onClick={() => onChange(!checked)}
            title={disabled ? 'Names are part of this map' : undefined}>
            <span>{label}</span><i aria-hidden="true" />
        </button>
    );
}

const SCHEME_NAMES = [['aurora', 'Aurora'], ['viridis', 'Viridis'], ['custom', 'Custom']];
const STOP_NAMES = [['poor', 'Poor'], ['middle', 'Middle'], ['good', 'Good']];
// Where the cell scores come from: computed in advance (fast), or by the model during the request
const SOURCE_NAMES = [['precomputed', 'Precomputed'], ['live', 'Live']];
// How much longer than the shortest route the options may be: a share of it, and at most so many km (the smaller wins)
export const DETOUR_CHOICES = [0.5, 0.75, 1];
export const EXTRA_KM_CHOICES = [2, 5, 10];
export const DEFAULT_LIMITS = { detour: 0.5, km: 2 };

const clock = s => `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;

// Live scores are computed by the GPUs that happen to be up, usually one (a new one takes about 40 s to start). Warming
// keeps all of them up, so live scores use them all at once; the server lets them go after 5 minutes without a ride
// request. Warming and turning off need the demo password. Hidden where the server has no warm-up (local development).
function GpuWarm() {
    const [gpu, setGpu] = useState(null);           // the server's status, and when it was read (at)
    const [asking, setAsking] = useState(null);     // the password field is open to: 'warm' | 'off'
    const [password, setPassword] = useState('');
    const [error, setError] = useState('');
    const [busy, setBusy] = useState(false);
    const [now, setNow] = useState(Date.now());
    const used = useRef('');                        // the password that warmed them here, so Turn off needs no retyping

    useEffect(() => {
        let alive = true;
        const load = () => DataService.GpuStatus().then(s => { if (alive) setGpu({ ...s, at: Date.now() }); }).catch(() => {});
        load();
        const poll = setInterval(load, 15000);
        const second = setInterval(() => setNow(Date.now()), 1000);
        return () => { alive = false; clearInterval(poll); clearInterval(second); };
    }, []);

    async function send(action, pass) {
        if (!pass) { setError('Enter the password first.'); return; }
        setBusy(true); setError('');
        try {
            const s = await (action === 'warm' ? DataService.GpuWarm(pass) : DataService.GpuOff(pass));
            setGpu({ ...s, at: Date.now() });
            used.current = action === 'warm' ? pass : '';
            setAsking(null); setPassword('');
        } catch (e) {
            setError(e.message || 'That did not work. Please try again.');
            setPassword('');                        // retype from scratch
        } finally {
            setBusy(false);
        }
    }

    if (!gpu?.configured) return null;
    const left = gpu.on ? Math.max(0, (gpu.off_in_s ?? 0) - Math.floor((now - gpu.at) / 1000)) : 0;
    const starting = gpu.on && gpu.starting && now - gpu.at < 60000;
    return (
        <>
            <div className="settings-row">
                <span>GPUs</span>
                {asking ? (
                    <form className="gpu-pass" onSubmit={e => { e.preventDefault(); send(asking, password); }}>
                        <input type="password" inputMode="numeric" autoComplete="off" autoFocus placeholder="Password" aria-label="GPU password"
                            value={password} onChange={e => { setPassword(e.target.value); setError(''); }} />
                        <button type="submit" className="text-button" disabled={busy}>{asking === 'warm' ? 'Start' : 'Turn off'}</button>
                    </form>
                ) : gpu.on ? (
                    <span className="gpu-state">
                        {starting ? `Starting ${gpu.gpus}…` : `${gpu.gpus} on · ${clock(left)}`}
                        <button type="button" className="text-button" disabled={busy}
                            onClick={() => (used.current ? send('off', used.current) : setAsking('off'))}>Turn off</button>
                    </span>
                ) : (
                    <button type="button" className="text-button" onClick={() => setAsking('warm')}>Warm up {gpu.gpus}</button>
                )}
            </div>
            {error ? <p className="settings-note error" role="alert">{error}</p>
                : gpu.on ? <p className="settings-note">Off after 5 min without a ride request</p>
                    : asking === 'warm' ? <p className="settings-note">All {gpu.gpus} start in about a minute, about $8.50 an hour</p> : null}
        </>
    );
}

// What the advisor keeps about how the rider rides: each entry can be deleted, or all of them
function Memory({ memories, loadError, onForget, onForgetAll }) {
    const [open, setOpen] = useState(false);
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
        <>
            <button type="button" className="settings-disclosure" aria-expanded={open} onClick={() => setOpen(o => !o)}>
                <span>Memory</span><small>{memories.length ? `${memories.length} kept` : 'nothing kept'}</small><Icon name="chevron" size={14} />
            </button>
            {open && (
                <div className="memory-list">
                    {memories.length ? (
                        <>
                            <ul>
                                {memories.map(m => (
                                    <li key={m.id}>
                                        <span>{m.text}</span>
                                        <button type="button" className="side-icon side-delete" disabled={busy} aria-label={`Forget: ${m.text}`}
                                            title="Forget this" onClick={() => run(() => onForget(m.id))}><Icon name="trash" size={14} /></button>
                                    </li>
                                ))}
                            </ul>
                            <button type="button" className="text-button" disabled={busy}
                                onClick={() => (confirm ? run(onForgetAll) : setConfirm(true))}>
                                {confirm ? 'Click again to forget everything' : 'Forget everything'}
                            </button>
                        </>
                    ) : <p>Tell the advisor how you ride, then tap Remember.</p>}
                </div>
            )}
            {(error || loadError) && <p className="settings-note error" role="alert">{error || loadError}</p>}
        </>
    );
}

function Settings({ memory, trafficColours, setTrafficColours, basemap, setBasemap, labels, setLabels, scoreSource, setScoreSource, limits, setLimits, scheme, setScheme, gradient, mapColours, setMapColours, rideCount, onClear, onClose }) {
    const [confirm, setConfirm] = useState(false);
    const [palette, setPalette] = useState(false);
    const box = useRef(null);
    useEffect(() => {
        const away = e => { if (!box.current?.contains(e.target) && !e.target.closest?.('[data-settings-trigger]')) onClose(); };
        const key = e => { if (e.key === 'Escape') onClose(); };
        document.addEventListener('pointerdown', away);
        document.addEventListener('keydown', key);
        return () => { document.removeEventListener('pointerdown', away); document.removeEventListener('keydown', key); };
    }, [onClose]);
    return (
        <div className="settings" ref={box} role="dialog" aria-label="Settings">
            <div className="settings-row">
                <span>Map</span>
                <div className="segmented small three" role="group" aria-label="Map style" data-pos={['satellite', 'street', 'plain'].indexOf(basemap)}>
                    <span className="segmented-thumb" aria-hidden="true" />
                    {[['satellite', 'Satellite'], ['street', 'Map'], ['plain', 'Plain']].map(([id, name]) => (
                        <button key={id} type="button" className={basemap === id ? 'on' : ''} aria-pressed={basemap === id} onClick={() => setBasemap(id)}>{name}</button>
                    ))}
                </div>
            </div>
            <Switch checked={labels} onChange={setLabels} label="Place names" />
            <Switch checked={trafficColours} onChange={setTrafficColours} label="Traffic colours" />
            <hr />
            <div className="settings-row">
                <span>Scores</span>
                <div className="segmented small" role="group" aria-label="Scores" data-pos={SOURCE_NAMES.findIndex(([id]) => id === scoreSource)}>
                    <span className="segmented-thumb" aria-hidden="true" />
                    {SOURCE_NAMES.map(([id, name]) => (
                        <button key={id} type="button" className={scoreSource === id ? 'on' : ''} aria-pressed={scoreSource === id} onClick={() => setScoreSource(id)}>{name}</button>
                    ))}
                </div>
            </div>
            {scoreSource === 'live' && <GpuWarm />}
            <div className="settings-row">
                <span>Detour</span>
                <div className="segmented small three" role="group" aria-label="Longest detour, share of the shortest route" data-pos={DETOUR_CHOICES.indexOf(limits.detour)}>
                    <span className="segmented-thumb" aria-hidden="true" />
                    {DETOUR_CHOICES.map(d => (
                        <button key={d} type="button" className={limits.detour === d ? 'on' : ''} aria-pressed={limits.detour === d}
                            onClick={() => setLimits(l => ({ ...l, detour: d }))}>+{Math.round(d * 100)}%</button>
                    ))}
                </div>
            </div>
            <div className="settings-row">
                <span>At most</span>
                <div className="segmented small three" role="group" aria-label="Longest detour in kilometres" data-pos={EXTRA_KM_CHOICES.indexOf(limits.km)}>
                    <span className="segmented-thumb" aria-hidden="true" />
                    {EXTRA_KM_CHOICES.map(km => (
                        <button key={km} type="button" className={limits.km === km ? 'on' : ''} aria-pressed={limits.km === km}
                            onClick={() => setLimits(l => ({ ...l, km }))}>+{km} km</button>
                    ))}
                </div>
            </div>
            <div className="settings-row">
                <span>Heatmap</span>
                <div className="segmented small three" role="group" aria-label="Heatmap colours" data-pos={SCHEME_NAMES.findIndex(([id]) => id === scheme.id)}>
                    <span className="segmented-thumb" aria-hidden="true" />
                    {SCHEME_NAMES.map(([id, name]) => (
                        <button key={id} type="button" className={scheme.id === id ? 'on' : ''} aria-pressed={scheme.id === id}
                            onClick={() => setScheme(current => ({ ...current, id }))}>{name}</button>
                    ))}
                </div>
            </div>
            <div className="settings-scale">
                <i style={{ background: gradient }} aria-hidden="true" />
                {scheme.id === 'custom' ? (
                    <div className="colour-picks">
                        {STOP_NAMES.map(([key, name]) => (
                            <label key={key} className="colour-pick">
                                <input type="color" value={scheme.custom[key]} aria-label={`${name} match colour`}
                                    onChange={e => setScheme(current => ({ ...current, custom: { ...current.custom, [key]: e.target.value } }))} />
                                <span>{name}</span>
                            </label>
                        ))}
                    </div>
                ) : <div className="scale-ends"><span>Poor match</span><span>Good match</span></div>}
            </div>
            <hr />
            <button type="button" className="settings-disclosure" aria-expanded={palette} onClick={() => setPalette(p => !p)}>
                <span>Map colours</span><small>for the Map style</small><Icon name="chevron" size={14} />
            </button>
            {palette && (
                <div className="map-colours">
                    {MAP_COLOURS.map(entry => (
                        <label key={entry.key} className="colour-pick">
                            <input type="color" value={mapColours[entry.key] || entry.value} aria-label={`${entry.name} colour`}
                                onChange={e => setMapColours(current => ({ ...current, [entry.key]: e.target.value }))} />
                            <span>{entry.name}</span>
                        </label>
                    ))}
                    <button type="button" className="text-button" onClick={() => setMapColours(DEFAULT_MAP_COLOURS)}>Reset to default</button>
                </div>
            )}
            <hr />
            <Memory {...memory} />
            <hr />
            <button type="button" className={confirm ? 'settings-danger armed' : 'settings-danger'} disabled={!rideCount}
                onClick={() => { if (confirm) { onClear(); setConfirm(false); } else setConfirm(true); }}>
                {confirm ? 'Click again to delete all rides and chats' : 'Clear rides and conversations'}
            </button>
        </div>
    );
}

export default function Sidebar({
    open, onToggle, rides, currentId, onRestore, onNewRide, basemap, setBasemap, labels, setLabels, scoreSource, setScoreSource, limits, setLimits, scheme, setScheme, gradient,
    mapColours, setMapColours, onClearRides, onDeleteRide, onHome, memories = [], memoryError, onForget, onForgetAll,
    trafficColours = true, setTrafficColours,
}) {
    const { user, openAccount } = useAuth();
    const [settings, setSettings] = useState(false);
    const [deleteId, setDeleteId] = useState(null);
    const [deletingId, setDeletingId] = useState(null);
    return (
        <nav id="sidebar" className="sidebar" aria-label="Rides">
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
            <div className="side-rides">
                {rides.length > 0 && <h3>Rides</h3>}
                <ul>
                    {rides.map(ride => (
                        <li key={ride.id} className="side-ride-row">
                            <button type="button" className={ride.id === currentId ? 'side-ride on' : 'side-ride'} aria-current={ride.id === currentId || undefined}
                                disabled={deletingId === ride.id} onClick={() => { setDeleteId(null); onRestore(ride); }} title={ride.text}>
                                <span>{ride.text}</span><Icon name="chevron" size={14} />
                            </button>
                            <button type="button" className="side-icon side-delete" disabled={deletingId === ride.id}
                                aria-label={deleteId === ride.id ? 'Confirm delete ride and conversation' : 'Delete ride and conversation'}
                                title={deleteId === ride.id ? 'Click again to permanently delete this ride and conversation' : 'Delete ride and conversation'}
                                onClick={async () => {
                                    if (deleteId !== ride.id) { setDeleteId(ride.id); return; }
                                    setDeletingId(ride.id);
                                    try { await onDeleteRide(ride.id); } finally { setDeleteId(null); setDeletingId(null); }
                                }}><Icon name={deleteId === ride.id ? 'check' : 'trash'} size={16} /></button>
                        </li>
                    ))}
                </ul>
            </div>
            <div className="side-bottom">
                {user?.isAnonymous && <p className="side-auth-hint">Keep access to your guest rides. <button type="button" onClick={openAccount}>Sign in to continue across devices.</button></p>}
                <button type="button" className="side-item" onClick={openAccount} title={user?.email || 'Account'} aria-label="Account">
                    <Icon name="account" /><span>{user?.isAnonymous ? 'Guest account' : user?.email || 'Account'}</span>
                </button>
                <button type="button" className="side-item" data-settings-trigger aria-expanded={settings} onClick={() => setSettings(s => !s)} title="Settings">
                    <Icon name="gear" /><span>Settings</span>
                </button>
                {settings && (
                    <Settings memory={{ memories, loadError: memoryError, onForget, onForgetAll }}
                        trafficColours={trafficColours} setTrafficColours={setTrafficColours} basemap={basemap} setBasemap={setBasemap} labels={labels} setLabels={setLabels} scoreSource={scoreSource} setScoreSource={setScoreSource}
                        limits={limits} setLimits={setLimits} scheme={scheme} setScheme={setScheme} gradient={gradient} mapColours={mapColours} setMapColours={setMapColours} rideCount={rides.length}
                        onClear={onClearRides} onClose={() => setSettings(false)} />
                )}
            </div>
        </nav>
    );
}
