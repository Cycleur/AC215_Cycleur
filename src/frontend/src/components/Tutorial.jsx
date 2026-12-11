'use client';
// The tour's overlay (lib/tutorial.mjs has the steps): the page dims, except the parts the step is about, which stay lit exactly
// as they are (their own edges and corners, nothing round them; a route on the map lights along its line); a card beside them
// says what they are and what to do. The light's edge is soft: it fades into the dim just past the part. Only the parts the step asks for
// can be pressed (the rest of the page waits under the dim); pressing elsewhere nudges the card. The lit places follow their
// parts as they move (a panel sliding in, the map moving), but from one step to the next nothing glides: the step's lit places
// fade out as the next one's fade in, and the card fades in at its new place.
import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { DEMO, PARTS, progressOf, textOf } from '@/lib/tutorial.mjs';

const GAP = 14;                         // between a part and the card
const EDGE = 10;                        // the card keeps this far from the window's edges
const SOFT_GROW = 4;                    // a lit place reaches this far past its part (px), then
const SOFT_BLUR = 5;                    // fades into the dim over about twice this
const ROUND = 18;                       // a part with no frame of its own: its lit place's corners are at least this round,
const PAD = 10;                         // and it reaches this far past the part, so the fade stays clear of its text (px)
const FADE_MS = 240;                    // a lit place fading out is removed after this (global.css .tour-hole fades for less)
const SVG = 'http://www.w3.org/2000/svg';

// a part on screen: its box (a traced line, only needs a length)
const visible = el => {
    const r = el.getBoundingClientRect();
    return (el.classList.contains('tour-trace') ? r.width + r.height > 0 : r.width > 0 && r.height > 0) ? r : null;
};
// The parts a selector names that are on screen: the first, or (every) all of them
function find(selector, every) {
    const hits = [];
    for (const el of document.querySelectorAll(selector)) {
        const r = visible(el);
        if (r) { hits.push({ el, r }); if (!every) break; }
    }
    return hits;
}
// a rounded rectangle, as a path (drawn with the window's rectangle, evenodd: a hole)
const roundRect = ({ x, y, w, h, r }) => {
    const k = Math.max(0, Math.min(r, w / 2, h / 2));
    return `M${x + k} ${y}H${x + w - k}A${k} ${k} 0 0 1 ${x + w} ${y + k}V${y + h - k}A${k} ${k} 0 0 1 ${x + w - k} ${y + h}`
        + `H${x + k}A${k} ${k} 0 0 1 ${x} ${y + h - k}V${y + k}A${k} ${k} 0 0 1 ${x + k} ${y}Z`;
};
const clear = colour => colour === 'transparent' || /^rgba\(.*,\s*0\)$/.test(colour);
const looks = new WeakMap();
// A part's corners, and whether it has a frame of its own (a fill, a border or a shadow)
function lookOf(el) {
    if (!looks.has(el)) {
        const cs = getComputedStyle(el);
        const framed = !clear(cs.backgroundColor) || cs.backgroundImage !== 'none' || parseFloat(cs.borderTopWidth) > 0 || cs.boxShadow !== 'none';
        looks.set(el, { r: parseFloat(cs.borderTopLeftRadius) || 0, framed });
    }
    return looks.get(el);
}
// A part's lit place, or a route traced on the map (line: its path and where the map is, lit along it). A framed part: its own box
// and corners (a circle stays a circle). A part with no frame (a list, a group): a little past it, with round corners, so its text
// is lit right to the edge.
function holeOf({ el, r }) {
    if (el.classList.contains('tour-trace')) {
        const at = el.ownerSVGElement.getBoundingClientRect();
        return { x: r.left, y: r.top, w: r.width, h: r.height, r: 0, line: { d: el.getAttribute('d'), x: at.left, y: at.top } };
    }
    const look = lookOf(el);
    if (!look.framed) return { x: r.left - PAD, y: r.top - PAD, w: r.width + 2 * PAD, h: r.height + 2 * PAD, r: Math.max(ROUND, look.r + PAD) };
    const round = r.width === r.height && look.r >= r.width / 2 - 1;
    return { x: r.left, y: r.top, w: r.width, h: r.height, r: round ? r.width / 2 : look.r };
}
// the box round some lit places
const unionOf = holes => {
    if (!holes.length) return null;
    const x = Math.min(...holes.map(h => h.x)), y = Math.min(...holes.map(h => h.y));
    return { x, y, w: Math.max(...holes.map(h => h.x + h.w)) - x, h: Math.max(...holes.map(h => h.y + h.h)) - y, r: 0 };
};

