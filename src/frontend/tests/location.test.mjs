import test from 'node:test';
import assert from 'node:assert/strict';
import {
    blockedSteps, boxAround, browserOf, compassOf, courseOf, deviceOf, failureOf, failureText, FAILURE_TEXT, fixOf, IOS_DENIED_TEXT, nearestTurn,
    normaliseDeg, OPEN_ON_RIDER, OPEN_PLACE, OPEN_PLACE_BOX_M, OPEN_PLACE_PHONE_BOX_M, pickHeading, turned,
} from '../src/lib/location.mjs';

test('degrees wrap into 0..360 and anything else is null', () => {
    assert.equal(normaliseDeg(370), 10);
    assert.equal(normaliseDeg(-10), 350);
    assert.equal(normaliseDeg(360), 0);
    assert.equal(normaliseDeg(NaN), null);
    assert.equal(normaliseDeg(null), null);
    assert.equal(normaliseDeg(undefined), null);
});

test('a turn goes the short way round, so the cone never spins the long way', () => {
    assert.equal(nearestTurn(359, 1), 361);
    assert.equal(nearestTurn(1, 359), -1);
    assert.equal(nearestTurn(10, 350), -10);
    assert.equal(nearestTurn(90, 100), 100);
    assert.equal(nearestTurn(null, 200), 200);
    assert.equal(nearestTurn(720 + 5, 355), 720 - 5);          // the drawn angle may have wound up past 360
});

test('a heading that barely moved is not redrawn', () => {
    assert.equal(turned(100, 101), false);
    assert.equal(turned(100, 103), true);
    assert.equal(turned(359, 0), false);                       // a turn across north is measured the short way
    assert.equal(turned(359, 1), true);                        // 2 degrees is enough
    assert.equal(turned(null, 50), true);
    assert.equal(turned(50, null), false);
});

test('the direction of travel counts only while moving', () => {
    assert.equal(courseOf({ heading: 90, speed: 4 }), 90);
    assert.equal(courseOf({ heading: 90, speed: 0.2 }), null);
    assert.equal(courseOf({ heading: null, speed: 5 }), null);
    assert.equal(courseOf({ heading: NaN, speed: 5 }), null);
    assert.equal(courseOf({ heading: 90, speed: null }), null);
    assert.equal(courseOf(null), null);
});

test('compass: iOS heading as is, others from the absolute alpha, none from a relative event', () => {
    assert.equal(compassOf({ webkitCompassHeading: 123 }), 123);
    assert.equal(compassOf({ absolute: true, alpha: 90 }), 270);          // alpha runs counter-clockwise: 90 is facing west
    assert.equal(compassOf({ absolute: true, alpha: 0 }), 0);
    assert.equal(compassOf({ absolute: true, alpha: 90 }, 90), 0);       // landscape: the screen is turned a quarter
    assert.equal(compassOf({ absolute: false, alpha: 90 }), null);       // alpha is then relative to wherever the page started
    assert.equal(compassOf({ absolute: true, alpha: null }), null);
    assert.equal(compassOf(null), null);
});

test('the heading shown: course while moving, else compass, else the last one', () => {
    assert.equal(pickHeading({ course: 10, compass: 200, last: 50 }), 10);
    assert.equal(pickHeading({ course: null, compass: 200, last: 50 }), 200);
    assert.equal(pickHeading({ course: null, compass: null, last: 50 }), 50);
    assert.equal(pickHeading({ course: null, compass: null }), null);
    assert.equal(pickHeading({ course: 0, compass: 200 }), 0);            // due north is a real heading
});

test('a position fix becomes lat, lng and accuracy', () => {
    assert.deepEqual(fixOf({ coords: { latitude: 42.36, longitude: -71.06, accuracy: 12 } }), { lat: 42.36, lng: -71.06, accuracy: 12 });
    assert.deepEqual(fixOf({ coords: { latitude: 42.36, longitude: -71.06, accuracy: null } }), { lat: 42.36, lng: -71.06, accuracy: 0 });
    assert.equal(fixOf({ coords: { latitude: NaN, longitude: 1 } }), null);
    assert.equal(fixOf(null), null);
});

