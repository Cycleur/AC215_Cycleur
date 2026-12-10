// The tour (components/Tutorial.jsx): a guided first ride, step by step. Each step points at a part of the page (spot: CSS
// selectors; the first one places the card), says what it is, and either waits for the rider to do one thing there
// (kind 'do': only the `open` parts can be pressed; "Do it for me" does it) or goes on with Next. every: each part a selector
// names is shown (all the street photos), not only the first; whole: the card goes beside all of them, not the first. A
// part a step lets the rider press is one of its spots too (inside a bigger one, it adds no light of its own: the list is lit
// as one, and only Best match in it can be pressed). A step is passed by
// itself once done(state) holds; with then: 'next' it stays, with its done text and a Next button, so the answer can be read.
// skip(state) leaves a step out (no street photos on the route, nothing changed by the refinement). compare names a part of
// the state the card shows as bars (how well routes fit). The state is what the page knows (tourState in app/page.jsx).

// The demo ride: a loop out past a place and back, in an area with scores made in advance, so it plans in seconds. The words
// and the wish Gemini read from them (with the photo) are fixed: the demo gives the same routes every time.
export const DEMO = {
    start: { lat: 42.373473, lng: -71.118943, name: 'Harvard Square' },
    stop: { lat: 42.274382, lng: -71.189736, name: 'Cutler Park' },
    // what the map shows while the points are set: both of them, with room round them for the loop (out along the Charles
    // River to Cutler Park, back by Jamaica Pond)
    view: [[42.255, -71.27], [42.39, -71.09]],
    // a frame from a 360° street photo on the route, by the Charles River (Mapillary image 308336087584909, CC BY-SA 4.0)
    photo: '/tutorial/demo-photo.jpg',
    photoCredit: 'Photo: lxmbos6 · Mapillary · CC BY-SA',
    text: 'A quiet ride along the water, under plenty of trees',
    // what Gemini read from the words: planned with it, the loop is 37.0 km at the shortest and 39.8 km for the best match
    wish: {
        weights: [
            { dimension: 'water_access', reason: 'direct wish for a ride along the water', weight: 1 },
            { dimension: 'tree_canopy', reason: 'direct wish for plenty of trees', weight: 1 },
            { dimension: 'road_width', reason: 'proxy for quiet ride', weight: -0.6 },
            { dimension: 'commercial_district', reason: 'proxy for quiet ride', weight: -0.3 },
            { dimension: 'urban_density', reason: 'proxy for quiet ride', weight: -0.3 },
            { dimension: 'forest_environment', reason: 'association with trees', weight: 0.3 },
            { dimension: 'scenic_appeal', reason: 'association with enjoying the surroundings', weight: 0.3 },
        ],
        must_have: [],
        length: 'same',
    },
    settings: { score_source: 'precomputed', max_detour: 1, max_extra_m: 10000 },
    routeMode: 'standard',
    questions: ['What will the weather be like on this ride?', 'How much climbing is there?'],
    refine: 'Take me through more woods and parks',
};

export const PARTS = ['Welcome', 'Around the app', 'Your points', 'Describe it', 'Your routes', 'Ask and change', 'Done'];

