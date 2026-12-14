'use client';
// The top right of the map: four menus in a row, like a map app's toolbar. The areas we cover (the map flies to the one
// picked); the map style (Satellite, Map, Plain); the layers drawn over the map, each with a switch and, while it is on,
// what its colours mean; and the heatmap of how well each place matches the ride. One menu is open at a time, under the
// row, with a small notch pointing at its button.
import { useEffect, useRef, useState } from 'react';
import { Icon, Spinner } from './icons';
import { Rows } from './MapCorner';
import { NO_SCORE, ROUTE_KINDS, ROUTE_LABELS, ROUTE_LINES, SCHEMES, makeScale } from './palette';
import { Toggle } from './SettingsDialog';
import { TRAFFIC_COLORS, TRAFFIC_LABELS } from '@/lib/traffic.mjs';
import { statesToCome } from '@/lib/areas.mjs';

export const BASEMAPS = [
    ['satellite', 'Satellite', 'Aerial photos'],
    ['street', 'Map', 'Streets, parks and water'],
    ['plain', 'Plain', 'Light grey, so the routes stand out'],
];
const SCHEME_IDS = [['aurora', SCHEMES.aurora.name], ['viridis', SCHEMES.viridis.name], ['custom', 'Custom']];
const WIDTHS = { areas: 240, style: 248, layers: 336, heat: 300 };

function MapStyle({ basemap, onPick }) {
    return (
        <ul className="mb-options" role="listbox" aria-label="Map style">
            {BASEMAPS.map(([id, name, hint]) => (
                <li key={id}>
                    <button type="button" role="option" aria-selected={basemap === id} className={basemap === id ? 'on' : ''} onClick={() => onPick(id)}>
                        <span><b>{name}</b><small>{hint}</small></span>
                        {basemap === id && <Icon name="check" size={16} />}
                    </button>
                </li>
            ))}
        </ul>
    );
}

// The areas we cover, by name; the one the middle of the map is in has a check mark. Under them, every other state, locked:
// pressed, one says it is still being built.
function Areas({ areas, here, onPick }) {
    const [asked, setAsked] = useState(null);       // the locked state last pressed
    if (!areas.length) return <p className="mb-empty"><Spinner />Loading the areas we cover…</p>;
    const sorted = [...areas].sort((a, b) => (a.name || a.region_id).localeCompare(b.name || b.region_id));
    const toCome = statesToCome(areas);
    return (
        <>
            <ul className="mb-options" role="listbox" aria-label="Areas we cover">
                {sorted.map(area => (
                    <li key={area.region_id}>
                        <button type="button" role="option" aria-selected={here === area.region_id} className={here === area.region_id ? 'on' : ''}
                            onClick={() => onPick(area)}>
                            <span><b>{area.name || area.region_id}</b></span>
                            {here === area.region_id && <Icon name="check" size={16} />}
                        </button>
                    </li>
                ))}
            </ul>
            {toCome.length > 0 && (
                <section className="mb-soon" aria-label="Coming soon">
                    <h3>Coming soon</h3>
                    <ul className="mb-options">
                        {toCome.map(([code, name]) => (
                            <li key={code}>
                                <button type="button" className="locked" aria-disabled="true" data-asked={asked === code || undefined}
                                    onClick={() => setAsked(code)}>
                                    <span><b>{name}</b>{asked === code && <small role="status">Still in development: coming soon</small>}</span>
                                    <Icon name="lock" size={15} />
                                </button>
                            </li>
                        ))}
                    </ul>
                </section>
            )}
        </>
    );
}

// One row of the Layers menu: a switch, and while it is on, a line about it and its legend
function Layer({ icon, name, about, note, on, onChange, disabled, children }) {
    return (
        <section className={on ? 'mb-layer' : 'mb-layer off'}>
            <header>
                <Icon name={icon} size={18} />
                <h3>{name}</h3>
                <Toggle checked={on} onChange={onChange} label={name} disabled={disabled} />
            </header>
            {note && <p className="mb-layer-note">{note}</p>}
            {on && (about || children) && (
                <div className="mb-layer-body">
                    {about && <p>{about}</p>}
                    {children}
                </div>
            )}
        </section>
    );
}

