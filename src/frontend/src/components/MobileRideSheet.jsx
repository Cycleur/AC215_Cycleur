'use client';
// The phone's conversation: one card over the map with the message box at its foot. Closed, it shows a one-line summary;
// open, it reaches up to just under the ride's points, or half the screen when new routes are to be compared.
// It closes with a drag down on its grip or on messages already at the top, or with a tap on the map.
import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { Icon, Spinner } from '@/components/icons';
import { restingDetent, rubberBand, sheetHeights, sizesFor } from '@/lib/mobile-layout.mjs';
import { guardTaps } from '@/lib/tap-guard.mjs';

const HANDLE = 30;                  // height of the open card's grip bar
const GAP = 10;                     // the floating card's gap from the screen's sides, and above the keyboard
const FOOT_GAP = 24;                // closed card's gap from the bottom when no safe-area inset is reported; some in-app
                                    // browsers draw under the home indicator without reporting one
const SAFE_GAP = 6;                 // gap above the home indicator or browser bar when an inset is reported
const KEYBOARD_GUESS = 0.46;        // keyboard height as a share of the screen before one has been seen (iPhone Safari);
                                    // guessing high settles fine, guessing low leaves the card covered
const TUCK_GAP = 10;                // a map button stays only this far clear of the card

// The keyboard's last height as {width, base, height}, kept in localStorage so the card can rise with the keyboard from
// the tap instead of after it. When Safari's bars change the screen height, the stored height shifts by the difference.
const KEYBOARD_KEY = 'cycleur.keyboard';
let keyboardSeen;
function keyboardFor(base) {
    if (keyboardSeen === undefined) {
        try { keyboardSeen = JSON.parse(localStorage.getItem(KEYBOARD_KEY)) || null; } catch { keyboardSeen = null; }
    }
    const k = keyboardSeen;
    if (k && k.width === window.innerWidth && k.height > 100) return Math.round(k.height + (base - k.base));
    return Math.round(base * KEYBOARD_GUESS);
}
function keyboardWas(base, height) {
    const next = { width: window.innerWidth, base, height };
    if (keyboardSeen && keyboardSeen.width === next.width && keyboardSeen.base === base && keyboardSeen.height === height) return;
    keyboardSeen = next;
    try { localStorage.setItem(KEYBOARD_KEY, JSON.stringify(next)); } catch { /* private mode: kept for this page only */ }
}

