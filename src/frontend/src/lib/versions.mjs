// The versions of a ride. Every set of routes a ride gets is a version: planned from a description, changed by a message
// after a route was chosen, or an earlier version used again. They are never edited, and they come one after another in
// one line per ride: using an older one again, or changing it, makes a new version at the end, so nothing is lost and each
// version says where it came from (its origin). They are numbered in the order they came (v1, v2, ...), except a version
// used again: it keeps the number of the one it copies, marked (v6′), so going back does not run the numbers up.

// A changed ride (result.refine) puts its original route in the "shortest" slot (drawn grey and dashed) and its changes in
// the others
export const REFINE_LABELS = { shortest: 'Original', efficient: 'Small change', balanced: 'Changed', preferred: 'Bigger change' };

// A loop's routes: its first option is the loop planned without the wish (kind "shortest"), not the shortest ride: another
// option may well be shorter
export const isLoopResult = result => !!result?.planned_with?.loop_m;
export const PLAIN_LOOP = 'Plain loop';
// A loop's routes without its plain loop (only the loops found for the wish are shown), unless the plain loop is all there
// is; a changed route keeps its original. The same array when nothing is left out.
export const withoutPlainLoop = result => (isLoopResult(result) && !result.refine && result.routes.some(r => r.kind !== 'shortest')
    ? result.routes.filter(r => r.kind !== 'shortest') : result.routes);

// The names of a result's routes: a changed ride's own, else the planner's (palette ROUTE_LABELS), with a loop's first
// option called the Plain loop
export const labelsFor = (result, base) => (result?.refine ? REFINE_LABELS
    : isLoopResult(result) ? { ...base, shortest: PLAIN_LOOP } : base);

const VERSION_RESULT = /-result$/;

// The versions of the ride in order: one per route result in the history (its records end in "-result"), then the current
// one if it has routes. A version used again takes the number of the one it copies (again: true, named "v6′"); the next new
// version counts on from the last number given. [{id, n, name, again, origin, current}]
export function versionList(history, current) {
    const out = [];
    const byId = new Map();
    let count = 0;
    const add = (id, origin, isCurrent) => {
        const source = origin?.kind === 'restore' ? byId.get(origin.from) : null;
        const n = source ? source.n : ++count;
        const version = { id, n, name: `v${n}${source ? '′' : ''}`, again: !!source, origin: origin || null, current: isCurrent };
        byId.set(id, version);
        out.push(version);
    };
    for (const item of history) {
        const id = item.route_version_id;
        if (!id || !VERSION_RESULT.test(item.id || '') || byId.has(id)) continue;
        add(id, item.origin, false);
    }
    if (current?.id && current.hasResult && !byId.has(current.id)) add(current.id, current.origin, true);
    return out;
}

// "changed from v2" (nameOf: version id -> its name, "v2" or "v6′"); a version used again shows the number it copies, so
// it only says "used again"
export function originLabel(origin, nameOf) {
    const from = (origin?.from && nameOf(origin.from)) || 'an earlier version';
    switch (origin?.kind) {
        case 'refine': return `changed from ${from}`;
        case 'restore': return 'used again';
        case 'points': return 'new points';
        // a new set for a change to the routes of an earlier version (its wish, with the change): origin.chain
        case 'plan': return origin.chain ? `new set from ${from}` : origin.from ? 'described again' : 'first plan';
        case 'copy': return 'copied from another ride';
        default: return '';
    }
}

// What the routes were found for so far, for the follow-up's context: a changed version adds its message to what its parent
// was found for (origin.chain; a version used again keeps the chain of the one it copies)
export const MAX_CHAIN = 4000;
export function wishChain(origin, asked) {
    const own = (asked || '').trim() || '(a photo)';
    const chain = origin?.chain ? `${origin.chain} → ${own}` : own;
    return chain.length > MAX_CHAIN ? chain.slice(chain.length - MAX_CHAIN) : chain;
}

const km = metres => `${(metres / 1000).toFixed(1)} km`;
const list = parts => (parts.length > 1 ? `${parts.slice(0, -1).join(', ')} and ${parts[parts.length - 1]}` : parts[0]);

// The versions a version came from, oldest first (the chips under its answer): it follows origin.from back, whatever made
// each version (a change, a version used again, a new set, new points, a ride described again), so the whole line it
// grew from is kept. A version used again starts from the one it copies, so the versions after that one drop out of its
// line. A copy from another ride has nothing before it.
export function lineage(versions, id) {
    const byId = new Map(versions.map(v => [v.id, v]));
    const out = [];
    const seen = new Set([id]);
    let v = byId.get(id);
    while (v?.origin?.from) {
        const from = byId.get(v.origin.from);
        if (!from || seen.has(from.id)) break;
        seen.add(from.id);
        out.unshift(from);
        v = from;
    }
    return out;
}

// What the conversation says when an earlier version is used again (the tick on one of its routes)
export const restoreNote = n => `Back to v${n}: here are its routes again, as they were. Carry on from here: ask about a route, or say how to change it.`;

// What a version was asked with: its question in the history ({text, photo}; text '' for a photo alone). A version used
// again was asked with what the one it copies was. null when there is no question (routes for new points, a copy).
export function askedOf(history, version, versions = []) {
    const byId = new Map(versions.map(v => [v.id, v]));
    const seen = new Set();
    for (let v = version; v && !seen.has(v.id); v = v.origin?.kind === 'restore' ? byId.get(v.origin.from) : null) {
        seen.add(v.id);
        const question = history.find(m => m.id === `${v.id}-question`);
        if (question) return { text: question.text?.trim() || '', photo: !!question.image };
    }
    return null;
}

