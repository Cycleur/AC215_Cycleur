'use client';
// A bottom sheet for the phone, modelled on the model picker in Claude's app. It floats 10px inside the screen edges and
// is never full screen; the choices sit in white rounded cards (PhoneGroup) of rows (PhoneRow).
// It closes with X, a tap on the dimmed backdrop, Escape, or a drag down. A drag let go early springs back.
import { useCallback, useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { Icon } from './icons';

const LEAVE_MS = 280;           // must match .phone-sheet[data-leaving] in the CSS
const DISMISS_PX = 90;          // a drag this far down closes the sheet; so does a flick

// onBack shows ‹ instead of X, for a page further in. trigger is a ref to the opening button, which gets focus back.
// children may be a function that receives close(), so a choice can dismiss the sheet the same way X does.
export default function PhoneSheet({ title, onClose, onBack = null, trigger = null, children }) {
    const [leaving, setLeaving] = useState(false);
    const [viewport, setViewport] = useState({ height: 0, top: 0 });
    const panel = useRef(null);
    const done = useRef(onClose);
    useEffect(() => { done.current = onClose; });

    const leave = useCallback(() => setLeaving(true), []);
    // Unmount once the exit animation has finished
    useEffect(() => {
        if (!leaving) return undefined;
        const quick = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
        const timer = setTimeout(() => done.current(), quick ? 0 : LEAVE_MS);
        return () => clearTimeout(timer);
    }, [leaving]);

    useEffect(() => {
        const vv = window.visualViewport;
        const measure = () => setViewport({ height: vv?.height || window.innerHeight, top: vv?.offsetTop || 0 });
        measure();
        panel.current.focus({ preventScroll: true });
        const key = e => {
            if (e.key === 'Escape') { e.preventDefault(); leave(); }
            if (e.key !== 'Tab') return;
            const buttons = [...panel.current.querySelectorAll('button:not(:disabled)')];
            const first = buttons[0], last = buttons.at(-1);
            if (e.shiftKey && (document.activeElement === first || document.activeElement === panel.current)) { e.preventDefault(); last.focus(); }
            else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
        };
        document.addEventListener('keydown', key);
        vv?.addEventListener('resize', measure); vv?.addEventListener('scroll', measure);
        window.addEventListener('resize', measure);
        const back = trigger?.current;
        return () => {
            document.removeEventListener('keydown', key);
            vv?.removeEventListener('resize', measure); vv?.removeEventListener('scroll', measure);
            window.removeEventListener('resize', measure);
            back?.focus?.({ preventScroll: true });
        };
    }, [leave, trigger]);

    // A drag down follows the finger. On release the sheet closes if dragged far enough or flicked, else springs back.
    useEffect(() => {
        const el = panel.current;
        let g = null;
        const start = e => {
            if (e.touches.length !== 1) return;
            const list = el.querySelector('.phone-sheet-body');
            const fromTop = e.target.closest('.phone-sheet-head') || !list || list.scrollTop <= 0;
            g = fromTop ? { y: e.touches[0].clientY, last: e.touches[0].clientY, at: performance.now(), v: 0, active: false } : null;
        };
        const move = e => {
            if (!g) return;
            const y = e.touches[0].clientY, dy = y - g.y;
            if (!g.active) {
                if (dy < -4) { g = null; return; }           // upwards: the list scrolls
                if (dy < 6) return;
                g.active = true;
                el.style.transition = 'none';
            }
            e.preventDefault();
            const now = performance.now();
            g.v = 0.8 * (y - g.last) / Math.max(now - g.at, 1) + 0.2 * g.v;
            g.last = y; g.at = now;
            el.style.transform = `translateY(${Math.max(dy, 0)}px)`;
        };
        const end = () => {
            const was = g;
            g = null;
            if (!was?.active) return;
            const dy = was.last - was.y, v = performance.now() - was.at > 90 ? 0 : was.v;
            el.style.transition = '';
            // from where the finger let go, slide out or back up
            el.style.transform = dy > DISMISS_PX || v > 0.5 ? 'translateY(calc(100% + 24px))' : '';
            if (el.style.transform) leave();
        };
        el.addEventListener('touchstart', start, { passive: true });
        el.addEventListener('touchmove', move, { passive: false });
        el.addEventListener('touchend', end);
        el.addEventListener('touchcancel', end);
        return () => {
            el.removeEventListener('touchstart', start); el.removeEventListener('touchmove', move);
            el.removeEventListener('touchend', end); el.removeEventListener('touchcancel', end);
        };
    }, [leave]);

    return createPortal(
        <div className="phone-sheet-backdrop" data-leaving={leaving || undefined} style={{ top: viewport.top, height: viewport.height || '100dvh' }}
            onPointerDown={e => { if (e.target === e.currentTarget) leave(); }}>
            <section ref={panel} className="phone-sheet" data-leaving={leaving || undefined} role="dialog" aria-modal="true" aria-label={title} tabIndex={-1}>
                <header className="phone-sheet-head">
                    <i className="phone-sheet-grip" aria-hidden="true" />
                    {onBack
                        ? <button type="button" className="phone-sheet-x" aria-label="Back" onClick={onBack}><Icon name="chevronLeft" size={20} /></button>
                        : <button type="button" className="phone-sheet-x" aria-label="Close" onClick={leave}><Icon name="close" size={18} /></button>}
                    <h2>{title}</h2>
                </header>
                <div className="phone-sheet-body" key={title}>{typeof children === 'function' ? children(leave) : children}</div>
            </section>
        </div>, document.body,
    );
}

// A white rounded card of rows, with an optional note below
export function PhoneGroup({ label, note, children }) {
    return (
        <div className="phone-group" role={label ? 'group' : undefined} aria-label={label}>
            <div className="phone-card">{children}</div>
            {note && <p className="phone-note">{note}</p>}
        </div>
    );
}

// A row with a name and hint. On the right it shows a check, a value with › for a page further in, or `end`, such as
// a switch.
export function PhoneRow({ name, hint, checked, value, end, onClick, role, disabled }) {
    const inner = (
        <>
            <span className="phone-row-text"><b>{name}</b>{hint && <small>{hint}</small>}</span>
            {value != null && <span className="phone-row-value">{value}</span>}
            {value != null && <Icon name="chevron" size={16} />}
            {checked && <Icon name="check" size={20} />}
            {end}
        </>
    );
    if (!onClick) return <div className="phone-row">{inner}</div>;
    return (
        <button type="button" className="phone-row" role={role} aria-checked={role ? !!checked : undefined} onClick={onClick} disabled={disabled}>
            {inner}
        </button>
    );
}