// content: the conversation has something in it; without it the card is just the message box. news: {text, busy, warn}
// for the closed line. wake: {key, size: 'half' | 'full'} or a list of them, opening the card once per key. thinking keeps
// the newest line in view. reveal changes with each new set of routes, which are then centred. away slides the card off
// the bottom, as for a street photo or a tour step on the map; shut holds it closed and restores it afterwards.
export default function MobileRideSheet({ children, footer, content = false, news = null, wake = null, thinking = false, glow = 'off', onLayout,
    blocked = false, away = false, shut = false, reveal = null, choose = null }) {
    const [open, setOpen] = useState(null);          // null (closed), 'half' or 'full'
    const [drag, setDrag] = useState(null);          // the height while a finger or the mouse moves it, else null
    const [sizes, setSizes] = useState({ news: 0, foot: 0, lines: 0 });   // measured: the news line, the footer, all the lines
    const [viewport, setViewport] = useState({ height: 0, top: 0, layout: 0, clear: 0, safe: 0, typing: false });
    const [behind, setBehind] = useState(false);     // the conversation is scrolled up from its newest line
    const gesture = useRef(null);           // {y, x, at, from, velocity, active, pointer}
    const dragged = useRef(0);              // when the last drag ended, so the click after it is not taken as a tap
    const sheet = useRef(null);
    const dragging = drag !== null;

    const visible = viewport.height || 800;
    const layout = viewport.layout || visible;
    const typing = viewport.typing;
    // The bottom edge rests on the screen's bottom when open, and a little above it when closed, clear of the home
    // indicator. While typing the card sits above the keyboard; that lift is a transform so it moves on the compositor.
    const lifted = Math.max(FOOT_GAP, viewport.safe + SAFE_GAP);
    const restFor = isOpen => (isOpen ? layout : layout - lifted);
    const bottomFor = isOpen => (typing ? viewport.top + visible - GAP : restFor(isOpen));
    const clear = viewport.top + viewport.clear;     // just under the ride's points; the keyboard may pan the screen
    const closedH = (content ? sizes.news : 0) + sizes.foot;
    const heights = sheetHeights({ bottom: bottomFor(true), clear, closed: closedH, open: HANDLE + sizes.lines + sizes.foot, layout });
    const available = sizesFor(heights);
    const isOpen = content && !away && !shut && open !== null && available.length > 1;
    const at = isOpen ? (available.includes(open) ? open : 'full') : 'closed';
    const height = drag ?? heights[at];
    const bottom = bottomFor(isOpen);       // a drag keeps the edge it began on; let go, the card goes to its new one
    const top = bottom - height;
    const restTop = restFor(isOpen) - height;
    const lift = top - restTop;             // up above the keyboard (negative), else 0
    const floating = !isOpen || typing;
    // at its highest (it covers the map, which then rests)
    const expanded = isOpen && top <= clear + 2;

    // The app opens the card once per wake key, when the rider is waiting on something: routes, a finished answer, a card
    // to answer. Not while typing, and never with nothing to show.
    const [woken, setWoken] = useState(() => new Set());
    const fresh = [wake].flat().filter(w => w?.key && !woken.has(w.key));
    if (fresh.length) {
        setWoken(new Set([...woken, ...fresh.map(w => w.key)]));
        if (!typing) setOpen(fresh.at(-1).size || 'full');
    }
    if (!content && open !== null) setOpen(null);
    // The keyboard coming up folds an open conversation away so the map stays in view. Tapping the news line reopens it
    // with the keyboard still up.
    const [wasTyping, setWasTyping] = useState(false);
    if (typing !== wasTyping) {
        setWasTyping(typing);
        if (typing && open !== null) setOpen(null);
    }

    const latest = useRef({});
    useLayoutEffect(() => { latest.current = { height, layout, heights, available, at, typing }; });

    // Track the visual viewport and the keyboard. While the message box has focus the card floats just above the keyboard.
    // Sending, a tap on the map or a swipe down on the box puts the keyboard away; a field elsewhere leaves the card alone.
    useEffect(() => {
        const vv = window.visualViewport;
        const el = sheet.current;
        const app = el.closest('.app');
        const safeProbe = el.querySelector('.sheet-safe');
        let base = window.innerHeight, width = window.innerWidth;
        let expecting = 0;          // after a tap on the card's box, wait until this time for the keyboard
        const measure = () => {
            const shown = vv?.height || window.innerHeight;
            const rotated = width !== window.innerWidth;
            if (rotated || shown > base - 100) { base = window.innerHeight; width = window.innerWidth; }
            const keyboard = shown < base - 100;
            if (keyboard) keyboardWas(base, base - shown);
            const offset = keyboard || (vv?.scale || 1) > 1 ? vv?.offsetTop || 0 : 0;
            // Safari can pan the visual viewport even with overflow:hidden: the map and the bar at the top follow it
            app.style.setProperty('--mobile-top', `${offset}px`);
            app.style.setProperty('--mobile-layout-h', `${base}px`);
            app.style.setProperty('--mobile-visible-h', `${shown}px`);
            if (window.scrollY) window.scrollTo(0, 0);
            // At its highest the card stops under the ride's points (safe area included), so they stay in reach
            const points = app.querySelector('[data-sheet-clear]');
            const room = points ? points.getBoundingClientRect().bottom - app.getBoundingClientRect().top + 10 : 66;
            const safe = safeProbe?.offsetHeight || 0;
            const typing = keyboard && el.contains(document.activeElement);
            // the keyboard is on its way, so don't pull back the card that is already rising with it
            if (!keyboard && Date.now() < expecting && el.contains(document.activeElement)) return;
            expecting = 0;
            setViewport(v => (v.height === shown && v.top === offset && v.layout === base && v.clear === room && v.safe === safe && v.typing === typing
                ? v : { height: shown, top: offset, layout: base, clear: room, safe, typing }));
        };
        // iOS Safari scrolls the whole page up when a box at the bottom of the screen takes the focus (to keep it above
        // the keyboard), and the page then jumps back: the card seemed lifted by the keyboard and dropped again. So a tap
        // on the card's box focuses it here instead, with the box moved far up for that moment, so Safari finds nothing to
        // scroll; the card then rises with the keyboard on its own (top, above).
        const ios = /iP(hone|ad|od)/.test(navigator.userAgent) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
        let touch = null;
        const press = e => { touch = e.touches.length === 1 ? { x: e.touches[0].clientX, y: e.touches[0].clientY } : null; };
        const tap = e => {
            const field = e.target.closest?.('textarea, input:not([type="file"]):not([type="checkbox"]):not([type="radio"])');
            const point = e.changedTouches[0];
            const moved = !touch || !point || Math.hypot(point.clientX - touch.x, point.clientY - touch.y) > 10;
            touch = null;
            if (!field || moved || field.disabled || field.readOnly || document.activeElement === field) return;
            e.preventDefault();
            field.style.transform = 'translateY(-2000px)';
            field.focus({ preventScroll: true });
            requestAnimationFrame(() => { field.style.transform = ''; });
            // Safari reports the keyboard's size only once it is up, so rise with last time's height, or a guess, and
            // measure again once it is there
            if (el.contains(field)) {
                const shown = base - keyboardFor(base);
                expecting = Date.now() + 1000;
                setViewport(v => ({ ...v, height: shown, top: 0, layout: base, typing: true }));
                setTimeout(measure, 1050);     // no keyboard after all (a hardware one): back where it was
            }
        };
        if (ios) {
            el.addEventListener('touchstart', press, { passive: true });
            el.addEventListener('touchend', tap, { passive: false });
        }
        // Sending puts the keyboard away. While it is up, the box's buttons don't steal focus from the text, so the keyboard
        // stays up until one of them is pressed.
        const sent = () => { if (el.contains(document.activeElement)) document.activeElement.blur(); };
        const keep = e => {
            if (latest.current.typing && e.target.closest('.sheet-footer button, .sheet-news, .sheet-grab')) e.preventDefault();
        };
        el.addEventListener('submit', sent);
        el.addEventListener('pointerdown', keep);
        el.addEventListener('mousedown', keep);
        measure();
        vv?.addEventListener('resize', measure);
        vv?.addEventListener('scroll', measure);
        window.addEventListener('resize', measure);
        app.addEventListener('focusin', measure);
        app.addEventListener('focusout', measure);
        return () => {
            vv?.removeEventListener('resize', measure); vv?.removeEventListener('scroll', measure); window.removeEventListener('resize', measure);
            app.removeEventListener('focusin', measure); app.removeEventListener('focusout', measure);
            el.removeEventListener('touchstart', press); el.removeEventListener('touchend', tap);
            el.removeEventListener('submit', sent); el.removeEventListener('pointerdown', keep); el.removeEventListener('mousedown', keep);
            ['--mobile-top', '--mobile-layout-h', '--mobile-visible-h', '--sheet-live'].forEach(key => app.style.removeProperty(key));
            delete app.dataset.sheetMoving;
        };
    }, []);

    // Measure the news line, the footer and the conversation's full height, which set the card's sizes
    useLayoutEffect(() => {
        const el = sheet.current, foot = el.querySelector('.sheet-footer');
        const scroll = el.querySelector('.convo-scroll'), text = scroll?.querySelector('.convo-text');
        const measure = () => {
            const news = el.querySelector('.sheet-news')?.offsetHeight || 0;
            let lines = 0;
            if (text?.offsetHeight) {
                const style = getComputedStyle(scroll);
                lines = Math.ceil(text.offsetHeight + parseFloat(style.paddingTop) + parseFloat(style.paddingBottom));
            }
            const next = { news, foot: Math.round(foot.offsetHeight), lines };
            setSizes(s => (s.news === next.news && s.foot === next.foot && s.lines === next.lines ? s : next));
        };
        measure();
        const watch = new ResizeObserver(measure);
        [foot, text].forEach(box => box && watch.observe(box));
        const added = new MutationObserver(() => {
            const news = el.querySelector('.sheet-news');
            if (news) watch.observe(news);
            measure();
        });
        added.observe(el, { childList: true });
        const news = el.querySelector('.sheet-news');
        if (news) watch.observe(news);
        return () => { watch.disconnect(); added.disconnect(); };
    }, []);

    // After a change, hold the conversation's scroll for a moment. 'newest' keeps the last line in view while lines arrive
    // and the card glides; 'reveal' centres the newest route cards. data-settling pauses the panel's own scrolling, and a
    // touch on the card ends it.
    const settling = useRef(null);          // {kind: 'newest' | 'reveal', until, ends (times)}
    const ticker = useRef(null);            // a check every few frames while settling, besides the size watcher
    const apply = () => {
        const step = settling.current, el = sheet.current;
        if (!step || !el) return;
        // called from effects, timers and observers only, never while rendering
        if (performance.now() > Math.min(step.until, step.ends)) { stop(); return; }   // eslint-disable-line react-hooks/purity
        const scroll = el.querySelector('.convo-scroll');
        if (!scroll) return;
        // while anything still moves, extend the step until it has been still for half a second
        const size = `${scroll.scrollHeight} ${scroll.clientHeight}`;
        if (size !== step.size) { step.size = size; step.until = Math.max(step.until, performance.now() + 500); }   // eslint-disable-line react-hooks/purity
        if (step.kind === 'newest') { scroll.scrollTo({ top: scroll.scrollHeight, behavior: 'instant' }); return; }
        const list = [...scroll.querySelectorAll('.route-list')].at(-1);
        if (!list) return;
        const box = scroll.getBoundingClientRect(), cards = list.getBoundingClientRect();
        const want = scroll.scrollTop + cards.top - box.top - Math.max((box.height - cards.height) / 2, 8);
        scroll.scrollTo({ top: Math.max(want, 0), behavior: 'instant' });
    };
    const stop = () => {
        settling.current = null;
        clearInterval(ticker.current);
        if (sheet.current) delete sheet.current.dataset.settling;
    };
    const settleFor = step => {
        const now = performance.now();
        settling.current = { ...step, until: now + step.ms, ends: now + Math.max(step.ms, 6000) };   // kept longer while it moves
        sheet.current.dataset.settling = '';
        apply();
        clearInterval(ticker.current);
        ticker.current = setInterval(apply, 120);
    };
    useEffect(() => {
        const el = sheet.current, scroll = el.querySelector('.convo-scroll');
        if (!scroll) return undefined;
        // watch the message box, which resizes as the card moves, and its children, which grow as lines arrive
        const watch = new ResizeObserver(() => apply());
        const observe = () => { watch.observe(scroll); [...scroll.children].forEach(c => watch.observe(c)); };
        observe();
        const added = new MutationObserver(observe);
        added.observe(scroll, { childList: true });
        const mine = () => { if (settling.current) stop(); };
        el.addEventListener('touchstart', mine, { passive: true });
        el.addEventListener('wheel', mine, { passive: true });
        el.addEventListener('pointerdown', mine);
        // Away from its newest line, a button above the message box goes back there
        const check = () => setBehind(scroll.scrollHeight - scroll.scrollTop - scroll.clientHeight > 120);
        scroll.addEventListener('scroll', check, { passive: true });
        const sized = new ResizeObserver(check);
        sized.observe(scroll);
        return () => {
            stop(); watch.disconnect(); added.disconnect(); sized.disconnect(); scroll.removeEventListener('scroll', check);
            el.removeEventListener('touchstart', mine); el.removeEventListener('wheel', mine); el.removeEventListener('pointerdown', mine);
        };
    }, []);   // eslint-disable-line react-hooks/exhaustive-deps

    // Settle on the newest line while the app thinks and as the card opens, and on the routes when they arrive
    useLayoutEffect(() => {
        if (thinking) settleFor({ kind: 'newest', ms: 120000 });
        else if (settling.current?.kind === 'newest') settleFor({ kind: 'newest', ms: 1500 });
    }, [thinking]);   // eslint-disable-line react-hooks/exhaustive-deps
    useLayoutEffect(() => {
        if (content && !settling.current) settleFor({ kind: 'newest', ms: 1500 });
    }, [content]);   // eslint-disable-line react-hooks/exhaustive-deps
    useLayoutEffect(() => {
        if (reveal) settleFor({ kind: 'reveal', ms: 2500 });
    }, [reveal]);   // eslint-disable-line react-hooks/exhaustive-deps
    useLayoutEffect(() => {
        if (isOpen && !settling.current) settleFor({ kind: 'newest', ms: 600 });
    }, [isOpen]);   // eslint-disable-line react-hooks/exhaustive-deps

    // Publish the card's top edge as --sheet-live. Map buttons the card would reach are tucked away, lowest first, and
    // come back as it goes down.
    useLayoutEffect(() => {
        const app = sheet.current.closest('.app');
        const live = away ? 0 : layout - top;
        app.style.setProperty('--sheet-live', `${live}px`);
        if (dragging) app.dataset.sheetMoving = ''; else delete app.dataset.sheetMoving;
        const corner = app.querySelector('.map-corner');
        if (!corner) return;
        const from = corner.getBoundingClientRect().top - app.getBoundingClientRect().top;
        [...corner.children].filter(b => b.matches('.ctl-square')).forEach(button => {
            const gone = !away && from + button.offsetTop + button.offsetHeight > layout - live - TUCK_GAP;
            if (gone) button.dataset.tucked = ''; else delete button.dataset.tucked;
        });
    }, [top, layout, away, dragging]);
    // The map's inset is reported only once the card is at rest, so a drag never re-frames the map
    useEffect(() => {
        if (dragging || away) return;
        onLayout({ height: layout - top, expanded, tight: top - viewport.top < 240 });
    }, [top, expanded, dragging, away, onLayout, layout, viewport.top]);

    // A tap on the map closes the card and the keyboard. Drags and taps on routes, markers or buttons don't count.
    useEffect(() => {
        const app = sheet.current.closest('.app');
        let down = null;
        const press = e => {
            const on = e.isPrimary && e.target.closest?.('.map-area')
                && !e.target.closest('.dock, .map-corner, .map-controls, .leaflet-interactive, .leaflet-marker-icon, .leaflet-control, button, a, input');
            down = on ? { x: e.clientX, y: e.clientY, at: performance.now() } : null;
        };
        const lift = e => {
            const d = down;
            down = null;
            if (!d || Math.hypot(e.clientX - d.x, e.clientY - d.y) > 10 || performance.now() - d.at > 500) return;
            // this tap only puts the card (or the keyboard) away: it does not also drop a point on the map
            const s = latest.current;
            if (s.typing || s.at !== 'closed') guardTaps();
            if (sheet.current?.contains(document.activeElement)) document.activeElement.blur();
            setOpen(null);
        };
        app.addEventListener('pointerdown', press, true);
        app.addEventListener('pointerup', lift, true);
        return () => { app.removeEventListener('pointerdown', press, true); app.removeEventListener('pointerup', lift, true); };
    }, []);

    // Dragging the top bar moves the card between closed and its highest, rubber-banding past either end, and on release
    // it settles on a detent. As in iOS sheets, a pull down on messages already at the top drags the card too.
    const begin = y => {
        gesture.current = { y, at: performance.now(), from: latest.current.height, velocity: 0, active: false };
    };
    const activate = y => {
        const g = gesture.current;
        g.active = true; g.y = y; g.at = performance.now(); g.from = latest.current.height;
        setDrag(g.from);
    };
    const follow = y => {
        const g = gesture.current, s = latest.current;
        const now = performance.now(), dt = Math.max(now - g.at, 1);
        g.velocity = 0.8 * ((g.lastY ?? g.y) - y) / dt + 0.2 * g.velocity;   // px/ms, upwards positive
        g.lastY = y; g.at = now;
        setDrag(rubberBand(g.from + g.y - y, s.heights.closed, s.heights[s.available.at(-1)], s.layout));
    };
    const release = () => {
        const g = gesture.current;
        gesture.current = null;
        if (!g?.active) return;
        const s = latest.current;
        dragged.current = performance.now();
        // held still before letting go: no flick, whatever the last move was
        const velocity = performance.now() - g.at > 90 ? 0 : g.velocity;
        const to = restingDetent(s.height, velocity, s.heights, s.available);
        setOpen(to === 'closed' ? null : to);
        setDrag(null);
    };
    useEffect(() => {
        const el = sheet.current;
        const start = e => {
            if (e.touches.length !== 1) return;
            const t = e.touches[0];
            // a swipe down on the message box while typing puts the keyboard away
            if (latest.current.typing && e.target.closest('.sheet-footer')) {
                gesture.current = { box: true, x: t.clientX, y: t.clientY };
                return;
            }
            const messages = e.target.closest('.convo-scroll');
            if (messages && latest.current.at !== 'closed' && !latest.current.typing) {
                gesture.current = { messages, x: t.clientX, y: t.clientY };
                return;
            }
            if (!e.target.closest('.sheet-bar')) return;
            begin(t.clientY);
            gesture.current.x = t.clientX;
        };
        const move = e => {
            const g = gesture.current;
            if (!g || e.touches.length !== 1) return;
            const t = e.touches[0], dx = t.clientX - g.x, dy = t.clientY - g.y;
            if (g.box) {
                if (dy > 24 && dy > Math.abs(dx) * 1.5) {
                    gesture.current = null;
                    if (el.contains(document.activeElement)) document.activeElement.blur();
                }
                return;
            }
            if (g.messages) {
                // decide within the first few pixels, before the browser scrolls: only a pull down at the top moves the
                // card, anything else scrolls the messages
                if (Math.max(Math.abs(dx), Math.abs(dy)) < 6) return;
                if (!(dy > Math.abs(dx) && g.messages.scrollTop <= 0 && e.cancelable)) { gesture.current = null; return; }
                begin(t.clientY);
                gesture.current.x = t.clientX;
                activate(t.clientY);
                e.preventDefault();
                return;
            }
            if (!g.active) {
                if (Math.abs(dx) > 8 && Math.abs(dx) > Math.abs(dy)) { gesture.current = null; return; }
                if (Math.abs(dy) < 6) return;
                activate(t.clientY);
            }
            e.preventDefault();
            follow(t.clientY);
        };
        const end = () => { if (gesture.current?.box) gesture.current = null; else release(); };
        el.addEventListener('touchstart', start, { passive: true });
        el.addEventListener('touchmove', move, { passive: false });
        el.addEventListener('touchend', end);
        el.addEventListener('touchcancel', end);
        return () => { el.removeEventListener('touchstart', start); el.removeEventListener('touchmove', move); el.removeEventListener('touchend', end); el.removeEventListener('touchcancel', end); };
    }, []);
    // ...and the mouse, the same way
    const mouse = {
        onPointerDown: e => {
            if (e.pointerType === 'touch' || e.button !== 0) return;
            begin(e.clientY);
            gesture.current.pointer = e.pointerId;
        },
        onPointerMove: e => {
            const g = gesture.current;
            if (!g || g.pointer !== e.pointerId) return;
            if (!g.active) {
                if (Math.abs(e.clientY - g.y) < 4) return;
                // captured only once it is a drag, so a tap still reaches the buttons as a click
                activate(e.clientY);
                e.currentTarget.setPointerCapture(e.pointerId);
            }
            follow(e.clientY);
        },
        onPointerUp: () => { if (gesture.current?.pointer != null) release(); },
        onPointerCancel: () => { if (gesture.current?.pointer != null) release(); },
    };
    const tapped = then => () => { if (performance.now() - dragged.current > 300) then(); };
    const toLatest = () => {
        const scroll = sheet.current.querySelector('.convo-scroll');
        scroll?.scrollTo({ top: scroll.scrollHeight, behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' });
    };

    return (
        <section ref={sheet} className="mobile-sheet" aria-label="Ride conversation" inert={blocked || away || undefined}
            data-compact={visible < 500 || undefined} data-dragging={dragging || undefined} data-away={away || undefined}
            data-open={isOpen || undefined} data-floating={floating || undefined} data-typing={typing || undefined} data-expanded={expanded || undefined}
            data-behind={(isOpen && behind) || undefined}
            style={{ height, top: viewport.height ? restTop : undefined, '--foot-h': `${sizes.foot}px`,
                transform: away ? 'translateY(calc(100% + 24px))' : lift ? `translateY(${lift}px)` : undefined }}>
            {content && (
                <div className="sheet-bar" {...mouse}>
                    {/* Closed, the news line opens the conversation; open, the grip closes it. For a route tapped on the map
                        but not chosen yet, the line chooses it and its chevron opens the conversation. */}
                    {choose ? (
                        <div className="sheet-choose-row" inert={isOpen || undefined}>
                            <button type="button" className="sheet-news" onClick={tapped(choose.onChoose)}>
                                <i className="sheet-choose-tick" aria-hidden="true"><Icon name="check" size={15} /></i>
                                <span>Choose this route<small>{choose.label}</small></span>
                            </button>
                            <button type="button" className="sheet-open" aria-controls="conversation" aria-expanded="false"
                                aria-label="Open the conversation" onClick={tapped(() => setOpen('half'))}><Icon name="chevronDown" size={18} /></button>
                        </div>
                    ) : (
                        <button type="button" className="sheet-news" data-busy={news?.busy || undefined} data-warn={news?.warn || undefined}
                            aria-controls="conversation" aria-expanded="false" inert={isOpen || undefined} onClick={tapped(() => setOpen('half'))}>
                            {news?.busy ? <Spinner /> : <i className="sheet-news-dot" aria-hidden="true" />}
                            <span>{news?.text || 'Conversation'}</span>
                            <Icon name="chevronDown" size={18} />
                        </button>
                    )}
                    <div className="sheet-handle" inert={!isOpen || undefined}>
                        <button type="button" className="sheet-grab" aria-controls="conversation" aria-expanded="true" aria-label="Close the conversation"
                            onClick={tapped(() => setOpen(null))}><i className="sheet-grip" aria-hidden="true" /></button>
                    </div>
                </div>
            )}
            {children}
            <button type="button" className="sheet-latest" data-shown={(isOpen && behind) || undefined} inert={!(isOpen && behind) || undefined}
                aria-label="Go to the newest message" onClick={toLatest}><Icon name="arrowDown" size={18} /></button>
            <div className="sheet-footer">{footer}</div>
            <i className="sheet-safe" aria-hidden="true" />
            {/* While the app works, a glow runs round the card's edge (.sheet-glow in global.css). Plain <img>s on purpose:
                the GPU scales and turns one small picture, where next/image would make it responsive. */}
            {glow !== 'off' && (
                <i className="sheet-glow" data-glow={glow} aria-hidden="true">
                    {/* closed, an arc with a gap runs round the card; open, a full ring stays lit and swells widen it in
                        places */}
                    <i className="sg-line">
                        {/* eslint-disable-next-line @next/next/no-img-element */}
                        <img className="sg-arc" src="/glow-arc.png" alt="" draggable="false" />
                        {/* eslint-disable-next-line @next/next/no-img-element */}
                        <img className="sg-ring" src="/glow-ring.png" alt="" draggable="false" />
                    </i>
                    {/* eslint-disable-next-line @next/next/no-img-element */}
                    <i className="sg-swell"><u><img src="/glow-ring.png" alt="" draggable="false" /></u></i>
                </i>
            )}
        </section>
    );
}
