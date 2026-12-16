export const PHONE_QUERY = '(max-width: 600px)';
// Heights of the phone's conversation card (MobileRideSheet). Closed shows the news line over the message box; half
// leaves the map the rest of the screen for comparing routes; full reaches just under the ride's points. Open, the card
// is never taller than its content, so with only a few lines half and full are the same.
export const SHEET_HALF = 0.5;
export const FLICK = 0.45;      // px per ms: let go faster than this, the card goes on at least one height that way
const PROJECT_MS = 200;         // let go while moving, it settles near where that speed would carry it in this long
const MIN_GAP = 48;             // two heights closer than this are one
const NOTHING = 24;             // less than this above the closed card: nothing to open

// The card's heights in pixels. bottom is the y of its bottom edge and clear the y its top must stay below. closed and
// open are its measured heights when closed and with everything shown; layout is the screen's height.
export function sheetHeights({ bottom, clear = 0, closed, open = Infinity, layout }) {
    const full = Math.max(closed, Math.min(open, bottom - clear));
    return { closed, half: Math.min(full, Math.max(Math.round(layout * SHEET_HALF), closed)), full };
}

// The heights it can be at: closed, half when it differs enough from the others, and full when there is something to open
export function sizesFor(h) {
    if (h.full - h.closed < NOTHING) return ['closed'];
    return h.half - h.closed >= MIN_GAP && h.full - h.half >= MIN_GAP ? ['closed', 'half', 'full'] : ['closed', 'full'];
}

// Where a sheet let go at `height` (pixels) comes to rest: the height nearest to where its speed would carry it (velocity:
// px per ms, upwards positive), and with a flick at least the next height that way
export function restingDetent(height, velocity, stops, available) {
    const projected = height + velocity * PROJECT_MS;
    let best = available[0];
    for (const d of available) if (Math.abs(stops[d] - projected) < Math.abs(stops[best] - projected)) best = d;
    if (Math.abs(velocity) > FLICK) {
        const ahead = available.filter(d => (velocity > 0 ? stops[d] > height + 8 : stops[d] < height - 8));
        const next = velocity > 0 ? ahead[0] : ahead.at(-1);
        if (next && (velocity > 0 ? stops[best] < stops[next] : stops[best] > stops[next])) best = next;
    }
    return best;
}

// Dragged past the lowest or the highest height, the sheet follows the finger less and less, rather than stopping dead
export function rubberBand(height, low, high, dimension) {
    const band = over => (over * dimension * 0.55) / (dimension + 0.55 * over);
    return height < low ? low - band(low - height) : height > high ? high + band(height - high) : height;
}

// The first line of a message, plain (no Markdown marks), for the closed card's news line
export function firstLine(text = '') {
    const line = String(text).split(/\n\s*\n|\n/).map(l => l.trim()).find(Boolean) || '';
    return line.replace(/!?\[([^\]]*)\]\([^)]*\)/g, '$1').replace(/^(#{1,6}\s+|[-*+]\s+|\d+[.)]\s+|>\s*)/, '')
        .replace(/(\*\*|__|\*|_|`)/g, '').trim();
}

// What the closed conversation says in its one line (MobileRideSheet's news): what the app is doing now, else the newest
// thing said, else the routes on the map. busy: a spinner goes with it; warn: it went wrong.
export function newsLine(s) {
    if (s.reading) return { text: 'Reading your message…', busy: true };
    if (s.pending) return { text: 'Thinking…', busy: true };
    if (s.phase === 'planning') return { text: 'Finding the shortest route…', busy: true };
    if (s.phase === 'running') return { text: 'Planning your routes…', busy: true };
    if (s.failure) return { text: firstLine(s.failure), warn: true };
    if (s.said) return { text: firstLine(s.said) };
    if (s.routes) return { text: s.chosen ? `${s.chosen} route chosen` : `${s.routes} routes ready` };
    if (s.guide) return { text: firstLine(s.guide) };
    return s.next ? { text: firstLine(s.next) } : null;
}

// Only the newest complete snapshot is published. Flush/cancel invalidates pending work
// before a result, reset, version change, or a new request can replace it.
export function latestBatch(publish, delay = 300, clock = globalThis) {
    let timer = null, latest, generation = 0;
    const cancel = () => { generation++; if (timer !== null) clock.clearTimeout(timer); timer = null; latest = undefined; };
    return {
        push(value) {
            latest = value;
            if (timer !== null) return;
            const mine = generation;
            timer = clock.setTimeout(() => {
                if (mine !== generation) return;
                timer = null;
                const value = latest;
                latest = undefined;
                publish(value);
            }, delay);
        },
        flush(value) { cancel(); publish(value); },
        cancel,
    };
}
