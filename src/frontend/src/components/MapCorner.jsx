'use client';
// The map's bottom-right corner: legend, My location, zoom and Help.
// The legend explains every colour on the current map, and shrinks so it never covers the message box.
import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { Icon, Spinner } from './icons';
import useShowcase from '@/hooks/useShowcase';
import { MAP_COLOURS } from './mapStyle';
import { NO_SCORE, PIN_PATH, ROUTE_KINDS, ROUTE_LABELS, ROUTE_LINES } from './palette';
import { TRAFFIC_COLORS, TRAFFIC_LABELS } from '@/lib/traffic.mjs';
import { ABOUT_HREF, warmAbout } from '@/lib/about.mjs';

const MAP_NAMES = { satellite: 'Satellite map', street: 'Street map', plain: 'Plain map' };   // the Satellite, Map and Plain styles

// The Plain style is Esri's Light Gray Canvas: its colours, as they look on screen
const PLAIN = [
    ['area', 'Land', '#e8e8e6'], ['area', 'Water', '#c6ced3'], ['area', 'Parks', '#dde2d6'],
    ['road', 'Streets', '#ffffff', '#d3d3d3'], ['road', 'Main roads', '#fbfbfb', '#bdbdbd'], ['text', 'Place names', '#7c7c7c'],
];

// The Map style, from its palette: [kind, name, colour, edge colour]
function streetRows(colours) {
    const c = key => colours?.[key] || MAP_COLOURS.find(entry => entry.key === key).value;
    return [
        ['area', 'Land', c('land')], ['area', 'Built-up areas', c('builtUp')], ['area', 'Parks and woods', c('parks')],
        ['area', 'Water', c('water')], ['area', 'Buildings', c('buildings')],
        ['road', 'Streets', c('streets'), c('roadEdges')], ['road', 'Main roads', c('mainRoads'), c('roadEdges')],
        ['road', 'Highways', c('highways'), c('highwayEdges')], ['rail', 'Railways', c('rail')],
        ['text', 'Place names', c('labels')], ['text', 'Water names', c('waterLabels')],
    ];
}

// A small drawing of what the row means, 40 x 14
export function Swatch({ kind, color, edge, dashed, width = 40 }) {
    if (kind === 'area') return <i className="lg-area" style={{ background: color }} />;
    if (kind === 'text') return <i className="lg-text" style={{ color }}>Aa</i>;
    if (kind === 'dot') return <i className="lg-dot" style={{ background: color }} />;
    if (kind === 'pin') {
        return (
            <svg className="lg-pin" width="12" height="17" viewBox="0 0 28 40" aria-hidden="true">
                <path d={PIN_PATH} fill={color} stroke="rgba(0,0,0,0.25)" strokeWidth="1.2" /><circle cx="14" cy="14" r="8.25" fill="#fff" />
                <circle cx="14" cy="14" r="3.75" fill={color} />
            </svg>
        );
    }
    if (kind === 'outline') return <i className="lg-outline" />;
    return (
        <svg className="lg-line" width={width} height="14" viewBox={`0 0 ${width} 14`} aria-hidden="true">
            {edge && <line x1="3" y1="7" x2={width - 3} y2="7" stroke={edge} strokeWidth={kind === 'road' ? 7 : 8} strokeLinecap="round" />}
            <line x1="3" y1="7" x2={width - 3} y2="7" stroke={color} strokeWidth={kind === 'road' ? 4.5 : kind === 'rail' ? 2.5 : 4.5}
                strokeLinecap={dashed ? 'butt' : 'round'} strokeDasharray={dashed ? '6 4' : kind === 'rail' ? '5 3' : undefined} />
        </svg>
    );
}

// short: two columns with shorter swatches (the Layers menu); a single row takes both columns
export function Rows({ rows, short }) {
    return (
        <ul className={short ? 'lg-rows short' : 'lg-rows'}>
            {rows.map(([kind, name, color, edge, dashed]) => (
                <li key={name}><Swatch kind={kind} color={color} edge={edge} dashed={dashed} width={short ? 30 : 40} /><span>{name}</span></li>
            ))}
        </ul>
    );
}

