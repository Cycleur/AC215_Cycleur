import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
    LOOP_MAX_KM, LOOP_MIN_KM, MAX_VIA, NEW_RIDE_POINTS, NO_POINTS, addStop, backToStart, effective, needsLength, getPoint, hasLength, isComplete, placesOf, reachM, reachOf, removeStop, rideFields,
    movePoint, namePoint, orderOf, sameRide, setLoop, setPoint, swapPoints, viaId, viaIndex, withDefaults,
} from '../src/lib/ride-points.mjs';

const A = { lat: 42.35, lng: -71.1, name: 'A' }, B = { lat: 42.36, lng: -71.07 }, C = { lat: 42.34, lng: -71.09 }, D = { lat: 42.37, lng: -71.05 };

test('a plain ride asks for a start and a destination only', () => {
    assert.deepEqual(rideFields({ ...NO_POINTS, origin: A, destination: B }),
        { origin: { lat: 42.35, lon: -71.1 }, destination: { lat: 42.36, lon: -71.07 } });
});

test('stops are sent in order, and empty ones are left out', () => {
    let p = { ...NO_POINTS, origin: A, destination: B };
    p = addStop(addStop(p));
    p = setPoint(p, viaId(1), C);
    assert.equal(p.via.length, 2);
    assert.deepEqual(rideFields(p).via, [{ lat: 42.34, lon: -71.09 }]);
    p = setPoint(p, viaId(0), D);
    assert.deepEqual(rideFields(p).via.map(v => v.lat), [42.37, 42.34]);
    assert.deepEqual(placesOf(p).map(x => x.lat), [42.35, 42.37, 42.34, 42.36]);
});

test('no more than MAX_VIA stops', () => {
    let p = { ...NO_POINTS };
    for (let i = 0; i < MAX_VIA + 2; i++) p = addStop(p);
    assert.equal(p.via.length, MAX_VIA);
});

test('a round trip with stops goes through them and back: no destination, no length', () => {
    let p = setLoop({ ...NO_POINTS, origin: A, destination: B }, 15);
    assert.equal(hasLength(p), true);
    p = setPoint(addStop(p), 'via0', C);
    assert.equal(hasLength(p), false);
    assert.deepEqual(rideFields(p), { origin: { lat: 42.35, lon: -71.1 }, via: [{ lat: 42.34, lon: -71.09 }] });
    assert.deepEqual(effective(p), { origin: A, destination: null, via: [C], loop: { km: 15 } });
    assert.deepEqual(placesOf(p), [A, C]);
    assert.equal(reachOf(p), null);
    assert.equal(isComplete(p), true);
});

test('an empty stop in a round trip still asks for the length', () => {
    const p = addStop(setLoop({ ...NO_POINTS, origin: A }, 8));
    assert.deepEqual(rideFields(p), { origin: { lat: 42.35, lon: -71.1 }, loop_m: 8000 });
});

test('the circle a loop reaches grows with its length, around the start', () => {
    assert.ok(Math.abs(reachM(8) - 2175) < 5);          // api-service: 2 * polygon_radius(8000)
    const r = reachOf(setLoop({ ...NO_POINTS, origin: A }, 8));
    assert.equal(r.lat, 42.35);
    assert.ok(reachM(16) > reachM(8));
    assert.equal(reachOf(setLoop(NO_POINTS, 8)), null);
    assert.equal(reachOf({ ...NO_POINTS, origin: A, destination: B }), null);
});

test('a loop asks for the start and a length in metres, nothing else', () => {
    const p = setLoop({ ...NO_POINTS, origin: A, destination: B }, 15);
    assert.deepEqual(rideFields(p), { origin: { lat: 42.35, lon: -71.1 }, loop_m: 15000 });
    assert.deepEqual(effective(p), { origin: A, destination: null, via: [], loop: { km: 15 } });
});

test('the length of a loop stays between what the API accepts', () => {
    assert.equal(setLoop(NO_POINTS, 1).loop.km, LOOP_MIN_KM);
    assert.equal(setLoop(NO_POINTS, 500).loop.km, LOOP_MAX_KM);
    assert.equal(setLoop({ ...NO_POINTS, loop: { km: 9 } }, 0).loop, null);
});

test('a ride is complete with a start and a destination, or a start and a loop', () => {
    assert.equal(isComplete({ ...NO_POINTS, origin: A }), false);
    assert.equal(isComplete({ ...NO_POINTS, origin: A, destination: B }), true);
    assert.equal(isComplete({ ...NO_POINTS, origin: A, loop: { km: 12 } }), true);
    assert.equal(isComplete({ ...NO_POINTS, destination: B, loop: { km: 12 } }), false);
});

test('swapping reverses the stops; a loop stays as it is', () => {
    const p = { ...NO_POINTS, origin: A, destination: B, via: [C, D] };
    const s = swapPoints(p);
    assert.equal(s.origin, B);
    assert.equal(s.destination, A);
    assert.deepEqual(s.via, [D, C]);
    const loop = setLoop({ ...NO_POINTS, origin: A }, 20);
    assert.equal(swapPoints(loop), loop);
});

