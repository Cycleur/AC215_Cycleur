// A tap that only puts something away (a sheet, a menu, the keyboard, the open conversation) must not also count as a tap
// on what lies under it: on the map it would drop a point. Whatever closes on a tap calls guardTaps(); the map asks
// tapGuarded() before it acts on a tap. The guard lasts long enough for the tap's own click to arrive (a phone sends it
// up to a few hundred ms after the finger lifts) and no longer, so the next real tap works.
const GUARD_MS = 450;
let until = 0;

export function guardTaps(ms = GUARD_MS, now = Date.now()) {
    until = Math.max(until, now + ms);
}

export function tapGuarded(now = Date.now()) {
    return now < until;
}

export function clearTapGuard() {
    until = 0;
}
