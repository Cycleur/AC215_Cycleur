'use client';
// The search picker under the message box, styled like a chat app's model picker. Range sets how much longer than the
// shortest route the options may be (keys 1 2 3 while open). Scores picks Precomputed or Live, where Live runs the model
// on 6 GPUs and asks for the password while they are off. Deployments without live scores (GKE) hide it.
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { Icon } from './icons';
import PhoneSheet, { PhoneGroup, PhoneRow } from './PhoneSheet';

// Each range allows a share of the shortest route or a number of km extra, whichever is smaller. The API caps it at 10 km.
export const TIERS = [
    { id: 'close', name: 'Close', detour: 0.5, km: 2, note: 'Near the shortest route. Quickest.' },
    { id: 'balanced', name: 'Balanced', detour: 0.75, km: 5, note: 'Some room for a nicer way.' },
    { id: 'wide', name: 'Wide', detour: 1, km: 10, note: 'The most choice. A little slower.' },
];
export const DEFAULT_LIMITS = { detour: 1, km: 10 };
export const tierOf = limits => TIERS.find(t => t.detour === limits?.detour && t.km === limits?.km);

const SOURCES = [
    ['precomputed', 'Precomputed', 'Scored in advance. Fast.'],
    ['live', 'Live', 'Scored as you ask, on 6 GPUs. Slower.'],
];
// Precomputed scores are called Standard where they are the only kind (GKE)
const fixedName = liveScores => (liveScores ? 'Precomputed' : 'Standard');
const SIDE_W = 236;                 // side panel width, used to decide whether it fits on the right

// m:ss, or h:mm:ss from an hour (the GPUs stay on for 1.5 hours)
const clock = s => (s >= 3600 ? `${Math.floor(s / 3600)}:${String(Math.floor(s / 60) % 60).padStart(2, '0')}` : `${Math.floor(s / 60)}`)
    + `:${String(s % 60).padStart(2, '0')}`;

