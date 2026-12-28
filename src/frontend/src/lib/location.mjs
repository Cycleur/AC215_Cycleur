// The rider's own position and the way they face, as the map shows them (a blue dot with a cone, like Google Maps).
// Pure functions only; the browser APIs are used in hooks/useLocation.js.

export const MOVING_MPS = 1.0;          // at or above this speed the direction of travel is trusted over the compass
export const MIN_TURN_DEG = 2;          // a heading that moves less than this is ignored (the compass jitters)
export const FOCUS_BOX_M = 500;         // the box the map flies to when it centres on the rider
export const CITY_BOX_M = 30000;        // about a city and its edges (Greater Boston)
export const OPEN_BOX_M = 700;          // the box the map opens on round the rider: a few streets, the buildings plain (as a maps app opens)
export const OPEN_ON_RIDER = false;     // true: opening the map asks for the rider's position and goes there; false: it opens on OPEN_PLACE
export const OPEN_PLACE = { lat: 42.3744, lng: -71.1169 };   // Harvard University (Harvard Yard)
export const OPEN_PLACE_BOX_M = 6500;   // the box round it on a computer: Cambridge and the Charles, with Fresh Pond and downtown Boston in view
export const OPEN_PLACE_PHONE_BOX_M = 4000;   // ... and on a phone, whose narrow screen shows far more above and below the box

const finite = x => typeof x === 'number' && Number.isFinite(x);

/** Degrees as 0 <= d < 360 (null for anything that is not a number). */
export function normaliseDeg(d) {
    return finite(d) ? ((d % 360) + 360) % 360 : null;
}

/** The heading to draw: `next` as the angle nearest to `previous`, so turning from 359 to 1 degree is a turn of 2, not 358. */
export function nearestTurn(previous, next) {
    if (!finite(previous)) return next;
    return previous + ((((next - previous) % 360) + 540) % 360 - 180);
}

/** True when the heading changed enough to be worth redrawing. */
export function turned(previous, next) {
    if (!finite(next)) return false;
    if (!finite(previous)) return true;
    return Math.abs(nearestTurn(previous, next) - previous) >= MIN_TURN_DEG;
}

/** Heading from a position fix (GeolocationCoordinates): only while moving, since a still phone reports none. */
export function courseOf(coords) {
    if (!coords || !finite(coords.heading) || !finite(coords.speed) || coords.speed < MOVING_MPS) return null;
    return normaliseDeg(coords.heading);
}

/**
 * Heading from a device orientation event, degrees clockwise from north, or null when the device has no compass.
 * iOS gives webkitCompassHeading directly; elsewhere the absolute event gives alpha, counter-clockwise from north.
 * `screenAngle` is how far the screen is turned from the device's natural orientation.
 */
export function compassOf(event, screenAngle = 0) {
    if (!event) return null;
    if (finite(event.webkitCompassHeading)) return normaliseDeg(event.webkitCompassHeading);
    if (event.absolute && finite(event.alpha)) return normaliseDeg(360 - event.alpha + (finite(screenAngle) ? screenAngle : 0));
    return null;
}

/** The direction of travel while moving, else the compass, else what was shown last (null if never known). */
export function pickHeading({ course, compass, last = null }) {
    if (finite(course)) return course;
    if (finite(compass)) return compass;
    return finite(last) ? last : null;
}

/** A position fix as the map wants it: {lat, lng, accuracy} (accuracy in metres, at least 0). */
export function fixOf(position) {
    const c = position?.coords;
    if (!c || !finite(c.latitude) || !finite(c.longitude)) return null;
    return { lat: c.latitude, lng: c.longitude, accuracy: finite(c.accuracy) ? Math.max(0, c.accuracy) : 0 };
}

/** What a failed position request means: 'denied' (the rider said no), 'unavailable' (no signal or no sensor), 'timeout'. */
export function failureOf(error) {
    if (error?.code === 1) return 'denied';
    if (error?.code === 3) return 'timeout';
    return 'unavailable';
}

export const FAILURE_TEXT = {
    denied: 'Location is blocked for this site. Allow it in the browser settings to see where you are.',
    unavailable: 'Could not find your location. Check that location services are on.',
    timeout: 'Finding your location is taking too long. Try again in the open.',
    unsupported: 'This browser cannot tell where you are.',
};

// iPhones and iPads keep the switch for websites in the Settings app, not in the browser, so they are told where it is
export const IOS_DENIED_TEXT = 'Location is off for this site. On iPhone: Settings › Privacy & Security › Location Services, '
    + 'then Safari Websites (or Chrome) › While Using the App, and try again.';

// A phone or tablet, from the browser's navigator: {ios, handheld}
export function deviceOf(navigator) {
    const ua = navigator?.userAgent || '';
    const ios = /iPhone|iPad|iPod/.test(ua) || (/Macintosh/.test(ua) && navigator?.maxTouchPoints > 1);
    return { ios, handheld: ios || /Android/.test(ua) };
}

// Which phone browser, for where its location switch is: safari | chrome | ios (another browser on an iPhone) | android
export function browserOf(navigator) {
    const ua = navigator?.userAgent || '';
    if (!deviceOf(navigator).ios) return 'android';
    if (/CriOS/.test(ua)) return 'chrome';
    return /FxiOS|EdgiOS|OPiOS|GSA\//.test(ua) ? 'ios' : 'safari';
}

// The steps to turn the position back on (a page cannot bring back the browser's own prompt once it was refused, nor open
// the Settings app): [{name, hint}], in order
const IOS_FIRST = { name: 'Open Settings › Privacy & Security › Location Services', hint: 'Turn Location Services on' };
const PRECISE = 'Choose While Using the App, and turn on Precise Location';
export function blockedSteps(browser) {
    if (browser === 'android') return [
        { name: 'Tap the icon left of the web address', hint: 'Permissions › Location › Allow' },
        { name: 'Swipe down from the top of the screen', hint: 'Make sure Location is on' },
    ];
    if (browser === 'chrome') return [IOS_FIRST, { name: 'Scroll down to Chrome', hint: PRECISE }];
    if (browser === 'ios') return [IOS_FIRST, { name: 'Scroll down to this browser', hint: PRECISE }];
    return [IOS_FIRST, { name: 'Scroll down to Safari Websites', hint: PRECISE },
        { name: 'Back here, tap aA in the address bar', hint: 'Website Settings › Location › Ask' }];
}

/** What to tell when the position could not be had: FAILURE_TEXT, with the Settings path on an iPhone or iPad. */
export function failureText(status, device = {}) {
    return status === 'denied' && device.ios ? IOS_DENIED_TEXT : FAILURE_TEXT[status];
}

const toRad = d => (d * Math.PI) / 180;

/** The two corners of a box of `size` metres around the rider, in the shape the map's focus takes: [[lat, lng], [lat, lng]]. */
export function boxAround(me, size = FOCUS_BOX_M) {
    const dLat = (size / 2) / 111320;
    const dLng = (size / 2) / (111320 * Math.max(0.01, Math.cos(toRad(me.lat))));
    return [[me.lat - dLat, me.lng - dLng], [me.lat + dLat, me.lng + dLng]];
}
