'use client';
// The map: satellite imagery, a calm vector street map (mapStyle.js, colours adjustable) or a plain grey map; place names
// can be hidden on all three. On top: the H3 cells (drawn and animated by HexField), the start and end points and the
// route lines. The selected route is coloured from its weakest stretch to its best (the heatmap's colours, routeHeat);
// the other routes are solid colour (light on the dark imagery, deeper on the light maps). Lines grow from start to end
// the first time they appear, thicken under the pointer, and report hover and click so the page can show the route's card.
import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from 'react';
import L from 'leaflet';
import 'leaflet/dist/leaflet.css';
import 'maplibre-gl/dist/maplibre-gl.css';
import { DEFAULT_MAP_COLOURS, MAP_ATTRIBUTION, loadMapStyle, paintMap, paintStyle } from './mapStyle';
import { HexField } from './HexField';
import { PIN_PATH, ROUTE_LINES, routePalette, stopColour } from './palette';
import { spring, settleTime, springEasing, reducedMotion } from './spring';
import { cutRoute, TRAFFIC_COLORS } from '@/lib/traffic.mjs';
import { heatStretches } from '@/lib/route-heat.mjs';

// Esri serves the same tiles from two hosts. Each allows a browser only 6 requests at a time, so the tiles are spread over
// both ({s}: picked by the tile's place, so a tile always comes from the same host and stays cached)
const ESRI = 'https://{s}.arcgisonline.com/ArcGIS/rest/services';
const ESRI_HOSTS = ['server', 'services'];
// A coarse copy of the raster map lies under it, so a part of the map still loading shows blurred instead of empty (the
// dark ground of the satellite map): from this zoom, made of tiles of that zoom (a few of them cover the window). It reaches
// down to a city's scale, so a flight that rises out of the close zooms on its way (a route fitted, the tour) keeps it too
const UNDER_FROM = 9;
const UNDER_NATIVE = 10;
// MapLibre (about 1 MB) only draws the vector street map: it is loaded when that map is shown, or once the first tiles
// are in, so switching to it stays quick
// The credits (each map's sources must be named on it): shown this long when the map opens or changes style, then folded
// into a small "i" that shows them again
const CREDITS_MS = 6000;
let vectorLib = null;
const loadVector = () => (vectorLib ||= import('@maplibre/maplibre-gl-leaflet').then(mod => mod.maplibreGL)
    .catch(error => { vectorLib = null; throw error; }));
// street is a vector map whose names are text layers inside it; the raster maps get names from a separate tile layer.
// fallback: the raster map shown if the vector style cannot be loaded.
const BASEMAPS = {
    satellite: { base: `${ESRI}/World_Imagery/MapServer/tile/{z}/{y}/{x}`, native: 19, tone: 'dark',
        labels: `${ESRI}/Reference/World_Boundaries_and_Places/MapServer/tile/{z}/{y}/{x}`, labelsNative: 18 },
    street: { vector: true, tone: 'light', fallback: `${ESRI}/World_Street_Map/MapServer/tile/{z}/{y}/{x}`, native: 19 },
    plain: { base: `${ESRI}/Canvas/World_Light_Gray_Base/MapServer/tile/{z}/{y}/{x}`, native: 16, tone: 'light',
        labels: `${ESRI}/Canvas/World_Light_Gray_Reference/MapServer/tile/{z}/{y}/{x}`, labelsNative: 16 },
};
// A phone: Leaflet loads tiles there only once the map has stopped, keeps two rows of them past the edges and fetches none
// ahead, so a swipe (and its glide, up to a second and a half) showed the edges blank or blurred, and a swipe back fetched
// and faded in again what had just been there. Here tiles come in as the map moves (every 100 ms at most), a ring of them
// past the edges is fetched ahead (ahead: rings; not while zooming, when each level would fetch it), and the tiles left
// behind are kept three rows further (a swipe back finds them; further away they come from the browser's cache, a day).
const PHONE_TILES = { updateWhenIdle: false, updateInterval: 100, keepBuffer: 3 };
const Tiles = L.TileLayer.extend({
    getEvents() {
        return { ...L.TileLayer.prototype.getEvents.call(this), zoomstart: this._zoomStarts, zoomend: this._zoomEnds };
    },
    _zoomStarts() { this._inZoom = true; },
    _zoomEnds() { this._inZoom = false; },
    _getTiledPixelBounds(center) {
        const bounds = L.TileLayer.prototype._getTiledPixelBounds.call(this, center);
        const ahead = this.options.ahead;
        if (!ahead || this._inZoom || this._map._animatingZoom) return bounds;
        const pad = this.getTileSize().multiplyBy(ahead);
        return L.bounds(bounds.min.subtract(pad), bounds.max.add(pad));
    },
});
const tileOptions = phone => (phone ? { ...PHONE_TILES, ahead: 1 } : {});

// The raster maps' place names are pictures of text, and transparent: a tile of another zoom level kept while the new ones
// load shows through them. Leaflet keeps tiles up to five levels away for that; for the names only the next level up or
// down stands in (as for a one-step zoom), since from further away the text would be drawn 4 to 32 times too big or small.
const NamesLayer = Tiles.extend({
    _retainParent(x, y, z, minZoom) { return L.TileLayer.prototype._retainParent.call(this, x, y, z, Math.max(minZoom, z - 1)); },
    _retainChildren(x, y, z, maxZoom) { L.TileLayer.prototype._retainChildren.call(this, x, y, z, Math.min(maxZoom, z + 1)); },
});

// On a touch screen the map moves on after the fingers leave it, as a maps app's does (a mouse keeps Leaflet's own short
// glide, as before: the map options below).
// A drag let go while moving carries on at the finger's speed and slows smoothly to a stop, over about a second and a half;
// a fast throw goes far. Leaflet's own glide starts at half the finger's speed and slows at a steady rate, so it
// stopped short. The speed is read from the moves' own times (when the finger was there, not when the page got round to
// them), so a busy frame that hands over several moves at once cannot turn a short drag into a throw.
// A pinch let go while still opening or closing goes on that way a little, up to a level more, about where the fingers
// were. Leaflet's pinch stopped where the fingers left it.
const FLING_GLIDE = 450, FLING_CURVE = 3, FLING_MAX = 6;   // ms of glide per unit of speed (distance = speed × this); its ease-out power; px per ms at most
const PINCH_CARRY = 120;                                    // ms: a pinch goes on as far as its speed would take it in this long
function flingAndCarry(m) {
    let trail = [], touch = false;
    // which hand moves the map: a finger gets this fling (and a double tap a whole level in), a mouse Leaflet's own glide
    // and half a level, as before. Both options are read by Leaflet when the drag ends or the double click comes.
    m.getContainer().addEventListener('pointerdown', e => {
        touch = e.pointerType === 'touch';
        m.options.inertia = !touch;
        m.options.zoomDelta = touch ? 1 : 0.5;
    }, true);
    const recent = (samples, now) => {
        const last = samples.at(-1);
        if (!last || now - last[0] > 60) return null;           // held still before letting go: no fling
        const first = samples.find(s => last[0] - s[0] <= 80);
        return last[0] - first[0] >= 12 ? [first, last] : null;
    };
    m.on('dragstart', () => { trail = []; });
    m.on('drag', e => {
        const stamp = e.originalEvent?.timeStamp, now = performance.now();
        const at = stamp && Math.abs(now - stamp) < 1000 ? stamp : now;
        trail.push([at, m._getMapPanePos()]);
        while (trail.length > 2 && at - trail[0][0] > 100) trail.shift();
    });
    m.on('dragend', () => {
        const span = touch ? recent(trail, performance.now()) : null;
        trail = [];
        if (!span) return;
        const [[t0, p0], [t1, p1]] = span;
        let velocity = p1.subtract(p0).divideBy(t1 - t0);          // px per ms, the way the map moves under the finger
        const speed = velocity.distanceTo([0, 0]);
        if (speed < 0.25) return;
        if (speed > FLING_MAX) velocity = velocity.multiplyBy(FLING_MAX / speed);
        // panBy moves the view, the opposite way to the map; its ease-out starts at distance × power / duration, which
        // is the finger's speed. It stops at the top and bottom of the world (maxBounds), as a drag does.
        const offset = m._limitOffset(velocity.multiplyBy(-FLING_GLIDE).round(), m.options.maxBounds);
        if (offset.x || offset.y) m.panBy(offset, { animate: true, duration: (FLING_GLIDE * FLING_CURVE) / 1000, easeLinearity: 1 / FLING_CURVE, noMoveStart: true });
    });
    const pinch = [];
    m.on('zoomstart', () => { pinch.length = 0; });
    m.on('zoom', e => {
        if (!e.pinch) return;
        const now = performance.now();
        pinch.push([now, m.getZoom()]);
        while (pinch.length > 2 && now - pinch[0][0] > 100) pinch.shift();
    });
    const handler = m.touchZoom, end = handler._onTouchEnd;
    // Leaflet binds this when a pinch starts and ends it at the zoom and centre it leaves in _zoom and _center
    handler._onTouchEnd = function (...args) {
        const span = this._zooming && this._moved ? recent(pinch, performance.now()) : null;
        pinch.length = 0;
        if (span && this._pinchStartLatLng && this._center) {
            const [[t0, z0], [t1, z1]] = span;
            const more = Math.max(-1, Math.min(1, ((z1 - z0) / (t1 - t0)) * PINCH_CARRY));
            const from = this._zoom, to = m._limitZoom(from + more);
            // keep the place under the fingers where it is: the same offset from the centre at the new zoom
            const offset = m.project(this._pinchStartLatLng, from).subtract(m.project(this._center, from));
            this._center = m.unproject(m.project(this._pinchStartLatLng, to).subtract(offset), to);
            this._zoom = to;
        }
        return end.apply(this, args);
    };
}

