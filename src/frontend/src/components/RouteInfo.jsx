'use client';
// The card that floats above a route line with its name, length and match. Hovering a line shows it; clicking pins it.
// A pinned card grows a round check button that chooses the route. Both sit under an SVG "goo" filter, so the button
// seems to flow out of the card like a drop of liquid.
import { useEffect, useRef, useState } from 'react';
import { Icon } from './icons';
import { ROUTE_LABELS } from './palette';
import { useRouteColours } from './routeColours';

const EXIT_MS = 200;
const DROP_MS = 240;          // the check flows out this long after the card springs out

// point: {x, y} of the anchor on the line, kept while the card leaves. delay: ms before it appears, so the routes grow
// first. label: a name other than the planner's, such as "Original" on a changed ride. actionLabel: what the check does
// when it is not choosing the route. detour: show the extra length over the base; off for loops, whose base is hidden.
export default function RouteInfo({ route, label, show, point, pinned, chosen, delay = 0, actionLabel, onChoose, detour = true }) {
    const [mounted, setMounted] = useState(show);
    const [open, setOpen] = useState(false);            // the check is out, shortly after the card is pinned
    const colours = useRouteColours().ui;
    const last = useRef(point);
    if (point) last.current = point;

    useEffect(() => {
        if (show) { setMounted(true); return undefined; }
        setOpen(false);
        const t = setTimeout(() => setMounted(false), EXIT_MS);
        return () => clearTimeout(t);
    }, [show]);
    useEffect(() => {
        if (!pinned) { setOpen(false); return undefined; }
        const t = setTimeout(() => setOpen(true), delay + DROP_MS);
        return () => clearTimeout(t);
    }, [pinned, delay]);

    if (!mounted || !last.current) return null;
    const { x, y } = last.current;
    const name = label || ROUTE_LABELS[route.kind];
    const cls = ['route-info', show ? 'in' : 'out', pinned && 'pinned', open && 'open'].filter(Boolean).join(' ');

    return (
        <div className={cls} style={{ transform: `translate(${x}px, ${y}px)`, '--c': colours[route.kind], '--delay': `${delay}ms` }}>
            <span className="ri-anchor" aria-hidden="true" />
            <div className="ri-pop">
                <div className="ri-body">
                    <div className="ri-shadow" aria-hidden="true">
                        <div className="ri-goo">
                            <span className="ri-blob ri-pill" />
                            <span className="ri-blob ri-dot one" />
                        </div>
                    </div>
                    <span className="ri-label">
                        <i className="ri-swatch" />
                        <strong>{name}</strong>
                        <span className="ri-meta">{(route.distance_m / 1000).toFixed(1)} km{detour && route.kind !== 'shortest' && ` · ${route.detour < 0 ? '−' : '+'}${Math.abs(Math.round(route.detour * 100))}%`} · {Math.round(route.match * 100)}%</span>
                        {chosen && <span className="ri-state chosen" title="Chosen"><Icon name="check" size={14} /></span>}
                    </span>
                    {pinned && (
                        <button type="button" className={chosen ? 'ri-action one on' : 'ri-action one'}
                            aria-pressed={chosen} aria-label={actionLabel || (chosen ? `Stop following the ${name} route` : `Choose the ${name} route`)}
                            title={actionLabel}
                            onClick={onChoose}>
                            <Icon name="check" size={17} />
                        </button>
                    )}
                </div>
            </div>
        </div>
    );
}
