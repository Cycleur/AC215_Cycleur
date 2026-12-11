'use client';
// Under the message box, like a chat app's model picker: how wide to search for a nicer route, and where the scores come
// from. Plain text on the map (white on the dark imagery, dark on the light maps); a click opens a menu upwards.
//   Range                     Close / Balanced / Wide: how much longer than the shortest route the options may be (a
//                             side panel like Routes, each with its exact limits; keys 1 2 3 while the menu is open)
//   Effort                    live scores only: Medium (the GPUs that are up) or Extra (warm up all of them, password)
//   Scores                    Precomputed (made in advance, fast) or Live (by the model, now); hidden where the
//                             deployment has no live scores (liveScores false, GKE)
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { Icon } from './icons';

// Each search: a share of the shortest route and at most so many km longer (the smaller wins; the API allows 10 km)
export const TIERS = [
    { id: 'close', name: 'Close', detour: 0.5, km: 2, note: 'Near the shortest route. Quickest.' },
    { id: 'balanced', name: 'Balanced', detour: 0.75, km: 5, note: 'Some room for a nicer way.' },
    { id: 'wide', name: 'Wide', detour: 1, km: 10, note: 'The most choice. A little slower.' },
];
export const DEFAULT_LIMITS = { detour: 1, km: 10 };
export const tierOf = limits => TIERS.find(t => t.detour === limits?.detour && t.km === limits?.km);

const SOURCES = [
    ['precomputed', 'Precomputed', 'Scored in advance. Fast.'],
    ['live', 'Live', 'Scored as you ask. Slower.'],
];
const EFFORTS = [['medium', 'Medium'], ['extra', 'Extra']];
const SIDE_W = 236;                 // the side panel's width: it opens on the right of the menu where it fits, else on the left