const GAP = 8;
const LEGEND_W = 276;

// Place the legend right-aligned above the corner buttons and below the top menus, clear of the message box and the
// status line, which sit below it on a wide screen and above it on a phone.
function placeLegend(box) {
    const area = box.closest('.map-area'), corner = box.parentElement.getBoundingClientRect();
    const width = Math.min(LEGEND_W, window.innerWidth - 24);
    const left = corner.right - width;
    let top = (area?.querySelector('.map-bar')?.getBoundingClientRect().bottom ?? 0) + GAP;
    let bottom = corner.top - GAP;
    for (const el of area ? area.querySelectorAll('.dock, .status') : []) {
        const r = el.getBoundingClientRect();
        if (!r.width || r.right <= left - GAP || r.left >= corner.right || r.bottom <= top || r.top >= bottom) continue;
        if (r.top + r.height / 2 > (top + bottom) / 2) bottom = Math.min(bottom, r.top - GAP);
        else top = Math.max(top, r.bottom + GAP);
    }
    return { left, width, bottom: window.innerHeight - bottom, maxHeight: Math.max(140, bottom - top) };
}

function Legend({ basemap, labels, mapColours, routeColours, gradient, onClose }) {
    const box = useRef(null);
    const [place, setPlace] = useState(null);
    useLayoutEffect(() => {
        const measure = () => { if (box.current) setPlace(placeLegend(box.current)); };
        measure();
        const dock = box.current?.closest('.map-area')?.querySelector('.dock');
        const watch = new ResizeObserver(measure);
        if (dock) watch.observe(dock);
        window.addEventListener('resize', measure);
        return () => { watch.disconnect(); window.removeEventListener('resize', measure); };
    }, []);
    const tone = basemap === 'satellite' ? 'dark' : 'light';
    const lines = routeColours?.[tone] || ROUTE_LINES[tone];
    const routes = ROUTE_KINDS.map(kind => ['route', ROUTE_LABELS[kind], lines[kind], tone === 'dark' ? routeColours?.edges?.[kind] : null, kind === 'shortest']);
    const map = basemap === 'street' ? streetRows(mapColours) : basemap === 'plain' ? PLAIN : null;
    return (
        <section className="map-legend" role="dialog" aria-label={`${MAP_NAMES[basemap]} legend`} ref={box}
            style={place ? { left: place.left, width: place.width, bottom: place.bottom, maxHeight: place.maxHeight } : { visibility: 'hidden' }}>
            <header>
                <h2>{MAP_NAMES[basemap]} legend</h2>
                <button type="button" className="lg-close" onClick={onClose} aria-label="Close legend"><Icon name="close" size={16} /></button>
            </header>
            <div className="lg-scroll">
                <h3>Routes</h3>
                <Rows rows={[...routes, ['pin', 'Start', ROUTE_LINES.light.shortest], ['pin', 'Destination', ROUTE_LINES.light.preferred]]} />
                <h3>Places along the ride</h3>
                <div className="lg-scale"><i style={{ background: gradient }} /><span>Poor match</span><span>Good match</span></div>
                <Rows rows={[['area', 'No score yet', NO_SCORE], ['outline', 'Area we cover']]} />
                <h3>Traffic on the chosen route</h3>
                <Rows rows={Object.keys(TRAFFIC_LABELS).map(status => ['route', TRAFFIC_LABELS[status], TRAFFIC_COLORS[status]])} />
                <h3>{MAP_NAMES[basemap]}</h3>
                {map ? <Rows rows={labels ? map : map.filter(([kind]) => kind !== 'text')} /> : (
                    <p className="lg-note">Aerial photos (Esri World Imagery).{labels ? ' Place names and borders are drawn on top.' : ' Place names are hidden.'}</p>
                )}
                {basemap === 'street' && <p className="lg-note">Change these colours in Settings › Map.</p>}
            </div>
        </section>
    );
}

