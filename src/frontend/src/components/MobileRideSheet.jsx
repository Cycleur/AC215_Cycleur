'use client';
// The phone's ride sheet: the conversation and the message box in one card over the map.
//
// It rests low while only the ends of the ride are set (the map keeps about three quarters), rises a little when the
// rider asks for something, halfway when the routes come (centred on them), and nearly to the top for a past ride.
// Between those it goes wherever it is dragged; a flick carries it on to the next resting height. Every move that is not a finger on it glides (CSS transition).
//
// The keyboard: the sheet follows the visible part of the screen only while its own message box has the focus, and then
// reaches on down beneath the keyboard, so the two move as one. A
// field elsewhere (start, destination) leaves it where it is, and while those are picked (away) it slides off the
// bottom altogether, so the keyboard never pushes the message box up the screen.
//
// Drags change only this sheet and a CSS variable on the app (--sheet-live, which the map's buttons follow). The map's
// own inset is reported (onLayout) once the sheet comes to rest, so a drag never re-frames the map.
import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { SHEET_ASK, SHEET_LOW, SHEET_MAX, SHEET_MID, nextSnap, sheetHeight, visibleSheetHeight } from '@/lib/mobile-layout.mjs';

const TUCK = 0.6, TUCK_STEP = 54;  // the map's buttons go from 60% of the screen, one per 54px (a button and its gap)
const FLICK = 0.45;         // px per ms: released faster than this, the sheet goes on to the next resting height

