// The conversation's fixed replies and next-step lines, and how a message is handled at each stage
// (PLAN-conversation-flow.md). During setup no model reads the words; once routes are in, the API triages each message,
// and with a route ticked it goes to /route/refine. A question that needs a route waits until one is ticked.

// A length typed in words: "20 km", "a 10k loop", "10 miles", "20公里"

const MILE_KM = 1.609344;
const LENGTH = /(\d+(?:[.,]\d+)?)\s*(?:(km|kms|k|kilometers?|kilometres?)(?![a-z])|(miles?|mi)(?![a-z])|(公里|千米|英里))/i;
// What else may be said with a length and still be only the length ("about 20 km", "a 10 mile loop", "骑20公里左右")
const FILLER = /\b(?:a|an|about|around|roughly|approx(?:imately)?|maybe|loop|ride|route|trip|long|of|please|make|it|i|want|like|would)\b|[约大概左右一圈环线骑的想要我吧]/gi;

// {km, only} for the first length in the text, rounded and clamped to [min, max]. only is true when the message says
// nothing else. null if there is no length.
export function lengthIn(text, min = 3, max = 60) {
    const found = LENGTH.exec(text || '');
    if (!found) return null;
    const value = Number(found[1].replace(',', '.'));
    const miles = !!found[3] || found[4] === '英里';
    const km = Math.min(max, Math.max(min, Math.round(miles ? value * MILE_KM : value)));
    const rest = text.replace(found[0], ' ').replace(FILLER, ' ').replace(/[^\p{L}\p{N}]/gu, '');
    return { km, only: rest.length === 0 };
}

// Words sent while the points are being set up

