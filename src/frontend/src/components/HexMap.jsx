'use client';
// The Leaflet map: a satellite, vector street (mapStyle.js) or plain grey basemap, with the H3 cells (HexField), the ride's
// points and the route lines on top. The selected route can be coloured by its scores, and hovering or clicking a line is
// reported so the page can show that route's card.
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

// Esri serves the same tiles from two hosts, and a browser allows only 6 requests per host at a time, so tiles are spread
// over both. Leaflet picks {s} from the tile's position, so each tile always uses the same host and stays cached.
const ESRI = 'https://{s}.arcgisonline.com/ArcGIS/rest/services';
const ESRI_HOSTS = ['server', 'services'];
// A coarse copy of the raster map sits underneath, so tiles still loading show blurred instead of empty. It is shown from
// zoom UNDER_FROM using zoom UNDER_NATIVE tiles, which still covers a flight that passes through city scale.
const UNDER_FROM = 9;
const UNDER_NATIVE = 10;
// Each map must credit its sources. The credits show this long when the map opens or changes style, then fold into an "i".
const CREDITS_MS = 6000;
// MapLibre (about 1 MB) only draws the vector street map. It loads when that map is shown, or once the first raster tiles
// are in, so switching to it stays quick.
let vectorLib = null;
const loadVector = () => (vectorLib ||= import('@maplibre/maplibre-gl-leaflet').then(mod => mod.maplibreGL)
    .catch(error => { vectorLib = null; throw error; }));
// The street map is vector, with place names as text layers inside it; the raster maps take names from a separate tile
// layer. fallback is the raster map used if the vector style cannot be loaded.
const BASEMAPS = {
    satellite: { base: `${ESRI}/World_Imagery/MapServer/tile/{z}/{y}/{x}`, native: 19, tone: 'dark',
        labels: `${ESRI}/Reference/World_Boundaries_and_Places/MapServer/tile/{z}/{y}/{x}`, labelsNative: 18 },
    street: { vector: true, tone: 'light', fallback: `${ESRI}/World_Street_Map/MapServer/tile/{z}/{y}/{x}`, native: 19 },
    plain: { base: `${ESRI}/Canvas/World_Light_Gray_Base/MapServer/tile/{z}/{y}/{x}`, native: 16, tone: 'light',
        labels: `${ESRI}/Canvas/World_Light_Gray_Reference/MapServer/tile/{z}/{y}/{x}`, labelsNative: 16 },
};
// On phones Leaflet loads tiles only once the map stops and fetches none past the edges, so a swipe showed blank edges
// and a swipe back reloaded what had just been there. Here tiles load while moving (every 100 ms at most), `ahead` rings
// past the edges are prefetched except while zooming, and three extra rows of old tiles are kept for a swipe back.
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

// Raster place names are transparent images of text, so a placeholder tile from another zoom shows through them. Leaflet
// keeps placeholders up to five levels away; names allow only one, since text from further off is 4 to 32 times too big
// or small.
const NamesLayer = Tiles.extend({
    _retainParent(x, y, z, minZoom) { return L.TileLayer.prototype._retainParent.call(this, x, y, z, Math.max(minZoom, z - 1)); },
    _retainChildren(x, y, z, maxZoom) { L.TileLayer.prototype._retainChildren.call(this, x, y, z, Math.min(maxZoom, z + 1)); },
});