// shown: the shortest route is on screen; thinking: the rider asked and the app is working; reveal: a key that changes
// with each new set of routes. Each raises the sheet a step (below).
export default function MobileRideSheet({ children, footer, thinking = false, shown = false, restored = false, onLayout, blocked = false, away = false, reveal = null }) {
    const [fraction, setFraction] = useState(restored ? SHEET_MAX : SHEET_LOW);
    const [viewport, setViewport] = useState({ height: 0, top: 0, layout: 0, clear: 0, typing: false });
    const [dragging, setDragging] = useState(false);
    const gesture = useRef(null);           // {y, at, height, velocity, scroll, active, pointer}
    const dragged = useRef(false);          // a drag just ended: the click that follows it is not a tap on the grip
    const sheet = useRef(null);

    const visible = viewport.height || 800;
    const layout = viewport.layout || visible;
    const clear = viewport.clear;
    // Only while its own box is typed in does the sheet sit on the keyboard; otherwise it keeps to the layout
    const seen = viewport.typing ? visible : layout;
    const height = visibleSheetHeight(fraction, layout, seen, clear);
    const top = viewport.typing ? viewport.top + visible - height : layout - height;
    // While its box is typed in, the sheet goes on down under the keyboard (padding as tall as the keyboard, and a
    // little more for the bar above it), so keyboard and sheet read as one surface and no map shows between them
    const under = viewport.typing ? Math.max(layout - visible, 0) + 60 : 0;
    const full = visibleSheetHeight(SHEET_MAX, layout, seen, clear);
    const expanded = height >= full - 2;

    useEffect(() => {
        const vv = window.visualViewport;
        const el = sheet.current;
        const app = el.closest('.app');
        let base = window.innerHeight, width = window.innerWidth;
        let keyboardH = 0;          // the keyboard's height when last open: the sheet sets off with it next time (below)
        let expecting = 0;          // until when a keyboard on its way is waited for (a tap on the sheet's box)
        const measure = () => {
            const shown = vv?.height || window.innerHeight;
            const rotated = width !== window.innerWidth;
            if (rotated || shown > base - 100) { base = window.innerHeight; width = window.innerWidth; }
            const keyboard = shown < base - 100;
            if (keyboard) keyboardH = base - shown;
            const offset = keyboard || (vv?.scale || 1) > 1 ? vv?.offsetTop || 0 : 0;
            // Safari can pan the visual viewport even with overflow:hidden: the map and the bar at the top follow it
            app.style.setProperty('--mobile-top', `${offset}px`);
            app.style.setProperty('--mobile-layout-h', `${base}px`);
            app.style.setProperty('--mobile-visible-h', `${shown}px`);
            if (window.scrollY) window.scrollTo(0, 0);
            // At its highest the sheet stops under the menu button (safe area included), so the drawer stays in reach
            const button = app.querySelector('.menu-button');
            const room = button ? button.offsetTop + button.offsetHeight + 10 : 64;
            const typing = keyboard && el.contains(document.activeElement);
            // the keyboard is on its way: the sheet already rising with it is not called back meanwhile
            if (!keyboard && Date.now() < expecting && el.contains(document.activeElement)) return;
            expecting = 0;
            setViewport(v => (v.height === shown && v.top === offset && v.layout === base && v.clear === room && v.typing === typing
                ? v : { height: shown, top: offset, layout: base, clear: room, typing }));
        };
        // iOS Safari scrolls the whole page up when a box at the bottom of the screen takes the focus (to keep it above
        // the keyboard), and the page then jumps back: the sheet seemed lifted by the keyboard and dropped again. So a tap
        // on the sheet's box focuses it here instead, with the box moved far up for that moment, so Safari finds nothing to
        // scroll; the sheet then glides up onto the keyboard on its own (top, above).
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
            // Safari tells the keyboard's size only once it is up: with the size from last time the sheet rises with it
            // rather than after it (measured again when it is up)
            if (keyboardH && el.contains(field)) {
                const shown = base - keyboardH;
                expecting = Date.now() + 1000;
                setViewport(v => ({ ...v, height: shown, top: 0, layout: base, typing: true }));
                setTimeout(measure, 1050);     // no keyboard after all (a hardware one): back where it was
            }
        };
        if (ios) {
            el.addEventListener('touchstart', press, { passive: true });
            el.addEventListener('touchend', tap, { passive: false });
        }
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
            ['--mobile-top', '--mobile-layout-h', '--mobile-visible-h', '--sheet-live'].forEach(key => app.style.removeProperty(key));
            delete app.dataset.sheetMoving;
        };
    }, []);

    const latest = useRef({ height, layout, clear });
    useLayoutEffect(() => { latest.current = { height, layout, clear }; }, [height, layout, clear]);

    // Resting heights follow the conversation, and only ever go up (a drag in between is kept until the next step):
    //   shortest route in (shown): as tall as its words need, up to halfway (lower too: a new ride starts over);
    //   the rider asks (thinking): taller again, so their words and the thinking show (the newest line kept in view);
    //   routes in (reveal): halfway, with the newest route cards in the middle of what shows.
    // The conversation draws its lines over a moment (a note, then the Next box), so each step is a short settling time
    // rather than one measurement: while it lasts every change in the conversation's size is answered at once, and the
    // panel's own scrolling to its newest line waits (data-settling). A touch on the sheet ends it: the rider has it.
    const settling = useRef(null);          // {kind: 'fit' | 'reveal', min, cap (heights); until, ends (times)}
    const ticker = useRef(null);            // a check every few frames while settling, besides the size watcher
    const fitted = () => {
        // the height drawn this moment (it may be on its way), less the messages' box, plus all the messages need
        const el = sheet.current, scroll = el?.querySelector('.convo-scroll');
        if (!scroll) return 0;
        const drawn = el.getBoundingClientRect().height - (parseFloat(el.style.paddingBottom) || 0);
        const box = scroll.getBoundingClientRect();
        const bottom = Math.max(box.top, ...[...scroll.children].map(c => c.getBoundingClientRect().bottom));
        const need = bottom - box.top + scroll.scrollTop + (parseFloat(getComputedStyle(scroll).paddingBottom) || 0);
        return (drawn - scroll.clientHeight + Math.max(need, scroll.scrollHeight > scroll.clientHeight ? scroll.scrollHeight : 0)) / latest.current.layout;
    };
    const apply = () => {
        const step = settling.current, el = sheet.current;
        if (!step || !el) return;
        // called from effects, timers and observers only, never while rendering
        if (performance.now() > Math.min(step.until, step.ends)) { stop(); return; }   // eslint-disable-line react-hooks/purity
        const scroll = el.querySelector('.convo-scroll');
        if (!scroll) return;
        // still moving (lines coming, a block folding, the sheet on its way): the step lasts until it has been still a moment
        const size = `${scroll.scrollHeight} ${scroll.clientHeight}`;
        if (size !== step.size) { step.size = size; step.until = Math.max(step.until, performance.now() + 500); }   // eslint-disable-line react-hooks/purity
        if (step.kind === 'fit') {
            const target = Math.min(Math.max(fitted(), step.min), step.cap);
            setFraction(f => (step.exact || f < target ? target : f));
            scroll.scrollTo({ top: scroll.scrollHeight, behavior: 'instant' });
            return;
        }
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
        settling.current = { ...step, until: now + step.ms, ends: now + Math.max(step.ms, 6000) };   // kept longer while it moves, never past cap
        sheet.current.dataset.settling = '';
        apply();
        clearInterval(ticker.current);
        ticker.current = setInterval(apply, 120);
    };
    useEffect(() => {
        const el = sheet.current, scroll = el.querySelector('.convo-scroll');
        if (!scroll) return undefined;
        // the box of the messages (it changes while the sheet moves) and everything in it (it grows as lines come)
        const watch = new ResizeObserver(() => apply());
        const observe = () => { watch.observe(scroll); [...scroll.children].forEach(c => watch.observe(c)); };
        observe();
        const added = new MutationObserver(observe);
        added.observe(scroll, { childList: true });
        const mine = () => { if (settling.current) stop(); };
        el.addEventListener('touchstart', mine, { passive: true });
        el.addEventListener('wheel', mine, { passive: true });
        el.addEventListener('pointerdown', mine);
        return () => { stop(); watch.disconnect(); added.disconnect(); el.removeEventListener('touchstart', mine); el.removeEventListener('wheel', mine); el.removeEventListener('pointerdown', mine); };
    }, []);   // eslint-disable-line react-hooks/exhaustive-deps
    useLayoutEffect(() => {
        // a new ride (new points, or all cleared and set again) starts over: the height its words need, lower or not
        if (shown) settleFor({ kind: 'fit', min: SHEET_LOW, cap: SHEET_MID, ms: 1500, exact: true });
    }, [shown]);   // eslint-disable-line react-hooks/exhaustive-deps
    useLayoutEffect(() => {
        // while the app thinks, the sheet keeps growing with what it says, up to just under halfway; afterwards (an
        // answer instead of routes) a moment more
        if (thinking) settleFor({ kind: 'fit', min: SHEET_ASK, cap: SHEET_MID - 0.04, ms: 120000 });
        else if (settling.current?.kind === 'fit') settleFor({ kind: 'fit', min: SHEET_LOW, cap: SHEET_MID, ms: 1500 });
    }, [thinking]);   // eslint-disable-line react-hooks/exhaustive-deps

    const [revealed, setRevealed] = useState(reveal);
    if (revealed !== reveal) {
        setRevealed(reveal);
        if (reveal) setFraction(f => (f < SHEET_MID ? SHEET_MID : f));
    }
    useLayoutEffect(() => {
        if (reveal) settleFor({ kind: 'reveal', ms: 2500 });
    }, [reveal]);   // eslint-disable-line react-hooks/exhaustive-deps

    // The map's buttons ride on the sheet's top edge, frame by frame while dragged, gliding with it otherwise
    useLayoutEffect(() => {
        const app = sheet.current.closest('.app');
        const live = away ? 0 : Math.max(height, layout - seen + height);
        app.style.setProperty('--sheet-live', `${live}px`);
        if (dragging) app.dataset.sheetMoving = ''; else delete app.dataset.sheetMoving;
        // Past 60% of the screen the buttons go one by one, the top one first, a button's height apart, so they never
        // crowd the bar at the top; they come back the same way as the sheet goes down
        const buttons = [...(app.querySelector('.map-corner')?.children || [])].filter(b => b.matches('.ctl-square'));
        buttons.forEach((button, i) => {
            const gone = live >= layout * TUCK + i * TUCK_STEP;
            if (gone) button.dataset.tucked = ''; else delete button.dataset.tucked;
        });
    }, [height, layout, seen, away, dragging]);
    useEffect(() => {
        if (dragging || away) return;
        onLayout({ height: Math.max(height, layout - seen + height), expanded, tight: seen - height < 240 });
    }, [height, expanded, dragging, away, onLayout, layout, seen]);

    // One gesture for a finger and for a mouse: from the grip, or from the messages when they are scrolled to the top
    const begin = (y, height, scroll) => {
        gesture.current = { y, at: performance.now(), height, velocity: 0, scroll, active: false };
        dragged.current = false;
    };
    const follow = (y, latest) => {
        const g = gesture.current;
        const now = performance.now(), dt = Math.max(now - g.at, 1);
        g.velocity = 0.8 * ((g.lastY ?? g.y) - y) / dt + 0.2 * g.velocity;   // px/ms, upwards positive
        g.lastY = y; g.at = now;
        setFraction(sheetHeight((g.height + g.y - y) / latest.layout, latest.layout, latest.clear) / latest.layout);
    };
    const release = latest => {
        const g = gesture.current;
        gesture.current = null;
        if (!g?.active) return;
        setDragging(false);
        if (Math.abs(g.velocity) > FLICK) setFraction(f => nextSnap(f, Math.sign(g.velocity), latest.layout, latest.clear));
    };

    useEffect(() => {
        const el = sheet.current;
        const start = e => {
            if (e.touches.length !== 1 || e.target.closest('input, textarea, select, [role="slider"], .route-list, .mobile-version-routes')) return;
            const scroll = e.target.closest('.convo-scroll');
            if (!scroll && !e.target.closest('.sheet-head')) return;
            if (!scroll && e.target.closest('button') && !e.target.closest('.sheet-grip')) return;
            begin(e.touches[0].clientY, latest.current.height, scroll);
            gesture.current.x = e.touches[0].clientX;
        };
        const move = e => {
            const g = gesture.current;
            if (!g || e.touches.length !== 1) return;
            const t = e.touches[0], dx = t.clientX - g.x, dy = t.clientY - g.y;
            if (!g.active) {
                if (Math.abs(dx) > 8 && Math.abs(dx) > Math.abs(dy)) { gesture.current = null; return; }
                if (Math.abs(dy) < 6) return;
                // inside the messages a drag down only moves the sheet once they are scrolled to the top
                if (g.scroll && (g.scroll.scrollTop > 0 || dy <= 0)) { g.y = t.clientY; g.x = t.clientX; return; }
                g.active = true; g.y = t.clientY; g.height = latest.current.height;
                dragged.current = true;
                setDragging(true);
            }
            e.preventDefault();
            follow(t.clientY, latest.current);
        };
        const end = () => release(latest.current);
        el.addEventListener('touchstart', start, { passive: true });
        el.addEventListener('touchmove', move, { passive: false });
        el.addEventListener('touchend', end);
        el.addEventListener('touchcancel', end);
        return () => { el.removeEventListener('touchstart', start); el.removeEventListener('touchmove', move); el.removeEventListener('touchend', end); el.removeEventListener('touchcancel', end); };
    }, []);

    const settle = setFraction;
    return (
        <section ref={sheet} className="mobile-sheet" aria-label="Ride conversation" inert={blocked || away || undefined}
            data-compact={visible < 500 || undefined} data-dragging={dragging || undefined} data-away={away || undefined}
            data-expanded={expanded || undefined} style={{ height: height + under, paddingBottom: under, top: viewport.height ? top : undefined }}>
            <header className="sheet-head" onPointerDown={e => {
                if (e.pointerType === 'touch' || e.button !== 0) return;
                begin(e.clientY, height, null);
                gesture.current.pointer = e.pointerId;
            }} onPointerMove={e => {
                const g = gesture.current;
                if (!g || g.pointer !== e.pointerId) return;
                if (!g.active) {
                    if (Math.abs(e.clientY - g.y) < 4) return;
                    // captured only once it is a drag, so a tap still reaches the grip as a click
                    g.active = true; dragged.current = true; setDragging(true);
                    e.currentTarget.setPointerCapture(e.pointerId);
                }
                follow(e.clientY, latest.current);
            }} onPointerUp={() => { if (gesture.current?.pointer != null) release(latest.current); }}
                onPointerCancel={() => { if (gesture.current?.pointer != null) release(latest.current); }}>
                {/* The grip is the one control: drag it anywhere, or tap it to go between the lowest and the full height */}
                <button type="button" className="sheet-grip" aria-controls="conversation" aria-expanded={expanded}
                    aria-label={expanded ? 'Lower the conversation' : 'Raise the conversation'}
                    onClick={() => { if (!dragged.current) settle(expanded ? SHEET_LOW : SHEET_MAX); dragged.current = false; }}><i aria-hidden="true" /></button>
            </header>
            {children}
            <div className="sheet-footer">{footer}</div>
        </section>
    );
}