// Help links open in a new tab so a ride being planned stays on the map. An item without a link only closes the menu.
// About Cycleur comes first where the deployment offers it, which is Cloud Run.
export const HELP_LINKS = [
    { label: 'Contact Support', href: '/contact' },
];

// Presentation mode (hooks/useShowcase.js) warms every service except the GPUs for 3 hours, then shows the time left and
// what was warmed. area() gives {region_id, lon, lat} at the map's centre, or {}, so that area's roads and scores warm too.
const SHOWCASE_STEPS = { areas: 'Areas', map: 'Roads and scores here', knowledge: 'Knowledge base' };
const stepText = step => {
    const label = SHOWCASE_STEPS[step.name] || step.name;
    if (!step.ok) return `${label} \u00b7 failed`;
    return step.name === 'map' ? `${label} \u00b7 ${/tiles$/.test(step.detail) ? step.detail : 'no area in view'}` : label;
};
const hours = s => `${Math.floor(s / 3600)}:${String(Math.floor(s / 60) % 60).padStart(2, '0')}:${String(s % 60).padStart(2, '0')}`;

function ShowcaseRow({ area }) {
    const show = useShowcase();
    const press = () => (show.on ? show.turnOff() : show.turnOn(area() || {}));
    const note = show.error ? show.error
        : show.warming ? 'Warming up the API, map data and knowledge base…'
        : show.on ? `On \u00b7 ${hours(show.left)} left`
        : 'Keeps the API, knowledge base and this area\u2019s map data warm for 3 hours. Not the GPUs: Live mode below keeps those on.';
    return (
        <div className="help-showcase">
            <button type="button" role="menuitemcheckbox" aria-checked={show.on} disabled={show.busy} onClick={press}>
                <span>Presentation mode</span>
                {show.warming ? <Spinner /> : <span className="toggle" aria-hidden="true"><i /></span>}
            </button>
            <p className={show.error ? 'help-note error' : 'help-note'} aria-live="polite">{note}</p>
            {show.on && !show.warming && show.steps.length > 0 && (
                <ul className="help-steps">
                    {show.steps.map(step => (
                        <li key={step.name} data-ok={step.ok}>
                            <Icon name={step.ok ? 'check' : 'close'} size={12} />{stepText(step)}
                        </li>
                    ))}
                </ul>
            )}
        </div>
    );
}

// Live mode (hooks/useGpuWarm.js) keeps all 6 GPUs on for 1.5 hours. Its password is typed into the message box, so the
// menu closes whenever one is asked for.
function GpuRow({ gpu, onClose }) {
    const { refresh } = gpu;
    useEffect(() => { refresh(); }, [refresh]);
    const press = async () => { if (await gpu.onToggle()) onClose(); };    // true: the message box asks for the password
    const note = gpu.on ? (gpu.starting ? `Starting ${gpu.gpus} GPUs\u2026` : `${gpu.gpus} GPUs on \u00b7 ${hours(gpu.left)} left`)
        : `Keeps all ${gpu.gpus} GPUs on for 1.5 hours, so live scores never wait for one to start. About $8.50 an hour. Password.`;
    return (
        <div className="help-showcase">
            <button type="button" role="menuitemcheckbox" aria-checked={gpu.on} onClick={press}>
                <span>Live mode</span>
                <span className="toggle" aria-hidden="true"><i /></span>
            </button>
            <p className="help-note" aria-live="polite">{note}</p>
        </div>
    );
}