// A question, by its form only (no model reads the words yet): a question mark, a question word first, or 吗/呢/什么/怎么...
const QUESTION = /[?？]\s*$|^\s*(?:what|what's|whats|how|when|where|why|who|which|will|would|is|are|was|do|does|did|can|could|should|any)\b|[吗呢]\s*$|什么|怎么|多少|多久|几点/i;
export const isQuestion = text => QUESTION.test(text || '');

// The reply to words (or a photo) sent before the points are set: a question waits for the route, a wish for the points
export function setupReply(text, photo = false) {
    if (text && isQuestion(text)) {
        return 'I don\'t know where you\'ll ride yet, so I can\'t answer that now. I\'ll keep your question: set where you start and where you\'re going, and once your route is ready I\'ll look into it.';
    }
    return photo && !text ? 'Nice photo: I\'ll look for places like it once the points are set.'
        : 'Noted: I\'ll plan your ride around that once the points are set.';
}

// The reply to a message that is only a length. where is 'slider' when the loop's length card is open, 'loop' for a loop
// whose length has not been asked yet, and anything else when the ride is not a loop.
export function lengthReply(km, where) {
    if (where === 'slider') return `Set the loop to about ${km} km.`;
    if (where === 'loop') return `Noted: about ${km} km. I'll use it when you choose the loop's length.`;
    return `Noted: about ${km} km. For a loop of that length, choose Same as start in the destination.`;
}

// A ride back to the start without a place to pass gets one round of questions as soon as it is set

export const LOOP_ASK = 'This ride comes back to where it starts. I\'d suggest adding a place to pass on the way: it gives the loop a clear shape. How would you like to go on?';
export const LOOP_PICKS = { stop: 'Add a place to pass', loop: 'Just ride a loop' };     // the recommended one first
export const LOOP_LENGTH_ASK = 'How long should the loop be?';
export const LOOP_PRESETS = [5, 10, 15, 20, 30];                                          // km, above the slider
// where to put the place is said by the Next line under it
export const LOOP_STOP_REPLY = "Good: a place to pass gives the loop its shape. I'll find a loop through it and back to the start.";

// "about 12 km (10–14 km)": the API allows a loop 15% either way
export const LOOP_SLACK = 0.15;
export const loopRange = km => `about ${km} km (${Math.round(km * (1 - LOOP_SLACK))}–${Math.round(km * (1 + LOOP_SLACK))} km)`;

// The reply once the shortest route is in; what to do next is the Next line
export function shortestGuide(distanceM, loop) {
    return `${loop ? 'The loop' : 'The shortest route'} is ${(distanceM / 1000).toFixed(1)} km.`;
}
// For a loop of a chosen length the plain loop is not shown, so the guide states the length instead
export const loopGuide = km => `A loop of ${loopRange(km)}, back to your start.`;
export const LOOP_DESCRIBE = "Now tell me what you'd like the loop to ride past, or add a photo, and I'll find the loops that fit it best.";

// A question that needs a route, such as the weather, asked while none is ticked

const TOPICS = { weather: 'the weather', sunset: 'the sunset and the light', hills: 'the hills', traffic: 'the traffic', time: 'how long it takes' };

// Such a question is kept and asked once a route is ticked; the Next line says what is still missing
export function keptReply(topic, routesOnMap) {
    const what = TOPICS[topic] || 'that';
    return routesOnMap
        ? `I can check ${what} once you tick one of these routes: it depends on where you ride. I've kept your question and will answer it as soon as you do.`
        : `I can check ${what} once you've ticked a route: it depends on where you ride. I've kept your question and will answer it as soon as you tick one.`;
}

// The Next line under the newest reply: what to do now

// Words sent before the points (one message a line) hold a wish unless every line is a question; a photo is a wish. A wish
// waits for "Plan my ride"; questions alone go on by themselves once the shortest route is in.
export const holdsWish = (text, photo) => !!photo || (text || '').split('\n').some(line => line.trim() && !isQuestion(line));

// A waiting description as the Next line quotes it: its words in quotes (cut short), or "your photo"
export function quoteWish(text, photo) {
    const words = (text || '').replace(/\s+/g, ' ').trim();
    if (!words) return photo ? 'your photo' : 'your ride';
    return `“${words.length > 60 ? `${words.slice(0, 57).trimEnd()}…` : words}”${photo ? ' and your photo' : ''}`;
}

// s.stage is 'setup', 'shortest', 'routes' (none ticked) or 'ticked'. Setup reads s.origin, s.destination, s.loop,
// s.emptyStop (the first empty stop's number, or 0), s.stops (how many are filled) and s.round (null, 'asked', 'loop',
// 'stop'). s.kept is a question waiting for a route. In 'shortest', s.go quotes the description waiting for "Plan my
// ride", and s.goKind says whether it was sent before the points ('pending') or is the earlier routes' own ('reuse').
// Returns one line or several, or null when a card in the conversation asks. Lines suggest the map first, since tapping
// it is the quickest way to set a point.
export function nextStep(s) {
    if (s.stage === 'setup') {
        if (!s.origin) return 'Tap the map to set where you start, or search for a place.';
        // every point set: the route is being found by itself (no Confirm), and a loop with no place to pass asks in a card
        if (s.loop) {
            if (s.round === 'stop' && s.emptyStop) return `Tap the map to drop the place to pass in stop ${s.emptyStop}, or search for it, and I'll find a loop through it and back.`;
            return null;
        }
        if (!s.destination) {
            return s.emptyStop === 1 && s.stops === 0
                ? 'Tap the map to drop a place you\'d like to pass on the way (recommended), then your destination. You can also search for them.'
                : 'Now tap the map for your destination, or search for it. To come back to the start, choose Same as start.';
        }
        return null;
    }
    const kept = s.kept ? `“${s.kept}”` : '';
    // s.phone: routes are chosen on their cards in the conversation ("Choose this route"), not ticked on the map
    if (s.stage === 'shortest') {
        // a description is waiting (sent before the points, or the one the earlier routes were planned for): nothing costly
        // starts until "Plan my ride" is pressed, so the points can still be moved
        if (s.go) {
            return [`Points look right? Press Plan my ride and I'll plan routes for ${s.go}.`,
                s.goKind === 'reuse' ? 'You can still move the points, or describe a different ride.'
                    : 'You can still move the points, or add to what you asked for.',
                ...(kept ? [s.phone ? `Then choose one, and I'll answer ${kept} for it.` : `Then tick one, and I'll answer ${kept} for it.`] : [])];
        }
        return [s.loopKm ? LOOP_DESCRIBE : 'Tell me what you\'d like to ride past, or add a photo, and I\'ll plan a few routes.',
            ...(kept ? [s.phone ? `Then choose one, and I'll answer ${kept} for it.` : `Then tick one, and I'll answer ${kept} for it.`] : [])];
    }
    if (s.stage === 'routes') {
        if (s.phone) {
            return [kept ? `Choose one of the routes above, and I'll answer ${kept} for it.`
                : 'Like one? Tap Choose this route on its card to ask about it or fine-tune it.',
            'Not quite? Describe the ride again, or change the stops, for a new set.'];
        }
        return [kept ? `Click a route on the map and tick ✓, and I'll answer ${kept} for it.`
            : 'Like one? Click the route and tick ✓ to ask about it or fine-tune it.',
        'Not quite? Describe the ride again, or change the stops, for a new set.'];
    }
    if (s.stage === 'ticked') {
        return s.phone ? 'Ask about this route, or tell me how to change it. Tap Unchoose route to plan a new set.'
            : 'Ask about this route, or tell me how to change it. Untick it to plan a new set.';
    }
    return null;
}

// A change to the routes on the map while none is ticked

export const CHOICE_TEXT = 'That sounds like a change to these routes, but none is ticked. I can plan a new set with your earlier wish and this change, or you can tick one route and I\'ll change only that one.';
export const TICK_TEXT = 'Click a route on the map and tick ✓: I\'ll change that route with your message.';

// The wish to send back to POST /route/stream (its `wish` field): what the API understood, planned without reading again
export function wishOf(understood, length = understood?.length || 'same') {
    return {
        weights: (understood?.weights || []).map(({ dimension, reason, weight }) => ({ dimension, reason: reason || '', weight })),
        must_have: understood?.must_have || [],
        length,
    };
}

// The wish behind the routes on the map, for the API to compare a message with (earlier_text, earlier)
export function earlierOf(chain, result) {
    return { earlier_text: chain, earlier: { weights: result?.weights || [], must_have: result?.must_have || [] } };
}

// The settings with the limits the API actually planned with, since a "shorter" or "longer" set changes them. A later
// change then asks for the same ones.
export function withLimits(settings, plannedWith) {
    const out = { ...settings };
    if (plannedWith?.max_detour != null) out.max_detour = plannedWith.max_detour;
    if (plannedWith?.max_extra_m != null) out.max_extra_m = plannedWith.max_extra_m;
    return out;
}

// A loop planned shorter or longer: the new length (whole km) for the slider; the same points otherwise
export function loopAfter(points, plannedWith) {
    const m = plannedWith?.loop_m;
    if (!m || !points?.loop || points.via?.length) return points;
    const km = Math.round(m / 1000);
    return km === points.loop.km ? points : { ...points, loop: { km } };
}

// The routes found, in plain words, never the raw scores

const percent = value => `${Math.round(value * 100)}%`;
const SAME_M = 50;                  // closer than this in length: "about as long"

// "is 0.3 km longer (+4%)", "is 0.6 km shorter (−8%)" or "is about as long": a route against the one it is compared with
export function lengthWords(route, base) {
    const d = route.distance_m - base.distance_m;
    if (Math.abs(d) < SAME_M) return 'is about as long';
    const share = percent(Math.abs(route.distance_m / base.distance_m - 1));
    return `is ${(Math.abs(d) / 1000).toFixed(1)} km ${d > 0 ? `longer (+${share})` : `shorter (−${share})`}`;
}

// How much more (or less) of something a route has, from two scores between 0 and 1; null when about the same
export function changeWord(before, after) {
    const d = after - before, size = Math.abs(d);
    if (size < 0.02) return null;
    const way = d > 0 ? 'more' : 'less';
    return size >= 0.15 ? `much ${way}` : size >= 0.06 ? way : `a little ${way}`;
}

// The ways a route differs from the one it is compared with, for the (at most three) things the rider cared most about:
// ["much more tree canopy", "a little more scenic appeal"]
export function differences(base, route, weights, name = d => d.replace(/_/g, ' ')) {
    return [...weights].sort((a, b) => Math.abs(b.weight) - Math.abs(a.weight)).slice(0, 3)
        .filter(w => base.profile?.[w.dimension] !== undefined && route.profile?.[w.dimension] !== undefined)
        .map(w => { const word = changeWord(base.profile[w.dimension], route.profile[w.dimension]); return word && `${word} ${name(w.dimension)}`; })
        .filter(Boolean);
}

// The line about the route selected, against the one the others are compared with (base: the shortest route, a loop's
// plain loop, or a changed ride's original). name is the route's label, baseName how the base is called in a sentence.
export function routeLine({ route, base, name, baseName, refine = false }) {
    if (route === base) return refine ? `Your original route matches the new wish ${percent(route.match)}.` : `The ${baseName} matches your ride ${percent(route.match)}.`;
    const subject = refine ? `The ${name.toLowerCase()}` : `The ${name} route`;
    if (route.alternative && !refine) return `${subject} takes different streets: it ${lengthWords(route, base)} and matches your ride ${percent(route.match)}.`;
    const fit = route.match > base.match + 0.005
        ? `fits your ride better: ${percent(route.match)} match instead of ${percent(base.match)}`
        : `matches your ride ${percent(route.match)} (the ${baseName}: ${percent(base.match)})`;
    return `${subject} ${lengthWords(route, base)} and ${fit}.`;
}
