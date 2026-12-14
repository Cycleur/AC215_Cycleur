'use client';
// The points of the ride, in one row just above the message box, in riding order: the start, the stops (numbered 1 to
// MAX_VIA, added with "+ Stop") and the destination. Each is a chip: type a place in it (or tap the map while it is
// picked), change it as often as you like. There is no Confirm: once every point is set the page plans the shortest route by
// itself, a moment after the last change, and plans it again whenever a point changes.
// The chips share the row: the more there are, the narrower they get. The one being filled is wider; a narrow one shows
// only its mark, and the pointer over it shows what it holds. Drag a chip to change the order (or Alt + ← / → in its
// field): whatever ends up first is the start and last the destination, the rest are the stops in order.
// There is no switch between a route and a round trip: the kind follows the points. "Same as start" in the destination
// makes the ride end where it started: with stops it goes through them and back, without any the conversation asks at once
// whether to add a place to pass or how long the loop should be (its card holds the slider; the map shows how far a loop of
// that length reaches).
// × on "Back to start" makes it a route again. A new ride has an empty stop before the destination: it is filled first.
// The rider's own position (shared with the map) is the start to begin with (origin.here), marked with the locate icon.
// Any empty field can take it too: its locate button ("Use my location"), unless another point is there already.
// On a phone (mobile) it is the same row, at the top of the screen: the chip open (mobileField) takes nearly the whole row
// and the others keep only their marks, the places found drop below it, and + (a place to pass) and × (every point off)
// close the row. A tap opens a chip, a second tap brings up the keyboard; a chip held a moment lifts and can be dragged
// to another place in the row, as with a mouse. Its ⌄ unfolds the row into a list, one point a line from the start to the
// destination with its whole name, as Google Maps' directions: a tap on a line types in it, a line held a moment is
// dragged up or down, and below them are "Add a place to pass", Clear and ⌃ (folded back; so does a tap outside it). Once a place is set the next empty field opens by itself (the start, the
// place to pass, the destination), with the keyboard still up if it was.
// A point tapped on the map is a dropped pin until its name comes (the page asks the API for it).
import { useEffect, useId, useLayoutEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import DataService from '@/services/DataService';
import { Icon } from './icons';
import { reducedMotion } from './spring';
import { stopColour } from './palette';
import { MAX_VIA, getPoint, hasLength, viaId, viaIndex } from '@/lib/ride-points.mjs';

const WAIT_MS = 350;      // after the last keystroke
const MIN_CHARS = 3;
const DRAG_PX = 5;        // a press that moves less is a tap: it opens the field
const HOLD_MS = 320;      // a finger held this long on a chip picks it up (moving before that is a tap or nothing)
const HOLD_SLOP_PX = 8;
const NARROW_PX = 76;     // a chip this narrow shows only its mark (as in the CSS)
const TIP_DELAY_MS = 320; // as in the CSS
const NAME_HOLD_MS = 450; // a phone: a finger held this long on a button with only its mark shows its name
const fieldInfo = id => (id === 'origin' ? { name: 'Start', placeholder: 'Choose a starting point' }
    : id === 'destination' ? { name: 'Destination', placeholder: 'Choose a destination' }
        : { name: `Stop ${viaIndex(id) + 1}`, placeholder: 'A place to pass (recommended)', short: 'A place to pass' });

export const pointLabel = point => (point ? point.name || 'Dropped pin' : '');

// A key per point, so a chip keeps its element when the points are reordered (and can slide to its new place)
const pointKeys = new WeakMap();
let lastKey = 0;
function keyOf(point) {
    if (!pointKeys.has(point)) pointKeys.set(point, `p${++lastKey}`);
    return pointKeys.get(point);
}

// Whether a field's text is cut off (a text field does not report it: its scrollWidth stays its width)
let ruler = null;
function clipped(input) {
    ruler ??= document.createElement('canvas').getContext('2d');
    const style = getComputedStyle(input);
    ruler.font = `${style.fontWeight} ${style.fontSize} ${style.fontFamily}`;
    return ruler.measureText(input.value || input.placeholder).width > input.clientWidth + 1;
}

// Past the ends of the row a dragged chip follows less and less, rather than stopping dead
const rubber = (over, size) => (over * size * 0.55) / (size + 0.55 * Math.abs(over));

function Badge({ which, point }) {
    const stop = viaIndex(which);
    if (stop >= 0) return <span className="rp-badge via" style={{ background: stopColour(stop) }}>{stop + 1}</span>;
    if (point?.here) return <span className="rp-badge here"><Icon name="locate" size={14} /></span>;
    return <span className={`rp-badge ${which}`} />;
}

// draft: {origin, destination, via: [...], loop: {km} or null} as shown, each point {lat, lng, name?} or null (ride-points.mjs).
// armed: the id of the field the next map tap fills. wanted: the field the conversation asks for (its outline pulses).
// within(point): inside an outline on the map. searchArea(id): where to search the places typed in that field,
// {regionIds, near} (lib/areas.mjs). onArm(id|null), onSet(id, point|null), onMove(from, to) (places in riding
// order), onCancel (canCancel: changes to a planned ride can still be given up), onAddStop(), onRemoveStop(i),
// onBackToStart() ("Same as start"), onEndElsewhere() (back to a route with a destination), onHere(id) (the rider's
// position in that field; locating: the field waiting for the first fix).
// mobile: the phone's row; mobileField: the chip open there (a tap opens it: a set point to type in at once, an empty one
// to wait for the map); onFieldDone(): it
// closes (its field let go of the focus, or a place was chosen); onFieldFocus(bool): a field of the row has the focus (the
// keyboard is up for it) or no longer; onClearAll(): the row's × (every point off).
export default function RoutePicker({ draft, armed, wanted, busy, canCancel, within, searchArea, onArm, onSet, onMove, onCancel,
    onAddStop, onRemoveStop, onBackToStart, onEndElsewhere, onHere, locating = null, mobile = false, mobileField = null, onFieldDone, onFieldFocus, onClearAll }) {
    const loop = !!draft.loop;
    const ids = ['origin', ...draft.via.map((p, i) => viaId(i)), ...(loop ? [] : ['destination'])];
    const lengthShown = hasLength(draft) && !!draft.loop.km;       // a loop's length, once it is chosen
    const [typing, setTyping] = useState(null);     // {which, text} while a field is being typed in
    const [places, setPlaces] = useState([]);
    const [placeSource, setPlaceSource] = useState('');
    const [active, setActive] = useState(0);
    const [note, setNote] = useState('');
    const [sorting, setSorting] = useState(null);   // the key of the chip being dragged
    const [unfolded, setUnfolded] = useState(false); // phone: the row shown as a list, one point a line
    const listed = mobile && unfolded;
    const [tip, setTip] = useState(null);           // {key, instant, at}: the chip whose full name shows
    const inputs = useRef({});
    const chipEls = useRef(new Map());              // key → the chip's element
    const strip = useRef(null);
    const drag = useRef(null);
    const flip = useRef(null);                      // where the chips were when a drag ended, to slide them from there
    const clickGuard = useRef(false);
    const tipSeen = useRef(0);
    const seen = useRef(null);                      // the chips at the last render (null before the first): a new one grows in
    const hintId = useId();
    const query = typing?.text.trim() ?? '';
    // On a phone a chip is opened first (a tap: it widens, and the next tap on the map fills it) and typed in only when it is
    // tapped again, so the keyboard never comes up by itself; closed (a place chosen, a tap on the map), it lets go
    useLayoutEffect(() => {
        if (mobile && !mobileField && strip.current?.contains(document.activeElement)) document.activeElement.blur();
    }, [mobile, mobileField, loop]);

    // The list folds back into the row at a press outside it (the press does nothing else: page.jsx) or Esc
    useEffect(() => {
        if (!listed) return undefined;
        const form = strip.current?.closest('form');
        const away = e => { if (form && !form.contains(e.target)) setUnfolded(false); };
        const key = e => { if (e.key === 'Escape' && !form?.contains(document.activeElement)) setUnfolded(false); };
        document.addEventListener('pointerdown', away, true);
        document.addEventListener('keydown', key);
        return () => { document.removeEventListener('pointerdown', away, true); document.removeEventListener('keydown', key); };
    }, [listed]);
    // ...and the map's buttons under it step down by as much as it grew (--rp-grow, global.css), so they stay in view
    useLayoutEffect(() => {
        const form = strip.current?.closest('form'), app = form?.closest('.app');
        if (!listed || !app) return undefined;
        const strip0 = 48;                              // the row's height (global.css: .app[data-mobile] .route-picker)
        const grow = () => app.style.setProperty('--rp-grow', `${Math.max(0, Math.round(form.getBoundingClientRect().height - strip0))}px`);
        grow();
        const sized = new ResizeObserver(grow);
        sized.observe(form);
        return () => { sized.disconnect(); app.style.removeProperty('--rp-grow'); };
    }, [listed]);

    // The chips in riding order. An empty one is keyed by its place (it has no point to follow).
    const used = new Set();
    const chips = ids.map((which, index) => {
        const point = getPoint(draft, which);
        let key = point ? keyOf(point) : `empty-${which}`;
        if (used.has(key)) key = `${key}-${index}`;
        used.add(key);
        return { which, index, point, key };
    });

    // A chip that was not there before (a stop added, the round trip's end) grows into the row rather than jumping in
    useLayoutEffect(() => {
        const before = seen.current;
        seen.current = new Set(chipEls.current.keys());
        if (!before || mobile || reducedMotion()) return;
        chipEls.current.forEach((el, key) => {
            if (!before.has(key)) el.animate?.([{ flexGrow: 0, opacity: 0 }, { opacity: 1 }], { duration: 260, easing: 'cubic-bezier(0.23, 1, 0.32, 1)' });
        });
    });

    useEffect(() => {
        setPlaces([]);
        setNote('');
        if (query.length < MIN_CHARS) return undefined;
        const abort = new AbortController();
        const timer = setTimeout(async () => {
            try {
                const answer = await DataService.Geocode(query, searchArea(typing.which), abort.signal);
                const found = answer.places.filter(p => within({ lat: p.lat, lng: p.lon }));
                if (abort.signal.aborted) return;
                setPlaces(found);
                setPlaceSource(answer.source);
                setActive(0);
                if (!found.length) setNote('No match inside the area we cover.');
            } catch (error) {
                if (!abort.signal.aborted) setNote(error.message);
            }
        }, WAIT_MS);
        return () => { clearTimeout(timer); abort.abort(); };
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [query, typing?.which]);

    // After a drag the chips are in their new places: each slides there from where it was when the pointer let go
    useLayoutEffect(() => {
        const f = flip.current;
        if (!f) return;
        flip.current = null;
        const els = [...chipEls.current];
        els.forEach(([, el]) => { el.style.transition = 'none'; el.style.transform = ''; });
        if (reducedMotion()) { els.forEach(([, el]) => { el.style.transition = ''; }); return; }
        els.forEach(([key, el]) => {
            const before = f.rects.get(key), now = el.getBoundingClientRect();
            const dx = before == null ? 0 : before.x - now.left, dy = before == null ? 0 : before.y - now.top;
            if (Math.abs(dx) > 0.5 || Math.abs(dy) > 0.5) el.style.transform = `translate(${dx}px, ${dy}px)`;
        });
        const landed = chipEls.current.get(f.landed);
        if (landed) landed.style.zIndex = '3';
        void strip.current?.offsetWidth;            // the shifted places are where the slide starts
        els.forEach(([, el]) => { el.style.transition = ''; el.style.transform = ''; });
        if (landed) setTimeout(() => { landed.style.zIndex = ''; }, 300);
    });

    function choose(which, place) {
        setTyping(null);
        onSet(which, { lat: place.lat, lng: place.lon, name: place.name });
        if (mobile) {
            // the next field still needed is typed in next, the keyboard staying up; with the ride complete it goes away
            const filled = id => id === which || !!getPoint(draft, id);
            const next = filled('origin') && (loop || filled('destination')) ? null : ids.find(id => !filled(id));
            if (next) { inputs.current[next]?.focus(); return; }
            inputs.current[which]?.blur(); onFieldDone?.(); return;
        }
        const next = ids.find(id => id !== which && !getPoint(draft, id));        // the next field still empty
        if (next) inputs.current[next]?.focus();
        else inputs.current[which]?.blur();
    }

    function keys(which, event) {
        if (event.nativeEvent.isComposing) return;
        const listed = typing?.which === which && places.length > 0;
        const from = ids.indexOf(which);
        if (event.altKey && !mobile && (event.key === 'ArrowLeft' || event.key === 'ArrowRight')) {
            const to = from + (event.key === 'ArrowLeft' ? -1 : 1);
            event.preventDefault();
            if (!getPoint(draft, which) || to < 0 || to >= ids.length) return;
            setTyping(null);
            onMove(from, to);
            requestAnimationFrame(() => inputs.current[ids[to]]?.focus());
        } else if (event.key === 'ArrowDown' && listed) { event.preventDefault(); setActive(i => Math.min(i + 1, places.length - 1)); }
        else if (event.key === 'ArrowUp' && listed) { event.preventDefault(); setActive(i => Math.max(i - 1, 0)); }
        else if (event.key === 'Enter') {
            event.preventDefault();
            if (listed) choose(which, places[active]);      // the place it sets may complete the ride: then it is planned
        } else if (event.key === 'Escape' && typing) {
            event.stopPropagation();
            setTyping(null);
        }
    }

    // ---- Dragging a chip to another place in the row -------------------------------------------------------------
    // A press on a chip that holds a point (not on its buttons, nor in a field being typed in) may become a drag: past
    // DRAG_PX the chip follows the pointer and the others make room; less than that is a tap, which opens the field.
    const typingIn = which => typeof document !== 'undefined' && document.activeElement === inputs.current[which];

    function press(chip, event) {
        setTip(null);
        if (busy || !chip.point || event.button !== 0 || drag.current) return;     // one pointer at a time
        if (event.target.closest('button') || typingIn(chip.which)) return;
        const d = { pointerId: event.pointerId, key: chip.key, from: chip.index, x0: event.clientX, y0: event.clientY, moved: false };
        drag.current = d;
        // the handle on a line of the list: it lifts at once, no hold
        if (event.target.closest('.rp-grip')) {
            const el = chipEls.current.get(d.key);
            if (!el) { drag.current = null; return; }
            event.preventDefault();
            d.moved = true;
            el.setPointerCapture?.(d.pointerId);
            navigator.vibrate?.(8);
            begin(d, el);
            return;
        }
        // a finger holds the chip a moment first (a quick tap opens it); then it lifts and follows the finger
        if (event.pointerType !== 'mouse') {
            d.hold = setTimeout(() => {
                const el = chipEls.current.get(d.key);
                if (drag.current !== d || !el) return;
                d.moved = true;
                el.setPointerCapture?.(d.pointerId);
                navigator.vibrate?.(8);
                begin(d, el);
            }, HOLD_MS);
        }
    }

    function begin(d, el) {
        const active = document.activeElement;
        if (active && strip.current?.contains(active)) active.blur();
        strip.current?.setAttribute('data-sorting', '');           // the chips keep their widths from here on
        // along the row, or down the list (unfolded): left/right are then top/bottom
        d.vertical = listed;
        d.slots = chips.map(c => {
            const r = chipEls.current.get(c.key).getBoundingClientRect();
            return d.vertical ? { key: c.key, left: r.top, right: r.bottom, mid: r.top + r.height / 2 }
                : { key: c.key, left: r.left, right: r.right, mid: r.left + r.width / 2 };
        });
        const me = d.slots[d.from];
        d.width = me.right - me.left;
        d.gap = parseFloat(d.vertical ? getComputedStyle(strip.current).rowGap : getComputedStyle(strip.current).columnGap) || 0;
        d.minDx = d.slots[0].left - me.left;
        d.maxDx = d.slots[d.slots.length - 1].right - me.right;
        d.to = d.from;
        el.style.transition = 'box-shadow 150ms ease, background-color 150ms ease';
        setTyping(null);
        setSorting(d.key);
    }

    function slide(event) {
        const d = drag.current;
        if (!d || event.pointerId !== d.pointerId) return;
        const el = chipEls.current.get(d.key);
        if (!el) { clearTimeout(d.hold); drag.current = null; return; }
        const far = Math.hypot(event.clientX - d.x0, event.clientY - d.y0);
        if (d.hold && !d.moved) {
            // moved before it was held long enough: not a drag
            if (far > HOLD_SLOP_PX) { clearTimeout(d.hold); drag.current = null; }
            return;
        }
        if (!d.moved) {
            if (far < DRAG_PX) return;
            d.moved = true;
            el.setPointerCapture(event.pointerId);
            begin(d, el);
        }
        const dx = d.vertical ? event.clientY - d.y0 : event.clientX - d.x0;
        const axis = d.vertical ? 'translateY' : 'translateX';
        const kept = Math.min(d.maxDx, Math.max(d.minDx, dx));
        el.style.transform = `${axis}(${kept + rubber(dx - kept, d.width)}px)`;
        // it goes before a chip on its left once its left edge passes that chip's middle, after one on its right likewise
        const left = d.slots[d.from].left + kept, right = left + d.width;
        const to = d.from - d.slots.filter((s, i) => i < d.from && left < s.mid).length
            + d.slots.filter((s, i) => i > d.from && right > s.mid).length;
        if (to === d.to) return;
        d.to = to;
        const step = d.width + d.gap;
        d.slots.forEach((s, i) => {
            if (i === d.from) return;
            const shift = d.from < to && i > d.from && i <= to ? -step : to < d.from && i >= to && i < d.from ? step : 0;
            const other = chipEls.current.get(s.key);
            if (other) other.style.transform = shift ? `${axis}(${shift}px)` : '';
        });
    }

    function drop(event, cancelled) {
        const d = drag.current;
        if (!d || event.pointerId !== d.pointerId) return;
        drag.current = null;
        clearTimeout(d.hold);
        if (!d.moved) return;
        clickGuard.current = true;                  // the click that ends a drag does not open the field
        setTimeout(() => { clickGuard.current = false; }, 0);
        flip.current = { rects: new Map([...chipEls.current].map(([key, el]) => { const r = el.getBoundingClientRect(); return [key, { x: r.left, y: r.top }]; })), landed: d.key };
        strip.current?.removeAttribute('data-sorting');
        setSorting(null);
        const to = cancelled ? d.from : d.to;
        if (to !== d.from) onMove(d.from, to);
    }

    function tap(chip, event) {
        if (clickGuard.current) { clickGuard.current = false; return; }
        if (busy || event.target.closest('button')) return;
        // a phone: a set point opens to be edited at once (the keyboard, focused here in the tap so iOS brings it up; the
        // page says over the map that its pin can be dragged instead). An empty one opens without the keyboard and waits
        // for the map (its field takes no taps until then, global.css). In the list a tap types in the line at once
        if (mobile && !listed && mobileField !== chip.which) {
            onArm(chip.which);
            if (chip.point) inputs.current[chip.which]?.focus();
            return;
        }
        if (!typingIn(chip.which)) inputs.current[chip.which]?.focus();
    }

    // The full name over a chip too narrow to show it (a mouse only: a tap opens the chip instead)
    function hover(chip, event) {
        if (event.pointerType !== 'mouse' || drag.current?.moved || typingIn(chip.which)) return;
        const el = chipEls.current.get(chip.key), input = inputs.current[chip.which];
        // its name if the chip is too narrow to show it, and on any set point (with another to swap with) that it can be
        // dragged: the points change places along the row, the start and the destination too
        const movable = !!chip.point && chips.filter(c => c.point).length > 1;
        if (!(el && el.clientWidth <= NARROW_PX) && !(input && clipped(input)) && !movable) return;
        setTip({ key: chip.key, instant: event.timeStamp - tipSeen.current < 500, at: event.timeStamp });
    }

    function unhover(event) {
        if (tip && (tip.instant || event.timeStamp - tip.at > TIP_DELAY_MS)) tipSeen.current = event.timeStamp;
        setTip(null);
    }

    // A phone: a round button with only its mark says its name while a finger rests on it, as iOS's toolbar buttons do (let
    // go after that, it does nothing: holding it was asking what it is)
    const [named, setNamed] = useState(null);      // {name, y, left | right}: the name shown under the button held
    const naming = useRef({ timer: 0, shown: false });
    useEffect(() => () => clearTimeout(naming.current.timer), []);
    const letGo = () => { clearTimeout(naming.current.timer); setNamed(null); };
    const nameOnHold = name => (!mobile ? {} : {
        onPointerDown: e => {
            if (e.pointerType === 'mouse') return;
            const el = e.currentTarget, hold = naming.current;
            clearTimeout(hold.timer);
            hold.shown = false;
            hold.timer = setTimeout(() => {
                const r = el.getBoundingClientRect(), W = window.innerWidth;
                hold.shown = true;
                setNamed(r.left + r.width / 2 > W / 2 ? { name, y: r.bottom + 8, right: W - r.right } : { name, y: r.bottom + 8, left: r.left });
            }, NAME_HOLD_MS);
        },
        onPointerUp: letGo, onPointerCancel: letGo,
        onContextMenu: e => e.preventDefault(),
    });
    // the press that only showed the name
    const onlyNamed = () => { const was = naming.current.shown; naming.current.shown = false; return was; };

    const typingName = typing ? fieldInfo(typing.which).name.toLowerCase() : '';
    return (
        <form className="route-picker" aria-label={loop ? 'Start, stops and loop length' : 'Start, stops and destination'}
            data-sheet-clear={mobile || undefined} data-editing={(mobile && !!mobileField) || undefined} data-list={listed || undefined}
            onSubmit={e => e.preventDefault()}>
            <span id={hintId} hidden>Drag a point, or press Alt and an arrow key in its field, to change the order.</span>
            <div className="rp-strip" ref={strip} data-sorting={sorting ? '' : undefined}>
                {chips.map(chip => {
                    const { which, point, key } = chip;
                    const { name, placeholder, short } = fieldInfo(which);
                    const own = typing?.which === which;
                    const stop = viaIndex(which) >= 0;
                    const clearable = stop || (own ? typing.text : point);
                    const hereOffered = !point && !(own && typing.text) && !busy && !chips.some(c => c.which !== which && c.point?.here);
                    return (
                        <div key={key} ref={el => { if (el) chipEls.current.set(key, el); else chipEls.current.delete(key); }}
                            className="rp-chip" data-kind={stop ? 'via' : which} data-armed={armed === which || undefined}
                            data-editing={(mobile && mobileField === which) || undefined}
                            data-wanted={(wanted === which && !point) || undefined}
                            data-filled={point ? '' : undefined} data-open={(which === 'destination' && !point) || undefined}
                            data-dragging={sorting === key || undefined}
                            onPointerDown={e => press(chip, e)} onPointerMove={slide} onPointerUp={e => drop(e, false)}
                            onPointerCancel={e => drop(e, true)} onLostPointerCapture={e => drop(e, false)}
                            onMouseDown={e => { if (point && !busy && !typingIn(which) && !e.target.closest('button')) e.preventDefault(); }}
                            onClick={e => tap(chip, e)} onPointerEnter={e => hover(chip, e)} onPointerLeave={unhover}>
                            <div className="rp-in">
                                <Badge which={which} point={point} />
                                <input ref={el => { inputs.current[which] = el; }} type="text" autoComplete="off" maxLength={100} disabled={busy}
                                    aria-label={name} aria-describedby={point && !mobile ? hintId : undefined}
                                    placeholder={!mobile ? placeholder : mobileField === which ? (stop ? short : `Set ${which === 'origin' ? 'start' : 'destination'}`) : listed ? placeholder : name}
                                    value={own ? typing.text : pointLabel(point)}
                                    onFocus={e => { setTip(null); onArm(which); onFieldFocus?.(true); e.target.select(); }}
                                    onChange={e => setTyping({ which, text: e.target.value })}
                                    onBlur={e => {
                                        setTyping(current => (current?.which === which ? null : current));
                                        // on a phone the chip closes once the focus leaves the row (the keyboard put away)
                                        if (mobile && !e.currentTarget.form?.contains(e.relatedTarget)) {
                                            onFieldFocus?.(false);
                                            if (mobileField === which) onFieldDone?.();
                                        }
                                    }}
                                    onKeyDown={e => keys(which, e)} />
                                {listed && point && !own && chips.length > 1 && (
                                    <span className="rp-grip" aria-hidden="true" title="Drag to change the order"><Icon name="grip" size={20} /></span>
                                )}
                                {hereOffered && (
                                    <button type="button" className="rp-here" title="Use my location" aria-label={`Use my location as the ${name.toLowerCase()}`}
                                        data-locating={locating === which || undefined}
                                        onMouseDown={e => e.preventDefault()} onClick={() => { setTyping(null); inputs.current[which]?.blur(); onHere(which); }}>
                                        <Icon name="locate" size={15} />
                                    </button>
                                )}
                                {which === 'destination' && !point && !(own && typing.text) && !busy && draft.origin && (
                                    <button type="button" className="rp-same" title="End where the ride starts: a round trip" aria-label="Same as start"
                                        onMouseDown={e => e.preventDefault()} {...nameOnHold('Same as start')}
                                        onClick={() => { if (onlyNamed()) return; setTyping(null); onBackToStart(); }}>
                                        <Icon name="loop" size={mobile ? 18 : 14} /><span>Same as start</span>
                                    </button>
                                )}
                                {clearable && !busy && (
                                    <button type="button" className="rp-x" aria-label={stop ? `Remove ${name.toLowerCase()}` : `Clear the ${name.toLowerCase()}`}
                                        title={stop ? 'Remove this stop' : `Clear the ${name.toLowerCase()}`} onMouseDown={e => e.preventDefault()}
                                        onClick={() => {
                                            setTyping(null);
                                            setTip(null);
                                            if (stop) onRemoveStop(viaIndex(which));
                                            else { const typed = typingIn(which); onSet(which, null); if (!mobile || typed) inputs.current[which]?.focus(); }
                                        }}>×</button>
                                )}
                            </div>
                            {tip?.key === key && !sorting && (
                                <span className="rp-tip" aria-hidden="true" data-instant={tip.instant || undefined}>
                                    <b>{name}</b>{point ? pointLabel(point) : placeholder}
                                    {point && chips.length > 1 && <small>Drag to change the order</small>}
                                </span>
                            )}
                        </div>
                    );
                })}
                {loop && (
                    <div className="rp-chip rp-back" data-length={lengthShown || undefined}
                        onClick={mobile && !busy && !listed ? () => { setTip(null); onEndElsewhere(); requestAnimationFrame(() => onArm('destination')); } : undefined}
                        ref={el => { if (el) chipEls.current.set('back', el); else chipEls.current.delete('back'); }}
                        onPointerEnter={e => {
                            const el = e.currentTarget;
                            if (e.pointerType === 'mouse' && el.clientWidth <= NARROW_PX) setTip({ key: 'back', instant: e.timeStamp - tipSeen.current < 500, at: e.timeStamp });
                        }}
                        onPointerLeave={unhover}>
                        <div className="rp-in">
                            <span className="rp-badge back"><Icon name="loop" size={14} /></span>
                            <span className="rp-back-label">Back to start{lengthShown && <b> · {draft.loop.km} km</b>}</span>
                            {!busy && (
                                <button type="button" className="rp-x" aria-label="End somewhere else" title="End somewhere else"
                                    onClick={() => { setTip(null); onEndElsewhere(); requestAnimationFrame(() => inputs.current.destination?.focus()); }}>×</button>
                            )}
                        </div>
                        {tip?.key === 'back' && (
                            <span className="rp-tip" aria-hidden="true" data-instant={tip.instant || undefined}><b>Round trip</b>Back to start{lengthShown && ` · ${draft.loop.km} km`}</span>
                        )}
                    </div>
                )}
                {!mobile && draft.via.length < MAX_VIA && (
                    <button type="button" className="rp-add" disabled={busy} onClick={onAddStop}
                        title={loop ? 'Go through a place before coming back: the stops set the length' : 'Ride through another place on the way'}>
                        <Icon name="plus" size={14} /><span>Stop</span>
                    </button>
                )}
                {mobile && !mobileField && !listed && (<>
                    <button type="button" className="rp-add" aria-label="Add a place to pass" onClick={onAddStop}
                        disabled={busy || draft.via.filter(Boolean).length >= MAX_VIA}><Icon name="plus" size={20} /></button>
                    <button type="button" className="rp-unfold" aria-label="Show the points as a list" aria-expanded="false"
                        onClick={() => { setTip(null); setUnfolded(true); }}><Icon name="chevronDown" size={20} /></button>
                </>)}
            </div>
            {listed && (
                <div className="rp-list-foot">
                    <button type="button" className="rp-foot-add" onClick={onAddStop} disabled={busy || draft.via.filter(Boolean).length >= MAX_VIA}>
                        <Icon name="plus" size={20} /><span>Add a place to pass</span>
                    </button>
                    {(draft.origin || draft.destination || draft.via.some(Boolean) || loop) && (
                        <button type="button" className="rp-foot-clear" onClick={onClearAll} disabled={busy}>Clear</button>
                    )}
                    <button type="button" className="rp-fold" aria-label="Fold the list into one row" aria-expanded="true"
                        onClick={() => { inputs.current[mobileField]?.blur(); setUnfolded(false); }}><Icon name="chevronDown" size={20} /></button>
                </div>
            )}
            {typing && (places.length > 0 || note) && (
                <ul className="rp-list" role="listbox" aria-label={`Places for the ${typingName}`}>
                    {places.map((place, i) => (
                        <li key={`${place.lat},${place.lon},${place.name}`} role="option" aria-selected={i === active}>
                            {/* mousedown must not blur the field, or the list would close before the click */}
                            <button type="button" className={i === active ? 'on' : ''} onMouseDown={e => e.preventDefault()}
                                onClick={() => choose(typing.which, place)} onMouseEnter={() => setActive(i)}>
                                <span>{place.name}</span>
                                {place.detail && <small>{place.detail}</small>}
                            </button>
                        </li>
                    ))}
                    {note && <li className="rp-note" role="status">{note}</li>}
                    {places.length > 0 && <li className="rp-note">{placeSource === 'tomtom' ? 'Search by TomTom' : 'Search by Google Maps'}</li>}
                </ul>
            )}
            {canCancel && (
                <div className="rp-actions">
                    <button type="button" className="rp-cancel" onClick={() => { setTyping(null); onCancel(); }}>Cancel</button>
                </div>
            )}
            {named && createPortal(
                <span className="press-name" role="tooltip" data-side={named.right !== undefined ? 'right' : 'left'}
                    style={{ top: named.y, left: named.left, right: named.right }}>{named.name}</span>, document.body)}
        </form>
    );
}
