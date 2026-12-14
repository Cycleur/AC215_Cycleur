// Street photos along a route. The API lists the places that fit the preference best (route.spots, best first, spread
// out); most places have no photo, so the photos are asked for all of them and the best few places that have one are shown.

export const SHOTS_MAX = 3;

/** The places to show: the first `max` spots, in the API's order (best fit first), that have a photo. `photos[i]` belongs to `spots[i]`. */
export function pickShots(spots, photos, max = SHOTS_MAX) {
    const shots = [];
    for (let i = 0; i < (spots || []).length && shots.length < max; i++) {
        const photo = photos?.[i];
        // facing: the way to what the rider asked for beside the road (the water, the trees), or null: a panorama opens turned there
        if (photo) shots.push({ lat: spots[i].lat, lng: spots[i].lon, match: spots[i].match, along_m: spots[i].along_m, facing: spots[i].facing ?? null, photo });
    }
    return shots;
}

/** The places to ask photos for: what the API's /street-photos takes. */
export const askPlacesOf = spots => (spots || []).map(s => (typeof s.facing === 'number' ? { lat: s.lat, lon: s.lon, facing: s.facing } : { lat: s.lat, lon: s.lon }));

/** A key that tells two routes apart, so photos are asked for once per route. */
export const routeId = (regionId, route) => `${regionId}:${route.kind}:${route.distance_m}:${route.geometry.coordinates.length}`;

/** The photo's year, for the caption ("" without a date). */
export function yearOf(photo) {
    return photo?.captured_at ? String(new Date(photo.captured_at).getUTCFullYear()) : '';
}

// ---- Walking along the street: the photos taken just before and after one (its Mapillary sequence) ---------------------
// The API gives a window of the sequence at a time ({total, start, index, images: [{id, at, ...}]}, `at` the place in the
// whole sequence); the viewer keeps every window it was given, in order, and asks for the next one before the rider reaches
// the end of what it has.

/** Windows merged into one list in sequence order (by `at`, no repeats): {total, images}. `known` may be null. */
export function mergeSequence(known, answer) {
    const byAt = new Map((known?.images || []).map(image => [image.at, image]));
    for (const image of answer?.images || []) byAt.set(image.at, image);
    return { total: answer?.total ?? known?.total ?? byAt.size, images: [...byAt.values()].sort((a, b) => a.at - b.at) };
}

/** The photo to ask a new window around when `pos` is within `margin` photos of an end of what is known and the sequence goes
 * on past it; null when nothing more is needed. */
export function edgeToLoad(seq, pos, margin = 4) {
    const images = seq?.images || [];
    if (!images.length) return null;
    const last = images.length - 1;
    if (pos >= last - margin && images[last].at < seq.total - 1) return images[last].id;
    if (pos <= margin && images[0].at > 0) return images[0].id;
    return null;
}

/** "Mar 21, 2024" for a photo's date ("" without one). */
export function dayOf(photo) {
    if (!photo?.captured_at) return '';
    return new Date(photo.captured_at).toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric', timeZone: 'UTC' });
}