function Layers({ layers, onLayer, routeColours, basemap, gradient }) {
    const tone = basemap === 'satellite' ? 'dark' : 'light';
    const lines = routeColours?.[tone] || ROUTE_LINES[tone];
    const routes = ROUTE_KINDS.map(kind => ['route', ROUTE_LABELS[kind], lines[kind], tone === 'dark' ? routeColours?.edges?.[kind] : null, kind === 'shortest']);
    const set = key => value => onLayer(key, value);
    return (
        <div className="mb-layers">
            <Layer icon="route" name="Routes" about="The selected route is coloured from its weakest stretch to its best. Tap a route for its card."
                on={layers.routes} onChange={set('routes')}>
                <div className="lg-scale"><i style={{ background: gradient }} /><span>Weakest stretch</span><span>Best stretch</span></div>
                <Rows short rows={routes} />
            </Layer>
            <Layer icon="pin" name="Start and destination" about="Always shown while you choose them." on={layers.points} onChange={set('points')}>
                <Rows short rows={[['pin', 'Start', ROUTE_LINES.light.shortest], ['pin', 'Destination', ROUTE_LINES.light.preferred]]} />
            </Layer>
            <Layer icon="camera" name="Street photos" on={layers.photos} onChange={set('photos')}
                about="Photos of the best places along a route you tap. Open one to walk along the street." />
            <Layer icon="labels" name="Place names" about="Towns, streets and water, written on the map." on={layers.labels} onChange={set('labels')} />
            <Layer icon="outline" name="Area we cover" on={layers.areas} onChange={set('areas')}>
                <Rows short rows={[['outline', 'Rides are planned inside this outline']]} />
            </Layer>
            <Layer icon="traffic" name="Traffic" about="On the chosen route, once the advisor checks it." on={layers.traffic} onChange={set('traffic')}>
                <Rows short rows={Object.keys(TRAFFIC_LABELS).map(status => ['route', TRAFFIC_LABELS[status], TRAFFIC_COLORS[status]])} />
            </Layer>
        </div>
    );
}

function Heatmaps({ heat, scheme, setScheme }) {
    const gradientOf = id => makeScale({ id, custom: scheme.custom }).gradient;
    return (
        <div className="mb-layers">
            <Layer icon="hex" name="Match heatmap" on={heat.on} onChange={heat.onChange} disabled={!heat.available}
                about="How well each place along the ride matches what you asked for."
                note={heat.available ? null : heat.on ? 'Shown while the places along your ride are scored.' : 'Plan a ride to see it: the places along it are scored first.'}>
                <div className="lg-scale"><i style={{ background: gradientOf(scheme.id) }} /><span>Poor match</span><span>Good match</span></div>
                <Rows short rows={[['area', 'No score yet', NO_SCORE]]} />
            </Layer>
            <section className="mb-schemes">
                <h3>Colours</h3>
                <div role="radiogroup" aria-label="Heatmap colours">
                    {SCHEME_IDS.map(([id, name]) => (
                        <button key={id} type="button" role="radio" aria-checked={scheme.id === id} className={scheme.id === id ? 'on' : ''}
                            onClick={() => setScheme(current => ({ ...current, id }))}>
                            <span className="mb-radio" aria-hidden="true" /><span>{name}</span><i style={{ background: gradientOf(id) }} aria-hidden="true" />
                        </button>
                    ))}
                </div>
                <p className="mb-note">Custom colours are chosen in Settings › Appearance.</p>
            </section>
        </div>
    );
}

