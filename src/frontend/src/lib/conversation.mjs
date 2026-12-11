// What the conversation says by itself, and how a message is sent, stage by stage (PLAN-conversation-flow.md):
//   ① no points yet, ② a loop being set up: the words wait for the points (no model reads them), each with a fixed reply;
//      a ride back to the start with no place to pass asks one round of questions on Confirm (a place to pass, or a length);
//   ③ the shortest route is in, ④ routes are in and none is ticked: the API reads the message first (triage): a question goes
//      to the advisor, a change to the routes on the map waits for a choice (a new set, or tick a route), a wish is planned;
//   ⑤ a route is ticked: /route/refine, as before.
// The replies here, the cards and the Next line under the newest reply are fixed text: no model writes them. A question that
// needs a route (the weather, the sunset, ...) is kept until a route is ticked, then asked.

// ---------- A length typed in words: "20 km", "a 10k loop", "10 miles", "20公里" ----------

const MILE_KM = 1.609344;
const LENGTH = /(\d+(?:[.,]\d+)?)\s*(?:(km|kms|k|kilometers?|kilometres?)(?![a-z])|(miles?|mi)(?![a-z])|(公里|千米|英里))/i;
// What else may be said with a length and still be only the length ("about 20 km", "a 10 mile loop", "骑20公里左右")
const FILLER = /\b(?:a|an|about|around|roughly|approx(?:imately)?|maybe|loop|ride|route|trip|long|of|please|make|it|i|want|like|would)\b|[约大概左右一圈环线骑的想要我吧]/gi;

// {km, only} for the first length in the text (km rounded, kept between `min` and `max`): only is true when the message says
// nothing else (no wish to keep). null without a length.
export function lengthIn(text, min = 3, max = 60) {
    const found = LENGTH.exec(text || '');
    if (!found) return null;
    const value = Number(found[1].replace(',', '.'));
    const miles = !!found[3] || found[4] === '英里';
    const km = Math.min(max, Math.max(min, Math.round(miles ? value * MILE_KM : value)));
    const rest = text.replace(found[0], ' ').replace(FILLER, ' ').replace(/[^\p{L}\p{N}]/gu, '');
    return { km, only: rest.length === 0 };
}

// ---------- Words sent while the points are set up (①②) ----------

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

// The reply to a message that is only a length ("20 km"). where: 'slider' (the loop's length card is open: it moved there),
// 'loop' (a loop whose length is not asked yet: it is used then), or anything else (not a loop)
export function lengthReply(km, where) {
    if (where === 'slider') return `Set the loop to about ${km} km.`;
    if (where === 'loop') return `Noted: about ${km} km. I'll use it when you choose the loop's length.`;
    return `Noted: about ${km} km. For a loop of that length, choose Same as start in the destination.`;
}

// ---------- A ride back to the start without a place to pass: one round of questions on Confirm (②) ----------

export const LOOP_ASK = 'This ride comes back to where it starts. I\'d suggest adding a place to pass on the way: it gives the loop a clear shape. How would you like to go on?';
export const LOOP_PICKS = { stop: 'Add a place to pass', loop: 'Just ride a loop' };     // the recommended one first
export const LOOP_LENGTH_ASK = 'How long should the loop be?';
export const LOOP_PRESETS = [5, 10, 15, 20, 30];                                          // km, above the slider
// (where to put the place is the Next line under it)
export const LOOP_STOP_REPLY = "Good: a place to pass gives the loop its shape. I'll find a loop through it and back to the start.";

// "about 12 km (10–14 km)": the API allows a loop 15% either way
export const LOOP_SLACK = 0.15;
export const loopRange = km => `about ${km} km (${Math.round(km * (1 - LOOP_SLACK))}–${Math.round(km * (1 + LOOP_SLACK))} km)`;

// ③ The shortest route is in (what to do next is the Next line)
export function shortestGuide(distanceM, loop) {
    return `${loop ? 'The loop' : 'The shortest route'} is ${(distanceM / 1000).toFixed(1)} km.`;
}

// ---------- A question that needs a route (the weather, the sunset, ...) asked while none is ticked (③④) ----------

const TOPICS = { weather: 'the weather', sunset: 'the sunset and the light', hills: 'the hills', traffic: 'the traffic', time: 'how long it takes' };

// It is kept and asked once a route is ticked: first that it needs a route, then (the Next line) what is still missing
export function keptReply(topic, routesOnMap) {
    const what = TOPICS[topic] || 'that';
    return routesOnMap
        ? `I can check ${what} once you tick one of these routes: it depends on where you ride. I've kept your question and will answer it as soon as you do.`
        : `I can check ${what} once you've ticked a route: it depends on where you ride. I've kept your question and will answer it as soon as you tick one.`;
}

// ---------- The Next line under the newest reply: what to do now ----------

// s.stage: 'setup' (the points), 'shortest' (③), 'routes' (④, none ticked), 'ticked' (⑤). For setup: s.origin, s.destination
// (set or not), s.loop (back to the start), s.emptyStop (the number of the first empty stop, or 0), s.stops (filled),
// s.round (the loop's round of questions: null, 'asked', 'loop', 'stop'), s.needsLength. s.kept: a question waiting for a
// route. One line or several; null when a card in the conversation is the question.
export function nextStep(s) {
    if (s.stage === 'setup') {
        if (!s.origin) return 'Set where you start: search for a place, or tap the map.';
        if (s.loop) {
            if (s.stops === 0 && (s.round === 'asked' || s.round === 'loop')) return null;      // the card asks
            if (s.round === 'stop' && s.emptyStop) return `Search for the place to pass in stop ${s.emptyStop}, or tap the map. Then press Confirm.`;
            if (s.stops > 0) return 'Press Confirm, and I\'ll find a loop through your stops and back.';
            return 'Press Confirm, and I\'ll help you shape the loop.';
        }
        if (!s.destination) {
            return s.emptyStop === 1 && s.stops === 0
                ? 'Add a place you\'d like to pass on the way (optional), then your destination: search for them, or tap the map.'
                : 'Now your destination: search for it, or tap the map. To come back to the start, choose Same as start.';
        }
        return 'Press Confirm to see the shortest route.';
    }
    const kept = s.kept ? `“${s.kept}”` : '';
    // s.phone: routes are chosen on their cards in the conversation ("Choose this route"), not ticked on the map
    if (s.stage === 'shortest') {
        return ['Tell me what you\'d like to ride past, or add a photo, and I\'ll plan a few routes.',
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

// ---------- A change to the routes on the map while none is ticked (④) ----------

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

// The settings a set of routes was planned with: the limits the API used (planned_with: a "shorter" or "longer" set changes
// them), so a later change to it asks for the same ones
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

// ---------- The routes found, in words (③④): plain words, never the raw scores ----------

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