const clock = s => `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;

// limits / onLimits({detour, km}); source / onSource; gpu: useGpuWarm();
// effort ('medium' | 'extra') / onEffort;
// liveScores: whether the deployment offers live scores at all
export default function SearchMenu({ limits, onLimits, source, onSource, gpu, effort, onEffort, liveScores = true, mobile = false }) {
    const [open, setOpen] = useState(false);
    const [side, setSide] = useState(null);         // {kind: 'range' | 'effort' | 'source', bottom}
    const [left, setLeft] = useState(false);        // no room on the right of the menu: the side panel opens on its left
    const box = useRef(null);
    const menu = useRef(null);
    const trigger = useRef(null);
    const tier = tierOf(limits) || TIERS[TIERS.length - 1];
    const live = source === 'live';
    const showEffort = live && gpu.configured;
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
    // The menu stays over its text; the side panel goes on its right when that fits in the window, else on its left.
    // Decided as the menu opens (and again if the window is resized), so it never jumps sides while hovering.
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

    const effortName = effort === 'extra' ? 'Extra' : 'Medium';
    const detail = live ? `Live · ${effortName}` : 'Precomputed';

    return (
        <div className="search-menu" ref={box}>
            <button ref={trigger} type="button" className="search-pill" aria-haspopup={mobile ? 'dialog' : 'menu'} aria-expanded={open} onClick={() => setOpen(o => !o)}
                aria-label={`Search: ${tier.name}, ${detail}`} title={mobile ? `${tier.name} · ${detail}` : undefined}>
                {mobile ? <Icon name="sliders" size={19} /> : <><b>{tier.name}</b><span>{detail}</span></>}
            </button>
            {open && mobile && <MobileSearchDialog anchorRef={trigger} onClose={close} tier={tier} onPick={pick} live={live} liveScores={liveScores}
                onSource={onSource} showEffort={showEffort} effort={effort} onEffort={onEffort} gpu={gpu} />}
            {open && !mobile && (
                <div className="sm-menu" ref={menu} role="menu" aria-label="Search">
                    <button type="button" className="sm-item sm-sub" aria-haspopup="menu" aria-expanded={side?.kind === 'range'}
                        onMouseEnter={e => show('range', e.currentTarget)} onClick={e => show('range', e.currentTarget)}>
                        <span>Range</span><small>{tier.name}</small><Icon name="chevron" size={14} />
                    </button>
                    {liveScores && <hr />}
                    {showEffort && (
                        <>
                            <button type="button" className="sm-item sm-sub" aria-haspopup="menu" aria-expanded={side?.kind === 'effort'}
                                onMouseEnter={e => show('effort', e.currentTarget)} onClick={e => show('effort', e.currentTarget)}>
                                <span>Effort</span><small>{effortName}</small><Icon name="chevron" size={14} />
                            </button>
                            <hr />
                        </>
                    )}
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
                            {side.kind === 'effort' && (
                                <>
                                    <p className="sm-note">More GPUs: faster live scores, higher cost.</p>
                                    {EFFORTS.map(([id, name]) => (
                                        <button key={id} type="button" role="menuitemradio" aria-checked={effort === id} className="sm-item"
                                            onClick={() => { onEffort(id); setOpen(false); }}>
                                            <span>{name}</span>
                                            {id === 'medium' && <em>Recommended</em>}
                                            {id === 'extra' && <small>{gpu.on ? (gpu.starting ? `Starting ${gpu.gpus}…` : `${gpu.gpus} on · ${clock(gpu.left)}`) : `${gpu.gpus} GPUs · password`}</small>}
                                            {effort === id && <Icon name="check" size={16} />}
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
                                            <span>{name}<small>{note}</small></span>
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

// A single-column portal keeps the phone menu out of the sheet's clipping and
// avoids desktop-style submenus extending beyond a narrow viewport.
function MobileSearchDialog({ anchorRef, onClose, tier, onPick, live, liveScores, onSource, showEffort, effort, onEffort, gpu }) {
    const box = useRef(null);
    const [viewport, setViewport] = useState({ height: 0, top: 0 });
    useEffect(() => {
        const previous = anchorRef.current || document.activeElement;
        const vv = window.visualViewport;
        const measure = () => setViewport({ height: vv?.height || window.innerHeight, top: vv?.offsetTop || 0 });
        measure();
        box.current.querySelector('button')?.focus({ preventScroll: true });
        const key = e => {
            if (e.key === 'Escape') { e.preventDefault(); onClose(); }
            if (e.key !== 'Tab') return;
            const buttons = [...box.current.querySelectorAll('button:not(:disabled)')];
            const first = buttons[0], last = buttons.at(-1);
            if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
            else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
        };
        document.addEventListener('keydown', key);
        vv?.addEventListener('resize', measure); vv?.addEventListener('scroll', measure);
        window.addEventListener('resize', measure);
        return () => {
            document.removeEventListener('keydown', key);
            vv?.removeEventListener('resize', measure); vv?.removeEventListener('scroll', measure);
            window.removeEventListener('resize', measure);
            previous?.focus?.({ preventScroll: true });
        };
    }, [onClose, anchorRef]);
    return createPortal(
        <div className="mobile-search-backdrop" style={{ top: viewport.top, height: viewport.height || '100dvh' }}
            onPointerDown={e => { if (e.target === e.currentTarget) onClose(); }}>
            <section ref={box} className="mobile-search-dialog" role="dialog" aria-modal="true" aria-labelledby="mobile-search-title">
                <header><h2 id="mobile-search-title">Ride preferences</h2><button type="button" aria-label="Close ride preferences" onClick={onClose}><Icon name="close" /></button></header>
                <div role="radiogroup" aria-label="Search range">
                    <h3>Search range</h3>
                    {TIERS.map(t => <button key={t.id} type="button" role="radio" aria-checked={t.id === tier.id} onClick={() => onPick(t)}>
                        <span><b>{t.name}</b><small>Up to +{Math.round(t.detour * 100)}% or +{t.km} km. {t.note}</small></span>
                        {t.id === tier.id && <Icon name="check" size={18} />}
                    </button>)}
                </div>
                {liveScores ? <div role="radiogroup" aria-label="Scores">
                    <h3>Scores</h3>
                    {SOURCES.map(([id, name, note]) => <button key={id} type="button" role="radio" aria-checked={(live ? 'live' : 'precomputed') === id}
                        onClick={() => { onSource(id); onClose(); }}><span><b>{name}</b><small>{note}</small></span>
                        {(live ? 'live' : 'precomputed') === id && <Icon name="check" size={18} />}</button>)}
                </div> : <p className="mobile-search-note">Scores: Precomputed</p>}
                {showEffort && <div role="radiogroup" aria-label="Effort"><h3>Effort</h3>
                    {EFFORTS.map(([id, name]) => <button key={id} type="button" role="radio" aria-checked={effort === id}
                        onClick={() => { onEffort(id); onClose(); }}><span><b>{name}</b>
                            <small>{id === 'medium' ? 'Recommended' : gpu.on ? `${gpu.gpus} GPUs on` : `${gpu.gpus} GPUs · password`}</small></span>
                        {effort === id && <Icon name="check" size={18} />}</button>)}
                </div>}
            </section>
        </div>, document.body,
    );
}
