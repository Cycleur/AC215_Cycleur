'use client';
// The tour's overlay; lib/tutorial.mjs has the steps. The page dims except the parts a step is about, and a card beside
// them says what to do. Only those parts take presses; pressing elsewhere nudges the card.
// A part is lit only once it has settled in place, and its light then follows it. Between steps the lights cross-fade.
import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { DEMO, PARTS, progressOf, textOf } from '@/lib/tutorial.mjs';

const GAP = 14;                         // between a part and the card
const EDGE = 10;                        // the card keeps this far from the window's edges
const GROW = 6;                         // px a lit place reaches past its part, so its edges and shadow are lit too
const FEATHER = 1.2;                    // the lit place's edge is softened over about twice this (px)
const LINE_BLUR = 5;                    // blur on a route lit along its line, so it fades softly into the dim
// The blur filters' regions are fitted to what is lit. Over the whole window, a big screen took several frames per change
// and the dim came in in bands.
const LINE_PAD = 13 + 3 * LINE_BLUR + 4;   // past a route's traced line: half the lit line's width, and its fade
const EDGE_PAD = 3 * FEATHER + 2;          // past a lit place
const ROUND = 12;                       // minimum corner radius for a lit part that has none of its own
const SETTLE_FRAMES = 3;                // a part is lit once it has held still (place and fade) for this many frames,
const SETTLE_MAX_MS = 1200;             //   or after this long, whatever it does
const CARD_WAIT_MS = 1600;              // if a step's parts never show, its card comes in after this anyway; cardWait overrides
const FADE_MS = 240;                    // a lit place fading out is removed after this (global.css .tour-hole fades for less)
// On a phone the card runs the width of the screen, docked at the top, the bottom or beside its part, never over what
// the step is about (forPhone in lib/tutorial.mjs).
const PHONE_EDGE = 12;                  // the card keeps this far from the screen's sides and its bottom (past the safe area)
const PHONE_ROUND = 25 + GROW;          // corner radius for a lit part without its own: the message box's 25px, grown
const PRESS_PAD = GROW + 2;             // a part to tap also takes presses this far past its edges
const SVG = 'http://www.w3.org/2000/svg';
// Panels over the map on a computer. Anything lit on the map stays dim under them.
const COVERS = '#sidebar, .convo[data-open="true"], .dock .route-picker, .dock .composer, .ctl-button, .legend[data-visible="true"], '
    + '.mb-panel, .map-legend, .street-viewer, .status';