// Where the card goes beside its part: the side asked for if it fits, else the one with the most room; no part, the middle
function placeCard(a, cw, ch, place, W, H) {
    const clampX = x => Math.max(EDGE, Math.min(W - cw - EDGE, x));
    const clampY = y => Math.max(EDGE, Math.min(H - ch - EDGE, y));
    if (place === 'top-centre') {
        // over the open part of the map (right of the sidebar and the conversation), under the map's menus
        const covers = [...document.querySelectorAll('#sidebar, .convo[data-open="true"]')].map(el => el.getBoundingClientRect()).filter(r => r.width && r.left < W / 2);
        const left = Math.max(0, ...covers.map(r => r.right));
        return { x: clampX(left + (W - left - cw) / 2), y: 76 };
    }
    if (!a || place === 'centre') return { x: (W - cw) / 2, y: (H - ch) / 2 };
    const room = { right: W - (a.x + a.w) - GAP - EDGE, left: a.x - GAP - EDGE, top: a.y - GAP - EDGE, bottom: H - (a.y + a.h) - GAP - EDGE };
    const fits = side => (side === 'right' || side === 'left' ? room[side] >= cw : room[side] >= ch);
    const order = place === 'right' ? ['right', 'left', 'top', 'bottom'] : place === 'left' ? ['left', 'right', 'bottom', 'top']
        : place === 'top' ? ['top', 'bottom', 'right', 'left']
        : ['bottom', 'top', 'right', 'left'].sort((p, q) => room[q] / (q === 'right' || q === 'left' ? cw : ch) - room[p] / (p === 'right' || p === 'left' ? cw : ch));
    const side = order.find(fits);
    if (side === 'right') return { x: a.x + a.w + GAP, y: clampY(a.y + a.h / 2 - ch / 2) };
    if (side === 'left') return { x: a.x - GAP - cw, y: clampY(a.y + a.h / 2 - ch / 2) };
    if (side === 'top') return { x: clampX(a.x + a.w / 2 - cw / 2), y: a.y - GAP - ch };
    if (side === 'bottom') return { x: clampX(a.x + a.w / 2 - cw / 2), y: a.y + a.h + GAP };
    return { x: clampX(a.x + a.w + GAP), y: clampY(a.y) };       // nowhere fits: over the part's edge, inside the window
}

// The ring on the map that a step asks the rider to tap (rendered in the map's overlay, at the point's place)
export function TourRing({ at, colour, label, onPress }) {
    if (!at) return null;
    return (
        <button type="button" className="tour-ring" style={{ transform: `translate(${at.x}px, ${at.y}px)`, '--ring-c': colour }}
            aria-label={label} title={label} onClick={onPress}>
            <i /><i />
        </button>
    );
}

// Routes on the map a step is about (the two compared, the stretch a change made), traced along their lines so the overlay can
// light just them: lines are paths of points in the map's pixels ({x, y} each, from the map's project). Nothing is drawn.
export function TourTrace({ lines }) {
    const paths = (lines || []).map(points => {
        let d = '', last = null;
        for (const p of points) {
            if (!p || (last && Math.abs(p.x - last.x) < 1.5 && Math.abs(p.y - last.y) < 1.5)) continue;
            d += `${d ? 'L' : 'M'}${Math.round(p.x * 10) / 10} ${Math.round(p.y * 10) / 10}`;
            last = p;
        }
        return d;
    }).filter(d => d.includes('L'));
    if (!paths.length) return null;
    return <svg className="tour-traces" aria-hidden="true">{paths.map((d, i) => <path key={i} className="tour-trace" d={d} />)}</svg>;
}

