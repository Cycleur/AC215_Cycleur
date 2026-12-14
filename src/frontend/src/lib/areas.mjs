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

// Every US state (and DC), by postal code. The Areas menu lists the ones no area covers yet, locked: still being built.
export const US_STATES = [
    ['al', 'Alabama'], ['ak', 'Alaska'], ['az', 'Arizona'], ['ar', 'Arkansas'], ['ca', 'California'], ['co', 'Colorado'],
    ['ct', 'Connecticut'], ['de', 'Delaware'], ['dc', 'District of Columbia'], ['fl', 'Florida'], ['ga', 'Georgia'],
    ['hi', 'Hawaii'], ['id', 'Idaho'], ['il', 'Illinois'], ['in', 'Indiana'], ['ia', 'Iowa'], ['ks', 'Kansas'],
    ['ky', 'Kentucky'], ['la', 'Louisiana'], ['me', 'Maine'], ['md', 'Maryland'], ['ma', 'Massachusetts'], ['mi', 'Michigan'],
    ['mn', 'Minnesota'], ['ms', 'Mississippi'], ['mo', 'Missouri'], ['mt', 'Montana'], ['ne', 'Nebraska'], ['nv', 'Nevada'],
    ['nh', 'New Hampshire'], ['nj', 'New Jersey'], ['nm', 'New Mexico'], ['ny', 'New York'], ['nc', 'North Carolina'],
    ['nd', 'North Dakota'], ['oh', 'Ohio'], ['ok', 'Oklahoma'], ['or', 'Oregon'], ['pa', 'Pennsylvania'], ['ri', 'Rhode Island'],
    ['sc', 'South Carolina'], ['sd', 'South Dakota'], ['tn', 'Tennessee'], ['tx', 'Texas'], ['ut', 'Utah'], ['vt', 'Vermont'],
    ['va', 'Virginia'], ['wa', 'Washington'], ['wv', 'West Virginia'], ['wi', 'Wisconsin'], ['wy', 'Wyoming'],
];

// The states no area covers yet ([code, name], A to Z): neither an area's own state (state_xx) nor named as one
export function statesToCome(areas) {
    const ids = new Set(areas.map(a => a.region_id));
    const names = new Set(areas.map(a => String(a.name || '').trim().toLowerCase()));
    return US_STATES.filter(([code, name]) => !ids.has(`state_${code}`) && !names.has(name.toLowerCase()));
}