test('why a position request failed', () => {
    assert.equal(failureOf({ code: 1 }), 'denied');
    assert.equal(failureOf({ code: 2 }), 'unavailable');
    assert.equal(failureOf({ code: 3 }), 'timeout');
    assert.equal(failureOf(null), 'unavailable');
});

test('an iPhone or iPad told no is shown where the Settings switch is; other devices and failures keep their text', () => {
    const iphone = deviceOf({ userAgent: 'Mozilla/5.0 (iPhone; CPU iPhone OS 19_1 like Mac OS X) Version/19.1 Mobile/15E148 Safari/604.1' });
    const ipad = deviceOf({ userAgent: 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) Version/19.1 Safari/605.1.15', maxTouchPoints: 5 });
    const android = deviceOf({ userAgent: 'Mozilla/5.0 (Linux; Android 16; Pixel 10) Chrome/143.0 Mobile Safari/537.36' });
    const mac = deviceOf({ userAgent: 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) Version/19.1 Safari/605.1.15', maxTouchPoints: 0 });
    assert.deepEqual([iphone, ipad, android, mac], [
        { ios: true, handheld: true }, { ios: true, handheld: true }, { ios: false, handheld: true }, { ios: false, handheld: false }]);
    assert.equal(failureText('denied', iphone), IOS_DENIED_TEXT);
    assert.equal(failureText('denied', android), FAILURE_TEXT.denied);
    assert.equal(failureText('timeout', iphone), FAILURE_TEXT.timeout);
    assert.equal(failureText('denied'), FAILURE_TEXT.denied);
});

test('a refused position is turned back on where this browser keeps its switch', () => {
    const ua = s => ({ userAgent: `Mozilla/5.0 (${s}` });
    assert.equal(browserOf(ua('iPhone; CPU iPhone OS 19_1 like Mac OS X) Version/19.1 Mobile/15E148 Safari/604.1')), 'safari');
    assert.equal(browserOf(ua('iPhone; CPU iPhone OS 19_1 like Mac OS X) CriOS/143.0 Mobile/15E148 Safari/604.1')), 'chrome');
    assert.equal(browserOf(ua('iPhone; CPU iPhone OS 19_1 like Mac OS X) FxiOS/150.0 Mobile/15E148 Safari/605.1.15')), 'ios');
    assert.equal(browserOf(ua('Linux; Android 16; Pixel 10) Chrome/143.0 Mobile Safari/537.36')), 'android');
    const safari = blockedSteps('safari');
    assert.equal(safari.length, 3);
    assert.match(safari[1].name, /Safari Websites/);
    assert.match(blockedSteps('chrome')[1].name, /Chrome/);
    assert.match(blockedSteps('android')[0].hint, /Location › Allow/);
    for (const b of ['safari', 'chrome', 'ios', 'android']) assert.ok(blockedSteps(b).every(s => s.name && s.hint));
});

test('the map opens on Harvard University, not on the rider', () => {
    assert.equal(OPEN_ON_RIDER, false);
    for (const size of [OPEN_PLACE_BOX_M, OPEN_PLACE_PHONE_BOX_M]) {
        const [[s, w], [n, e]] = boxAround(OPEN_PLACE, size);
        for (const [lat, lng] of [[42.3744, -71.1169], [42.373473, -71.118943]]) {      // Harvard Yard, Harvard Square
            assert.ok(s < lat && lat < n && w < lng && lng < e);
        }
    }
});

test('the box the map flies to is centred on the rider and about 500 m across', () => {
    const me = { lat: 42.36, lng: -71.06 };
    const [[s, w], [n, e]] = boxAround(me);
    assert.ok(s < me.lat && me.lat < n && w < me.lng && me.lng < e);
    assert.ok(Math.abs((n - s) * 111320 - 500) < 2);
    assert.ok(Math.abs((e - w) * 111320 * Math.cos((me.lat * Math.PI) / 180) - 500) < 2);
});