test('dragging a point to another place reorders the ride: first is the start, last the destination', () => {
    const p = { ...NO_POINTS, origin: A, destination: B, via: [C, D] };
    assert.deepEqual(orderOf(p), [A, C, D, B]);
    const stopFirst = movePoint(p, 2, 0);                       // stop 2 (D) becomes the start
    assert.deepEqual(orderOf(stopFirst), [D, A, C, B]);
    assert.equal(stopFirst.origin, D);
    assert.deepEqual(stopFirst.via, [A, C]);
    const startLast = movePoint(p, 0, 3);                       // the start goes to the end: it is the destination now
    assert.equal(startLast.origin, C);
    assert.equal(startLast.destination, A);
    assert.deepEqual(startLast.via, [D, B]);
    const plain = { ...NO_POINTS, origin: A, destination: B };
    assert.deepEqual(orderOf(movePoint(plain, 0, 1)), [B, A]);  // two points: the same as swapping
    assert.equal(movePoint(p, 1, 1), p);
    assert.equal(movePoint(p, 0, 9), p);
});

test('in a round trip only the start and the stops move; the trip still comes back to whatever is first', () => {
    const loop = setLoop({ ...NO_POINTS, origin: A, via: [C, D], destination: B }, 20);
    assert.deepEqual(orderOf(loop), [A, C, D]);
    const moved = movePoint(loop, 2, 0);
    assert.equal(moved.origin, D);
    assert.deepEqual(moved.via, [A, C]);
    assert.equal(moved.destination, B);                         // kept for when it is a route again
    assert.deepEqual(moved.loop, loop.loop);
});

test('removing a stop keeps the others in order', () => {
    const p = { ...NO_POINTS, origin: A, destination: B, via: [C, D, null] };
    assert.deepEqual(removeStop(p, 0).via, [D, null]);
});

test('the same ride is recognised whatever the fields still hold', () => {
    const route = { ...NO_POINTS, origin: A, destination: B };
    assert.equal(sameRide(route, { ...route, via: [null] }), true);                       // an empty stop plans nothing
    assert.equal(sameRide(route, { ...route, via: [C] }), false);
    const loop = setLoop({ ...route }, 15);
    assert.equal(sameRide(loop, { ...loop, destination: D }), true);                       // a round trip ignores the destination
    assert.equal(sameRide(loop, { ...loop, via: [C] }), false);
    assert.equal(sameRide({ ...loop, via: [C] }, { ...setLoop(loop, 16), via: [C] }), true);   // with stops the km do not count
    assert.equal(sameRide(loop, setLoop(loop, 16)), false);
    assert.equal(sameRide(loop, route), false);
});

test('a ride saved before stops and loops existed still reads', () => {
    const old = { origin: { lat: 1, lng: 2 }, destination: { lat: 3, lng: 4 } };
    const p = withDefaults(old);
    assert.deepEqual(p.via, []);
    assert.equal(p.loop, null);
    assert.deepEqual(rideFields(p), { origin: { lat: 1, lon: 2 }, destination: { lat: 3, lon: 4 } });
    assert.deepEqual(withDefaults(null), NO_POINTS);
});

test('field ids', () => {
    assert.equal(viaIndex('via2'), 2);
    assert.equal(viaIndex('origin'), -1);
    const p = setPoint({ ...NO_POINTS, via: [C] }, 'destination', B);
    assert.equal(getPoint(p, 'destination'), B);
    assert.equal(getPoint(p, 'via0'), C);
    assert.equal(getPoint(p, 'via1'), null);
});

test('a new ride asks for a place to pass first; left empty it is not part of the ride', () => {
    assert.deepEqual(NEW_RIDE_POINTS.via, [null]);
    const p = { ...NEW_RIDE_POINTS, origin: A, destination: B };
    assert.equal(isComplete(p), true);
    assert.deepEqual(rideFields(p), rideFields({ ...NO_POINTS, origin: A, destination: B }));
    assert.equal(sameRide(p, { ...NO_POINTS, origin: A, destination: B }), true);
});

test('back to the start has no length until one is chosen', () => {
    const p = backToStart({ ...NEW_RIDE_POINTS, origin: A, destination: B });
    assert.equal(p.destination, null);
    assert.equal(isComplete(p), true);                   // every point is set: the conversation asks how to ride the loop first
    assert.equal(needsLength(p), true);
    assert.equal(reachOf(p), null);                      // no circle on the map yet
    const chosen = backToStart(p, 20);
    assert.equal(needsLength(chosen), false);
    assert.equal(rideFields(chosen).loop_m, 20000);
    assert.equal(backToStart(p, 500).loop.km, LOOP_MAX_KM);
    const through = setPoint(p, viaId(0), C);           // a place to pass: it sets the length, none is asked for
    assert.equal(needsLength(through), false);
    assert.deepEqual(rideFields(through), { origin: { lat: 42.35, lon: -71.1 }, via: [{ lat: 42.34, lon: -71.09 }] });
});

test('a tapped point takes its name once it is known, wherever it is now; a named or moved one is left alone', () => {
    const ride = { ...NO_POINTS, origin: A, via: [B], destination: C };
    const named = namePoint(ride, { lat: B.lat, lng: B.lng }, 'Lobby 7');
    assert.equal(named.via[0].name, 'Lobby 7');
    assert.equal(named.origin, A);
    assert.ok(sameRide(named, ride));
    const moved = movePoint(ride, 1, 2);            // B is the destination now
    assert.equal(namePoint(moved, B, 'Lobby 7').destination.name, 'Lobby 7');
    assert.equal(namePoint(ride, D, 'Elsewhere'), ride);           // not there any more: the same object
    assert.equal(namePoint(ride, A, 'Other'), ride);               // already named
    assert.equal(namePoint(null, A, 'X'), null);
});