// heat: {on, available, onChange}: the heatmap can be switched once a ride is planned and its places are scored.
// areas: the areas we cover ({region_id, name, bbox}); onArea(area): one was picked; whereNow(): the region_id of the area
// the middle of the map is in, or null.
export default function MapBar({ basemap, setBasemap, layers, onLayer, heat, scheme, setScheme, routeColours, areas = [], onArea, whereNow, mobile = false }) {
    const [open, setOpen] = useState(null);         // {id, width, right, notch, here}: the open menu, where it sits and where its notch points
    const bar = useRef(null);
    const close = () => setOpen(null);
    useEffect(() => {
        if (!open) return undefined;
        const away = e => { if (!bar.current?.contains(e.target)) setOpen(null); };
        const key = e => {
            if (e.key !== 'Escape') return;
            setOpen(null);
            bar.current?.querySelector(`[aria-controls="mb-${open.id}"]`)?.focus();
        };
        document.addEventListener('pointerdown', away);
        document.addEventListener('keydown', key);
        return () => { document.removeEventListener('pointerdown', away); document.removeEventListener('keydown', key); };
    }, [open]);

    // Under its own button, its right edge lined up with the button's, moved back inside the window if it would leave it
    function toggle(id, e) {
        const button = e.currentTarget.getBoundingClientRect(), row = bar.current.getBoundingClientRect();
        const width = Math.min(WIDTHS[id], window.innerWidth - 24);
        const right = Math.max(row.right - window.innerWidth + 12, Math.min(row.right - button.right, row.right - width - 12));
        const notch = row.right - right - (button.left + button.width / 2);
        // As tall as the window allows, ending above the message box where the two would meet (wide screens)
        const top = row.bottom + 12, panelRight = row.right - right, panelLeft = panelRight - width;
        let limit = window.innerHeight - 16;
        const dock = bar.current.closest('.map-area')?.querySelector('.dock')?.getBoundingClientRect();
        if (dock?.width && dock.top > top && dock.right > panelLeft && dock.left < panelRight) limit = Math.min(limit, dock.top - 12);
        const here = id === 'areas' ? whereNow?.() ?? null : null;
        setOpen(current => (current?.id === id ? null : { id, width, right, notch, here, maxHeight: Math.max(160, limit - top) }));
    }
    const styleName = BASEMAPS.find(([id]) => id === basemap)?.[1] || 'Map';
    const menus = [
        ['areas', 'city', 'Areas', 'Areas we cover'],
        ['style', 'map', styleName, 'Map style'],
        ['layers', 'layers', 'Layers', 'Layers'],
        ['heat', 'hex', 'Heatmaps', 'Heatmaps'],
    ];
    // a phone has none of these: its map style and heatmap are in the layers sheet (MapOptions)
    if (mobile) return null;
    return (
        <div className="map-bar" ref={bar}>
            {menus.map(([id, icon, label, name]) => (
                <button key={id} type="button" className={`ctl-button mb-button mb-${id}-button${open?.id === id ? ' on' : ''}`}
                    aria-expanded={open?.id === id} aria-controls={`mb-${id}`} aria-haspopup="dialog" aria-label={id === 'style' ? `Map style: ${label}` : name}
                    onClick={e => toggle(id, e)}>
                    <Icon name={icon} size={17} /><span className="mb-label">{label}</span><span className="mb-chevron"><Icon name="chevronDown" size={14} /></span>
                </button>
            ))}
            {open && (
                <div id={`mb-${open.id}`} className={`mb-panel mb-${open.id}`} role="dialog" aria-label={menus.find(([id]) => id === open.id)[3]}
                    style={{ width: open.width, right: open.right, maxHeight: open.maxHeight, '--notch': `${open.notch}px` }}>
                    <div className="mb-scroll">
                        {open.id === 'areas' && <Areas areas={areas} here={open.here} onPick={area => { onArea?.(area); close(); }} />}
                        {open.id === 'style' && <MapStyle basemap={basemap} onPick={id => { setBasemap(id); close(); }} />}
                        {open.id === 'layers' && <Layers layers={layers} onLayer={onLayer} routeColours={routeColours} basemap={basemap} gradient={makeScale(scheme).gradient} />}
                        {open.id === 'heat' && <Heatmaps heat={heat} scheme={scheme} setScheme={setScheme} />}
                    </div>
                </div>
            )}
        </div>
    );
}
