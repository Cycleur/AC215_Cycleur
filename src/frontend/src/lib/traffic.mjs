// Traffic colours along a route. The API says which share of the route has which status; here the route's own line is cut
// at those shares.
export const TRAFFIC_COLORS = { ok: '#2fbf71', slow: '#ff3b30', closed: '#7a0b12', unknown: '#a9a9b2' };
export const TRAFFIC_LABELS = { ok: 'No slowdown seen', slow: 'Slow or jam', closed: 'Closed to cars', unknown: 'No data' };

// coordinates: [[lon, lat], ...]; spans: [[from, to, status], ...] with from and to in 0..1 of the length.
// Returns [{status, path: [[lat, lon], ...]}] for the map.
export function cutRoute(coordinates, spans) {
    if (!Array.isArray(coordinates) || coordinates.length < 2 || !Array.isArray(spans)) return [];
    const along = [0];
    for (let i = 1; i < coordinates.length; i++) {
        const [a, b] = [coordinates[i - 1], coordinates[i]];
        const x = (b[0] - a[0]) * Math.cos(((a[1] + b[1]) / 2) * Math.PI / 180);
        along.push(along[i - 1] + Math.hypot(x, b[1] - a[1]));
    }
    const total = along[along.length - 1];
    if (!(total > 0)) return [];
    const at = distance => {
        let i = 1;
        while (i < along.length - 1 && along[i] < distance) i++;
        const span = along[i] - along[i - 1];
        const t = span > 0 ? Math.min(1, Math.max(0, (distance - along[i - 1]) / span)) : 0;
        const [a, b] = [coordinates[i - 1], coordinates[i]];
        return [a[1] + (b[1] - a[1]) * t, a[0] + (b[0] - a[0]) * t];
    };
    return spans.filter(([from, to, status]) => to > from && TRAFFIC_COLORS[status]).map(([from, to, status]) => {
        const [start, end] = [Math.max(0, from) * total, Math.min(1, to) * total];
        const inside = coordinates.filter((_, i) => along[i] > start && along[i] < end).map(([lon, lat]) => [lat, lon]);
        return { status, path: [at(start), ...inside, at(end)] };
    });
}
