// What the page sends to the ride advisor and how it keeps the "Thinking" lines it gets back
// (docs/advisor/01-request.md and 02-events.md). Plain functions, so they are tested without a browser.

const MAX_TURNS = 12;        // messages of history: 6 turns
const MAX_CHARS = 4000;      // per history message
const MAX_POINTS = 100;      // points of the chosen route
const SPACING_M = 50;        // aim for a point about every 50 m on short routes

const round = (value, digits = 6) => Number(value.toFixed(digits));

function metres([lon1, lat1], [lon2, lat2]) {
    const rad = Math.PI / 180;
    const x = (lon2 - lon1) * rad * Math.cos(((lat1 + lat2) / 2) * rad);
    return Math.hypot(x, (lat2 - lat1) * rad) * 6371000;
}

// At most MAX_POINTS [lon, lat] points evenly spaced along the line, first and last included
export function sampleLine(coordinates, maxPoints = MAX_POINTS) {
    const along = [0];
    for (let i = 1; i < coordinates.length; i++) along.push(along[i - 1] + metres(coordinates[i - 1], coordinates[i]));
    const total = along[along.length - 1];
    const count = Math.min(maxPoints, Math.max(2, Math.ceil(total / SPACING_M) + 1));
    const points = [];
    for (let k = 0, i = 1; k < count; k++) {
        const at = (total * k) / (count - 1);
        while (i < coordinates.length - 1 && along[i] < at) i++;
        const span = along[i] - along[i - 1];
        const f = span > 0 ? Math.min(1, Math.max(0, (at - along[i - 1]) / span)) : 0;
        const [a, b] = [coordinates[i - 1], coordinates[i]];
        points.push([round(a[0] + (b[0] - a[0]) * f), round(a[1] + (b[1] - a[1]) * f)]);
    }
    return points;
}

// What a message said, as one string: ride advice carries its three recommendations along, so a follow-up can refer to them
const said = m => [m.text, ...(m.recommendations || []).map(r => `- ${r.topic}: ${r.text}`)].join('\n');

// The earlier turns of the ride, oldest first. `question` is what is being sent now: a retried question is already the
// last thing in the list and must not appear twice.
export function buildHistory(items, question) {
    const turns = items
        .filter(m => !m.error && (m.role === 'user' || m.role === 'assistant') && m.text?.trim())
        .map(m => ({ role: m.role, text: said(m).slice(0, MAX_CHARS) }));
    const last = turns[turns.length - 1];
    if (last && last.role === 'user' && last.text === question) turns.pop();
    return turns.slice(-MAX_TURNS);
}

const topFive = profile => Object.fromEntries(Object.entries(profile || {}).sort((a, b) => b[1] - a[1]).slice(0, 5));

// The chosen route in the shape of the contract: summaries of every option, geometry of the chosen one only
export function buildRoute({ result, kind, locked, points, asked }) {
    const chosen = result.routes.find(r => r.kind === kind);
    const shortest = result.routes.find(r => r.kind === 'shortest') || result.routes[0];
    return {
        state: locked ? 'locked' : 'chosen',
        region_id: result.region_id,
        origin: { lat: points.origin.lat, lon: points.origin.lng },
        destination: { lat: points.destination.lat, lon: points.destination.lng },
        shortest_m: shortest.distance_m,
        wish: {
            text: (asked || '').slice(0, 2000),
            weights: (result.weights || []).map(w => ({ dimension: w.dimension, weight: w.weight })),
            intensity: result.intensity ?? 0,
            must_have: result.must_have || [],
        },
        routes: result.routes.map(r => ({
            kind: r.kind, distance_m: r.distance_m, detour: r.detour, match: r.match,
            alternative: !!r.alternative, profile: topFive(r.profile),
            ...(r.conditions ? { conditions: r.conditions } : {}),      // rides saved before the road data have none
        })),
        recommended: result.recommended,
        selected: kind,
        selected_geometry: sampleLine(chosen.geometry.coordinates),
    };
}

export function buildRequest({ question, turnId, rideId, history, route, now = new Date(), tz }) {
    return {
        v: 1,
        message: question.slice(0, 2000),
        turn_id: turnId,
        ride_id: rideId || 'unsaved',
        client: { now: now.toISOString(), tz: tz || Intl.DateTimeFormat().resolvedOptions().timeZone },
        history,
        route,
    };
}

// A `step` event replaces the line with the same key where it is, or adds a new line at the end
export function applyStep(steps, event) {
    const { key, text, live = false, scores, note } = event;
    const line = { key, text, live, scores, note };
    return steps.some(s => s.key === key) ? steps.map(s => (s.key === key ? line : s)) : [...steps, line];
}