export const TOUR = [
    { id: 'welcome', part: 0, kind: 'next', spot: [], place: 'centre', title: 'Welcome to Cycleur',
        body: 'Take a two-minute tour: plan a loop by the water, look at it from the street, ask about it and change it. You can leave the tour at any time.',
        next: 'Start the tour' },
    { id: 'sidebar', part: 1, kind: 'next', spot: ['#sidebar'], place: 'right', title: 'Your rides',
        body: 'Each ride is one conversation, kept here. New ride starts another. Settings and your account are at the bottom.',
        skip: s => s.narrow },
    { id: 'dock', part: 1, kind: 'next', spot: ['.dock'], place: 'top', title: 'Where you plan',
        body: 'Your points sit above the message box: the start, places to pass, the destination. Under it: how far the routes may go for a nicer way.' },
    { id: 'start', part: 2, kind: 'do', spot: ['.tour-ring', '.rp-chip[data-kind="origin"]'], open: ['.tour-ring'], place: 'auto', title: 'Set your start',
        body: 'Tap the map, or type a place in Start. For the tour, tap the ring.', done: s => s.origin },
    { id: 'stop', part: 2, kind: 'do', spot: ['.tour-ring', '.rp-chip[data-kind="via"]'], open: ['.tour-ring'], place: 'auto', title: 'Add a place to pass',
        body: 'A place to pass gives the ride its shape. It is optional, but recommended. Tap the ring.', done: s => s.stop },
    { id: 'loop', part: 2, kind: 'do', spot: ['.rp-same'], open: ['.rp-same'], place: 'top', title: 'Come back to the start',
        body: 'Same as start makes it a round trip: out past your place and home again.', done: s => s.loop },
    { id: 'shortest', part: 2, kind: 'next', spot: ['#conversation'], place: 'right', title: 'The shortest way round',
        body: s => (s.km ? `The quickest loop is ${s.km} km. Next, tell Cycleur what you would like to see on the way.` : 'Finding the shortest way round…'),
        wait: s => !s.km },
    { id: 'photo', part: 3, kind: 'do', spot: ['.dock .composer'], open: [], place: 'top', tray: true, title: 'Show what you like',
        body: 'Drag this photo into the message box: Cycleur looks for places like it.', done: s => s.photo },
    { id: 'describe', part: 3, kind: 'do', spot: ['.dock .composer'], open: ['.dock .composer'], place: 'top', title: 'Say it in words',
        body: 'Add a few words. We wrote some for you: press Enter to plan.', done: s => s.sent },
    { id: 'scoring', part: 3, kind: 'wait', spot: [], dim: false, place: 'top-centre', title: 'Reading the satellite images',
        body: s => `Cycleur scores every place around your loop for what you asked${s.progress ? ` (${s.progress})` : ''}, then finds routes through the best ones.`,
        done: s => s.result },
    // only Best match can be clicked (and nothing ticked): it is the route the tour fine-tunes later
    { id: 'routes', part: 4, kind: 'do', spot: ['.route-list', '.route-row[data-kind="preferred"] .route-main'],
        open: ['.route-row[data-kind="preferred"] .route-main'], place: 'right', title: 'Your routes',
        body: 'Shortest is the direct way; the others ride a little further for more of what you asked. For the tour, click Best match.',
        done: s => s.pinned },
    // the shortest way against the best match, on the map (both routes) and in numbers
    { id: 'compare', part: 4, kind: 'next', spot: ['.tour-trace'], every: true, whole: true, place: 'left', title: 'Better for what you asked', compare: 'compare',
        body: s => s.compare?.text || '', skip: s => !s.compare },
    { id: 'photos', part: 4, kind: 'do', spot: ['.shot-card'], open: ['.shot-card'], every: true, place: 'auto', title: 'See it from the street',
        body: 'Photos from along the route, where it fits your wish best. Open one.', done: s => s.viewer, skip: s => s.noShots },
    { id: 'look', part: 4, kind: 'next', spot: ['.street-viewer'], open: ['.street-viewer'], place: 'auto', title: 'Look around',
        body: 'Drag the photo to look around. Next closes it.', skip: s => !s.viewer },
    { id: 'tick', part: 4, kind: 'do', spot: ['.route-row[data-open] .route-tick', '.ri-action'], open: ['.route-row[data-open] .route-tick', '.ri-action'], place: 'auto',
        title: 'Choose it', body: 'Like it? Tick ✓ to choose it. Then you can ask about it, or change it.', done: s => s.chosen },
    { id: 'ask', part: 5, kind: 'do', spot: ['#conversation'], open: [], place: 'right', title: 'Ask about it', chips: 'questions',
        body: 'Traffic, climbing, the weather, a place to stop: ask about the route you chose. Pick a question.',
        busy: 'Looking into it…', doneBody: 'The answer is in the conversation. You can ask anything in the message box too.',
        done: s => s.answered, then: 'next' },
    { id: 'refine', part: 5, kind: 'do', spot: ['#conversation'], open: [], place: 'right', title: 'Fine-tune it', chips: 'refine',
        body: 'Ask for a small change. Cycleur keeps the route you chose and changes only the stretches where it can do better. Try this one.',
        busy: 'Fine-tuning the route…', done: s => s.refined },
    // what the fine-tune changed: the stretch, close up, and how much better it fits there
    { id: 'changed', part: 5, kind: 'next', spot: ['.tour-trace'], every: true, whole: true, place: 'left', title: 'A small change, not a new route', compare: 'tweak',
        body: s => s.tweak?.text || '', skip: s => !s.tweak },
    { id: 'versions', part: 5, kind: 'next', spot: ['.lineage', '.lineage .lineage-chip'], every: true, open: ['.lineage .lineage-chip'],
        place: 'right', title: 'Every change is a version',
        body: 'The route before the fine-tune is kept: click v1 to see it again, and v2 now to come back. Nothing is lost.',
        skip: s => s.versions < 2 },
    { id: 'finish', part: 6, kind: 'end', spot: ['.side-ride.on'], place: 'right', title: 'You are set',
        body: 'This ride is kept on the left with all your rides. Enjoy the ride!' },
];

export const stepAt = i => TOUR[i] || null;

// The same words, whatever the case, spacing and punctuation ("…trees." is the demo's words too)
const bare = text => String(text || '').toLowerCase().replace(/[^\p{L}\p{N}]+/gu, ' ').trim();
export const sameWords = (a, b) => bare(a) === bare(b);
export const indexOf = id => TOUR.findIndex(s => s.id === id);

// The step to show from `i` on: steps left out (skip) are passed over
export function settle(i, state) {
    let n = i;
    while (n < TOUR.length && TOUR[n].skip?.(state)) n += 1;
    return n;
}

// Where the tour goes once the state changes: the next step when this one is done (unless it waits for Next), else the same
export function advance(i, state) {
    const step = TOUR[i];
    if (!step || step.then === 'next' || !step.done?.(state)) return settle(i, state);
    return settle(i + 1, state);
}

// What a step's card says now (some words follow the state)
export const textOf = (step, state, busy) => {
    if (step.then === 'next' && step.done?.(state)) return step.doneBody;
    if (busy && step.busy) return step.busy;
    return typeof step.body === 'function' ? step.body(state) : step.body;
};

// How far along: the part's place among the parts that are not the welcome or the end
export const progressOf = i => ({ n: Math.max(0, Math.min(i, TOUR.length - 1)), total: TOUR.length - 1 });

// Shown by itself the first time a rider with no rides opens the app (once per account in this browser); Help › Take the tour
// shows it again
export const TOUR_KEY = uid => `cycleur-tour:${uid}`;
export const shouldOffer = ({ seen, loaded, rides }) => !seen && loaded && rides === 0;

// A point the rider is asked to tap: within this many metres of it counts
export const near = (a, b, metres = 40) => !!a && !!b
    && Math.hypot((a.lat - b.lat) * 111320, (a.lng - b.lng) * 111320 * Math.cos((a.lat * Math.PI) / 180)) <= metres;