// Touch gestures that carry on after the fingers lift, like a native maps app; a mouse keeps Leaflet's own glide.
// A released drag keeps the finger's speed and eases to a stop over about 1.5 s, where Leaflet's glide starts at half
// speed and stops short. Speed comes from the events' own timestamps, so a busy frame that delivers several moves at
// once cannot turn a short drag into a throw. A released pinch carries on up to one more level around the fingers.
const FLING_GLIDE = 450, FLING_CURVE = 3, FLING_MAX = 6;   // ms of glide per px/ms of speed; ease-out power; max speed in px/ms
const PINCH_CARRY = 120;                                    // ms; a pinch carries on as far as its speed would go in this time
function flingAndCarry(m) {
    let trail = [], touch = false;
    // A finger gets this fling and a whole level per double tap; a mouse gets Leaflet's glide and half a level.
    // Leaflet reads both options when the drag ends or the double click arrives.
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
        // panBy moves the view, opposite to the map. Its ease-out starts at distance × power / duration, which equals the
        // finger's speed, and maxBounds stops it at the top and bottom of the world like a drag.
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
    // Leaflet binds this when a pinch starts and ends the pinch at this._zoom and this._center, so adjust those
    handler._onTouchEnd = function (...args) {
        const span = this._zooming && this._moved ? recent(pinch, performance.now()) : null;
        pinch.length = 0;
        if (span && this._pinchStartLatLng && this._center) {
            const [[t0, z0], [t1, z1]] = span;
            const more = Math.max(-1, Math.min(1, ((z1 - z0) / (t1 - t0)) * PINCH_CARRY));
            const from = this._zoom, to = m._limitZoom(from + more);
            // Keep the place under the fingers fixed: the same offset from the centre at the new zoom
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

// Direction chevrons along the selected route, ARROW_GAP pixels apart at any zoom. Each is aimed along the line over a
// few pixels, so a kink does not twist it.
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

// Grow route lines from start to end on a critically damped spring, so they never run past the end. The path is extended
// frame by frame, so dashes show from the first moment. Growth pauses while the map zooms, since a line redrawn inside a
// layer Leaflet is still scaling drifts off the route. Returns a function that stops the growth.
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

// Pop a point in with a light bounce, or drop a pin in onto its tip
function pop(layer, drop = false) {
    // Leaflet positions a marker's element with a transform, so animate its inner mark instead
    const el = layer instanceof L.Marker ? layer.getElement?.()?.firstElementChild : layer.getElement?.();
    if (!el?.animate || reducedMotion()) return;
    el.style.transformBox = 'fill-box';
    el.style.transformOrigin = drop ? '50% 100%' : 'center';
    const s = springEasing(0.55, 0.42);
    el.animate(drop ? [{ transform: 'translateY(-16px) scale(0.85)', opacity: 0 }, { transform: 'none', opacity: 1 }]
        : [{ transform: 'scale(0.6)', opacity: 0 }, { transform: 'scale(1)', opacity: 1 }], { duration: s.duration, easing: s.easing });
}

// Map pins: a glossy pin with a ground shadow and a white disc in its head. A stop shows its number in a deeper shade of
// its colour, so amber stays readable; start and destination are smaller pins with a coloured dot. The shine gradient is
// white over any colour, so every pin shares it.
const deeper = (hex, k = 0.42) => `#${[1, 3, 5].map(i => Math.round(parseInt(hex.slice(i, i + 2), 16) * (1 - k)).toString(16).padStart(2, '0')).join('')}`;
const pinHtml = (colour, label, [w, h]) => `<span class="pin-body"><svg viewBox="0 0 28 40" width="${w}" height="${h}" aria-hidden="true">`
    + '<defs><radialGradient id="pin-shine" cx="34%" cy="26%" r="70%"><stop offset="0" stop-color="#fff" stop-opacity="0.6"/>'
    + '<stop offset="0.42" stop-color="#fff" stop-opacity="0.06"/><stop offset="1" stop-color="#000" stop-opacity="0.22"/></radialGradient></defs>'
    + `<path d="${PIN_PATH}" fill="${colour}"/><path d="${PIN_PATH}" fill="url(#pin-shine)" stroke="rgba(0,0,0,0.3)" stroke-width="1"/>`
    + '<circle class="pin-disc" cx="14" cy="14" r="8.25"/>'
    + (label == null ? `<circle cx="14" cy="14" r="3.75" fill="${colour}"/>`
        : `<text x="14" y="14.6" text-anchor="middle" dominant-baseline="central" fill="${deeper(colour)}">${label}</text>`)
    + '</svg></span><span class="pin-ground"></span>';
const STOP_PIN = [30, 43], END_PIN = [24, 34];      // px; the tip is at 38/40 of the height
const pinIcon = (colour, label, size, extra) => L.divIcon({
    className: label == null ? 'map-pin end-pin' : 'map-pin', html: pinHtml(colour, label, size) + extra,
    iconSize: size, iconAnchor: [size[0] / 2, Math.round((size[1] * 38) / 40)],
});
// Tooltip over a point: its name on tap or hover, and how to move it
const escapeHtml = text => String(text).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);
const holdTip = name => '<em class="hold-tip">' + (name ? `<b class="tip-name">${escapeHtml(name)}</b>` : '')
    + '<span class="tip-mouse">Drag to move</span><span class="tip-touch">Hold to move</span></em>';
const DRAG_PX = 3;            // a mouse moving a point this far carries it
const HOLD_MS = 200;          // a finger held this long on a point picks it up
const HOLD_SLOP_PX = 10;      // a finger moving further before that pans the map instead

// scan {key, cells, route} sets the cells to score around the shortest route; a new key starts afresh. values maps
// h3_index to a 0..1 match and grows as predictions arrive. heat (off, scan, settle, shown, hidden) drives the cells.
// points {origin, destination, via} hold {lat, lng} or null. onPointMove(which, latlng) returns false to refuse a drop;
// without it the points cannot be dragged.
// routes are GeoJSON LineStrings in [lon, lat]. selected is the pinned route, drawn on top; chosen is the route the
// conversation is about, and the others are dimmed. onRouteHover and onRouteSelect get the kind and the nearest point.
// me {lat, lng, accuracy, heading} is the rider, with no cone when heading is null. onMeCentred(bool) reports whether the
// rider is in the middle of the open map, each time the map stops or the rider moves.
// shots are street photos along the selected route, opened with onShot; viewer {lat, lng, compass} marks the photo open
// in the street viewer. changed holds the stretches where an edited route leaves the original. routeHeat colours the
// selected route by values, against its own range. overlay(project) draws HTML over the map at project(latlng) pixels.
// focus {key, points, settle, ifHidden, glide} frames the points each time key changes. settle only adjusts a close
// view, ifHidden moves only if a point is out of sight, and glide is a slow flight time in seconds for the tour.
// inset {top, right, bottom, left} is the pixels covered by panels. simplified means a phone: the map rests in the
// background and rides are flown to only when there is room. paused means the map is covered.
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
    const grab = useRef(false);                     // a point is pressed or dragged, so don't redraw the points under it
    const drawLatest = useRef(null);                // redraws the points once a dragged point is let go
    const tipped = useRef(null);                    // { key, until } of the point whose name a tap is showing
    const lines = useRef({ group: null, drawn: new Set(), stops: [] });
    const placed = useRef(false);               // the map has a view, from the first fit or focus
    const focusedKey = useRef(null);            // the focus the map was last sent to
    const focusMoving = useRef(false);          // gliding or flying to a focus, until moveend
    const latest = useRef({});
    latest.current = { me, onMeCentred, onPick, onHeatSettled, onRouteHover, onRouteSelect, onPointMove, onShot, onCentre, values, heat, inset, colors, labels, mapColours, areas, paused, simplified };
    const [view, setView] = useState(0);        // bumps when the map moves, so the overlay follows
    const [zooming, setZooming] = useState(false);
    const [streetFailed, setStreetFailed] = useState(false);   // the vector street map failed, so Esri's raster stands in
    const [creditsOpen, setCreditsOpen] = useState(true);
    const creditsTimer = useRef(0);

    // Fit all supported areas as the first view once the map has a size, unless a route was focused first. Reads refs
    // only, so the resize observer can keep the first render's copy.
    function showAreas() {
        const m = map.current, all = latest.current.areas, i = latest.current.inset || {};
        if (!m || latest.current.paused || placed.current || !all?.length || !container.current?.clientWidth) return;
        m.fitBounds(all.flat(), { paddingTopLeft: [i.left ?? 0, i.top ?? 0], paddingBottomRight: [i.right ?? 0, i.bottom ?? 0] });
        placed.current = true;
    }

    // Whether the rider is in the middle of the map area not covered by panels. Reads refs only. The first fix can arrive
    // before the map has a view, which counts as not centred.
    function reportCentred() {
        const m = map.current, who = latest.current.me, size = m?.getSize();
        if (!m || !m._loaded || !who || !size?.x) { latest.current.onMeCentred?.(false); return; }
        const i = latest.current.inset || {};
        const mid = L.point((i.left ?? 0) + (size.x - (i.left ?? 0) - (i.right ?? 0)) / 2, (i.top ?? 0) + (size.y - (i.top ?? 0) - (i.bottom ?? 0)) / 2);
        latest.current.onMeCentred?.(m.latLngToContainerPoint([who.lat, who.lng]).distanceTo(mid) <= 60);
    }

    useEffect(() => {
        // Mouse inertia is capped: a busy frame can squeeze the last moves together and make a short drag throw the map
        // far. A wheel notch is about half a level; Leaflet divides a Mac's wheel by 3x the pixel ratio, so at 90 a notch
        // was only a quarter. maxBounds stops the world being dragged off the top or bottom. Touch is in flingAndCarry.
        const m = L.map(container.current, {
            zoomControl: false, attributionControl: false, zoomSnap: 0.25, zoomDelta: 0.5, wheelPxPerZoomLevel: 30, inertiaMaxSpeed: 600, inertiaDeceleration: 3400,
            maxBounds: L.latLngBounds([-85.05, -1e5], [85.05, 1e5]), maxBoundsViscosity: 1,
        });
        flingAndCarry(m);
        // Don't zoom out past the world filling the map's height, or it shrinks into a strip with grey above and below.
        // The world is 256 px tall at zoom 0 and doubles each level.
        const fitWorld = () => {
            const height = m.getSize().y;
            if (height) m.setMinZoom(Math.max(0, Math.ceil(Math.log2(height / 256) * 4) / 4));
        };
        fitWorld();
        placed.current = false;                 // a fresh map (also after a remount in development) has no view yet
        // Panes keep the order labels < cells < routes < markers however late each layer is added
        m.createPane('labels').style.zIndex = 300;
        m.getPane('labels').style.pointerEvents = 'none';
        // Hide place names during zooms of more than one level, which would blow them up mid-animation; the new level's
        // names fade in as they load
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
        // During flyTo Leaflet only scales the SVG, so routes would swell to many times their width. Redraw them at the
        // current zoom every 50 ms instead.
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
        // Re-measure on resize; the first real size may also fit the areas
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
            // a flight cut short here is flown again once the map shows
            if (focusMoving.current) focusedKey.current = null;
            m?.stop();
            if (layers.current.base?.vector) layers.current.base.getMaplibreMap()?.stop();
            lines.current.stops.forEach(stop => stop());
        } else { m?.invalidateSize({ pan: false }); showAreas(); }
        // While covered, pause the map's own animations. CSS transitions keep running: they are Leaflet's 0.25 s zoom, and
        // one held mid-way leaves a scaled-up layer of names over the next.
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

    // The basemap. The vector map is painted with the chosen colours before it is created, so it never flashes the
    // style's defaults; if its style cannot be loaded, the raster street map stands in.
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
            // Fixed zIndex, since bringToBack does nothing before the map has a view. The coarse layer needs no prefetch.
            const phone = latest.current.simplified;
            layers.current.under = L.tileLayer(url, { subdomains: ESRI_HOSTS, minZoom: UNDER_FROM, maxNativeZoom: UNDER_NATIVE, maxZoom: 19, zIndex: 0, ...(phone && PHONE_TILES) }).addTo(m);
            layers.current.base = new Tiles(url, { subdomains: ESRI_HOSTS, maxNativeZoom: style.native, maxZoom: 19, zIndex: 1, ...tileOptions(phone) }).addTo(m);
            // prefetch MapLibre once the first raster tiles are in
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

    // Place names. The vector map toggles its text layers; the raster maps add or drop a label tile layer.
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

    // The H3 cells. A new scan replaces them, predictions colour them, and the heat mode drives the animation.
    useEffect(() => {
        field.current?.setScan(scan);
        field.current?.setValues(latest.current.values || {});
        field.current?.setMode(latest.current.heat);
    }, [scan?.key]);  // eslint-disable-line react-hooks/exhaustive-deps
    useEffect(() => { field.current?.setValues(values || {}); }, [values]);
    useEffect(() => { field.current?.setMode(heat); }, [heat]);
    useEffect(() => { field.current?.setColors(colors); }, [colors]);

    // When a left panel opens or closes, pan by half the change so the middle of the open map stays put. Skip it if a
    // flight to a route just started, since two camera moves at once make the map judder.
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

    // The same on a phone, vertically, as the conversation card or keyboard rises and falls. A flight in progress is
    // left to land and then refitted for the new inset; while covered, the map waits and slides once it shows.
    const insetBottom = simplified ? inset?.bottom ?? 0 : 0;
    const lastBottom = useRef(insetBottom);
    const flown = useRef(null);         // {bounds, room, bottom} of the last focus flown to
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

    // Drag a point to move it. A mouse picks it up on the first move; a finger must hold HOLD_MS first, and moving sooner
    // pans the map. Each drop replans and the last one wins. A tap on a point never drops another point.
    function holdToMove(marker, which) {
        const el = marker.getElement();
        if (!el) return;
        el.classList.add('point-hold');
        el.addEventListener('click', e => e.stopPropagation());
        // On iOS Leaflet pans from touch events, not pointer events, so stop them here or the map pans under the point
        el.addEventListener('touchstart', e => { if (latest.current.onPointMove) e.stopPropagation(); }, { passive: true });
        el.addEventListener('pointerdown', e => {
            const m = map.current;
            if (!m || !latest.current.onPointMove || (e.pointerType === 'mouse' && e.button !== 0) || grab.current) return;
            e.stopPropagation();                    // this pointer now belongs to the point, not the map drag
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
                // keep the grab offset so the point does not jump under the pointer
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
                    // a tap on a touch screen shows its name and how to move it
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

    // Show a tapped point's name until `until`. Points are redrawn whenever any of them changes, so drawPoints puts the
    // tip back on the new marker.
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
        // Markers, not circle markers: the vector layer is only scaled during a flight, so a pixel-sized dot on it swells
        // into a huge disc on a long zoom
        const tip = p => (movable ? holdTip(p.name || (p.here ? 'Your location' : 'Dropped pin')) : '');
        const end = (p, color) => L.marker(p, { pane: 'markers', interactive: false, keyboard: false, icon: pinIcon(color, null, END_PIN, tip(p)) });
        const origin = points?.origin && end(points.origin, ROUTE_LINES.light.shortest);
        const destination = points?.destination && end(points.destination, ROUTE_LINES.light.preferred);
        // Stops are numbered pins coloured amber to blue, as in the fields. An empty stop keeps its slot so numbers stay.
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
        // new or moved points pop in; one just dragged there is already in place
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
        // don't redraw under a held point; it redraws once let go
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
            const marker = L.marker([me.lat, me.lng], { pane: 'markers', icon, interactive: false, keyboard: false, zIndexOffset: -1000 });   // below the pins, so a start set here stands on it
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
            // for a 360° panorama the card shows the middle quarter of the larger picture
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

    // Where the street viewer's photo was taken: a green dot with a cone for the camera heading. The cone turns the short
    // way round, and the map pans along when the walk leaves the open area.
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
    // Route lines. Each is a line on a darker casing so it reads on imagery and light maps alike, under a wide invisible
    // line that catches the pointer; the shortest route is dashed. With several routes only the selected one stands out,
    // drawn last with chevrons, and the rest stay faint until hovered. New routes grow in one after another.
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
        // A white band under the stretches where a changed route leaves the original. A 16px pale yellow band at 0.45
        // was lost on the satellite photos, hence 22px white.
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
            // The selected route in heatmap colours, stretch by stretch, over a casing that sets it off the map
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
            // a new route grows in as its casing and the colours follow (route-heat in global.css)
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
            // Direction chevrons: white with a thin dark outline so they show on any line colour. On a new route they fade
            // in once it has grown.
            if (on && path.length > 1) {
                const arrows = L.layerGroup().addTo(group);
                let first = isFresh && !reducedMotion();
                const draw = () => {
                    arrows.clearLayers();
                    if (!m._loaded) return;            // no view yet; drawn at the first zoomend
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
            // Hover thickens the line and brings a faint route forward; only a click pins the route's card
            const strokes = [line, ...parts].filter(Boolean);
            const thicken = by => {
                for (const stroke of strokes) stroke.setStyle({ weight: weight + by, ...(back ? { opacity: by ? 0.9 : lineOpacity } : {}) });
                edge.setStyle({ weight: edgeWidth + by, ...(back ? { opacity: by ? 0.6 : edgeOpacity } : {}) });
            };
            hit.on('mouseover', e => { thicken(1.75); latest.current.onRouteHover?.(r.kind, nearest(e.latlng)); });
            hit.on('mouseout', () => { thicken(0); latest.current.onRouteHover?.(null); });
            hit.on('click', e => latest.current.onRouteSelect?.(r.kind, nearest(e.latlng)));
            // on a phone a double tap opens the conversation for the route (page.jsx tapRoute), so don't zoom as well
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

    // Fly to a focus, keeping it clear of the panels. focus.room adds clearance on one side, e.g. for the tour's card.
    const focusSpace = !simplified || window.innerHeight - (inset?.top || 0) - (inset?.bottom || 0) >= 120;
    const paddingFor = (i, room = {}) => ({
        paddingTopLeft: [(i.left ?? 0) + 40 + (room.left || 0), (i.top ?? 0) + 40 + (room.top || 0)],
        paddingBottomRight: [(i.right ?? 0) + 40 + (room.right || 0), (i.bottom ?? 0) + 40 + (room.bottom || 0)],
    });
    // refit the last focus to the current inset, after a phone's card moved during the flight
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
        // with ifHidden, move only if a point is off the map or under a panel
        if (focus.ifHidden && placed.current && m._loaded) {
            const seen = focus.points.every(p => {
                const c = m.latLngToContainerPoint(p);
                return c.x >= (i.left ?? 0) && c.y >= (i.top ?? 0) && c.x <= size.x - (i.right ?? 0) && c.y <= size.y - (i.bottom ?? 0);
            });
            if (seen) return;
        }
        flewAt.current = performance.now();
        flown.current = { bounds, room: focus.room, bottom: i.bottom ?? 0 };
        // Flying needs a current view and size, so the very first placement jumps instead
        if (!placed.current || !m._loaded || !size.x || !size.y || reducedMotion()) m.fitBounds(bounds, { ...options, animate: false });
        else {
            // set first: a move with nothing to animate fires moveend inside the call
            focusMoving.current = true;
            // with settle the map is already close, e.g. at a ride's ends while it loaded, so adjust instead of flying
            if (focus.settle) m.fitBounds(bounds, { ...options, animate: true });
            else if (focus.glide) m.flyToBounds(bounds, { ...options, duration: focus.glide, easeLinearity: 0.25 });
            else {
                // A target in view gets a quick pan and zoom so the imagery stays sharp; only one out of sight gets a
                // full flight out, across and in.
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

    // Map credits are drawn here, not by Leaflet, because the street map plugin adds its own and never removes it
    const credit = (BASEMAPS[basemap] || BASEMAPS.satellite).vector && !streetFailed ? 'street' : 'esri';
    const [creditsFor, setCreditsFor] = useState(credit);
    if (creditsFor !== credit) { setCreditsFor(credit); setCreditsOpen(true); }     // a new basemap shows its credits again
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
