// The routes in plain words for the conversation's list: how long a ride takes, one sentence on why a route is offered,
// and its details (how much longer than the shortest, how the scenery changes), without scores.

const SPEED_KMH = 15;          // an easy city pace: the routes carry no time of their own

const km = metres => `${(metres / 1000).toFixed(1)} km`;

// "25 min", "1 h 05 min": at SPEED_KMH, to the nearest 5 minutes (5 at least)
export function rideTime(metres) {
    const minutes = Math.max(5, Math.round((metres / 1000 / SPEED_KMH) * 60 / 5) * 5);
    if (minutes < 60) return `${minutes} min`;
    return `${Math.floor(minutes / 60)} h ${String(minutes % 60).padStart(2, '0')} min`;
}

// What a route has more or less of, per quality the model reads from the satellite images
const PHRASES = {
    tree_canopy: ['more tree shade', 'fewer trees overhead'],
    forest_environment: ['more woodland', 'less woodland'],
    grassland: ['more grass and meadows', 'less grassland'],
    open_landscape: ['wider open views', 'fewer open views'],
    road_width: ['wider roads', 'narrower, quieter streets'],
    water_access: ['more time by the water', 'less water nearby'],
    urban_density: ['busier city blocks', 'fewer dense blocks'],
    street_enclosure: ['more enclosed streets', 'more open streets'],
    farmland_pastoral: ['more farmland', 'less farmland'],
    industrial_area: ['more industrial areas', 'fewer industrial areas'],
    historic_character: ['more historic streets', 'fewer historic streets'],
    commercial_district: ['more shops and cafés', 'fewer commercial streets'],
    scenic_appeal: ['nicer scenery', 'plainer scenery'],
    architectural_character: ['more interesting buildings', 'plainer buildings'],
    visual_clutter: ['busier streetscapes', 'less visual clutter'],
};
const MIN_CHANGE = 0.01;       // a quality closer than this to the shortest's is "about the same"

const pretty = name => name.replace(/_/g, ' ');
const phrase = (dimension, more) => PHRASES[dimension]?.[more ? 0 : 1] ?? `${more ? 'more' : 'less'} ${pretty(dimension)}`;
const capital = text => text.charAt(0).toUpperCase() + text.slice(1);
const both = parts => (parts.length > 1 ? `${parts.slice(0, -1).join(', ')} and ${parts.at(-1)}` : parts[0]);

// The qualities that make this route fit the wish better than the base, best first: [{dimension, more}]
function gains(route, base, weights = []) {
    return weights
        .map(w => {
            const a = base?.profile?.[w.dimension], b = route.profile?.[w.dimension];
            if (a === undefined || b === undefined || Math.abs(b - a) < MIN_CHANGE) return null;
            return { dimension: w.dimension, more: b > a, gain: w.weight * (b - a) };
        })
        .filter(g => g && g.gain > 0)
        .sort((x, y) => y.gain - x.gain);
}

// "0.8 km more", "0.3 km less", "" for the same length
function lengthWords(route, base) {
    const d = route.distance_m - base.distance_m;
    if (Math.abs(d) < 50) return '';
    return `${km(Math.abs(d))} ${d > 0 ? 'more' : 'less'}`;
}

// Why this route is offered, in one sentence. base: the shortest route (the original, when an earlier route is changed;
// for a loop, the plain loop: the loop planned without the wish, versions.mjs isLoopResult).
// hideBase: the base is not shown (a loop of a length), so the sentence says what the route has, not its length
// against the base
export function whyRoute(route, base, weights = [], { refine = false, loop = false, hideBase = false } = {}) {
    if (route.kind === 'shortest' || !base) return refine ? 'Your route as it was.' : loop ? 'The loop as it would be without your wish.' : 'The most direct way.';
    const better = gains(route, base, weights).slice(0, 2).map(g => phrase(g.dimension, g.more));
    if (hideBase) return better.length ? `${capital(both(better))}.` : 'Another way round.';
    const length = lengthWords(route, base);
    if (!better.length) return length ? `Different streets, ${length} riding.` : 'Different streets, about as long.';
    return `${capital(both(better))}${length ? `, for ${length} riding` : ', about as long'}.`;
}

// The details under a route opened in the list: its length and time against the base, and how the qualities asked for
// change along it, in words
// hideBase: the base is not shown (a loop of a length): how well the route fits the wish (its sentence already says what
// it has more of)
export function routeDetails(route, base, weights = [], { refine = false, loop = false, hideBase = false } = {}) {
    const lines = [];
    if (hideBase && route.kind !== 'shortest') return [`Fits your wish: ${Math.round(route.match * 100)}%.`];
    const baseName = refine ? 'your route' : loop ? 'the plain loop' : 'the shortest';
    if (route.kind !== 'shortest' && base) {
        const d = route.distance_m - base.distance_m;
        const minutes = Math.round((Math.abs(d) / 1000 / SPEED_KMH) * 60);
        const time = minutes >= 1 ? `, about ${minutes} min ${d > 0 ? 'more' : 'less'}` : ', about the same time';
        lines.push(Math.abs(d) < 50 ? `About as long as ${baseName}.` : `${km(Math.abs(d))} ${d > 0 ? 'longer' : 'shorter'} than ${baseName}${time}.`);
        const changes = [...weights].sort((a, b) => Math.abs(b.weight) - Math.abs(a.weight)).slice(0, 3)
            .filter(w => base.profile?.[w.dimension] !== undefined && route.profile?.[w.dimension] !== undefined)
            .map(w => {
                const a = base.profile[w.dimension], b = route.profile[w.dimension];
                return Math.abs(b - a) < MIN_CHANGE ? `about the same ${pretty(w.dimension)}` : phrase(w.dimension, b > a);
            });
        if (changes.length) lines.push(`Compared with ${baseName}: ${both(changes)}.`);
    } else {
        lines.push(refine ? 'The route you had before this change.' : loop ? 'The loop planned without your wish.' : 'The least riding between your points.');
    }
    return lines;
}