function HelpMenu({ onClose, onTour, showcase, gpu, about }) {
    const box = useRef(null);
    useEffect(() => { box.current?.querySelector('a, button')?.focus({ preventScroll: true }); }, []);
    return (
        <div className="help-menu" role="menu" aria-label="Cycleur Help" ref={box}>
            {/* one clip for the dark header and the white below it, so no white shows round the header's corners */}
            <div className="help-card">
                <div className="help-head">Cycleur Help</div>
                {onTour && <button type="button" role="menuitem" onClick={() => { onClose(); onTour(); }}>Take The Tour</button>}
                {onTour && <hr />}
                {showcase && <ShowcaseRow area={showcase} />}
                {showcase && <hr />}
                {gpu && <GpuRow gpu={gpu} onClose={onClose} />}
                {gpu && <hr />}
                {about && (
                    <a role="menuitem" href={ABOUT_HREF} onClick={onClose}
                        onPointerEnter={warmAbout} onFocus={warmAbout}>About Cycleur</a>
                )}
                {HELP_LINKS.map((item, i) => {
                    if (!item) return <hr key={`line-${i}`} />;
                    return item.href
                        ? <a key={item.label} role="menuitem" href={item.href} target="_blank" rel="noopener noreferrer" onClick={onClose}>{item.label}</a>
                        : <button key={item.label} type="button" role="menuitem" onClick={onClose}>{item.label}</button>;
                })}
            </div>
        </div>
    );
}

// The phone's heatmap key: a round button shaded with the scale, good at the top and poor at the bottom. Pressed, it
// unfolds into a column with the scale between a thumb up and a thumb down. It opens briefly the first time it appears,
// so riders see that it can.
function PhoneHeatKey({ on, colours, ends }) {
    const [open, setOpen] = useState(false);
    const seen = useRef(false);
    useEffect(() => {
        if (!on || seen.current) return undefined;
        seen.current = true;
        setOpen(true);
        const fold = setTimeout(() => setOpen(false), 2600);
        return () => { clearTimeout(fold); setOpen(false); };
    }, [on]);
    const { good, q1, mid, q3, poor } = colours;
    const deep = `color-mix(in srgb, ${mid} 84%, black)`;   // the ball's sides: a little deeper than the scale's middle
    const style = {
        '--key-good': `color-mix(in srgb, ${good} 88%, black)`, '--key-poor': `color-mix(in srgb, ${poor} 88%, black)`,
        '--key-bar': `linear-gradient(to bottom, ${good}, ${q1}, ${mid}, ${q3}, ${poor})`,
        '--key-ball': `conic-gradient(${good} 0deg, ${q1} 50deg, ${deep} 90deg, ${q3} 130deg, ${poor} 180deg, ${q3} 230deg, ${deep} 270deg, ${q1} 310deg, ${good} 360deg)`,
    };
    return (
        <button type="button" className="ctl-square heat-key" data-open={open || undefined} data-off={!on || undefined} style={style}
            aria-expanded={open} aria-hidden={!on} tabIndex={on ? 0 : -1} onClick={() => setOpen(o => !o)}
            aria-label={`Heatmap colours: ${ends[1]} at the top, ${ends[0]} at the bottom`} title="Heatmap colours">
            <span className="heat-key-ball" aria-hidden="true" />
            <span className="heat-key-scale" aria-hidden="true"><Icon name="thumbUp" size={18} /><i /><Icon name="thumbDown" size={18} /></span>
        </button>
    );
}