// limits / onLimits({detour, km}); source / onSource; gpu: useGpuWarm();
// liveScores: whether the deployment offers live scores at all
export default function SearchMenu({ limits, onLimits, source, onSource, gpu, liveScores = true, mobile = false }) {
    const [open, setOpen] = useState(false);
    const [side, setSide] = useState(null);         // {kind: 'range' | 'source', bottom}
    const [left, setLeft] = useState(false);        // no room on the right, so the side panel opens on the left
    const box = useRef(null);
    const menu = useRef(null);
    const trigger = useRef(null);
    const tier = tierOf(limits) || TIERS[TIERS.length - 1];
    const live = source === 'live';
    const close = useCallback(() => setOpen(false), []);

    useEffect(() => {
        if (!open || mobile) return undefined;
        const away = e => { if (!box.current?.contains(e.target)) setOpen(false); };
        const key = e => {
            if (e.key === 'Escape') { e.preventDefault(); setOpen(false); }
            const n = Number(e.key);
            if (n >= 1 && n <= TIERS.length && !e.target.closest?.('input, textarea')) { e.preventDefault(); pick(TIERS[n - 1]); }
        };
        document.addEventListener('pointerdown', away);
        document.addEventListener('keydown', key);
        return () => { document.removeEventListener('pointerdown', away); document.removeEventListener('keydown', key); };
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [open, mobile]);
    useEffect(() => { if (!open) setSide(null); }, [open]);
    // Pick the side panel's side when the menu opens or the window resizes, so it never jumps sides while hovering
    useLayoutEffect(() => {
        if (!open || mobile) return undefined;
        const place = () => {
            const m = menu.current?.getBoundingClientRect();
            if (m) setLeft(m.right + 8 + SIDE_W > window.innerWidth - 4);
        };
        place();
        window.addEventListener('resize', place);
        return () => window.removeEventListener('resize', place);
    }, [open, mobile]);

    // The side panel lines up with the bottom of the row it belongs to, and grows upwards
    function show(kind, row) {
        const m = menu.current?.getBoundingClientRect(), r = row.getBoundingClientRect();
        if (!m) return;
        setSide({ kind, bottom: m.bottom - r.bottom });
    }
    function pick(t) { onLimits({ detour: t.detour, km: t.km }); setOpen(false); }

    const detail = live ? (gpu.on ? `Live · ${gpu.gpus} GPUs` : 'Live') : fixedName(liveScores);

    return (
        <div className="search-menu" ref={box}>
            <button ref={trigger} type="button" className="search-pill" aria-haspopup={mobile ? 'dialog' : 'menu'} aria-expanded={open} onClick={() => setOpen(o => !o)}
                aria-label={`Search: ${tier.name}, ${detail}`} title={mobile ? `${tier.name} · ${detail}` : undefined}>
                <b>{tier.name}</b><span>{detail}</span>{mobile && <Icon name="chevronDown" size={14} />}
            </button>
            {open && mobile && <MobileSearchDialog anchorRef={trigger} onClose={close} tier={tier} onLimits={onLimits} live={live} liveScores={liveScores}
                onSource={onSource} gpu={gpu} />}
            {open && !mobile && (
                <div className="sm-menu" ref={menu} role="menu" aria-label="Search">
                    <button type="button" className="sm-item sm-sub" aria-haspopup="menu" aria-expanded={side?.kind === 'range'}
                        onMouseEnter={e => show('range', e.currentTarget)} onClick={e => show('range', e.currentTarget)}>
                        <span>Range</span><small>{tier.name}</small><Icon name="chevron" size={14} />
                    </button>
                    {liveScores && <hr />}
                    {liveScores && (
                        <button type="button" className="sm-item sm-sub" aria-haspopup="menu" aria-expanded={side?.kind === 'source'}
                            onMouseEnter={e => show('source', e.currentTarget)} onClick={e => show('source', e.currentTarget)}>
                            <span>Scores</span><small>{live ? 'Live' : 'Precomputed'}</small><Icon name="chevron" size={14} />
                        </button>
                    )}

                    {side && (
                        <div className={left ? 'sm-side left' : 'sm-side'} style={{ bottom: side.bottom }} role="menu">
                            {side.kind === 'range' && (
                                <>
                                    <p className="sm-note">How much longer than the shortest route the options may be.</p>
                                    {TIERS.map((t, i) => (
                                        <button key={t.id} type="button" role="menuitemradio" aria-checked={t.id === tier.id} className="sm-item sm-two"
                                            onClick={() => pick(t)}>
                                            <span>{t.name}<small>Up to +{Math.round(t.detour * 100)}% or +{t.km} km. {t.note}</small></span>
                                            {t.id === tier.id && <Icon name="check" size={16} />}
                                            <kbd>{i + 1}</kbd>
                                        </button>
                                    ))}
                                </>
                            )}
                            {side.kind === 'source' && (
                                <>
                                    <p className="sm-note">Where the scores of the places come from.</p>
                                    {SOURCES.map(([id, name, note]) => (
                                        <button key={id} type="button" role="menuitemradio" aria-checked={source === id} className="sm-item sm-two"
                                            onClick={() => { onSource(id); setOpen(false); }}>
                                            <span>{name}<small>{id === 'live' && gpu.on ? `${gpu.gpus} GPUs on \u00b7 ${clock(gpu.left)} left` : note}</small></span>
                                            {source === id && <Icon name="check" size={16} />}
                                        </button>
                                    ))}
                                </>
                            )}
                        </div>
                    )}
                </div>
            )}
        </div>
    );
}

// The phone version: a PhoneSheet with the range in one card and Scores as a row that opens its own page.
// Any choice closes the sheet.
function MobileSearchDialog({ anchorRef, onClose, tier, onLimits, live, liveScores, onSource, gpu }) {
    const [page, setPage] = useState(null);     // null (the range) or 'scores'
    const source = live ? 'live' : 'precomputed';
    const title = page === 'scores' ? 'Scores' : 'Search';
    return (
        <PhoneSheet title={title} onClose={onClose} onBack={page ? () => setPage(null) : null} trigger={anchorRef}>
            {close => (page === 'scores' ? (
                <PhoneGroup label="Scores" note="Where the scores of the places along your ride come from.">
                    {SOURCES.map(([id, name, note]) => (
                        <PhoneRow key={id} role="radio" name={name} hint={id === 'live' && gpu.on ? `${gpu.gpus} GPUs on \u00b7 ${clock(gpu.left)} left` : note}
                            checked={source === id} onClick={() => { onSource(id); close(); }} />
                    ))}
                </PhoneGroup>
            ) : (<>
                <PhoneGroup label="Search range">
                    {TIERS.map(t => (
                        <PhoneRow key={t.id} role="radio" name={t.name} hint={`Up to +${Math.round(t.detour * 100)}% or +${t.km} km. ${t.note}`}
                            checked={t.id === tier.id} onClick={() => { onLimits({ detour: t.detour, km: t.km }); close(); }} />
                    ))}
                </PhoneGroup>
                {liveScores
                    ? <PhoneGroup><PhoneRow name="Scores" value={live ? 'Live' : 'Precomputed'} onClick={() => setPage('scores')} /></PhoneGroup>
                    : <PhoneGroup><PhoneRow name="Scores" end={<span className="phone-row-value">{fixedName(false)}</span>} /></PhoneGroup>}
            </>))}
        </PhoneSheet>
    );
}
