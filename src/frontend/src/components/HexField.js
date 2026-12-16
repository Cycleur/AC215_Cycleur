// The H3 cells on the map, drawn on one canvas that is repainted every animation frame (a Leaflet renderer, so it pans
// and zooms with the map). Drawing the cells ourselves is what lets the scan move smoothly:
//
//   scan    every cell that will be predicted appears as frosted glass, rippling out from the shortest route, with a band
//           of light sweeping outward over it. A "front" travels outward from the route as predictions come back; the
//           predicted cells it passes turn into their colours. The front moves on every frame, but not as one even ring:
//           patch by patch (each patch of cells, an H3 parent, is a little ahead or behind the others), so the coloured
//           edge is ragged and grows outward the way a computation fills in, never
//           faster than MIN_REVEAL seconds across. Each cell clicks in with a quick lift and a brief light.
//           Live colours are measured against the cells scored so far, so a coloured cell can change: it blends into its
//           new colour, in a wave outward from the route.
//           Live scores (scan.fill) come back from the GPUs in batches from all over the area, not from the route outward,
//           so the front passes cells still being scored: those are coloured with the mean of the scores back in their
//           patch so far (the whole field's mean if none), and blend into their own colour when it comes. The front still
//           only goes as far as the count of scores back, so the cells beyond it stay empty glass, as with precomputed scores.
//   settle  the routes are in: the front finishes, then the cells fade away from the outside in.
//   shown / hidden   the heatmap toggle: cells come in one after another from the route outward (the same ragged order), and
//           fade from the outside in.
import L from 'leaflet';
import { cellToBoundary, cellToLatLng, cellToParent, getResolution } from 'h3-js';
import { spring, settleTime, reducedMotion } from './spring';
import { matchColor } from './palette';
import { groupLook, mergeLevel } from '@/lib/hex-merge.mjs';

const COLOR_ALPHA = 0.66;
// Each coloured cell has a thin white edge, which sets the cells apart up close. Zoomed out the cells shrink but the
// edge does not, until the edges are most of what is seen and the heatmap turns grey-white: the edge fades out as a
// cell's radius on screen falls from EDGE_FULL_PX to EDGE_NONE_PX, and the colour is laid on a little thicker instead.
const EDGE_FULL_PX = 18, EDGE_NONE_PX = 8, ZOOMED_OUT_ALPHA = 0.14;
const GLASS_RIPPLE = 0.45;       // seconds for the glass to ripple from the route to the farthest cell
const SHEEN_PERIOD = 2.2;        // seconds for one band of light to cross the field
const WAVE_SPREAD = 0.32;        // seconds between the nearest and the farthest cell when showing or hiding
const HOLD_AFTER_SCAN = 0.7;     // seconds the finished heatmap stays before it fades
const FADE_TIME = WAVE_SPREAD + settleTime(1, 0.45);
const RECOLOR_SPREAD = 0.35;     // seconds between the nearest and the farthest cell when colours change
const RECOLOR_RESPONSE = 0.5;    // the blend from the old colour to the new one (a spring without overshoot)
const RECOLOR_TIME = RECOLOR_SPREAD + settleTime(1, RECOLOR_RESPONSE);
// The colours coming in: the front (let out every frame: a tick of 0 ms) takes at least MIN_REVEAL seconds to cross
// the field, and each cell is put PATCH_JAG (its patch) and CELL_JAG (its own) cell sizes ahead or behind, which makes the edge ragged
const TICK_MIN = 0, TICK_MAX = 0, MIN_REVEAL = 2.6, PATCH_JAG = 3.2, CELL_JAG = 0.9;
const SHOW_SPREAD = 0.9;         // the toggle: seconds from the nearest cell to the farthest, each on its own (no batches)
const SHOW_TIME = SHOW_SPREAD + settleTime(1, 0.2);

// A steady number in 0..1 for an H3 index (FNV-1a), so a cell and its patch keep their place from one scan to the next
function hash(text) {
    let h = 2166136261;
    for (let i = 0; i < text.length; i++) h = Math.imul(h ^ text.charCodeAt(i), 16777619);
    return (h >>> 0) / 4294967296;
}

const KY = 110540;               // metres per degree of latitude

function nearest(px, py, line) {
    let best = Infinity;
    for (let i = 2; i < line.length; i += 2) {
        const ax = line[i - 2], ay = line[i - 1], dx = line[i] - ax, dy = line[i + 1] - ay;
        const t = Math.max(0, Math.min(1, ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy || 1)));
        best = Math.min(best, Math.hypot(px - ax - t * dx, py - ay - t * dy));
    }
    return best;
}

