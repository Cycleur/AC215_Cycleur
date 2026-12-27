// Every analytics event the app can send, with every value it can carry. Nothing else leaves: an event or a parameter that is
// not listed is dropped, and there is no free text, so an address, a coordinate or a question cannot be sent by mistake.
// The table in docs/privacy-analytics.md describes the same schema (a test compares them).
import { kindOf } from './ride-points.mjs';

const RIDE_TYPES = ['one_way', 'loop'];
const OUTCOMES = ['success', 'error', 'cancelled'];
const flag = { flag: true };
const count = (max, min = 0) => ({ min, max });      // a whole number, clamped to the range

export const PAGES = ['home', 'map', 'contact', 'privacy'];
export const FEATURES = [
    'ride_photo', 'locate_me', 'street_view', 'version_view', 'ride_fork', 'ride_open',
    'tutorial', 'settings', 'memory', 'data_export',
];

export const LAYERS = ['basemap', 'heatmap', 'routes', 'points', 'areas', 'photos', 'labels', 'traffic'];
export const PREFERENCES = ['theme', 'heatmap_colours', 'route_colours', 'map_colours'];

export const EVENTS = {
    page_view: { page: PAGES },
    page_engagement: { page: PAGES, seconds: count(3600, 1) },
    feature_use: { feature: FEATURES },
    map_layer_change: { layer: LAYERS, shown: flag },
    preference_update: { preference: PREFERENCES },
    route_generate: {
        mode: ['shortest', 'scenic', 'refine'], outcome: [...OUTCOMES, 'no_change'], ride_type: RIDE_TYPES, stops: count(10), used_photo: flag,
        route_count: count(4), seconds: count(900), distance: ['under_5_km', '5_to_10_km', '10_to_20_km', '20_to_40_km', 'over_40_km'],
        again: flag, in_tutorial: flag,
    },
    route_choose: { route_kind: ['shortest', 'efficient', 'balanced', 'preferred'] },
    route_save: { stage: ['shortest', 'scenic'], ride_type: RIDE_TYPES, stops: count(10) },
    assistant_request: { outcome: OUTCOMES, seconds: count(900) },
    assistant_feedback: { rating: ['up', 'down'] },
};

function clean(rule, value) {
    if (Array.isArray(rule)) return rule.includes(value) ? value : undefined;
    if (rule.flag) return typeof value === 'boolean' ? Number(value) : undefined;       // GA4 has no booleans
    return typeof value === 'number' && Number.isFinite(value) ? Math.min(rule.max, Math.max(rule.min, Math.round(value))) : undefined;
}

// The parameters that may be sent for this event, or null for an unknown event
export function sanitize(name, params = {}) {
    if (!Object.hasOwn(EVENTS, name)) return null;
    const kept = {};
    for (const [key, rule] of Object.entries(EVENTS[name])) {
        const value = clean(rule, params?.[key]);
        if (value !== undefined) kept[key] = value;
    }
    return kept;
}

// How a ride is shaped, never where it is
export const rideShape = points => ({
    ride_type: kindOf(points) === 'loop' ? 'loop' : 'one_way', stops: (points?.via || []).filter(Boolean).length,
});

export function distanceBand(metres) {
    if (typeof metres !== 'number' || !(metres >= 0)) return undefined;
    const km = metres / 1000;
    return km < 5 ? 'under_5_km' : km < 10 ? '5_to_10_km' : km < 20 ? '10_to_20_km' : km < 40 ? '20_to_40_km' : 'over_40_km';
}

// How a description that threw ended, for route_generate: null when it was not a route request. `read` is whether the API had said
// what the message is for. A question, or a message stopped before it was a plan, does not count. One that failed before it was read
// does: it may have been a question, but leaving it out would hide an API that is down.
export function endedAs({ started, read, stopped }) {
    if (!started && (read || stopped)) return null;
    return stopped ? 'cancelled' : 'error';
}
