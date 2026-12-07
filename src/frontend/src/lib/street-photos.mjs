// Street photos along a route. The API lists the places that fit the preference best (route.spots, best first, spread
// out); most places have no photo, so the photos are asked for all of them and the best few places that have one are shown.

export const SHOTS_MAX = 3;

/** The places to show: the first `max` spots, in the API's order (best fit first), that have a photo. `photos[i]` belongs to `spots[i]`. */
export function pickShots(spots, photos, max = SHOTS_MAX) {
    const shots = [];
    for (let i = 0; i < (spots || []).length && shots.length < max; i++) {
        const photo = photos?.[i];
        if (photo) shots.push({ lat: spots[i].lat, lng: spots[i].lon, match: spots[i].match, along_m: spots[i].along_m, photo });
    }
    return shots;
}

/** The places to ask photos for: what the API's /street-photos takes. */
export const askPlacesOf = spots => (spots || []).map(s => ({ lat: s.lat, lon: s.lon }));

/** A key that tells two routes apart, so photos are asked for once per route. */
export const routeId = (regionId, route) => `${regionId}:${route.kind}:${route.distance_m}:${route.geometry.coordinates.length}`;

/** The photo's year, for the caption ("" without a date). */
export function yearOf(photo) {
    return photo?.captured_at ? String(new Date(photo.captured_at).getUTCFullYear()) : '';
}