// How well each route fits, as bars (a step's compare: the state's {caption, rows: [{label, colour, fit 0..1, km}], note})
function Compare({ data }) {
    return (
        <div className="tour-compare">
            {data.caption && <div className="tour-compare-cap">{data.caption}</div>}
            {data.rows.map(r => (
                <div key={r.label} className="tour-bar" data-strong={r.strong || undefined}>
                    <span className="tour-bar-name"><i style={{ background: r.colour }} />{r.label}</span>
                    <span className="tour-bar-track"><b style={{ transform: `scaleX(${Math.max(0.02, Math.min(1, r.fit))})` }} /></span>
                    <span className="tour-bar-num">{Math.round(r.fit * 100)}%</span>
                </div>
            ))}
            {data.note && <p className="tour-compare-note">{data.note}</p>}
        </div>
    );
}

// The photo the tour gives to drag into the message box: it follows the pointer, and dropped on the box it is attached
function PhotoTray({ onDrop }) {
    const ghost = useRef(null);
    const [lifted, setLifted] = useState(false);
    function down(e) {
        if (e.button !== 0) return;
        e.preventDefault();
        const img = e.currentTarget.querySelector('img');
        const from = img.getBoundingClientRect();
        const dx = e.clientX - from.left, dy = e.clientY - from.top;
        const g = img.cloneNode();
        g.className = 'tour-ghost';
        Object.assign(g.style, { width: `${from.width}px`, height: `${from.height}px`, translate: `${from.left}px ${from.top}px` });
        document.body.appendChild(g);
        ghost.current = g;
        setLifted(true);
        e.currentTarget.setPointerCapture(e.pointerId);
        const over = (x, y) => {
            const box = document.querySelector('.mobile-sheet .composer-shell, .dock .composer-shell')?.getBoundingClientRect();
            return !!box && x >= box.left - 12 && x <= box.right + 12 && y >= box.top - 12 && y <= box.bottom + 12;
        };
        const target = e.currentTarget;
        const move = ev => {
            g.style.translate = `${ev.clientX - dx}px ${ev.clientY - dy}px`;
            document.documentElement.toggleAttribute('data-tour-drop', over(ev.clientX, ev.clientY));
        };
        const up = ev => {
            target.removeEventListener('pointermove', move);
            target.removeEventListener('pointerup', up);
            target.removeEventListener('pointercancel', up);
            const hit = ev.type === 'pointerup' && over(ev.clientX, ev.clientY);
            document.documentElement.removeAttribute('data-tour-drop');
            if (hit) {
                g.classList.add('dropped');
                setTimeout(() => g.remove(), 220);
                onDrop();
            } else {
                // back to the tray
                g.classList.add('back');
                g.style.translate = `${from.left}px ${from.top}px`;
                setTimeout(() => { g.remove(); setLifted(false); }, 320);
                return;
            }
            setLifted(false);
        };
        target.addEventListener('pointermove', move);
        target.addEventListener('pointerup', up);
        target.addEventListener('pointercancel', up);
    }
    useEffect(() => () => { ghost.current?.remove(); document.documentElement.removeAttribute('data-tour-drop'); }, []);
    return (
        <div className="tour-tray">
            <button type="button" className="tour-photo" data-lifted={lifted || undefined} onPointerDown={down}
                aria-label="Demo photo: drag it into the message box, or press Do it for me">
                <img src={DEMO.photo} alt="" draggable={false} />
            </button>
            <span className="tour-tray-note">Drag me into the message box{DEMO.photoCredit && <small>{DEMO.photoCredit}</small>}</span>
        </div>
    );
}

