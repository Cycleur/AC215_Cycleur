import test from 'node:test';
import assert from 'node:assert/strict';
import {
    FOV_MAX, FOV_MIN, PITCH_MAX, wrap, signed, headingOf, yawFor, dragged, zoomed, texCoord, coast,
} from '../src/lib/pano.mjs';

test('angles wrap the way round and the short way', () => {
    assert.equal(wrap(370), 10);
    assert.equal(wrap(-10), 350);
    assert.equal(signed(270), -90);
    assert.equal(signed(-190), 170);
});

test('the heading kept from one panorama is faced in the next', () => {
    // the first faces along its middle; turned 30 degrees right of a middle facing 80, the view faces 110
    assert.equal(yawFor(null, 80), 0);
    assert.equal(headingOf(80, 30), 110);
    // the next panorama's middle faces 350: to keep facing 110 it is turned 120 right
    assert.equal(yawFor(110, 350), 120);
    assert.equal(headingOf(350, yawFor(110, 350)), 110);
    assert.equal(headingOf(null, -20), 340);
});

test('the picture follows the finger, and the view cannot tip over', () => {
    const start = { yaw: 0, pitch: 0 };
    // 100 px right in a 400 px tall view showing 60 degrees: the view turns 15 degrees left
    assert.deepEqual(dragged(start, 100, 0, 60, 400), { yaw: -15, pitch: 0 });
    // dragging down looks up, never past the top
    assert.equal(dragged(start, 0, 40, 60, 400).pitch, 6);
    assert.equal(dragged(start, 0, 100000, 60, 400).pitch, PITCH_MAX);
    // turning on past behind stays in -180..180
    assert.equal(dragged({ yaw: 170, pitch: 0 }, -200, 0, 60, 400).yaw, -160);
});

test('zooming stays between the closest and the widest view', () => {
    assert.equal(zoomed(60, 0.5), FOV_MIN);
    assert.equal(zoomed(60, 10), FOV_MAX);
    assert.equal(zoomed(60, 1.25), 75);
});

test('a view ray points where the shader samples the picture', () => {
    assert.deepEqual(texCoord(0, 0), [0.5, 0.5]);                 // the middle
    assert.deepEqual(texCoord(90, 0), [0.75, 0.5]);               // a quarter turn right is three quarters across
    assert.deepEqual(texCoord(-90, 45), [0.25, 0.25]);
    assert.deepEqual(texCoord(180, 0), [0, 0.5]);                 // behind is the edge, where the picture joins
});

test('let go while turning, the view coasts, slows and stops', () => {
    const v1 = coast(0.5, 16);
    assert.ok(v1 > 0 && v1 < 0.5);
    let v = 0.5, t = 0;
    while (v !== 0 && t < 5000) { v = coast(v, 16); t += 16; }
    assert.equal(v, 0);
    assert.ok(t > 300 && t < 2000);
    assert.equal(coast(-0.003, 16), 0);
    assert.ok(coast(50, 0) <= 0.8);                               // a wild flick is held to a top speed
});