const routeKey = r => `${r.kind}:${r.distance_m}:${r.geometry.coordinates.length}`;
const subscribeVisibility = callback => {
    document.addEventListener('visibilitychange', callback);
    return () => document.removeEventListener('visibilitychange', callback);
};

// Which way a route runs: small chevrons along the selected line, a fixed number of pixels apart at any zoom (redrawn when
// the zoom changes), each turned to the way the line heads there (measured over a few pixels, so a kink does not twist it)
const ARROW_GAP = 90, ARROW_SIZE = 4.5;
function chevrons(map, path) {
    const pts = path.map(p => map.latLngToLayerPoint(p));
    const along = [0];
    for (let i = 1; i < pts.length; i++) along.push(along[i - 1] + pts[i - 1].distanceTo(pts[i]));
    const total = along[along.length - 1];
    if (total < ARROW_GAP * 0.6) return [];
    let i = 1;
    const at = d => {
        const target = Math.max(0, Math.min(total, d));
        while (i > 1 && along[i - 1] > target) i--;
        while (i < pts.length - 1 && along[i] < target) i++;
        const a = pts[i - 1], b = pts[i], f = (target - along[i - 1]) / ((along[i] - along[i - 1]) || 1);
        return L.point(a.x + (b.x - a.x) * f, a.y + (b.y - a.y) * f);
    };
    const out = [];
    for (let d = ARROW_GAP / 2; d < total - ARROW_GAP * 0.25; d += ARROW_GAP) {
        const back = at(d - 6), ahead = at(d + 6), c = at(d);
        const len = back.distanceTo(ahead);
        if (!len) continue;
        const ux = (ahead.x - back.x) / len, uy = (ahead.y - back.y) / len, s = ARROW_SIZE;
        const tip = L.point(c.x + ux * s * 0.6, c.y + uy * s * 0.6);
        const left = L.point(c.x - ux * s * 0.6 - uy * s, c.y - uy * s * 0.6 + ux * s);
        const right = L.point(c.x - ux * s * 0.6 + uy * s, c.y - uy * s * 0.6 - ux * s);
        out.push([left, tip, right].map(p => map.layerPointToLatLng(p)));
    }
    return out;
}
const pointKey = p => (p ? `${p.lat},${p.lng}` : '');

// Grow lines from the start of a route to its end: the drawn part of the path follows a critically damped spring (no
// overshoot, so it never runs past the end) and the width settles with a little bounce. The path itself is extended
// frame by frame, so a dashed line is dashed from the first moment. While the map zooms or flies the growth waits:
// redrawing a line mid-flight would place it at the new zoom inside a layer Leaflet is still scaling, so it would
// drift off its start and end. Returns a function that stops the growth.
function grow(map, layers, path, delay) {
    if (reducedMotion() || path.length < 2) return () => {};
    const points = path.map(p => L.latLng(p));
    const along = [0];
    for (let i = 1; i < points.length; i++) along.push(along[i - 1] + points[i - 1].distanceTo(points[i]));
    const total = along[along.length - 1];
    if (!total) return () => {};
    const until = settleTime(1, 0.95) * 1000;
    const start = performance.now() + delay;
    const width = springEasing(0.5, 0.6);
    const partial = p => {
        const reach = p * total;
        let i = 1;
        while (i < points.length - 1 && along[i] < reach) i++;
        const a = points[i - 1], b = points[i], span = along[i] - along[i - 1] || 1;
        const f = Math.max(0, Math.min(1, (reach - along[i - 1]) / span));
        return [...points.slice(0, i), L.latLng(a.lat + (b.lat - a.lat) * f, a.lng + (b.lng - a.lng) * f)];
    };
    for (const layer of layers) {
        layer.setLatLngs([points[0], points[0]]);
        layer.getElement?.()?.animate?.([{ strokeWidth: `${layer.options.weight * 0.3}px` }, { strokeWidth: `${layer.options.weight}px` }],
            { duration: width.duration, delay: delay + 120, easing: width.easing, fill: 'backwards' });
    }
    let zooming = !!map._animatingZoom, held = 0, last = performance.now();
    const hold = () => { zooming = true; };
    const release = () => { zooming = false; };
    map.on('zoomstart', hold);
    map.on('zoomend', release);
    const finish = () => { map.off('zoomstart', hold); map.off('zoomend', release); };
    let frame = requestAnimationFrame(function step(now) {
        if (zooming) held += now - last;            // time spent waiting does not count toward the growth
        last = now;
        const t = now - start - held;
        const done = t >= until;
        if (!zooming) {
            const line = done ? points : partial(spring(Math.max(0, t) / 1000, 1, 0.95));
            for (const layer of layers) layer.setLatLngs(line);
        }
        if (done && !zooming) { frame = 0; finish(); } else frame = requestAnimationFrame(step);
    });
    return () => { cancelAnimationFrame(frame); finish(); for (const layer of layers) layer.setLatLngs(points); };
}

// A start or end point pops in from a smaller size with a light bounce; a stop's pin drops in onto its tip
function pop(layer, drop = false) {
    // a marker's own element is placed by Leaflet's transform: its inner mark is what grows
    const el = layer instanceof L.Marker ? layer.getElement?.()?.firstElementChild : layer.getElement?.();
    if (!el?.animate || reducedMotion()) return;
    el.style.transformBox = 'fill-box';
    el.style.transformOrigin = drop ? '50% 100%' : 'center';
    const s = springEasing(0.55, 0.42);
    el.animate(drop ? [{ transform: 'translateY(-16px) scale(0.85)', opacity: 0 }, { transform: 'none', opacity: 1 }]
        : [{ transform: 'scale(0.6)', opacity: 0 }, { transform: 'scale(1)', opacity: 1 }], { duration: s.duration, easing: s.easing });
}