export const HexField = L.Renderer.extend({
    options: { padding: 0.15, pane: 'hexes', onSettled: null, colorFor: matchColor },

    initialize(options) {
        L.Renderer.prototype.initialize.call(this, options);
        this._cells = new Map();
        this._sorted = [];
        this._sortedJ = [];
        this._arrived = 0;
        this._maxD = 1;
        this._maxJ = 1;
        this._shownFront = 0;
        this._nextTick = 0;
        this._line = null;
        this._mode = 'off';
        this._groups = new Map();       // the phone, zoomed out: level -> Map(parent id -> parent) (see _groupsAt)
        this._groupsFresh = {};
        this._tick = this._tick.bind(this);
        // While the map is dragged the canvas moves with it; redraw now and then to fill in cells beyond its margin
        this._dragUpdate = L.Util.throttle(this._update, 120, this);
    },

    _initContainer() {
        this._container = L.DomUtil.create('canvas', 'hex-field');
        this._ctx = this._container.getContext('2d');
    },

    _destroyContainer() {
        cancelAnimationFrame(this._raf);
        this._raf = 0;
        L.DomUtil.remove(this._container);
    },

    getEvents() {
        const events = L.Renderer.prototype.getEvents.call(this);
        events.move = this._dragUpdate;               // keep the canvas under the cells while the map is dragged
        // While the map zooms or flies, the canvas is not redrawn (re-projecting every cell at each in-between zoom is
        // what made the flight stutter): Leaflet scales the canvas along, and it is redrawn once the zoom ends
        events.zoomstart = this._zoomStart;
        events.zoomend = this._zoomEnd;
        return events;
    },

    _zoomStart() { this._zooming = true; },

    _zoomEnd() {
        this._zooming = false;
        L.Renderer.prototype._onZoomEnd.call(this);
        this._update();
    },

    _update() {
        if (this._paused) return;
        if ((this._map._animatingZoom || this._zooming) && this._bounds) return;
        L.Renderer.prototype._update.call(this);
        const size = this._bounds.getSize();
        const dpr = Math.min(window.devicePixelRatio || 1, 2);
        L.DomUtil.setPosition(this._container, this._bounds.min);
        if (size.x !== this._w || size.y !== this._h || dpr !== this._dpr) {
            this._w = size.x; this._h = size.y; this._dpr = dpr;
            this._container.style.width = `${size.x}px`;
            this._container.style.height = `${size.y}px`;
        }
        if (!this._raf) this._draw(performance.now());
    },

    // The canvas holds pixels only while there are cells to draw. It is larger than the window and drawn at twice its
    // resolution, so even blank it kept tens of MB of graphics memory; with the map tiles and the panels on top, Chrome
    // ran short while the map zoomed and drew panels blank and tiles missing. (Resizing a canvas clears it, so its size
    // is only set when it changes.)
    _hold(active) {
        const c = this._container;
        const w = active ? Math.round(this._w * this._dpr) : 0, h = active ? Math.round(this._h * this._dpr) : 0;
        if (c.width !== w || c.height !== h) { c.width = w; c.height = h; }
    },

    // ---- data -------------------------------------------------------------------------------------------------------

    setPresentation({ paused = false, simplified = false }) {
        this._paused = paused;
        this._simplified = simplified;
        if (paused || simplified) { cancelAnimationFrame(this._raf); this._raf = 0; }
        // A covered or static field must still finish its lifecycle.
        if ((paused || simplified) && ['settle', 'fade'].includes(this._mode)) {
            this._mode = 'hidden';
            this.options.onSettled?.();
        }
        if (!paused && this._map) { this._update(); this._kick(); }
    },

    // The cells of a new plan (nearest to the route first) and the shortest route as [[lat, lng], ...]
    setScan(scan) {
        this._cells.clear();
        this._sorted = [];
        this._sortedJ = [];
        this._arrived = 0;
        this._line = null;
        this._mode = 'off';
        this._cellM = null;
        this._groups = new Map();
        this._groupsFresh = {};
        this._fill = !!scan?.fill;
        this._patchStats = new Map();                  // patch -> [sum, count] of the scores back (scan.fill)
        this._sum = 0;
        this._count = 0;
        if (scan?.route?.length) {
            this._lat0 = scan.route[0][0];
            this._kx = 111320 * Math.cos((this._lat0 * Math.PI) / 180);
            this._line = scan.route.flatMap(([lat, lng]) => [lng * this._kx, lat * KY]);
        }
        for (const id of scan?.cells ?? []) this._add(id, 0);
        this._resort();
    },

    _add(id, appearAt) {
        const [lat, lng] = cellToLatLng(id);
        const ring = cellToBoundary(id);
        const d = this._line ? nearest(lng * this._kx, lat * KY, this._line) : 0;
        if (this._cellM === null) {                    // the size of a cell (centre to corner), from the first one
            const kx = 111320 * Math.cos((lat * Math.PI) / 180);
            this._cellM = Math.hypot((ring[0][1] - lng) * kx, (ring[0][0] - lat) * KY) || 100;
            this._res = getResolution(id);
        }
        const patch = cellToParent(id, Math.max(0, getResolution(id) - 2));
        const jag = ((hash(patch) - 0.5) * PATCH_JAG + (hash(id) - 0.5) * CELL_JAG) * this._cellM;
        const cell = { id, ring, center: [lat, lng], d, dj: Math.max(0, d + jag), patch, appearAt, arrive: null, reveal: null, value: null, color: null,
            from: null, recolorAt: null, proj: null, z: null };
        this._cells.set(id, cell);
        return cell;
    },

    _resort() {
        this._sorted = [...this._cells.values()].map(c => c.d).sort((a, b) => a - b);
        this._sortedJ = [...this._cells.values()].map(c => c.dj).sort((a, b) => a - b);
        this._maxD = Math.max(1, this._sorted[this._sorted.length - 1] ?? 1);
        this._maxJ = Math.max(1, this._sortedJ[this._sortedJ.length - 1] ?? 1);
    },

    // values: {h3_index: match 0..1 or null}. Grows during a scan; new cells (a wider search) are added on the fly. A cell
    // whose value changes (live colours, measured against the cells scored so far) blends into its new colour.
    setValues(values) {
        const now = performance.now();
        let added = false;
        for (const [id, value] of Object.entries(values)) {
            let cell = this._cells.get(id);
            if (!cell) { cell = this._add(id, now); added = true; }
            if (cell.arrive === null) {
                const filled = cell.reveal !== null ? this._fillValue(cell) : null;   // shown with its patch's mean so far
                cell.arrive = now;
                cell.value = value;
                cell.color = this.options.colorFor(value);
                this._arrived++;
                this._count1(cell.patch, value, 1);
                if (filled !== null) {
                    cell.from = filled;
                    cell.recolorAt = now;
                    this._recolorUntil = now + RECOLOR_TIME * 1000;
                }
            } else if (value !== cell.value) {
                this._count1(cell.patch, cell.value, -1);
                this._count1(cell.patch, value, 1);
                cell.from = this._shownValue(cell, now);
                cell.value = value;
                cell.color = this.options.colorFor(value);
                cell.recolorAt = now + (cell.d / this._maxD) * RECOLOR_SPREAD * 1000;
                this._recolorUntil = now + RECOLOR_TIME * 1000;
            }
        }
        if (added) this._resort();
        this._groupsFresh = {};
        this._kick();
    },

    // The scores back so far, per patch and in all (scan.fill): a score in (sign 1) or out (-1); no score counts for nothing
    _count1(patch, value, sign) {
        if (!this._fill || value === null || value === undefined) return;
        const stats = this._patchStats.get(patch) ?? [0, 0];
        stats[0] += sign * value; stats[1] += sign;
        this._patchStats.set(patch, stats);
        this._sum += sign * value; this._count += sign;
    },

    // What a cell the front has passed but whose score is not back yet shows (scan.fill): the mean of its patch so far,
    // else of the whole field; null when nothing is back (or not filling)
    _fillValue(cell) {
        if (!this._fill) return null;
        const stats = this._patchStats.get(cell.patch);
        if (stats && stats[1] > 0) return stats[0] / stats[1];
        return this._count > 0 ? this._sum / this._count : null;
    },

    // The value a cell shows now: on its way from the old value to the new one while its colour changes
    _shownValue(cell, now) {
        if (cell.recolorAt === null) return cell.value;
        const k = spring((now - cell.recolorAt) / 1000, 1, RECOLOR_RESPONSE);
        if (k > 0.998) { cell.recolorAt = null; return cell.value; }
        if (cell.from === null || cell.value === null) return k < 0.5 ? cell.from : cell.value;     // no score: no blend
        return cell.from + (cell.value - cell.from) * k;
    },

    // colorFor(value) -> CSS colour: a new colour scheme recolours every cell at once
    setColors(colorFor) {
        if (!colorFor || colorFor === this.options.colorFor) return;
        this.options.colorFor = colorFor;
        for (const cell of this._cells.values()) if (cell.arrive !== null) cell.color = colorFor(cell.value);
        this._groupsFresh = {};
        if (!this._raf && this._map) this._draw(performance.now());
    },

    // off | scan | settle | shown | hidden
    setMode(mode) {
        const now = performance.now();
        const previous = this._mode;
        if (mode === previous || (mode === 'hidden' && (previous === 'fade' || previous === 'off'))) return;
        if ((this._simplified || this._paused) && mode === 'settle') {
            this._mode = 'hidden';
            this.options.onSettled?.();
            this._kick();
            return;
        }
        if (this._simplified && mode === 'hidden') { this._mode = mode; this._kick(); return; }
        if (mode === 'scan') {
            this._t0 = now;
            this._front = 0;
            this._shownFront = 0;
            this._nextTick = now;
            this._lastReveal = now;
            for (const cell of this._cells.values()) {
                cell.appearAt = now + (cell.d / this._maxD) * GLASS_RIPPLE * 1000;
                cell.reveal = null;
            }
        } else if (mode === 'hidden') {
            mode = 'fade';
            this._fadeStart = now;
        } else if (mode === 'shown') {
            this._showStart = now;
        }
        this._mode = mode;
        this._kick();
    },

    // ---- drawing ----------------------------------------------------------------------------------------------------

    _kick() {
        if (this._paused) return;
        if (!this._raf && this._map) this._raf = requestAnimationFrame(this._tick);
    },

    _tick(now) {
        this._raf = 0;
        if (this._zooming) { this._kick(); return; }   // hold the picture while the map zooms; keep the loop alive
        if (this._draw(now)) this._kick();
    },

    // Advances the scan front and the mode, then paints. Returns true while anything is still moving.
    _advance(now) {
        const dt = Math.min(0.064, (now - (this._last ?? now)) / 1000);
        this._last = now;
        const mode = this._mode;
        if (mode === 'scan' || mode === 'settle') {
            // The front (in the ragged distances) heads for the farthest cell that is back, never faster than MIN_REVEAL
            // seconds across; what is drawn follows it at each tick (every frame), so the colours flow in
            const n = this._sortedJ.length;
            const target = mode === 'settle' ? this._maxJ : this._arrived ? this._sortedJ[Math.min(this._arrived, n) - 1] : 0;
            const pace = (this._maxJ / MIN_REVEAL) * dt;
            this._front = Math.max(this._front, Math.min(this._front + pace, this._front + (target - this._front) * (1 - Math.exp(-dt / 0.3))));
            if (mode === 'settle' && this._front > this._maxJ - 2) this._front = this._maxJ;
            if (now >= this._nextTick || this._front === this._maxJ) {
                this._shownFront = this._front;
                this._nextTick = now + TICK_MIN + Math.random() * (TICK_MAX - TICK_MIN);
            }
            if (mode === 'settle' && this._shownFront === this._maxJ && now - (this._lastReveal ?? 0) > HOLD_AFTER_SCAN * 1000) {
                this._mode = 'fade';
                this._fadeStart = now;
            }
        } else if (mode === 'fade' && now - this._fadeStart > FADE_TIME * 1000) {
            this._mode = 'hidden';
            this.options.onSettled?.();
        }
        const settling = this._mode === 'shown' && now - this._showStart < SHOW_TIME * 1000;
        const recoloring = now < (this._recolorUntil ?? 0);
        return this._mode === 'scan' || this._mode === 'settle' || this._mode === 'fade' || settling || recoloring;
    },

    _draw(now) {
        if (this._paused) return false;
        const ctx = this._ctx;
        if (!ctx || !this._map || !this._w) return false;
        if (this._simplified) return this._drawStatic();
        const moving = this._advance(now);
        const mode = this._mode;
        const idle = mode === 'off' || mode === 'hidden' || !this._cells.size;
        this._hold(!idle);
        if (idle) return moving;
        ctx.setTransform(this._dpr, 0, 0, this._dpr, 0, 0);
        ctx.clearRect(0, 0, this._w, this._h);

        const map = this._map;
        const zoom = map.getZoom();
        const origin = map.getPixelOrigin();
        const ox = -origin.x - this._bounds.min.x, oy = -origin.y - this._bounds.min.y;
        const scanning = mode === 'scan' || mode === 'settle';
        const still = reducedMotion();               // reduced motion: keep the fades, drop the lift and the light band
        const sheenAt = scanning ? (((now - this._t0) / 1000 / SHEEN_PERIOD) % 1) * 1.6 - 0.3 : 0;
        const t = now / 1000;

        let edge = null;                              // how much of the white edge to draw at this zoom, 0..1
        for (const cell of this._cells.values()) {
            if (cell.z !== zoom) this._project(cell, zoom);
            if (edge === null) {
                const p = cell.proj, radius = Math.hypot(p[2] - p[0], p[3] - p[1]);
                edge = Math.min(1, Math.max(0, (radius - EDGE_NONE_PX) / (EDGE_FULL_PX - EDGE_NONE_PX)));
            }
            const cx = cell.proj[0] + ox, cy = cell.proj[1] + oy;
            if (cx < -60 || cy < -60 || cx > this._w + 60 || cy > this._h + 60) continue;
            const dn = cell.d / this._maxD;

            // How visible the whole cell is: hiding as a wave from the outside in; showing as a wave outward, in the ragged order
            let visible = 1, lift = 1;
            if (mode === 'fade') visible = 1 - spring(t - this._fadeStart / 1000 - (1 - dn) * WAVE_SPREAD, 1, 0.45);
            else if (mode === 'shown') {
                const s = t - this._showStart / 1000 - (cell.dj / this._maxJ) * SHOW_SPREAD;
                visible = spring(s, 1, 0.2);
                lift = 0.78 + 0.22 * spring(s, 0.7, 0.28);
            }
            if (visible < 0.004) continue;

            // Colour: the front reveals a cell once its prediction is back
            if (scanning && cell.reveal === null && cell.dj <= this._shownFront + 1 && (cell.arrive !== null || mode === 'settle' || this._fill)) {
                cell.reveal = now;
                this._lastReveal = now;
            }
            let colour = 0, glass = 0, scale = lift;
            // passed by the front while its live score is still being worked out: its patch's mean so far (scan.fill)
            const filled = cell.arrive === null && cell.reveal !== null ? this._fillValue(cell) : null;
            if (scanning || (mode === 'fade' && cell.reveal !== null) || (mode === 'fade' && cell.arrive === null)) {
                const g = spring(t - cell.appearAt / 1000, 1, 0.55);
                // a revealed cell clicks in: its colour in a fifth of a second, with a quick lift
                const r = cell.reveal === null ? 0 : spring(t - cell.reveal / 1000, 1, 0.2);
                colour = cell.color || filled !== null ? r : 0;
                glass = g * (1 - r);
                scale = cell.reveal === null ? 0.9 + 0.1 * spring(t - cell.appearAt / 1000, 0.7, 0.5)
                    : 0.74 + 0.26 * spring(t - cell.reveal / 1000, 0.7, 0.26);
            } else if (cell.color) {
                colour = 1;
            }

            if (still) scale = 1;
            if (glass > 0.004) {
                const sheen = scanning && !still ? Math.exp(-(((dn - sheenAt) / 0.13) ** 2)) : 0;
                this._path(ctx, cell, ox, oy, scale);
                ctx.globalAlpha = (0.15 + 0.38 * sheen) * glass * visible;
                ctx.fillStyle = '#ffffff';
                ctx.fill();
                ctx.globalAlpha = (0.5 + 0.5 * sheen) * glass * visible;
                ctx.strokeStyle = '#ffffff';
                ctx.lineWidth = 0.9 + 0.6 * sheen;
                ctx.stroke();
            }
            if (colour > 0.004) {
                this._path(ctx, cell, ox, oy, scale);
                ctx.globalAlpha = (COLOR_ALPHA + ZOOMED_OUT_ALPHA * (1 - edge)) * colour * visible;
                ctx.fillStyle = filled !== null ? this.options.colorFor(filled)
                    : cell.recolorAt === null ? cell.color : this.options.colorFor(this._shownValue(cell, now));
                ctx.fill();
                if (edge > 0.02) {
                    ctx.globalAlpha = 0.5 * edge * colour * visible;
                    ctx.strokeStyle = '#ffffff';
                    ctx.lineWidth = 0.6;
                    ctx.stroke();
                }
                const crest = 4 * colour * (1 - colour);           // a brief highlight while the colour arrives
                if (crest > 0.02) {
                    ctx.globalAlpha = 0.28 * crest * visible;
                    ctx.fillStyle = '#ffffff';
                    ctx.fill();
                }
            }
        }
        ctx.globalAlpha = 1;
        return moving;
    },

    // Mobile paints once per data/view change, without cell springs or a scan loop. Only what is near the screen is
    // projected and drawn; with more than MAX_DRAWN cells there (a long ride seen whole), their parents are drawn instead
    // (hex-merge.mjs), so a phone never fills tens of thousands of shapes at once.
    _drawStatic() {
        const active = ['scan', 'shown'].includes(this._mode) && this._cells.size > 0;
        this._hold(active);
        if (!active) return false;
        const ctx = this._ctx, zoom = this._map.getZoom(), origin = this._map.getPixelOrigin();
        const ox = -origin.x - this._bounds.min.x, oy = -origin.y - this._bounds.min.y;
        const view = this._map.getBounds().pad(0.3);          // a little beyond the screen, as the canvas is
        const s = view.getSouth(), n = view.getNorth(), w = view.getWest(), e = view.getEast();
        const near = ({ center: [lat, lng] }) => lat >= s && lat <= n && lng >= w && lng <= e;
        let seen = 0;
        for (const cell of this._cells.values()) if (near(cell)) seen++;
        const level = mergeLevel(seen);
        ctx.setTransform(this._dpr, 0, 0, this._dpr, 0, 0);
        ctx.clearRect(0, 0, this._w, this._h);
        for (const shape of level ? this._groupsAt(level) : this._cells.values()) {
            if (!near(shape)) continue;
            if (shape.z !== zoom) this._project(shape, zoom);
            const x = shape.proj[0] + ox, y = shape.proj[1] + oy;
            if (x < -60 || y < -60 || x > this._w + 60 || y > this._h + 60) continue;
            this._path(ctx, shape, ox, oy, 1);
            ctx.globalAlpha = shape.color ? COLOR_ALPHA * (shape.cover ?? 1) : 0.12;
            ctx.fillStyle = shape.color || '#ffffff';
            ctx.fill();
        }
        ctx.globalAlpha = 1;
        return false;
    },

    // The parents `level` steps up of every cell, each with its look (groupLook), made again after the cells or their
    // colours change. A parent keeps its outline and projection from one making to the next.
    _groupsAt(level) {
        let groups = this._groups.get(level);
        if (!groups) { groups = new Map(); this._groups.set(level, groups); }
        if (this._groupsFresh[level]) return groups.values();
        for (const g of groups.values()) { g.count = 0; g.arrived = 0; g.n = 0; g.sum = 0; }
        const res = this._res - level;
        for (const cell of this._cells.values()) {
            const parents = cell.parents || (cell.parents = []);
            const id = parents[level] || (parents[level] = cellToParent(cell.id, res));
            let g = groups.get(id);
            if (!g) {
                g = { id, ring: cellToBoundary(id), center: cellToLatLng(id), count: 0, arrived: 0, n: 0, sum: 0, color: null, cover: 1, proj: null, z: null };
                groups.set(id, g);
            }
            g.count++;
            if (cell.arrive === null) continue;
            g.arrived++;
            if (typeof cell.value === 'number') { g.n++; g.sum += cell.value; }
        }
        for (const [id, g] of groups) {
            if (!g.count) { groups.delete(id); continue; }
            Object.assign(g, groupLook(g, level, this.options.colorFor));
        }
        this._groupsFresh[level] = true;
        return groups.values();
    },

    _project(cell, zoom) {
        const map = this._map;
        const points = new Float64Array(2 + cell.ring.length * 2);
        const c = map.project(cell.center, zoom);
        points[0] = c.x; points[1] = c.y;
        cell.ring.forEach((latlng, i) => {
            const p = map.project(latlng, zoom);
            points[2 + i * 2] = p.x;
            points[3 + i * 2] = p.y;
        });
        cell.proj = points;
        cell.z = zoom;
    },

    _path(ctx, cell, ox, oy, scale) {
        const p = cell.proj, cx = p[0], cy = p[1];
        ctx.beginPath();
        for (let i = 2; i < p.length; i += 2) {
            const x = cx + (p[i] - cx) * scale + ox, y = cy + (p[i + 1] - cy) * scale + oy;
            if (i === 2) ctx.moveTo(x, y); else ctx.lineTo(x, y);
        }
        ctx.closePath();
    },
});
