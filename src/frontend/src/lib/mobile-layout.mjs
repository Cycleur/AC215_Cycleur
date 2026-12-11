export const PHONE_QUERY = '(max-width: 600px)';
// Where the ride sheet rests by itself: low while only the ends of the ride are set (the map keeps about three quarters),
// halfway once the rider asks for something, and nearly the whole screen for a past ride. Between them it goes anywhere.
export const SHEET_LOW = 0.25;
export const SHEET_ASK = 0.38;      // asked, and thinking: the question and the thinking show above the box
export const SHEET_MID = 0.5;
export const SHEET_MAX = 0.94;

// clear: pixels kept free at the top at the highest (the menu button stays visible above the sheet)
export function sheetHeight(fraction, viewport, clear = 0) {
    const max = Math.min(viewport * SHEET_MAX, viewport - clear);
    return Math.min(max, Math.max(Math.min(220, viewport * 0.8), viewport * fraction));
}

// After a flick: the next resting height in its direction (up: direction 1, down: -1), as a fraction; past the last
// one it stays at the last one. Heights are compared as drawn, so a minimum or a cap that makes two of them the same
// height counts them once.
export function nextSnap(fraction, direction, viewport, clear = 0) {
    const now = sheetHeight(fraction, viewport, clear);
    const stops = [SHEET_LOW, SHEET_MID, SHEET_MAX].map(f => ({ f, h: sheetHeight(f, viewport, clear) }));
    const ahead = direction > 0 ? stops.filter(s => s.h > now + 8) : stops.filter(s => s.h < now - 8).reverse();
    return (ahead[0] || (direction > 0 ? stops.at(-1) : stops[0])).f;
}

// Keep the user's height in layout pixels while the keyboard shrinks only the
// visual viewport. Closing it restores the same fraction without a new snap.
export function visibleSheetHeight(fraction, layoutHeight, visibleHeight, clear = 0) {
    return Math.min(sheetHeight(fraction, layoutHeight, clear), visibleHeight * SHEET_MAX, Math.max(visibleHeight - clear, 0));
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
