// A route coloured by how well the places along it match the ride: each short piece of the line takes the score of the H3
// cell it runs through (the cells of the heatmap), smoothed over a few dozen metres so a line along a cell edge does not
// flicker between two colours, and rounded to a few colour steps, so the line is drawn as a handful of stretches.
// By default the route is measured against itself: its weakest stretches take one end of the colour scale and its best the
// other, so where it is better or worse shows even when the whole route is middling.
import { getResolution, isValidCell, latLngToCell } from 'h3-js';

const KY = 110540;      // metres per degree of latitude
const LOW_Q = 0.05, HIGH_Q = 0.95;      // the ends of the route's own range, by length: a few metres cannot set them
const MIN_SPAN = 0.15;                  // a route that hardly varies is spread over at least this much, so it stays pale

// [low, high] of the smoothed scores along the route (length-weighted percentiles), at least MIN_SPAN apart; null if none
function ownRange(pieces, smooth) {
    const scored = [];
    let total = 0;
    for (let i = 0; i < pieces.length; i++) {
        if (smooth[i] === null) continue;
        scored.push([smooth[i], pieces[i].length]);
        total += pieces[i].length;
    }
    if (!scored.length || total <= 0) return null;
    scored.sort((a, b) => a[0] - b[0]);
    const at = q => {
        let run = 0;
        for (const [value, length] of scored) { run += length; if (run >= q * total) return value; }
        return scored[scored.length - 1][0];
    };
    let low = at(LOW_Q), high = at(HIGH_Q);
    if (high - low < MIN_SPAN) { const mid = (low + high) / 2; low = mid - MIN_SPAN / 2; high = mid + MIN_SPAN / 2; }
    return [low, high];
}

/** [{path: [[lat, lng], ...], value: 0..1 or null (no score)}] in route order; consecutive stretches share their end point.
 *  coords: GeoJSON [[lon, lat], ...]; values: {h3_index: match 0..1 or null}. [] when there are no scores.
 *  relative (default): value is the place within the route's own range (0 its weakest, 1 its best); false: the score itself. */
export function heatStretches(coords, values, { steps = 14, smoothM = 70, relative = true } = {}) {
    const key = Object.keys(values || {}).find(id => isValidCell(id));
    if (!coords || coords.length < 2 || !key) return [];
    const res = getResolution(key);
    const kx = 111320 * Math.cos((coords[0][1] * Math.PI) / 180);
    // each piece: its score and where its middle is along the route
    const pieces = [];
    let along = 0;
    for (let i = 1; i < coords.length; i++) {
        const [lon1, lat1] = coords[i - 1], [lon2, lat2] = coords[i];
        const length = Math.hypot((lon2 - lon1) * kx, (lat2 - lat1) * KY);
        const v = values[latLngToCell((lat1 + lat2) / 2, (lon1 + lon2) / 2, res)];
        pieces.push({ value: typeof v === 'number' ? v : null, mid: along + length / 2, length });
        along += length;
    }
    // smoothed: the length-weighted mean of the scored pieces within smoothM of each piece's middle
    const smooth = pieces.map(() => null);
    let lo = 0, hi = 0, sum = 0, weight = 0;
    for (let i = 0; i < pieces.length; i++) {
        const at = pieces[i].mid;
        while (hi < pieces.length && pieces[hi].mid <= at + smoothM) {
            if (pieces[hi].value !== null) { sum += pieces[hi].value * pieces[hi].length; weight += pieces[hi].length; }
            hi++;
        }
        while (pieces[lo].mid < at - smoothM) {
            if (pieces[lo].value !== null) { sum -= pieces[lo].value * pieces[lo].length; weight -= pieces[lo].length; }
            lo++;
        }
        // a piece without a score of its own stays unscored (grey), unless scored ones are on both sides of it nearby
        if (pieces[i].value !== null || (weight > 0 && pieces[i].length < smoothM)) smooth[i] = weight > 1e-9 ? sum / weight : null;
    }
    const range = relative ? ownRange(pieces, smooth) : null;
    const scale = range ? v => (v - range[0]) / (range[1] - range[0]) : v => v;
    const level = v => (v === null ? null : Math.round(Math.max(0, Math.min(1, scale(v))) * steps) / steps);
    const stretches = [];
    for (let i = 0; i < pieces.length; i++) {
        const value = level(smooth[i]);
        const last = stretches[stretches.length - 1];
        const end = [coords[i + 1][1], coords[i + 1][0]];
        if (last && last.value === value) last.path.push(end);
        else stretches.push({ value, path: [[coords[i][1], coords[i][0]], end] });
    }
    return stretches;
}

// How long a path ([[lat, lng], ...]) is, in metres
export function pathLength(path) {
    let metres = 0;
    for (let i = 1; i < path.length; i++) {
        const [lat1, lng1] = path[i - 1], [lat2, lng2] = path[i];
        metres += Math.hypot((lng2 - lng1) * 111320 * Math.cos((lat1 * Math.PI) / 180), (lat2 - lat1) * KY);
    }
    return metres;
}

/** The length-weighted mean score of the cells under some paths ([[lat, lng], ...] each), 0..1; null where none is scored.
 *  values: {h3_index: match 0..1 or null}, as for heatStretches. */
export function meanAlong(paths, values) {
    const key = Object.keys(values || {}).find(id => isValidCell(id));
    if (!key) return null;
    const res = getResolution(key);
    let sum = 0, weight = 0;
    for (const path of paths || []) {
        for (let i = 1; i < path.length; i++) {
            const length = pathLength([path[i - 1], path[i]]);
            const v = values[latLngToCell((path[i - 1][0] + path[i][0]) / 2, (path[i - 1][1] + path[i][1]) / 2, res)];
            if (typeof v === 'number') { sum += v * length; weight += length; }
        }
    }
    return weight > 0 ? sum / weight : null;
}
