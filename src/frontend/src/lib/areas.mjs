// The areas the app covers, from the API's regions: {region_id, name, bbox: [west, south, east, north], timezone, outline}.
// outline is the shape of a whole state (a GeoJSON MultiPolygon, lon/lat, made by region-builder), or null for a region made
// from a box: that region is its box. The map draws the outlines (dashed) and takes start and destination points inside them.

// The rings of a region in Leaflet's order ([lat, lng]): its outline's polygons, else its box
export function rings({ bbox: [w, s, e, n], outline }) {
    if (!outline?.coordinates?.length) return [[[s, w], [s, e], [n, e], [n, w]]];
    const polygons = outline.type === 'Polygon' ? [outline.coordinates] : outline.coordinates;
    return polygons.map(([outer]) => outer.map(([lon, lat]) => [lat, lon]));
}

// Is the point inside the ring? (a ray to the east crosses its edges an odd number of times)
function inRing(ring, lat, lng) {
    let inside = false;
    for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
        const [yi, xi] = ring[i], [yj, xj] = ring[j];
        if ((yi > lat) !== (yj > lat) && lng < ((xj - xi) * (lat - yi)) / (yj - yi) + xi) inside = !inside;
    }
    return inside;
}

export const holds = ({ bbox: [w, s, e, n], rings: shape }, { lat, lng }) =>
    lat >= s && lat <= n && lng >= w && lng <= e && shape.some(ring => inRing(ring, lat, lng));

const boxSize = ({ bbox: [w, s, e, n] }) => (e - w) * (n - s);

// The regions as areas, each with its rings, largest first. A region whose middle lies inside a larger area is left out
// (Greater Boston inside Massachusetts): the map draws only the outer outline, and rides there go to the larger region anyway.
export function areasOf(regions) {
    const all = regions.map(r => ({ ...r, rings: rings(r) })).sort((a, b) => boxSize(b) - boxSize(a));
    const middle = ({ bbox: [w, s, e, n] }) => ({ lat: (s + n) / 2, lng: (w + e) / 2 });
    return all.filter((r, i) => !all.slice(0, i).some(larger => holds(larger, middle(r))));
}

// The largest area that holds all the given points (undefined if none does)
export const areaOf = (areas, ...points) => areas.find(a => points.every(p => holds(a, p)));

// Where to search a typed place: {regionIds, near}. The area of `point` (a point already set, or the middle of the map),
// with the places near that point first; when no area holds it (the map shows a whole country), every area, unranked.
export function searchArea(areas, point) {
    const area = point && areaOf(areas, point);
    if (area) return { regionIds: [area.region_id], near: { lat: point.lat, lng: point.lng } };
    return { regionIds: areas.map(a => a.region_id), near: null };
}
