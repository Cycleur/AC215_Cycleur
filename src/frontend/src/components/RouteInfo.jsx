'use client';
// The card that floats above a route line: its name, length and match. Hovering a line shows it; clicking pins it.
// On a pinned card, a round button flows out of its right end like a drop of liquid (the shapes sit under an SVG "goo"
// filter that blurs them and sharpens the alpha again, so they merge while close and pull apart as it moves): a check
// that chooses this route (the conversation follows it, the other routes fade). It flows out by itself once the card is up.
import { useEffect, useRef, useState } from 'react';
import { Icon } from './icons';
import { ROUTE_LABELS } from './palette';
import { useRouteColours } from './routeColours';

const EXIT_MS = 200;
const DROP_MS = 240;          // after the card has sprung out, the check flows out of it

// show: whether the card should be visible; point: {x, y} pixels of the anchor on the line (kept while it leaves);
// pinned: clicked (the actions are available); delay: ms before it appears (lets the routes grow first).
// label: the route's name, when it is not the planner's (a changed ride: "Original", "Small change", ...)
// actionLabel: what the check does, when it is not choosing the route (on an earlier version: use that version again)
// detour: show how much longer than the base it is (not for a loop of a length, whose plain loop is not shown)
export default function RouteInfo({ route, label, show, point, pinned, chosen, delay = 0, actionLabel, onChoose, detour = true }) {
    const [mounted, setMounted] = useState(show);
    const [open, setOpen] = useState(false);            // the check is out (a moment after the card is pinned)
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