// A part's box if it is on screen; a traced line only needs a length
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
// A rounded rectangle as a path. Drawn evenodd inside the window's rectangle, it cuts a hole.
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
// A part's lit place: GROW past its box, with corners GROW rounder so the edge stays parallel and a circle stays a circle.
// Unframed parts such as lists get round corners. A traced route is lit along its line instead.
function holeOf({ el, r }, mobile = false) {
    if (el.classList.contains('tour-trace')) {
        const at = el.ownerSVGElement.getBoundingClientRect();
        return { x: r.left, y: r.top, w: r.width, h: r.height, r: 0, line: { d: el.getAttribute('d'), x: at.left, y: at.top } };
    }
    const look = lookOf(el);
    const circle = look.framed && Math.abs(r.width - r.height) < 1 && look.r >= r.width / 2 - 1;
    const radius = circle ? r.width / 2 + GROW : look.framed ? look.r + GROW : Math.max(mobile ? PHONE_ROUND : ROUND, look.r + GROW);
    return { x: r.left - GROW, y: r.top - GROW, w: r.width + 2 * GROW, h: r.height + 2 * GROW, r: radius };
}
// A box pad px round a part, its corners following the part's; on a phone, the area that takes presses
function padOf({ el, r }, pad) {
    const look = lookOf(el);
    const circle = Math.abs(r.width - r.height) < 1 && look.r >= r.width / 2 - 1;
    return { x: r.left - pad, y: r.top - pad, w: r.width + 2 * pad, h: r.height + 2 * pad, r: circle ? r.width / 2 + pad : look.r + pad };
}
// How much of a part shows: its own opacity times that of everything round it (0: hidden). A panel fading in is part way.
function shownOf(el) {
    if (el.classList.contains('tour-trace')) return 1;
    if (getComputedStyle(el).visibility !== 'visible') return 0;
    let shown = 1;
    for (let n = el; n && n !== document.body && shown > 0; n = n.parentElement) shown *= parseFloat(getComputedStyle(n).opacity) || 0;
    return shown;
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

// Where the card docks on a phone, full width. a is the box round the lit places, strip the points row at the top.
function dockCard(dock, a, ch, H, strip, safe) {
    const top = safe.top + 8, bottom = H - safe.bottom - PHONE_EDGE;
    const y = dock === 'bottom' ? bottom - ch
        : dock === 'top' ? (strip ? strip.bottom + GAP : top + 64)
        : dock === 'above' ? (a ? a.y - GAP - ch : bottom - ch)
        : dock === 'below' ? (a ? a.y + a.h + GAP : top + 64)
        : (H - ch) / 2;
    return { x: PHONE_EDGE, y: Math.max(top, Math.min(bottom - ch, y)) };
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

// Invisible paths along the routes a step is about, so the overlay can light just them. lines are lists of {x, y} in the
// map's pixels.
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

// How well each route fits, as bars. data: {caption, rows: [{label, colour, fit 0..1, km}], note}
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

// step and index come from lib/tutorial.mjs; state is the page's, used for the step's wording. busy means an answer or a
// change is in progress, so "Do it for me" waits. onPlan is the last step's "Plan my first ride".
export default function Tutorial({ step, index, state, busy, onNext, onSkip, onDo, onPhoto, onPlan, mobile = false, onCard }) {
    const svg = useRef(null);
    const card = useRef(null);
    const [nudge, setNudge] = useState({ id: null, n: 0 });   // presses outside the step's parts, on this step
    const lit = useRef(new Map());          // the lit places drawn: key (selector and which one) -> {path, hole, step}
    const anchor = useRef(null);            // the card's part: the first lit place of this step
    const safe = useRef(null);              // a phone's safe area (read from .tour-safe)
    const told = useRef(null);              // the card's box as last told (onCard)

    const done = step.then === 'next' && step.done?.(state);
    const live = useRef({ done, busy });    // read every frame
    live.current = { done, busy };
    const waiting = !!step.wait?.(state) || (step.kind === 'wait');
    const text = textOf(step, state, busy);
    const { n, total } = progressOf(index);
    const compare = step.compare ? state[step.compare] : null;

    // The card beside its part (or where the step says), inside the window
    const place = () => {
        const c = card.current;
        if (!c) return;
        const H = window.innerHeight;
        // on a phone, a card above part of the conversation goes above all of it
        const sheet = mobile && step.dock === 'above' ? document.querySelector('.mobile-sheet')?.getBoundingClientRect() : null;
        const a = sheet && anchor.current && anchor.current.y >= sheet.top - GROW - 1 ? { ...anchor.current, y: sheet.top } : anchor.current;
        const to = mobile
            ? dockCard(step.dock, a, c.offsetHeight, H, document.querySelector('[data-sheet-clear]')?.getBoundingClientRect(), safe.current || { top: 0, bottom: 0 })
            : placeCard(anchor.current, c.offsetWidth, c.offsetHeight, step.place, window.innerWidth, H);
        const at = `${Math.round(to.x)}px ${Math.round(to.y)}px`;
        if (c.style.translate !== at) c.style.translate = at;
        // tell the page where the card is, so the map can frame the step's places clear of it
        if (onCard && (mobile || step.place === 'top-centre')) {
            const box = { top: Math.round(to.y), bottom: Math.round(to.y + c.offsetHeight), H };
            const was = told.current;
            if (!was || Math.abs(was.top - box.top) > 2 || Math.abs(was.bottom - box.bottom) > 2 || was.H !== H) { told.current = box; onCard(box); }
        }
    };

    // Every frame, find the step's parts and move their lights with them. Lights the new step does not share fade out, and
    // new ones fade in once their part has settled. A layout effect, so the first frame places the card before paint.
    useLayoutEffect(() => {
        let raf = 0;
        const scrolled = new WeakSet();
        const holes = svg.current?.querySelector('.tour-holes');
        const mapHoles = svg.current?.querySelector('.tour-under');
        const lines = svg.current?.querySelector('.tour-lines');
        const block = svg.current?.querySelector('.tour-block');
        const cover = svg.current?.querySelector('.tour-cover');
        if (mobile) {
            const probe = svg.current?.parentElement?.querySelector('.tour-safe');
            const cs = probe ? getComputedStyle(probe) : null;
            safe.current = { top: parseFloat(cs?.paddingTop) || 0, bottom: parseFloat(cs?.paddingBottom) || 0 };
        }
        const settling = new Map();             // key -> {hole, shown, still, since}: a part found but not lit yet
        const began = performance.now();
        let ready = false;
        const drawn = {};                       // what was last written (the block, the view)
        // refit the blur filters' regions whenever a light is added, moved or removed
        let fitted = false;
        const soft = svg.current?.querySelector('#tour-soft'), edge = svg.current?.querySelector('#tour-edge');
        const fitTo = (filter, groups, pad) => {
            if (!filter) return;
            const boxes = groups.filter(g => g?.childElementCount).map(g => g.getBBox());
            const x = Math.min(...boxes.map(b => b.x)), y = Math.min(...boxes.map(b => b.y));
            const w = boxes.length ? Math.max(...boxes.map(b => b.x + b.width)) - x : 0, h = boxes.length ? Math.max(...boxes.map(b => b.y + b.height)) - y : 0;
            const r = boxes.length ? [x - pad, y - pad, w + 2 * pad, h + 2 * pad] : [0, 0, 0, 0];
            ['x', 'y', 'width', 'height'].forEach((k, i) => filter.setAttribute(k, Math.round(r[i])));
        };
        const fit = () => {
            fitTo(soft, [lines], LINE_PAD);
            if (!mobile) fitTo(edge, [holes, mapHoles], EDGE_PAD);
            fitted = true;
        };
        const fadeOut = entry => {
            entry.path.classList.remove('on');
            setTimeout(() => { entry.path.remove(); fitted = false; }, FADE_MS);
        };
        // the places the last step lit: kept only where this one lights the same part at about the same spot
        const kept = new Map(lit.current);
        lit.current = new Map();
        let first = true;
        const frame = () => {
            const W = window.innerWidth, H = window.innerHeight;
            // once a phone step's message is sent, light the whole conversation so the answer can be read
            const spots = (live.current.done || live.current.busy) && step.sentSpot ? step.sentSpot : step.spot;
            const measure = () => spots.flatMap(sel => find(sel, step.every).map((hit, i) => ({ key: `${sel}#${i}`, sel, hit })));
            let found = measure();
            // On a phone, the parts the step asks to tap. One inside the conversation waits until the sheet stops moving
            // (MobileRideSheet's data-settling), then is scrolled to the middle and lit.
            const placing = el => {
                const sheet = el.closest('.mobile-sheet');
                // a looping glow on the sheet does not count as moving
                return !!sheet && ('settling' in sheet.dataset || 'dragging' in sheet.dataset
                    || sheet.getAnimations().some(a => a.playState === 'running' && a.effect?.getComputedTiming().iterations !== Infinity));
            };
            // once its message is sent, a step may let the conversation be touched instead, to scroll the answer
            const sent = (live.current.done || live.current.busy) && step.sentPress;
            const pressing = () => (mobile && (sent || !live.current.done) ? (sent ? step.sentPress : step.press || []).flatMap(sel => find(sel, true).map((hit, i) => ({ key: `${sel}#${i}`, sel, hit })))
                .filter(p => sent || !placing(p.hit.el)) : []);
            let pressed = pressing();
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
            // ...and on a phone, keep everything to tap in view together, since the conversation may still be moving
            const lists = new Map();
            for (const p of pressed) {
                const scroller = p.hit.el.closest('.convo-scroll');
                if (!scroller) continue;
                const r = p.hit.el.getBoundingClientRect(), was = lists.get(scroller);
                lists.set(scroller, was ? { top: Math.min(was.top, r.top), bottom: Math.max(was.bottom, r.bottom) } : { top: r.top, bottom: r.bottom });
            }
            for (const [scroller, r] of lists) {
                const s = scroller.getBoundingClientRect(), room = Math.min(64, s.height / 4);
                if (r.top >= s.top + room && r.bottom <= s.bottom - room) continue;
                const h = r.bottom - r.top, gap = h > s.height - 2 * room ? room : (s.height - h) / 2;
                const want = Math.max(0, Math.min(scroller.scrollHeight - scroller.clientHeight, scroller.scrollTop + r.top - s.top - gap));
                if (Math.abs(want - scroller.scrollTop) > 2) { scroller.scrollTop = want; moved = true; }
            }
            if (moved) { found = measure(); pressed = pressing(); }
            const open = !live.current.done && !mobile ? step.open || [] : [];
            const seen = new Set();
            for (const f of found) {
                const hole = { ...holeOf(f.hit, mobile), open: open.includes(f.sel) };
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
                    // Light a part only once it is shown and has held still for a few frames, and for a part in the
                    // conversation, once that has stopped moving too. Otherwise the light lands short and drifts after it.
                    if (mobile && f.hit.el.matches('.mobile-sheet *') && placing(f.hit.el)) { settling.delete(f.key); continue; }
                    const now = performance.now();
                    const shown = shownOf(f.hit.el);
                    const was = settling.get(f.key);
                    const same = was && Math.abs(was.hole.x - hole.x) < 0.5 && Math.abs(was.hole.y - hole.y) < 0.5
                        && Math.abs(was.hole.w - hole.w) < 0.5 && Math.abs(was.hole.h - hole.h) < 0.5 && Math.abs(was.shown - shown) < 0.01;
                    const wait = { hole, shown, still: same ? was.still + 1 : 0, since: was?.since ?? now };
                    settling.set(f.key, wait);
                    if (shown < 0.05 || (wait.still < SETTLE_FRAMES && now - wait.since < SETTLE_MAX_MS)) continue;
                    settling.delete(f.key);
                    const path = document.createElementNS(SVG, 'path');
                    path.setAttribute('class', hole.line ? 'tour-hole line' : 'tour-hole');
                    // on a computer, a part on the map is lit under the panels, as a route is
                    const onMap = !mobile && !hole.line && !!f.hit.el.closest('.map-wrap') && !f.hit.el.matches(COVERS);
                    (hole.line ? lines : onMap ? mapHoles : holes)?.appendChild(path);
                    entry = { path, onMap };
                    lit.current.set(f.key, entry);
                    path.setAttribute('d', d);
                    path.getBoundingClientRect();             // drawn unlit first, so it fades in
                    path.classList.add('on');
                }
                if (entry.d !== d) { entry.path.setAttribute('d', d); entry.d = d; fitted = false; }
                const shift = hole.line ? `translate(${hole.line.x} ${hole.line.y})` : null;
                if (entry.shift !== shift) {
                    if (shift) entry.path.setAttribute('transform', shift); else entry.path.removeAttribute('transform');
                    entry.shift = shift;
                    fitted = false;
                }
                entry.hole = hole;
            }
            if (first) { for (const entry of kept.values()) fadeOut(entry); kept.clear(); first = false; }
            // a part that is gone (a panel closed): its place fades out
            for (const [key, entry] of lit.current) if (!seen.has(key)) { fadeOut(entry); lit.current.delete(key); }
            for (const key of settling.keys()) if (!seen.has(key)) settling.delete(key);
            if (!fitted) fit();
            const shown = [...lit.current.values()];
            // on a computer, a step's anchor part holds back the card until it is lit
            const own = !mobile && step.anchor ? lit.current.get(`${step.anchor}#0`) || null : undefined;
            // the card comes in with the light, at once if the step lights nothing, or after a timeout
            if (!ready && ((own === undefined ? shown.length : own) || !spots.length || performance.now() - began > (step.cardWait ?? CARD_WAIT_MS))) {
                ready = true;
                card.current?.setAttribute('data-ready', '');
            }
            // only the parts to press can be pressed: on a phone those found now
            const press = pressed.map(p => ({ ...p, ring: padOf(p.hit, PRESS_PAD) }));
            // write only on change; a phone repaints the whole dim for any change
            const cut = mobile ? press.map(p => roundRect(p.ring)) : shown.filter(e => e.hole.open).map(e => roundRect(e.hole));
            const blockD = `M0 0H${W}V${H}H0Z` + cut.join(''), view = `0 0 ${W} ${H}`;
            if (block && blockD !== drawn.block) { block.setAttribute('d', blockD); drawn.block = blockD; }
            if (svg.current && view !== drawn.view) { svg.current.setAttribute('viewBox', view); drawn.view = view; }
            // on a computer, panels over the map stay dim over a lit route, as if the light ran under them
            if (cover) {
                const covers = shown.some(e => e.hole.line || e.onMap)
                    ? [...document.querySelectorAll(COVERS)].map(el => { const r = el.getBoundingClientRect(); return r.width && r.height ? roundRect({ x: r.left, y: r.top, w: r.width, h: r.height, r: lookOf(el).r }) : ''; }).join('')
                    : '';
                if (covers !== drawn.cover) { cover.setAttribute('d', covers); drawn.cover = covers; }
            }
            // the card goes beside the anchor or the first part, or beside all of them for a whole step
            anchor.current = step.whole || mobile ? unionOf(shown.filter(e => !e.hole.line || step.whole).map(e => e.hole))
                : own !== undefined ? own?.hole || null : shown[0]?.hole || null;
            place();
            raf = requestAnimationFrame(frame);
        };
        frame();
        return () => cancelAnimationFrame(raf);
    }, [step]);  // eslint-disable-line react-hooks/exhaustive-deps

    // Expose the step on the root element, so the CSS can lock parts of the page per step
    useEffect(() => {
        const root = document.documentElement;
        root.dataset.tourStep = step.id;
        return () => { delete root.dataset.tourStep; };
    }, [step.id]);

    // On a computer the screen holds still: each step frames the map, so neither it nor the page zooms, but the
    // conversation still scrolls under the wheel. A press outside the step's parts nudges the card.
    const poke = () => setNudge(v => ({ id: step.id, n: v.id === step.id ? v.n + 1 : 1 }));
    const under = (x, y) => document.elementsFromPoint(x, y).find(el => !el.closest('.tour'));
    useEffect(() => {
        const layer = svg.current;
        if (mobile || !layer) return undefined;
        const scrollerOf = el => {
            for (let n = el; n && n !== document.body; n = n.parentElement) {
                const { overflowY, overflowX } = getComputedStyle(n);
                if ((/auto|scroll/.test(overflowY) && n.scrollHeight > n.clientHeight + 1) || (/auto|scroll/.test(overflowX) && n.scrollWidth > n.clientWidth + 1)) return n;
            }
            return null;
        };
        const wheel = e => {
            e.preventDefault();
            const el = under(e.clientX, e.clientY);
            if (!el || e.ctrlKey || el.closest('.leaflet-container')) return;
            const scroller = scrollerOf(el);
            if (!scroller) return;
            const unit = e.deltaMode === 1 ? 16 : e.deltaMode === 2 ? scroller.clientHeight : 1;
            scroller.scrollBy({ left: e.deltaX * unit, top: e.deltaY * unit, behavior: 'instant' });
        };
        layer.addEventListener('wheel', wheel, { passive: false });
        return () => layer.removeEventListener('wheel', wheel);
    }, [mobile]);

    // The primary button takes the focus on a step read with Next (a step done elsewhere leaves the focus where it is needed)
    const primary = useRef(null);
    useLayoutEffect(() => {
        if (step.kind === 'next' || step.kind === 'end' || done) primary.current?.focus({ preventScroll: true });
    }, [step.id, done]);  // eslint-disable-line react-hooks/exhaustive-deps

    const last = step.kind === 'end';
    return (
        <div className="tour" data-step={step.id} data-dim={step.dim === false ? 'off' : 'on'} data-phone={mobile || undefined} data-dock={mobile ? step.dock || 'centre' : undefined}>
            <svg ref={svg} className="tour-layer" aria-hidden="true">
                <defs>
                    {/* a lit part: a clean edge, softened over a pixel or two */}
                    <filter id="tour-edge" filterUnits="userSpaceOnUse" x="0" y="0" width="0" height="0">
                        <feGaussianBlur stdDeviation={FEATHER} />
                    </filter>
                    {/* a lit route fades softly into the dim; both filter regions are fitted in the frame loop */}
                    <filter id="tour-soft" filterUnits="userSpaceOnUse" x="0" y="0" width="0" height="0">
                        <feGaussianBlur stdDeviation={LINE_BLUR} />
                    </filter>
                    <mask id="tour-mask" maskUnits="userSpaceOnUse" x="0" y="0" width="100%" height="100%">
                        <rect width="100%" height="100%" fill="#fff" />
                        <g className="tour-lines" filter="url(#tour-soft)" />
                        {/* on a computer, parts lit on the map, drawn under the panels */}
                        {!mobile && <g className="tour-under" filter="url(#tour-edge)" />}
                        {/* on a computer, panels over the map stay dim over a lit route */}
                        {!mobile && <path className="tour-cover" fill="#fff" />}
                        {/* phones skip the blur: their screens are sharp enough without it, and redraws are much cheaper */}
                        <g className="tour-holes" filter={mobile ? undefined : 'url(#tour-edge)'} />
                    </mask>
                </defs>
                <rect className="tour-dim" width="100%" height="100%" mask="url(#tour-mask)" />
                <path className="tour-block" fillRule="evenodd" onPointerDown={poke} />
            </svg>
            {mobile && <i className="tour-safe" aria-hidden="true" />}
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