// What a version was asked with, quoted ("A photo" for a photo alone), else what made it: "New points"
export function promptOf(history, version, nameOf, versions = []) {
    const said = askedOf(history, version, versions);
    if (said) return said.text ? `“${said.text}”` : 'A photo';
    const label = originLabel(version.origin, nameOf);
    return label ? label[0].toUpperCase() + label.slice(1) : 'No message';
}

const pretty = name => name.replace(/_/g, ' ');
const pct = value => `${Math.round(value * 100)}%`;
const placeName = (p, fallback) => (p?.here ? 'your location' : p?.name?.trim() || fallback);

// Everything the routes on the map were found for, in one line at the start of the answer, so nothing asked earlier is
// forgotten: where (start, stops, back to the start or the destination), what the wish weighs (each with Gemini's short
// reason; a must-have marked), and how long it may be. points: the ride's points (ride-points.mjs); result: the routes.
export function recap(points, result) {
    if (!result) return '';
    const parts = [];
    if (points?.origin) {
        const stops = (points.via || []).map((p, i) => p && placeName(p, `stop ${i + 1}`)).filter(Boolean);
        let where = `from ${placeName(points.origin, 'the start')}`;
        if (stops.length) where += `, past ${list(stops)}`;
        if (points.loop) where += stops.length || !points.loop.km ? ' and back to the start' : ` on a loop of about ${points.loop.km} km`;
        else if (points.destination) where += ` to ${placeName(points.destination, 'the destination')}`;
        parts.push(where);
    }
    const must = new Set(result.must_have || []);
    const wants = [...(result.weights || [])].filter(w => w.weight).sort((a, b) => Math.abs(b.weight) - Math.abs(a.weight)).map(w => {
        const notes = [w.reason?.trim(), must.has(w.dimension) && 'a must'].filter(Boolean);
        return `${w.weight > 0 ? 'more' : 'less'} ${pretty(w.dimension)}${notes.length ? ` (${notes.join('; ')})` : ''}`;
    });
    for (const name of must) if (!(result.weights || []).some(w => w.dimension === name && w.weight)) wants.push(`${pretty(name)} (a must)`);
    if (wants.length) parts.push(wants.join(', '));
    const refine = result.refine;
    if (refine?.length === 'longer') parts.push(`longer than before, up to ${km(refine.limit_m)}`);
    else if (refine?.length === 'shorter') parts.push('shorter than before');
    else if (refine?.limit_m) parts.push(`up to ${km(refine.limit_m)} long`);
    else if (!points?.loop && result.max_detour) parts.push(`at most ${pct(result.max_detour)} longer than the shortest way`);
    return parts.length ? `Keeping in mind everything you asked for: ${parts.join('; ')}.` : '';
}

// What the app says when a message after a route was chosen did not change it (result.refine, reason other than changed)
export function refineNote(refine) {
    switch (refine?.reason) {
        case 'same_wish': return 'That is what these routes were already found for, so your route stays as it is. Ask for something different (more water, quieter, shorter…) to change it.';
        case 'unsupported': return `I cannot change ${list(refine.unsupported)} yet, only the scenery along the way (water, trees, quiet streets…) and the length, so your route stays as it is.`;
        case 'nothing_better': return `No way up to ${km(refine.limit_m)} long fits that better than your route, so it stays as it is.${refine.length === 'same' ? ' Say “longer” to look further.' : ''}`;
        case 'too_few_scores': return 'Too few places along your route have scores to compare ways, so it stays as it is.';
        default: return '';
    }
}

// ---------- Where a changed route leaves the original ----------

const NEAR_M = 30;                 // a point of the new route this close to the original lies along it
const STEP_M = 10;                 // the original is checked every this many metres

function metres(lat) {
    return [111320 * Math.cos((lat * Math.PI) / 180), 110540];
}

// The stretches of `route` that leave `original` (both GeoJSON [lon, lat] lines), as [[lat, lng], ...] paths for the map,
// each one point longer at both ends so it meets the original
export function changedStretches(route, original) {
    if (!route?.length || !original?.length) return [];
    const [kx, ky] = metres(original[0][1]);
    const cell = NEAR_M;
    const grid = new Map();
    const add = (x, y) => {
        const key = `${Math.floor(x / cell)},${Math.floor(y / cell)}`;
        if (!grid.has(key)) grid.set(key, []);
        grid.get(key).push([x, y]);
    };
    for (let i = 0; i < original.length; i++) {
        const [x1, y1] = [original[i][0] * kx, original[i][1] * ky];
        add(x1, y1);
        if (i + 1 < original.length) {
            const [x2, y2] = [original[i + 1][0] * kx, original[i + 1][1] * ky];
            const steps = Math.floor(Math.hypot(x2 - x1, y2 - y1) / STEP_M);
            for (let k = 1; k < steps; k++) add(x1 + ((x2 - x1) * k) / steps, y1 + ((y2 - y1) * k) / steps);
        }
    }
    const near = ([lon, lat]) => {
        const x = lon * kx, y = lat * ky, cx = Math.floor(x / cell), cy = Math.floor(y / cell);
        for (let dx = -1; dx <= 1; dx++) {
            for (let dy = -1; dy <= 1; dy++) {
                for (const [px, py] of grid.get(`${cx + dx},${cy + dy}`) || []) if (Math.hypot(px - x, py - y) <= NEAR_M) return true;
            }
        }
        return false;
    };
    const out = [];
    let run = null;
    route.forEach((p, i) => {
        if (!near(p)) {
            if (!run) run = i > 0 ? [route[i - 1]] : [];
            run.push(p);
        } else if (run) {
            run.push(p);
            out.push(run);
            run = null;
        }
    });
    if (run) out.push(run);
    return out.filter(r => r.length > 1).map(r => r.map(([lon, lat]) => [lat, lon]));
}