// locate: {status, onPress} for My location, status from hooks/useLocation.js; without it the button is left out.
// photos: {on, onToggle}, a quick switch for street photos when they cover the route. A phone always gets it, so off
// means no photos, not no button.
// mobile: a phone keeps the map clear with a layers button (MapOptions), the photo switch and My location. Pinching
// zooms, and the legend and Help are left out.
// showcase and gpu add the presentation and Live mode switches to Help; about adds About Cycleur (Cloud Run only).
// heatKey: {on, colours: {good, q1, mid, q3, poor}, ends: [poor, good]} for the phone's heatmap key.
export default function MapCorner({ basemap, labels, mapColours, routeColours, gradient, onZoomIn, onZoomOut, locate, photos, onTour, showcase, gpu = null, about = false, mobile = false, onLayers, heatKey = null }) {
    const [open, setOpen] = useState(null);         // null | 'legend' | 'help'
    const corner = useRef(null);
    const toggle = which => setOpen(current => (current === which ? null : which));
    useEffect(() => {
        if (!open) return undefined;
        const key = e => { if (e.key === 'Escape') setOpen(null); };
        // The help menu closes when anything else is pressed; the legend stays open while the map is used
        const away = e => { if (open === 'help' && !corner.current?.querySelector('.help-wrap')?.contains(e.target)) setOpen(null); };
        document.addEventListener('keydown', key);
        document.addEventListener('pointerdown', away);
        return () => { document.removeEventListener('keydown', key); document.removeEventListener('pointerdown', away); };
    }, [open]);
    return (
        <div className="map-corner" ref={corner}>
            {mobile && (
                <button type="button" data-map-layers className="ctl-button ctl-square" onClick={onLayers} aria-haspopup="dialog" aria-label="Map layers" title="Map layers">
                    <Icon name="layers" size={18} />
                </button>
            )}
            {!mobile && open === 'legend' && <Legend basemap={basemap} labels={labels} mapColours={mapColours} routeColours={routeColours} gradient={gradient} onClose={() => setOpen(null)} />}
            {!mobile && (
                <button type="button" className={open === 'legend' ? 'ctl-button ctl-square on' : 'ctl-button ctl-square'} aria-pressed={open === 'legend'} aria-expanded={open === 'legend'}
                    onClick={() => toggle('legend')} aria-label="Map legend" title="Map legend">
                    <Icon name="legend" size={18} />
                </button>
            )}
            {photos && (
                <button type="button" className={photos.on ? 'ctl-button ctl-square pop photo-switch on' : 'ctl-button ctl-square pop photo-switch'}
                    aria-pressed={photos.on} onClick={photos.onToggle} aria-label="Street photos"
                    title={photos.on ? 'Street photos are on: press to hide them' : 'Street photos are off: press to show them'}>
                    <Icon name="camera" size={18} />
                    {/* when off, a slash crosses the camera with a gap in the button's colour; turning on wipes it away */}
                    <svg className="photo-slash" width="18" height="18" viewBox="0 0 20 20" aria-hidden="true" focusable="false">
                        <path className="gap" d="M3.25 3.25 16.75 16.75" /><path d="M3.25 3.25 16.75 16.75" />
                    </svg>
                </button>
            )}
            {locate && (
                <button type="button" data-map-locate className={locate.status === 'on' ? 'ctl-button ctl-square on' : 'ctl-button ctl-square'} aria-pressed={locate.status === 'on'}
                    onClick={locate.onPress} disabled={locate.status === 'asking'} aria-label={locate.status === 'asking' ? 'Locating…' : 'My location'}
                    title={locate.status === 'on' ? 'Centre on me; press again while centred to hide my location' : 'Show where I am'}>
                    <Icon name="locate" size={18} />
                </button>
            )}
            {mobile && heatKey && <PhoneHeatKey {...heatKey} />}
            {!mobile && <>
            <div className="zoom-pair" role="group" aria-label="Zoom">
                <button type="button" onClick={onZoomIn} aria-label="Zoom in" title="Zoom in"><Icon name="plus" size={18} /></button>
                <button type="button" onClick={onZoomOut} aria-label="Zoom out" title="Zoom out"><Icon name="minus" size={18} /></button>
            </div>
            <div className="help-wrap">
                {open === 'help' && <HelpMenu onClose={() => setOpen(null)} onTour={onTour} showcase={showcase} gpu={gpu} about={about} />}
                <button type="button" className={open === 'help' ? 'ctl-button ctl-square help-button on' : 'ctl-button ctl-square help-button'}
                    aria-haspopup="menu" aria-expanded={open === 'help'} onClick={() => toggle('help')} aria-label="Help" title="Help">
                    <Icon name="help" size={19} />
                </button>
            </div>
            </>}
        </div>
    );
}