// A point on the map: a glossy pin standing on its tip, with a soft shadow on the ground, and a white disc in its head. A
// stop's pin is in the stops' palette with its number on the disc, in a deeper shade of that colour (readable on the white,
// amber too); the start and the destination are smaller pins in their colours (as in the fields), a dot of it on the disc.
// The shine is white over any colour, so every pin can share it.
const deeper = (hex, k = 0.42) => `#${[1, 3, 5].map(i => Math.round(parseInt(hex.slice(i, i + 2), 16) * (1 - k)).toString(16).padStart(2, '0')).join('')}`;
const pinHtml = (colour, label, [w, h]) => `<span class="pin-body"><svg viewBox="0 0 28 40" width="${w}" height="${h}" aria-hidden="true">`
    + '<defs><radialGradient id="pin-shine" cx="34%" cy="26%" r="70%"><stop offset="0" stop-color="#fff" stop-opacity="0.6"/>'
    + '<stop offset="0.42" stop-color="#fff" stop-opacity="0.06"/><stop offset="1" stop-color="#000" stop-opacity="0.22"/></radialGradient></defs>'
    + `<path d="${PIN_PATH}" fill="${colour}"/><path d="${PIN_PATH}" fill="url(#pin-shine)" stroke="rgba(0,0,0,0.3)" stroke-width="1"/>`
    + '<circle class="pin-disc" cx="14" cy="14" r="8.25"/>'
    + (label == null ? `<circle cx="14" cy="14" r="3.75" fill="${colour}"/>`
        : `<text x="14" y="14.6" text-anchor="middle" dominant-baseline="central" fill="${deeper(colour)}">${label}</text>`)
    + '</svg></span><span class="pin-ground"></span>';
const STOP_PIN = [30, 43], END_PIN = [24, 34];      // on screen; the tip is at 38/40 of the height
const pinIcon = (colour, label, size, extra) => L.divIcon({
    className: label == null ? 'map-pin end-pin' : 'map-pin', html: pinHtml(colour, label, size) + extra,
    iconSize: size, iconAnchor: [size[0] / 2, Math.round((size[1] * 38) / 40)],
});
// The words over a point: its name (shown on a tap, or with the mouse over it), and how to move it
const escapeHtml = text => String(text).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);
const holdTip = name => '<em class="hold-tip">' + (name ? `<b class="tip-name">${escapeHtml(name)}</b>` : '')
    + '<span class="tip-mouse">Drag to move</span><span class="tip-touch">Hold to move</span></em>';
const DRAG_PX = 3;            // a mouse moving a point this far carries it
const HOLD_MS = 200;          // a finger held this long on a point picks it up
const HOLD_SLOP_PX = 10;      // a finger moving further before that pans the map instead

