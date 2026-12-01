import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { test } from 'node:test';
import React from 'react';

const require = createRequire(import.meta.url);
const { transformSync } = require('next/dist/build/swc');
const { renderToStaticMarkup } = require('react-dom/server');

function load(path, imports = {}) {
    const source = readFileSync(new URL(path, import.meta.url), 'utf8');
    const { code } = transformSync(source, {
        jsc: { parser: { syntax: 'ecmascript', jsx: true }, transform: { react: { runtime: 'automatic' } } },
        module: { type: 'commonjs' },
    });
    const loaded = { exports: {} };
    new Function('require', 'module', 'exports', code)(name => imports[name] ?? require(name), loaded, loaded.exports);
    return loaded.exports;
}

const items = [{ kind: 'speed', text: 'Usually rides at 20 km/h.', speed_kmh: 20 }];

test('the memory card asks before keeping, and says so once kept', () => {
    const { default: MemoryCard } = load('../src/components/MemoryCard.jsx');
    const asking = renderToStaticMarkup(React.createElement(MemoryCard, { items, saved: false, onRemember: () => {} }));
    assert.match(asking, /Remember for later rides\?/);
    assert.match(asking, /Usually rides at 20 km\/h\./);
    assert.match(asking, />Remember<\/button>/);
    assert.match(asking, />Not now<\/button>/);
    const kept = renderToStaticMarkup(React.createElement(MemoryCard, { items, saved: true, onRemember: () => {} }));
    assert.match(kept, /<b>Remembered<\/b>/);
    assert.doesNotMatch(kept, /<button/);
});

test('the memory proxy forwards only well-formed ids', async () => {
    const forwarded = [];
    const route = load('../src/app/api/users/me/memories/[memory_id]/route.js', {
        '@/lib/api-proxy.mjs': { proxyApi: (path, request) => { forwarded.push([request.method, path]); return new Response('{}'); } },
    });
    const call = (method, memory_id) => route[method]({ method }, { params: Promise.resolve({ memory_id }) });
    await call('PUT', 'turn-1');
    await call('DELETE', 'turn-1-0');
    assert.equal((await call('DELETE', '../rides')).status, 422);
    assert.deepEqual(forwarded, [['PUT', '/users/me/memories/turn-1'], ['DELETE', '/users/me/memories/turn-1-0']]);
});
