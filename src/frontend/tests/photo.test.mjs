import test from 'node:test';
import assert from 'node:assert/strict';
import { fitSize, firstImage, readPhoto, SEND_SIDE } from '../src/lib/photo.mjs';

test('a photo is shrunk to its long side, never enlarged', () => {
    assert.deepEqual(fitSize(4032, 3024, SEND_SIDE), { width: 1024, height: 768 });
    assert.deepEqual(fitSize(3024, 4032, SEND_SIDE), { width: 768, height: 1024 });
    assert.deepEqual(fitSize(640, 480, SEND_SIDE), { width: 640, height: 480 });
    assert.deepEqual(fitSize(5000, 3, 320), { width: 320, height: 1 });          // a sliver keeps at least one pixel
});

test('a paste or a drop attaches its first image', () => {
    const text = { type: 'text/plain' }, png = { type: 'image/png' }, jpeg = { type: 'image/jpeg' };
    assert.equal(firstImage([text, png, jpeg]), png);
    assert.equal(firstImage([text]), null);
    assert.equal(firstImage(null), null);
});

test('a file that is not a picture is refused before it is opened', async () => {
    await assert.rejects(readPhoto({ type: 'application/pdf', size: 10 }), /Attach a photo/);
    await assert.rejects(readPhoto({ type: 'image/jpeg', size: 31 * 1024 * 1024 }), /too large/);
});