// scan: {key, cells, route} the cells to scan around the shortest route ([[lat, lng], ...]); a new key starts afresh.
// values: {h3_index: match 0..1 or null}, growing as predictions arrive. heat: off | scan | settle | shown | hidden;
// onHeatSettled(): the scan finished and the heatmap faded by itself.
// points: {origin, destination, via: [...]} as {lat, lng} or null (a stop not set yet is null); onPick(latlng): the map was clicked.
// onPointMove(which, {lat, lng}) or null: a point was held and dragged there (returns false if it cannot go there); while
// it is null the points cannot be picked up.
// routes: route options (GeoJSON LineStrings, [lon, lat]); selected: the pinned route (drawn on top), chosen: the route
// the conversation is about (the others are dimmed).
// onRouteHover(kind or null, latlng), onRouteSelect(kind, latlng): the pointer is over / clicked a route line, at the
// nearest point on it. me: {lat, lng, accuracy, heading} the rider's own position (a blue dot with the accuracy around it and
// a cone for the way they face; heading null draws no cone) or null; onMeCentred(bool): the rider is (not) in the middle of the open
// part of the map, reported whenever the map stops moving or the rider moves. shots: [{lat, lng, photo}] places on the selected
// route with a street photo (a dot with the photo above it; photo: {thumb, link, captured_at}); onShot(shot): one was clicked
// (the page opens it in the street viewer). viewer: {lat, lng, compass} where the photo in the street viewer was taken, or
// null. changed: stretches ([[lat, lng], ...]) where a changed route leaves the original, lit up underneath. routeHeat: colour the selected route by the scores in `values` (with `colors`), against its own range (route-heat.mjs). overlay(project): HTML drawn over the map; project(latlng) gives the pixel position.
// areas: [[[lat, lng], ...], ...] outlines of the supported areas (a state's shape, or a box), one ring each. onCentre(latlng): the map stopped moving
// with its middle there. focus: {key, points, settle?, ifHidden?, glide?}; the map flies to the points each time the key changes
// (with settle, it only adjusts: it is already close; with ifHidden, only when one of them is out of sight; with glide, it
// glides there that slowly (s), even close by: the tour's moves, slow enough to follow).
// inset: {top, right, bottom, left} pixels covered by panels. routeColours: routePalette() of the colours chosen in
// Settings. zoomRef: given {zoomIn, zoomOut} for the zoom buttons in the corner. simplified: a phone; the map rests while
// the app is in the background, and a ride's points are flown to only when there is room for them. Its animations (the
// heat growing and fading, the routes drawing, the points dropping) are the same as on a computer. paused: covered.
export default function HexMap({
    scan, values, heat, onHeatSettled, colors, points, onPick, routes, changed, selected, chosen, onRouteHover, onRouteSelect,
    onPointMove, faded, basemap, reach, me, onMeCentred, shots, onShot, viewer, routeHeat, labels, mapColours, areas, onCentre, focus,
    inset, overlay, traffic, routeColours, zoomRef, simplified = false, paused: covered = false,
}) {
    const documentHidden = useSyncExternalStore(subscribeVisibility, () => document.visibilityState === 'hidden', () => false);
    const paused = covered || (simplified && documentHidden);
    const container = useRef(null);
    const map = useRef(null);
    const layers = useRef({ base: null, labels: null });
    const field = useRef(null);
    const renderers = useRef({});
    const markers = useRef({ group: null, origin: '', destination: '', via: [] });
    const grab = useRef(false);                     // a point is pressed or carried: the points are not drawn again under it
    const drawLatest = useRef(null);                // draws the points as they are now (once a point is let go)
    const tipped = useRef(null);                    // the point whose name a tap shows, and until when: { key, until }
    const lines = useRef({ group: null, drawn: new Set(), stops: [] });
    const placed = useRef(false);               // the map has a view (set by the first fit or the first focus)
    const focusedKey = useRef(null);            // the focus the map was last sent to
    const focusMoving = useRef(false);          // the map is gliding or flying to a focus (until it comes to rest)
    const latest = useRef({});
    latest.current = { me, onMeCentred, onPick, onHeatSettled, onRouteHover, onRouteSelect, onPointMove, onShot, onCentre, values, heat, inset, colors, labels, mapColours, areas, paused, simplified };
    const [view, setView] = useState(0);        // bumps when the map moves, so the overlay follows
    const [zooming, setZooming] = useState(false);
    const [streetFailed, setStreetFailed] = useState(false);   // the vector street map could not load: Esri's raster stands in
    const [creditsOpen, setCreditsOpen] = useState(true);
    const creditsTimer = useRef(0);

    // The first view shows all the supported areas, once the map has a size and the areas are known (unless a route was
    // focused first). Reads refs only, so the resize observer can keep the copy of the first render.
    function showAreas() {
        const m = map.current, all = latest.current.areas, i = latest.current.inset || {};
        if (!m || latest.current.paused || placed.current || !all?.length || !container.current?.clientWidth) return;
        m.fitBounds(all.flat(), { paddingTopLeft: [i.left ?? 0, i.top ?? 0], paddingBottomRight: [i.right ?? 0, i.bottom ?? 0] });
        placed.current = true;
    }

    // Is the rider in the middle of the open part of the map (the part not covered by panels)? Reads refs only. The map
    // has no view until the areas or a ride place it, and the first fix can come before that (location allowed already).
    function reportCentred() {
        const m = map.current, who = latest.current.me, size = m?.getSize();
        if (!m || !m._loaded || !who || !size?.x) { latest.current.onMeCentred?.(false); return; }
        const i = latest.current.inset || {};
        const mid = L.point((i.left ?? 0) + (size.x - (i.left ?? 0) - (i.right ?? 0)) / 2, (i.top ?? 0) + (size.y - (i.top ?? 0) - (i.bottom ?? 0)) / 2);
        latest.current.onMeCentred?.(m.latLngToContainerPoint([who.lat, who.lng]).distanceTo(mid) <= 60);
    }

    useEffect(() => {
        // inertia (a mouse; a finger gets the fling below, flingAndCarry): Leaflet works out the glide after a drag from the
        // last pointer moves; when a busy frame squeezes those together the speed comes out huge and a short drag throws
        // the map far away, so it is capped. zoomDelta: half a level for a double click (a whole one for a double tap,
        // flingAndCarry). wheelPxPerZoomLevel: a notch of a mouse wheel is about half a level (Leaflet divides a Mac's wheel
        // by three times the pixel ratio, so at 90 a notch was a quarter of a level and took several to zoom). maxBounds: the world cannot be dragged off the top or bottom (sideways it repeats, as on any web map)
        const m = L.map(container.current, {
            zoomControl: false, attributionControl: false, zoomSnap: 0.25, zoomDelta: 0.5, wheelPxPerZoomLevel: 30, inertiaMaxSpeed: 600, inertiaDeceleration: 3400,
            maxBounds: L.latLngBounds([-85.05, -1e5], [85.05, 1e5]), maxBoundsViscosity: 1,
        });
        flingAndCarry(m);
        // Zoomed out no further than the world filling the map's height: past that it shrank into a strip with grey
        // above and below and copies of it side by side. The world is 256 px tall at zoom 0, twice that each level up.
        const fitWorld = () => {
            const height = m.getSize().y;
            if (height) m.setMinZoom(Math.max(0, Math.ceil(Math.log2(height / 256) * 4) / 4));
        };
        fitWorld();
        placed.current = false;                 // a fresh map (also after a remount in development) has no view yet
        // Panes keep the order labels < cells < routes < markers however late each layer is added
        m.createPane('labels').style.zIndex = 300;
        m.getPane('labels').style.pointerEvents = 'none';
        // A zoom of more than one level at once (a ride opened nearby, a flight to another place) would blow the names up
        // with the map as it moves: they are put away until it stops, and the new level's names fade in as they load
        const names = m.getPane('labels');
        m.on('zoomanim', e => { if (Math.abs(e.zoom - m.getZoom()) > 1) names.classList.add('names-away'); });
        m.on('zoom', e => { if (e.flyTo) names.classList.add('names-away'); });
        m.on('moveend', () => names.classList.remove('names-away'));
        m.createPane('hexes').style.zIndex = 410;
        m.createPane('routes').style.zIndex = 420;
        m.createPane('markers').style.zIndex = 430;
        renderers.current = {
            routes: L.svg({ pane: 'routes', padding: 0.4 }),
            markers: L.svg({ pane: 'markers', padding: 0.4 }),
        };
        // A flight only scales the drawn lines until it lands, so a route flown into would swell many times its width:
        // during a flight the lines are redrawn at the current zoom every few frames, so they keep their width
        let redrawn = 0;
        m.on('zoom', e => {
            if (!e.flyTo || performance.now() - redrawn < 50) return;
            redrawn = performance.now();
            for (const r of Object.values(renderers.current)) if (r._map) r._reset();
        });
        field.current = new HexField({ pane: 'hexes', onSettled: () => latest.current.onHeatSettled?.(), ...(latest.current.colors && { colorFor: latest.current.colors }) }).addTo(m);
        map.current = m;
        if (zoomRef) zoomRef.current = { zoomIn: () => m.zoomIn(0.5), zoomOut: () => m.zoomOut(0.5) };
        m.on('click', e => latest.current.onPick?.(e.latlng));
        m.on('moveend', () => { focusMoving.current = false; latest.current.onCentre?.(m.getCenter()); reportCentred(); });
        let frame = 0;
        const bump = () => { if (!frame) frame = requestAnimationFrame(() => { frame = 0; setView(v => v + 1); }); };
        m.on('move zoom viewreset resize', bump);
        m.on('zoomanim', () => setZooming(true));
        m.on('zoomend', () => { setZooming(false); bump(); });
        // Re-measure when the window changes (the first time the map has a size, it may show the areas)
        const observer = new ResizeObserver(() => {
            if (latest.current.paused) return;
            m.invalidateSize();
            fitWorld();
            showAreas();
        });
        observer.observe(container.current);
        return () => { cancelAnimationFrame(frame); observer.disconnect(); m.remove(); map.current = null; placed.current = false; };
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, []);

    useEffect(() => {
        field.current?.setPresentation({ paused });
        const m = map.current;
        if (paused) {
            // a flight to a ride that is cut short here never got there: it is flown again once the map shows
            if (focusMoving.current) focusedKey.current = null;
            m?.stop();
            if (layers.current.base?.vector) layers.current.base.getMaplibreMap()?.stop();
            lines.current.stops.forEach(stop => stop());
        } else { m?.invalidateSize({ pan: false }); showAreas(); }
        // Covered, the map's own animations wait (a mark pulsing, a line fading in). CSS transitions are left to run: they
        // are Leaflet's zoom (a quarter of a second), and one held mid-way leaves a layer of names scaled up over the next
        const animations = (container.current?.getAnimations?.({ subtree: true }) || []).filter(animation => !(window.CSSTransition && animation instanceof CSSTransition));
        animations.forEach(animation => { if (paused) animation.pause(); });
        return () => { animations.forEach(animation => { if (animation.playState === 'paused') animation.play(); }); };
    }, [paused]);

    // A dashed outline around each supported area
    useEffect(() => {
        const m = map.current;
        if (!m || !areas?.length) return undefined;
        const outlines = L.layerGroup(areas.map(ring => L.polygon(ring, {
            color: '#ffffff', weight: 1.5, opacity: 0.7, dashArray: '6 8', fill: false, interactive: false, className: 'area-outline',
        }))).addTo(m);
        showAreas();
        return () => outlines.remove();
    }, [areas]);  // eslint-disable-line react-hooks/exhaustive-deps

    // The basemap. The vector map is painted with the chosen colours before it is created (so it never flashes the
    // style's own colours); if its style cannot be loaded, the raster street map stands in.
    useEffect(() => {
        const m = map.current;
        if (!m) return undefined;
        const style = BASEMAPS[basemap] || BASEMAPS.satellite;
        let cancelled = false;
        layers.current.base?.remove();
        layers.current.base = null;
        layers.current.under?.remove();
        layers.current.under = null;
        const raster = url => {
            // fixed order (the map may have no view yet, when bringToBack does nothing): the coarse copy under the map
            // (the coarse copy: one or two tiles cover the window, nothing to fetch ahead)
            const phone = latest.current.simplified;
            layers.current.under = L.tileLayer(url, { subdomains: ESRI_HOSTS, minZoom: UNDER_FROM, maxNativeZoom: UNDER_NATIVE, maxZoom: 19, zIndex: 0, ...(phone && PHONE_TILES) }).addTo(m);
            layers.current.base = new Tiles(url, { subdomains: ESRI_HOSTS, maxNativeZoom: style.native, maxZoom: 19, zIndex: 1, ...tileOptions(phone) }).addTo(m);
            // the street map's code is fetched once this map's first tiles are in (it is not needed to show them)
            if (!vectorLib) layers.current.base.once('load', () => {
                const fetchVector = () => loadVector().catch(() => {});
                if (window.requestIdleCallback) window.requestIdleCallback(fetchVector, { timeout: 5000 }); else setTimeout(fetchVector, 1000);
            });
        };
        if (!style.vector) raster(style.base);
        else {
            Promise.all([loadMapStyle(), loadVector()]).then(([json, maplibreGL]) => {
                if (cancelled || map.current !== m) return;
                const { mapColours: colours, labels: names } = latest.current;
                layers.current.base = maplibreGL({ style: paintStyle(json, colours || DEFAULT_MAP_COLOURS, !!names) }).addTo(m);
                layers.current.base.vector = true;
                setStreetFailed(false);
            }, () => { if (!cancelled && map.current === m) { raster(style.fallback); setStreetFailed(true); } });
        }
        return () => { cancelled = true; };
    }, [basemap, simplified]);

    // Place names: the vector map hides its text layers; the raster maps add or drop a label tile layer
    useEffect(() => {
        const m = map.current;
        if (!m) return;
        layers.current.labels?.remove();
        layers.current.labels = null;
        const style = BASEMAPS[basemap] || BASEMAPS.satellite;
        const base = layers.current.base;
        if (base?.vector) paintMap(base.getMaplibreMap(), mapColours || DEFAULT_MAP_COLOURS, !!labels);
        if (!labels || !style.labels) return;
        layers.current.labels = new NamesLayer(style.labels, { pane: 'labels', subdomains: ESRI_HOSTS, maxNativeZoom: style.labelsNative, maxZoom: 19,
            ...tileOptions(simplified) }).addTo(m);
    }, [basemap, labels, mapColours, simplified]);

    // The cells: a new scan replaces them; predictions colour them; the heat mode drives the animation
    useEffect(() => {
        field.current?.setScan(scan);
        field.current?.setValues(latest.current.values || {});
        field.current?.setMode(latest.current.heat);
    }, [scan?.key]);  // eslint-disable-line react-hooks/exhaustive-deps
    useEffect(() => { field.current?.setValues(values || {}); }, [values]);
    useEffect(() => { field.current?.setMode(heat); }, [heat]);
    useEffect(() => { field.current?.setColors(colors); }, [colors]);

    // A panel opening on the left (or closing) shifts the open part of the map: slide the map by half as much, so what
    // was in the middle of the open part stays in its middle. If the same change also flies to a route (which already
    // frames it in the open part), the slide is skipped: two camera moves at once make the map judder.
    const insetLeft = inset?.left ?? 0;
    const lastLeft = useRef(insetLeft);
    const flewAt = useRef(0);
    useEffect(() => {
        const m = map.current, shift = insetLeft - lastLeft.current;
        lastLeft.current = insetLeft;
        if (!m || !placed.current || !m._loaded || Math.abs(shift) < 1) return undefined;
        const frame = requestAnimationFrame(() => {
            if (performance.now() - flewAt.current < 150) return;
            m.panBy([-shift / 2, 0], reducedMotion() ? { animate: false } : { duration: 0.6, easeLinearity: 0.2 });
        });
        return () => cancelAnimationFrame(frame);
    }, [insetLeft]);

    // A phone: the conversation (or the keyboard under it) rising or going down shifts the open part of the map the same
    // way, so the map slides up (or down) by half as much and what was in the middle of the open part stays in its middle,
    // moving with the card. While the map flies to a route it is left to land, then framed again for the new open part
    // (flown: the inset the flight framed for). Covered (the card at its highest), the map rests and slides once it shows.
    const insetBottom = simplified ? inset?.bottom ?? 0 : 0;
    const lastBottom = useRef(insetBottom);
    const flown = useRef(null);         // {bounds, room, bottom}: the last focus flown to
    useEffect(() => {
        const m = map.current;
        if (!simplified || paused) return undefined;
        const shift = insetBottom - lastBottom.current;
        lastBottom.current = insetBottom;
        if (!m || !placed.current || !m._loaded || Math.abs(shift) < 1) return undefined;
        const frame = requestAnimationFrame(() => {
            const f = flown.current;
            if (focusMoving.current) {
                if (f && f.bottom !== insetBottom) m.once('moveend', () => { if (lastBottom.current === insetBottom) refit(); });
                return;
            }
            if (performance.now() - flewAt.current < 150) return;
            m.panBy([0, shift / 2], reducedMotion() ? { animate: false } : { duration: 0.45, easeLinearity: 0.25 });
        });
        return () => cancelAnimationFrame(frame);
    }, [insetBottom, paused]);  // eslint-disable-line react-hooks/exhaustive-deps

    // How far a loop of the chosen length usually reaches from the start: a dashed circle that follows the slider
    useEffect(() => {
        const m = map.current;
        if (!m || !reach) return undefined;
        const colour = ROUTE_LINES[(BASEMAPS[basemap] || BASEMAPS.satellite).tone].shortest;      // white on imagery, grey on light maps
        const circle = L.circle([reach.lat, reach.lng], {
            pane: 'routes', renderer: renderers.current.routes, radius: reach.radius_m, interactive: false,
            color: colour, weight: 2.5, opacity: 1, dashArray: '9 8', fillColor: colour, fillOpacity: 0.08,
        }).addTo(m);
        return () => circle.remove();
    }, [reach?.lat, reach?.lng, reach?.radius_m, basemap]);  // eslint-disable-line react-hooks/exhaustive-deps

    // Pick a point up and move it: a mouse carries it as soon as it moves; a finger holds it HOLD_MS first (moving before that
    // pans the map, as usual). Where it is let go it moves to (the page plans again, even while it is still planning: the last
    // place wins). A tap on it does nothing (it does not drop another point).
    function holdToMove(marker, which) {
        const el = marker.getElement();
        if (!el) return;
        el.classList.add('point-hold');
        el.addEventListener('click', e => e.stopPropagation());
        // Leaflet drags the map from the touch events on a touch screen (iOS), not the pointer ones: a finger on the point
        // must not reach it, or the map pans under the point instead of the point moving (the pointer handler pans it)
        el.addEventListener('touchstart', e => { if (latest.current.onPointMove) e.stopPropagation(); }, { passive: true });
        el.addEventListener('pointerdown', e => {
            const m = map.current;
            if (!m || !latest.current.onPointMove || (e.pointerType === 'mouse' && e.button !== 0) || grab.current) return;
            e.stopPropagation();                    // not the map's own drag: this pointer is the point's now
            e.preventDefault();
            el.setPointerCapture?.(e.pointerId);
            grab.current = true;
            el.dataset.held = 'press';
            const mouse = e.pointerType === 'mouse';
            const id = e.pointerId, from = marker.getLatLng(), start = { x: e.clientX, y: e.clientY };
            let mode = 'wait', last = start, offset = null;
            const lift = () => {
                mode = 'drag';
                el.dataset.held = 'lifted';
                marker.setZIndexOffset(1000);
                m.getContainer().classList.add('point-dragging');
                // where on the point it was taken, so it does not jump under the pointer
                offset = m.latLngToContainerPoint(from).subtract(m.mouseEventToContainerPoint({ clientX: last.x, clientY: last.y }));
                if (!mouse) navigator.vibrate?.(8);
            };
            const timer = mouse ? null : setTimeout(lift, HOLD_MS);
            const move = ev => {
                if (ev.pointerId !== id) return;
                const at = { x: ev.clientX, y: ev.clientY }, far = Math.hypot(at.x - start.x, at.y - start.y);
                if (mode === 'wait' && mouse && far > DRAG_PX) lift();
                else if (mode === 'wait' && far > HOLD_SLOP_PX) {
                    mode = 'pan';
                    clearTimeout(timer);
                    delete el.dataset.held;
                }
                if (mode === 'pan') m.panBy([last.x - at.x, last.y - at.y], { animate: false });
                else if (mode === 'drag') marker.setLatLng(m.containerPointToLatLng(m.mouseEventToContainerPoint(ev).add(offset)));
                last = at;
            };
            const end = ev => {
                if (ev.pointerId !== id) return;
                clearTimeout(timer);
                el.removeEventListener('pointermove', move);
                el.removeEventListener('pointerup', end);
                el.removeEventListener('pointercancel', end);
                delete el.dataset.held;
                marker.setZIndexOffset(0);
                m.getContainer().classList.remove('point-dragging');
                grab.current = false;
                const stale = markers.current.stale;
                markers.current.stale = false;
                if (mode === 'drag') {
                    const to = marker.getLatLng(), onMove = latest.current.onPointMove;
                    const moved = ev.type === 'pointerup' && m.latLngToContainerPoint(to).distanceTo(m.latLngToContainerPoint(from)) > 2;
                    if (moved && onMove && onMove(which, { lat: to.lat, lng: to.lng }) !== false) {
                        markers.current.dropped = pointKey(to);    // drawn again with the new points, already in place
                        return;
                    }
                    marker.setLatLng(from);
                } else if (mode === 'wait' && ev.type === 'pointerup' && !mouse) {
                    // a tap on a touch screen: its name, and how to move it
                    tipped.current = { key: pointKey(from), until: Date.now() + 2600 };
                    showTip(el, tipped.current.until);
                }
                if (stale) drawLatest.current?.();     // the points changed while this one was held
            };
            el.addEventListener('pointermove', move);
            el.addEventListener('pointerup', end);
            el.addEventListener('pointercancel', end);
        });
    }

    // The name on a tapped point, until `until`. The points are drawn anew whenever any of them changes (a new fix of the
    // rider's place, a name found), so the label is put back on the new marker of the same point
    function showTip(el, until) {
        const left = until - Date.now();
        if (!el || left <= 0) return;
        clearTimeout(el.tipTimer);
        el.dataset.tip = '';
        el.tipTimer = setTimeout(() => { delete el.dataset.tip; }, left);
    }

    const movable = !!onPointMove;
    function drawPoints() {
        const m = map.current;
        if (!m) return;
        const previous = markers.current;
        previous.group?.remove();
        // Markers (not circle markers): the vector layer is scaled while the map flies and redrawn only once it stops, so a
        // dot sized in pixels on it swells to a huge disc on a long zoom (to the rider, from the whole state)
        const tip = p => (movable ? holdTip(p.name || (p.here ? 'Your location' : 'Dropped pin')) : '');
        const end = (p, color) => L.marker(p, { pane: 'markers', interactive: false, keyboard: false, icon: pinIcon(color, null, END_PIN, tip(p)) });
        const origin = points?.origin && end(points.origin, ROUTE_LINES.light.shortest);
        const destination = points?.destination && end(points.destination, ROUTE_LINES.light.preferred);
        // the stops are pins with their number and colour (amber to blue), as in the fields; an empty stop keeps its place,
        // so the numbers stay
        const pin = (p, i) => L.marker(p, {
            pane: 'markers', interactive: false, keyboard: false,
            icon: pinIcon(stopColour(i), i + 1, STOP_PIN, tip(p)),
        });
        const stops = (points?.via || []).map((p, i) => p && pin(p, i));
        const group = L.layerGroup([origin, destination, ...stops].filter(Boolean)).addTo(m);
        if (movable) {
            if (origin) holdToMove(origin, 'origin');
            if (destination) holdToMove(destination, 'destination');
            stops.forEach((marker, i) => { if (marker) holdToMove(marker, `via${i}`); });
            const t = tipped.current;
            const again = t && t.until > Date.now() && [origin, destination, ...stops].find(mk => mk && pointKey(mk.getLatLng()) === t.key);
            if (again) showTip(again.getElement(), t.until);
        }
        // a point that appears (or moves) pops in; one just dragged there is already in place
        const dropped = previous.dropped;
        const stopKeys = (points?.via || []).map(p => pointKey(p));
        const fresh = (p, before) => pointKey(p) !== before && pointKey(p) !== dropped;
        if (!paused) {
            if (origin && fresh(points.origin, previous.origin)) pop(origin, true);
            if (destination && fresh(points.destination, previous.destination)) pop(destination, true);
            stops.forEach((marker, i) => { if (marker && fresh(points.via[i], previous.via?.[i])) pop(marker, true); });
        }
        markers.current = { group, origin: pointKey(points?.origin), destination: pointKey(points?.destination), via: stopKeys };
    }
    drawLatest.current = drawPoints;
    useEffect(() => {
        // a point in the hand is not taken from under it: the points are drawn once it is let go
        if (grab.current) { markers.current.stale = true; return; }
        drawPoints();
    }, [points, movable, paused]);  // eslint-disable-line react-hooks/exhaustive-deps

    // The rider: a blue dot with a white ring, a pale circle for how far off the fix may be, and a cone for the way they face.
    // Made once, then moved and turned in place (the cone's turn is animated by the CSS), so a fix every second costs nothing.
    const rider = useRef(null);
    useEffect(() => {
        const m = map.current;
        if (!m) return undefined;
        if (!me) { rider.current?.group.remove(); rider.current = null; latest.current.onMeCentred?.(false); return undefined; }
        if (!rider.current) {
            const icon = L.divIcon({
                className: 'me-icon', iconSize: [64, 64], iconAnchor: [32, 32],
                html: '<div class="me"><i class="me-beam"></i><i class="me-dot"></i></div>',
            });
            const marker = L.marker([me.lat, me.lng], { pane: 'markers', icon, interactive: false, keyboard: false, zIndexOffset: -1000 });   // under the pins: a start set to it stands on it
            const halo = L.circle([me.lat, me.lng], {
                pane: 'markers', renderer: renderers.current.markers, radius: me.accuracy || 1, interactive: false,
                stroke: false, fillColor: '#1a73e8', fillOpacity: 0.14,
            });
            rider.current = { group: L.layerGroup([halo, marker]).addTo(m), marker, halo };
        }
        const { marker, halo } = rider.current;
        marker.setLatLng([me.lat, me.lng]);
        halo.setLatLng([me.lat, me.lng]);
        halo.setRadius(me.accuracy || 1);
        const beam = marker.getElement()?.querySelector('.me-beam');
        if (beam) {
            beam.style.setProperty('--heading', `${me.heading ?? 0}deg`);
            beam.hidden = me.heading === null || me.heading === undefined;
        }
        reportCentred();
    }, [me?.lat, me?.lng, me?.accuracy, me?.heading, !me]);  // eslint-disable-line react-hooks/exhaustive-deps

    // Street photos on the selected route: a dot on the road with the photo above it, which opens it in the street viewer.
    // Built from DOM nodes (the addresses come from outside) and only for https addresses.
    useEffect(() => {
        const m = map.current;
        if (!m || !shots?.length) return undefined;
        const secure = url => typeof url === 'string' && url.startsWith('https://');
        const markers = shots.filter(s => secure(s.photo?.thumb)).map((s, i) => {
            const root = document.createElement('div');
            root.className = 'shot';
            const card = document.createElement('div');
            card.className = 'shot-card';
            card.title = s.photo.is_pano ? '360° street photo from Mapillary (CC BY-SA). Open it to look around and walk along the street.'
                : 'Street photo from Mapillary (CC BY-SA). Open it to walk along the street.';
            const img = document.createElement('img');
            img.alt = 'Street photo along the route';
            img.width = 120; img.height = 80; img.draggable = false;
            // a panorama is the whole way round: the card shows its middle (a quarter of it across, from the larger picture)
            const pano = s.photo.is_pano && secure(s.photo.large);
            img.src = pano ? s.photo.large : s.photo.thumb;
            let pic = img;
            if (pano) {
                pic = document.createElement('span');
                pic.className = 'shot-pano';
                const mark = document.createElement('b');
                mark.textContent = '360°';
                pic.append(img, mark);
            }
            const caption = document.createElement('span');
            caption.className = 'shot-cap';
            const year = s.photo.captured_at ? new Date(s.photo.captured_at).getUTCFullYear() : '';
            caption.textContent = `${year ? `${year} · ` : ''}Mapillary CC BY-SA`;
            card.append(pic, caption);
            const dot = document.createElement('i');
            dot.className = 'shot-dot';
            root.append(card, dot);
            const icon = L.divIcon({ className: 'shot-icon', iconSize: [0, 0], html: root });
            const marker = L.marker([s.lat, s.lng], { pane: 'markers', icon, keyboard: false, interactive: true, bubblingMouseEvents: false, zIndexOffset: 1000 - i });
            marker.on('click', () => latest.current.onShot?.(s));
            return marker;
        });
        const group = L.layerGroup(markers).addTo(m);
        // Cards are 124 x 100 px: when zoomed out two would overlap, so a card goes below its dot when above is taken, in the order of the fit
        const W = 124, H = 100, GAP = 13;
        const arrange = () => {
            const taken = [];
            const clash = (a, b) => a[0] < b[2] && b[0] < a[2] && a[1] < b[3] && b[1] < a[3];
            markers.forEach(marker => {
                const p = m.latLngToContainerPoint(marker.getLatLng());
                const above = [p.x - W / 2, p.y - GAP - H, p.x + W / 2, p.y - GAP];
                const below = [p.x - W / 2, p.y + GAP, p.x + W / 2, p.y + GAP + H];
                const useBelow = taken.some(t => clash(above, t)) && !taken.some(t => clash(below, t));
                taken.push(useBelow ? below : above);
                marker.getElement()?.querySelector('.shot')?.classList.toggle('below', useBelow);
            });
        };
        arrange();
        m.on('zoomend moveend', arrange);
        return () => { m.off('zoomend moveend', arrange); group.remove(); };
    }, [shots]);

    // Where the photo in the street viewer was taken: a green dot with a cone for the way the camera faced. It turns the short
    // way round, and the map moves along when the walk leaves the open part of the map.
    const viewerMark = useRef(null);
    const viewerHeading = useRef(null);
    useEffect(() => {
        const m = map.current;
        if (!m) return;
        if (!viewer) { viewerMark.current?.remove(); viewerMark.current = null; viewerHeading.current = null; return; }
        if (!viewerMark.current) {
            const icon = L.divIcon({ className: 'sv-mark-icon', iconSize: [56, 56], iconAnchor: [28, 28], html: '<div class="sv-mark"><i></i><i></i></div>' });
            viewerMark.current = L.marker([viewer.lat, viewer.lng], { pane: 'markers', icon, interactive: false, keyboard: false, zIndexOffset: 2000 }).addTo(m);
        }
        viewerMark.current.setLatLng([viewer.lat, viewer.lng]);
        const cone = viewerMark.current.getElement()?.querySelector('.sv-mark i');
        if (cone) {
            const has = typeof viewer.compass === 'number';
            if (has) {
                const last = viewerHeading.current;
                viewerHeading.current = last === null ? viewer.compass : last + ((((viewer.compass - last) % 360) + 540) % 360) - 180;
                cone.style.setProperty('--heading', `${viewerHeading.current}deg`);
            }
            cone.hidden = !has;
        }
        const i = latest.current.inset || {}, size = m.getSize(), p = m.latLngToContainerPoint([viewer.lat, viewer.lng]);
        const left = (i.left ?? 0) + 40, right = size.x - (i.right ?? 0) - 40, top = (i.top ?? 0) + 40, bottom = size.y - (i.bottom ?? 0) - 40;
        if (right > left && bottom > top && (p.x < left || p.x > right || p.y < top || p.y > bottom)) {
            m.panBy([p.x - (left + right) / 2, p.y - (top + bottom) / 2], reducedMotion() ? { animate: false } : { duration: 0.5 });
        }
    }, [viewer?.lat, viewer?.lng, viewer?.compass, !viewer]);  // eslint-disable-line react-hooks/exhaustive-deps
    useEffect(() => () => { viewerMark.current?.remove(); }, []);

    const heatValues = routeHeat ? values : null;
    // Route lines: a solid line (the shortest route dashed) on an edge a deeper shade of its colour, so it stands out on the
    // dark imagery and the light maps alike (as Google draws routes), and a wide invisible line on top that catches the
    // pointer. Once there are several routes only the selected one stands out, with chevrons for the way it runs; the
    // others step back (thin and faint) until one is pointed at or clicked. The selected route is drawn last, on top;
    // routes not seen before grow in one after another.
    useEffect(() => {
        const m = map.current;
        if (!m) return;
        const state = lines.current;
        state.stops.forEach(stop => stop());
        state.stops = [];
        state.group?.remove();
        state.group = null;
        if (!routes?.length) { state.drawn.clear(); return; }
        const tone = (BASEMAPS[basemap] || BASEMAPS.satellite).tone;
        const look = routeColours || routePalette(null);
        const palette = look[tone];
        const ordered = [...routes].sort((a, b) => (a.kind === selected) - (b.kind === selected));
        const group = L.layerGroup().addTo(m);
        const fresh = [];
        const colorFor = colors || (v => v);
        const several = routes.length > 1;
        // Where a changed route leaves the original: one white band under those stretches (22px; the 16px pale yellow one
        // at 0.45 was lost on the satellite photos)
        if (!faded) {
            for (const path of changed || []) {
                L.polyline(path, {
                    pane: 'routes', renderer: renderers.current.routes, lineCap: 'round', lineJoin: 'round', interactive: false,
                    color: '#ffffff', weight: 22, opacity: tone === 'dark' ? 0.72 : 0.8, className: 'route-changed',
                }).addTo(group);
            }
        }
        for (const r of ordered) {
            const path = r.geometry.coordinates.map(([lon, lat]) => [lat, lon]);
            const on = r.kind === selected && !faded;
            const back = !on && !faded && several;           // another route of the set: faint until clicked
            const dim = faded || (chosen && r.kind !== chosen);
            const weight = on ? 6 : back ? 3.5 : 4.25;
            // The selected route in the heatmap's colours, stretch by stretch, on a casing that sets it off the map
            const stretches = on && heatValues ? heatStretches(r.geometry.coordinates, heatValues) : [];
            const heated = stretches.length > 0;
            const dashed = r.kind === 'shortest' && !heated;     // the base route: plain square-ended dashes
            const edgeOpacity = dim ? 0.22 : back ? 0.2 : heated ? (tone === 'dark' ? 0.7 : 0.6) : r.kind === 'shortest' ? 0.6 : 0.95;
            const lineOpacity = dim ? 0.35 : back ? 0.42 : 1;
            const edgeWidth = weight + (heated ? 4 : 3);
            const edge = L.polyline(path, {
                pane: 'routes', renderer: renderers.current.routes, lineCap: 'round', lineJoin: 'round', interactive: false,
                color: heated ? (tone === 'dark' ? '#121318' : '#1f2128') : look.edges[r.kind], weight: edgeWidth, opacity: edgeOpacity,
            }).addTo(group);
            const isFresh = !state.drawn.has(routeKey(r));
            const line = heated ? null : L.polyline(path, {
                pane: 'routes', renderer: renderers.current.routes, lineCap: dashed ? 'butt' : 'round', lineJoin: dashed ? 'miter' : 'round', interactive: false,
                color: palette[r.kind], weight, opacity: lineOpacity, dashArray: dashed ? (on ? '12 7' : '9 6') : undefined,
            }).addTo(group);
            // a new route grows in as its casing; its colours follow once it has grown (route-heat in global.css)
            const parts = stretches.map(part => L.polyline(part.path, {
                pane: 'routes', renderer: renderers.current.routes, lineCap: 'round', lineJoin: 'round', interactive: false,
                color: colorFor(part.value), weight, opacity: dim ? 0.35 : 1, className: isFresh ? 'route-heat fresh' : 'route-heat',
            }).addTo(group));
            // Traffic on the streets beside this route, painted over its own colour (its edge still shows which route it is)
            if (traffic?.route_kind === r.kind && !faded) {
                for (const part of cutRoute(r.geometry.coordinates, traffic.spans)) {
                    L.polyline(part.path, {
                        pane: 'routes', renderer: renderers.current.routes, lineCap: 'butt', lineJoin: 'round', interactive: false,
                        color: TRAFFIC_COLORS[part.status], weight: weight + 1, opacity: 1,
                    }).addTo(group);
                }
            }
            // The way the selected route runs: white chevrons with a thin dark outline, so they show on any colour under them
            // (the pale lines over the imagery, the deep ones on the light maps, the heatmap's colours from blue through
            // near-white). A new route shows them once it has grown.
            if (on && path.length > 1) {
                const arrows = L.layerGroup().addTo(group);
                let first = isFresh && !reducedMotion();
                const draw = () => {
                    arrows.clearLayers();
                    if (!m._loaded) return;            // no view yet (a fresh map): drawn at the first zoomend, once it has one
                    for (const chevron of chevrons(m, path)) {
                        const strokes = [['#15161b', 4.5, dim ? 0.2 : 0.55], ['#ffffff', 2.25, dim ? 0.4 : 1]].map(([color, w, opacity]) => L.polyline(chevron, {
                            pane: 'routes', renderer: renderers.current.routes, lineCap: 'round', lineJoin: 'round', interactive: false,
                            color, weight: w, opacity, className: 'route-arrow',
                        }).addTo(arrows));
                        if (first && !paused) for (const stroke of strokes) stroke.getElement?.()?.animate?.([{ opacity: 0 }, { opacity: 1 }], { duration: 260, delay: 900, easing: 'ease-out', fill: 'backwards' });
                    }
                    first = false;
                };
                draw();
                m.on('zoomend', draw);
                state.stops.push(() => m.off('zoomend', draw));
            }
            const hit = L.polyline(path, {
                pane: 'routes', renderer: renderers.current.routes, color: '#000000', weight: 22, opacity: 0, interactive: true, bubblingMouseEvents: false,
            }).addTo(group);
            const nearest = latlng => {
                const p = m.latLngToLayerPoint(latlng);
                let best = null, bestD = Infinity;
                for (let i = 1; i < path.length; i++) {
                    const q = L.LineUtil.closestPointOnSegment(p, m.latLngToLayerPoint(path[i - 1]), m.latLngToLayerPoint(path[i]));
                    const d = q.distanceTo(p);
                    if (d < bestD) { bestD = d; best = q; }
                }
                return best ? m.layerPointToLatLng(best) : latlng;
            };
            // Under the pointer the line thickens a little (no card: a click pins the route's card)
            // a faint route comes forward while it is pointed at
            const strokes = [line, ...parts].filter(Boolean);
            const thicken = by => {
                for (const stroke of strokes) stroke.setStyle({ weight: weight + by, ...(back ? { opacity: by ? 0.9 : lineOpacity } : {}) });
                edge.setStyle({ weight: edgeWidth + by, ...(back ? { opacity: by ? 0.6 : edgeOpacity } : {}) });
            };
            hit.on('mouseover', e => { thicken(1.75); latest.current.onRouteHover?.(r.kind, nearest(e.latlng)); });
            hit.on('mouseout', () => { thicken(0); latest.current.onRouteHover?.(null); });
            hit.on('click', e => latest.current.onRouteSelect?.(r.kind, nearest(e.latlng)));
            // a phone: a route tapped twice opens the conversation to it (page.jsx tapRoute), so the map does not zoom in too
            hit.on('dblclick', e => { if (latest.current.simplified) L.DomEvent.stop(e); });
            if (isFresh) fresh.push([r, path, [edge, line].filter(Boolean)]);
        }
        // Grow in route order (shortest first), a short beat apart
        const order = ['shortest', 'efficient', 'balanced', 'preferred'];
        fresh.sort((a, b) => order.indexOf(a[0].kind) - order.indexOf(b[0].kind)).forEach(([r, path, drawn], i) => {
            if (!paused) state.stops.push(grow(m, drawn, path, i * 110));
            state.drawn.add(routeKey(r));
        });
        state.group = group;
    }, [routes, changed, selected, chosen, basemap, faded, traffic, routeColours, heatValues, colors, paused]);

    // Fly to the routes, keeping them clear of the panels (focusedKey, focusMoving: above); room: more kept clear on a side
    // for this focus alone (the tour's card beside the routes)
    const focusSpace = !simplified || window.innerHeight - (inset?.top || 0) - (inset?.bottom || 0) >= 120;
    const paddingFor = (i, room = {}) => ({
        paddingTopLeft: [(i.left ?? 0) + 40 + (room.left || 0), (i.top ?? 0) + 40 + (room.top || 0)],
        paddingBottomRight: [(i.right ?? 0) + 40 + (room.right || 0), (i.bottom ?? 0) + 40 + (room.bottom || 0)],
    });
    // the last focus framed again for the open part as it is now (a phone's card moved while the map flew)
    const refit = () => {
        const m = map.current, f = flown.current;
        if (!m || !f || latest.current.paused) return;
        const i = latest.current.inset || {};
        f.bottom = i.bottom ?? 0;
        m.fitBounds(f.bounds, { ...paddingFor(i, f.room), animate: !reducedMotion() });
    };
    useEffect(() => {
        const m = map.current;
        if (!m || paused || !focusSpace || !focus?.points?.length || focusedKey.current === focus.key) return;
        focusedKey.current = focus.key;
        const i = latest.current.inset || {};
        const options = paddingFor(i, focus.room);
        const bounds = L.latLngBounds(focus.points);
        const size = m.getSize();
        // ifHidden: only when a point is out of sight (off the map, or under a panel); a place typed in view leaves it be
        if (focus.ifHidden && placed.current && m._loaded) {
            const seen = focus.points.every(p => {
                const c = m.latLngToContainerPoint(p);
                return c.x >= (i.left ?? 0) && c.y >= (i.top ?? 0) && c.x <= size.x - (i.right ?? 0) && c.y <= size.y - (i.bottom ?? 0);
            });
            if (seen) return;
        }
        flewAt.current = performance.now();
        flown.current = { bounds, room: focus.room, bottom: i.bottom ?? 0 };
        // Flying needs a current view and a size; the very first placement (a ride opened while the map loads) jumps there
        if (!placed.current || !m._loaded || !size.x || !size.y || reducedMotion()) m.fitBounds(bounds, { ...options, animate: false });
        else {
            // set first: a move that ends at once (nothing to animate) comes to rest inside the call (moveend, above)
            focusMoving.current = true;
            // settle: the map already flew close (to a ride's two ends while it loaded): adjust, rather than fly again
            if (focus.settle) m.fitBounds(bounds, { ...options, animate: true });
            else if (focus.glide) m.flyToBounds(bounds, { ...options, duration: focus.glide, easeLinearity: 0.25 });
            else {
                // Somewhere in view (another ride in the same area, the routes of this one): a quick glide and zoom, so the
                // imagery stays sharp. Only a place out of sight is flown to (out, across and in).
                const target = m._getBoundsCenterZoom(bounds, options);
                const near = m.getBounds().intersects(bounds) && Math.abs(target.zoom - m.getZoom()) <= 4;
                if (near) m.fitBounds(bounds, { ...options, animate: true });
                else m.flyToBounds(bounds, { ...options, duration: 0.9, easeLinearity: 0.35 });
            }
        }
        placed.current = true;
    }, [focus?.key, paused, focusSpace]);  // eslint-disable-line react-hooks/exhaustive-deps

    // Pixel position of a point on the map, for the overlay (null until the map has a view)
    const project = useCallback(latlng => {
        if (!placed.current || !map.current || !latlng) return null;
        return map.current.latLngToContainerPoint(latlng);
    }, [view]);  // eslint-disable-line react-hooks/exhaustive-deps

    // The credits of the map on screen (kept here, not by Leaflet: the street map's plugin adds its own and never takes it off)
    const credit = (BASEMAPS[basemap] || BASEMAPS.satellite).vector && !streetFailed ? 'street' : 'esri';
    const [creditsFor, setCreditsFor] = useState(credit);
    if (creditsFor !== credit) { setCreditsFor(credit); setCreditsOpen(true); }     // another map's credits: shown again
    useEffect(() => {
        creditsTimer.current = setTimeout(() => setCreditsOpen(false), CREDITS_MS);
        return () => clearTimeout(creditsTimer.current);
    }, [credit]);
    const toggleCredits = () => { clearTimeout(creditsTimer.current); setCreditsOpen(open => !open); };

    return (
        <div className="map-wrap">
            <div ref={container} className="map" />
            <div className={zooming ? 'map-overlay zooming' : 'map-overlay'}>{overlay?.(project)}</div>
            <div className={creditsOpen ? 'map-credits open' : 'map-credits'}>
                {credit === 'street'
                    ? <span className="map-credits-text" dangerouslySetInnerHTML={{ __html: MAP_ATTRIBUTION }} />
                    : <span className="map-credits-text">Imagery © Esri</span>}
                <button type="button" className="map-credits-toggle" aria-label="Map credits" aria-expanded={creditsOpen} onClick={toggleCredits}>i</button>
            </div>
        </div>
    );
}