// step: the step shown (lib/tutorial.mjs), index its place; state: the page's (for the words); busy: an answer or a change is
// being worked on (the step's chips wait). onNext, onSkip, onDo ("Do it for me"), onChip(text), onPhoto, onPlan (the last
// step's "Plan my first ride").
export default function Tutorial({ step, index, state, busy, onNext, onSkip, onDo, onChip, onPhoto, onPlan }) {
    const svg = useRef(null);
    const card = useRef(null);
    const [nudge, setNudge] = useState({ id: null, n: 0 });   // presses outside the step's parts, on this step
    const lit = useRef(new Map());          // the lit places drawn: key (selector and which one) -> {path, hole, step}
    const anchor = useRef(null);            // the card's part: the first lit place of this step

    const done = step.then === 'next' && step.done?.(state);
    const doneRef = useRef(done);
    doneRef.current = done;
    const waiting = !!step.wait?.(state) || (step.kind === 'wait');
    const text = textOf(step, state, busy);
    const { n, total } = progressOf(index);
    const chips = step.chips === 'questions' ? DEMO.questions : step.chips === 'refine' ? [DEMO.refine] : null;
    const compare = step.compare ? state[step.compare] : null;

    // The card beside its part (or where the step says), inside the window
    const place = () => {
        const c = card.current;
        if (!c) return;
        const to = placeCard(anchor.current, c.offsetWidth, c.offsetHeight, step.place, window.innerWidth, window.innerHeight);
        c.style.translate = `${Math.round(to.x)}px ${Math.round(to.y)}px`;
    };

    // Every frame: where the step's parts are now. A part's lit place follows it; a place of the last step that this one does
    // not light at the same spot fades out, and this step's new places fade in.
    // (a layout effect: the first frame is measured and the new card placed before the step is drawn, so it fades in there)
    useLayoutEffect(() => {
        let raf = 0;
        const scrolled = new WeakSet();
        const holes = svg.current?.querySelector('.tour-holes');
        const block = svg.current?.querySelector('.tour-block');
        const fadeOut = entry => {
            entry.path.classList.remove('on');
            setTimeout(() => entry.path.remove(), FADE_MS);
        };
        // the places the last step lit: kept only where this one lights the same part at about the same spot
        const kept = new Map(lit.current);
        lit.current = new Map();
        let first = true;
        const frame = () => {
            const W = window.innerWidth, H = window.innerHeight;
            const measure = () => step.spot.flatMap(sel => find(sel, step.every).map((hit, i) => ({ key: `${sel}#${i}`, sel, hit })));
            let found = measure();
            // a part in a scrolled list is brought to the middle of it once (not left against its edge)
            let moved = false;
            for (const f of found) {
                const scroller = f.hit.el.closest('.convo-scroll');
                if (scroller && !scrolled.has(f.hit.el)) {
                    scrolled.add(f.hit.el);
                    const s = scroller.getBoundingClientRect(), room = Math.min(64, s.height / 4);
                    if (f.hit.r.top < s.top + room || f.hit.r.bottom > s.bottom - room) { f.hit.el.scrollIntoView({ block: 'center', behavior: 'auto' }); moved = true; }
                }
            }
            if (moved) found = measure();
            const open = !doneRef.current ? step.open || [] : [];
            const seen = new Set();
            for (const f of found) {
                const hole = { ...holeOf(f.hit), open: open.includes(f.sel) };
                const d = hole.line ? hole.line.d : roundRect(hole);
                seen.add(f.key);
                let entry = lit.current.get(f.key);
                if (!entry && first) {
                    const was = kept.get(f.key);
                    if (was && Math.abs(was.hole.x - hole.x) < 24 && Math.abs(was.hole.y - hole.y) < 24
                        && Math.abs(was.hole.w - hole.w) < 24 && Math.abs(was.hole.h - hole.h) < 24) {
                        entry = was;                          // the same part at the same spot: it stays lit
                        kept.delete(f.key);
                        lit.current.set(f.key, entry);
                    }
                }
                if (!entry) {
                    const path = document.createElementNS(SVG, 'path');
                    path.setAttribute('class', hole.line ? 'tour-hole line' : 'tour-hole');
                    holes?.appendChild(path);
                    entry = { path };
                    lit.current.set(f.key, entry);
                    path.setAttribute('d', d);
                    path.getBoundingClientRect();             // drawn unlit first, so it fades in
                    path.classList.add('on');
                }
                if (entry.d !== d) { entry.path.setAttribute('d', d); entry.d = d; }
                const shift = hole.line ? `translate(${hole.line.x} ${hole.line.y})` : null;
                if (entry.shift !== shift) { if (shift) entry.path.setAttribute('transform', shift); else entry.path.removeAttribute('transform'); entry.shift = shift; }
                entry.hole = hole;
            }
            if (first) { for (const entry of kept.values()) fadeOut(entry); kept.clear(); first = false; }
            // a part that is gone (a panel closed): its place fades out
            for (const [key, entry] of lit.current) if (!seen.has(key)) { fadeOut(entry); lit.current.delete(key); }
            const shown = [...lit.current.values()];
            if (block) block.setAttribute('d', `M0 0H${W}V${H}H0Z` + shown.filter(e => e.hole.open).map(e => roundRect(e.hole)).join(''));
            svg.current?.setAttribute('viewBox', `0 0 ${W} ${H}`);
            // the card goes beside the first part, or (whole) beside all of them
            anchor.current = step.whole ? unionOf(shown.map(e => e.hole)) : shown[0]?.hole || null;
            place();
            raf = requestAnimationFrame(frame);
        };
        frame();
        return () => cancelAnimationFrame(raf);
    }, [step]);  // eslint-disable-line react-hooks/exhaustive-deps

    // The step shown, on the page's root: some steps lock parts of the page in CSS (global.css, the tour)
    useEffect(() => {
        const root = document.documentElement;
        root.dataset.tourStep = step.id;
        return () => { delete root.dataset.tourStep; };
    }, [step.id]);

    // The primary button takes the focus on a step read with Next (a step done elsewhere leaves the focus where it is needed)
    const primary = useRef(null);
    useLayoutEffect(() => {
        if (step.kind === 'next' || step.kind === 'end' || done) primary.current?.focus({ preventScroll: true });
    }, [step.id, done]);  // eslint-disable-line react-hooks/exhaustive-deps

    const poke = () => setNudge(v => ({ id: step.id, n: v.id === step.id ? v.n + 1 : 1 }));
    const last = step.kind === 'end';
    return (
        <div className="tour" data-step={step.id} data-dim={step.dim === false ? 'off' : 'on'}>
            <svg ref={svg} className="tour-layer" aria-hidden="true">
                <defs>
                    {/* soft edges: each lit place grows a little past its part, then fades into the dim (the part itself stays
                        fully lit) */}
                    <filter id="tour-soft" filterUnits="userSpaceOnUse" x="0" y="0" width="100%" height="100%">
                        <feMorphology operator="dilate" radius={SOFT_GROW} />
                        <feGaussianBlur stdDeviation={SOFT_BLUR} />
                    </filter>
                    <mask id="tour-mask" maskUnits="userSpaceOnUse" x="0" y="0" width="100%" height="100%">
                        <rect width="100%" height="100%" fill="#fff" />
                        <g className="tour-holes" filter="url(#tour-soft)" />
                    </mask>
                </defs>
                <rect className="tour-dim" width="100%" height="100%" mask="url(#tour-mask)" />
                <path className="tour-block" fillRule="evenodd" onPointerDown={poke} />
            </svg>
            <section key={step.id} ref={card} className="tour-card" data-nudge={nudge.id === step.id ? (nudge.n % 2 ? 'a' : 'b') : undefined} role="dialog" aria-modal="false"
                aria-labelledby="tour-title" aria-describedby="tour-body">
                <div className="tour-progress" aria-hidden="true"><i style={{ transform: `scaleX(${total ? n / total : 0})` }} /></div>
                <div className="tour-in">
                    <div className="tour-head">
                        <span className="tour-part">{PARTS[step.part]}</span>
                        {n > 0 && <span className="tour-count">{n} of {total}</span>}
                    </div>
                    <h2 id="tour-title" className="tour-title">{step.title}</h2>
                    <p id="tour-body" className="tour-body" aria-live="polite">{text}</p>
                    {compare?.rows?.length > 0 && <Compare data={compare} />}
                    {step.tray && <PhotoTray onDrop={onPhoto} />}
                    {chips && !done && (
                        <div className="tour-chips">
                            {chips.map(c => (
                                <button key={c} type="button" className="tour-chip" disabled={busy} onClick={() => onChip(c)}>{c}</button>
                            ))}
                        </div>
                    )}
                    <div className="tour-foot">
                        <button type="button" className="tour-skip" onClick={onSkip}>{last ? 'Keep exploring' : n === 0 ? 'Not now' : 'Skip tour'}</button>
                        <span className="tour-grow" />
                        {last ? (
                            <button ref={primary} type="button" className="pill solid tour-go" onClick={onPlan}>Plan my first ride</button>
                        ) : step.kind === 'next' || done ? (
                            <button ref={primary} type="button" className="pill solid tour-go" disabled={waiting && !done} onClick={onNext}>
                                {waiting && !done ? 'Wait…' : step.next || 'Next'}
                            </button>
                        ) : step.kind === 'do' ? (
                            <button type="button" className="pill tour-do" disabled={busy} onClick={onDo}>Do it for me</button>
                        ) : null}
                    </div>
                </div>
            </section>
        </div>
    );
}
