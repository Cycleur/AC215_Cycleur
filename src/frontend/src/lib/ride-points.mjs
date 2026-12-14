// The points of a ride and what the API is asked for them. A ride is either
//   a route: a start, up to MAX_VIA stops in order, and a destination; or
//   a round trip (`loop`), which ends where it started: with stops it goes through them and back; without any it is a loop
//   of a length from the start alone (the API makes it: api-service/api/loops.py).
// A point is {lat, lng, name?}. `draft` is what the fields show: it may hold empty stops, and a destination that a round
// trip ignores. `effective(draft)` is what is planned and saved with the ride.
export const MAX_VIA = 3;                                  // the API accepts this many (loops.MAX_VIA)
export const LOOP_MIN_KM = 3, LOOP_MAX_KM = 60, LOOP_DEFAULT_KM = 15;   // the API: loop_m between 3000 and 60000
export const NO_POINTS = { origin: null, destination: null, via: [], loop: null };
// A new ride's fields: the start, then a place to pass (recommended, filled first), then the destination
export const NEW_RIDE_POINTS = { ...NO_POINTS, via: [null] };

// The id of a field: 'origin', 'destination', or 'via0', 'via1', ... for the stops in order
export const viaId = i => `via${i}`;
export const viaIndex = id => (/^via\d+$/.test(id) ? Number(id.slice(3)) : -1);

// Rides saved before stops and loops existed have only {origin, destination}
export const withDefaults = points => ({ ...NO_POINTS, ...(points || {}), via: points?.via || [] });

export const samePoint = (a, b) => a === b || (!!a && !!b && a.lat === b.lat && a.lng === b.lng);

export function getPoint(points, id) {
    const i = viaIndex(id);
    return i >= 0 ? points.via[i] || null : points[id] || null;
}

export function setPoint(points, id, point) {
    const i = viaIndex(id);
    if (i < 0) return { ...points, [id]: point };
    const via = [...points.via];
    via[i] = point;
    return { ...points, via };
}

// A point tapped on the map gets its name once it is known (the API's reverse lookup): every unnamed point at those
// coordinates is named; the same object back when there is none (it was moved or cleared meanwhile)
export function namePoint(points, at, name) {
    if (!points || !at || !name) return points;
    let changed = false;
    const fix = p => {
        if (!p || p.name || !samePoint(p, at)) return p;
        changed = true;
        return { ...p, name };
    };
    const next = { ...points, origin: fix(points.origin), destination: fix(points.destination), via: (points.via || []).map(fix) };
    return changed ? next : points;
}

export const addStop = points => (points.via.length >= MAX_VIA ? points : { ...points, via: [...points.via, null] });
export const removeStop = (points, i) => ({ ...points, via: points.via.filter((_, j) => j !== i) });
const clampKm = km => Math.min(LOOP_MAX_KM, Math.max(LOOP_MIN_KM, Math.round(km)));
export const setLoop = (points, km) => ({ ...points, loop: km ? { km: clampKm(km) } : null });
// Back to the start ("Same as start"): a round trip whose length is not chosen yet (km null) unless one is given
export const backToStart = (points, km = null) => ({ ...points, destination: null, loop: { km: km ? clampKm(km) : null } });

// Start and destination change places and the stops come in the opposite order; a loop has only its start
export function swapPoints(points) {
    if (points.loop) return points;
    return { ...points, origin: points.destination, destination: points.origin, via: [...points.via].reverse() };
}

// The points in riding order: the start, the stops, then the destination (a round trip has none: it comes back)
export function orderOf(points) {
    const p = withDefaults(points);
    return p.loop ? [p.origin, ...p.via] : [p.origin, ...p.via, p.destination];
}

// The point at place `from` in riding order moved to place `to` (dragged in the fields): whatever ends up first is the
// start, last the destination, and the rest are the stops in order. Out of range or the same place: unchanged.
export function movePoint(points, from, to) {
    const order = orderOf(points);
    if (from === to || !(from >= 0 && from < order.length) || !(to >= 0 && to < order.length)) return points;
    const [moved] = order.splice(from, 1);
    order.splice(to, 0, moved);
    const p = withDefaults(points);
    if (p.loop) return { ...p, origin: order[0], via: order.slice(1) };
    return { ...p, origin: order[0], via: order.slice(1, -1), destination: order[order.length - 1] };
}

// A round trip without stops: its length is asked for. With stops they decide the length and the km are not used.
export const hasLength = points => { const p = effective(points); return !!p.loop && p.via.length === 0; };
// ... and it has not been chosen yet: the ride cannot be planned until it is
export const needsLength = points => hasLength(points) && !withDefaults(points).loop.km;

// What is planned: no empty stops; a round trip has no destination (its km may still be null: needsLength)
export function effective(points) {
    const p = withDefaults(points);
    if (p.loop) return { origin: p.origin, destination: null, via: p.via.filter(Boolean), loop: { km: p.loop.km } };
    return { origin: p.origin, destination: p.destination, via: p.via.filter(Boolean), loop: null };
}

// Every point is set (a round trip needs only its start; its length may still be asked for: needsLength)
export const isComplete = points => {
    const p = effective(points);
    return !!p.origin && (!!p.loop || !!p.destination);
};

export function sameRide(a, b) {
    const x = effective(a), y = effective(b);
    return samePoint(x.origin, y.origin) && samePoint(x.destination, y.destination)
        && x.via.length === y.via.length && x.via.every((v, i) => samePoint(v, y.via[i]))
        && !!x.loop === !!y.loop && (!hasLength(x) || x.loop.km === y.loop.km);
}

// Every place the ride passes, in order: the start, the stops, the destination (a round trip has none)
export function placesOf(points) {
    const p = effective(points);
    return [p.origin, ...p.via, p.destination].filter(Boolean);
}

// The fields of an API request for these points (api-service: RoutePlanRequest)
export function rideFields(points) {
    const p = effective(points);
    const at = point => ({ lat: point.lat, lon: point.lng });
    if (p.loop) return p.via.length ? { origin: at(p.origin), via: p.via.map(at) } : { origin: at(p.origin), loop_m: p.loop.km * 1000 };
    return { origin: at(p.origin), destination: at(p.destination), ...(p.via.length ? { via: p.via.map(at) } : {}) };
}

// A short name for the ride in lists and hints
export const kindOf = points => (effective(points).loop ? 'loop' : 'route');

// How far from the start a loop of this length usually reaches, in metres: the far corner of the square the API walks round
// (api-service loops.py: polygon_radius with CIRCUITY and LOOP_VIA + 1 sides; the far corner is twice that radius away).
const CIRCUITY = 1.3, SIDES = 4;
export const reachM = km => (km * 1000) / CIRCUITY / SIDES / Math.sin(Math.PI / SIDES);

// {lat, lng, radius_m} of the circle the map draws round the start while a loop's length is chosen; null otherwise
export function reachOf(points) {
    const p = effective(points);
    return hasLength(p) && p.origin && p.loop.km ? { lat: p.origin.lat, lng: p.origin.lng, radius_m: reachM(p.loop.km) } : null;
}
