import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { test } from 'node:test';
import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';

const require = createRequire(import.meta.url);
const { transformSync } = require('next/dist/build/swc');

// The search menu, compiled like the app compiles it; `open` makes it render with its menu open
function loadMenu({ open = false } = {}) {
    const source = readFileSync(new URL('../src/components/SearchMenu.jsx', import.meta.url), 'utf8');
    const { code } = transformSync(source, {
        jsc: { parser: { syntax: 'ecmascript', jsx: true }, transform: { react: { runtime: 'automatic' } } },
        module: { type: 'commonjs' },
    });
    let first = true;
    const react = { ...React, useState(initial) {
        const pair = React.useState(initial);
        if (!open || !first) return pair;
        first = false;                                  // the menu's first state is `open`
        return [true, () => {}];
    } };
    const imports = { react, './icons': { Icon: () => null } };
    const loaded = { exports: {} };
    new Function('require', 'module', 'exports', code)(name => imports[name] ?? require(name), loaded, loaded.exports);
    return loaded.exports;
}

const props = { limits: { detour: 1, km: 10 }, onLimits() {}, source: 'precomputed', onSource() {}, gpu: { configured: false },
    effort: 'medium', onEffort() {} };

test('the route mode is Standard unless Scenic is chosen, and the pill says when it is', () => {
    const { default: SearchMenu, ROUTE_MODES } = loadMenu();
    assert.deepEqual(ROUTE_MODES.map(([id]) => id), ['standard', 'scenic']);
    const plain = renderToStaticMarkup(React.createElement(SearchMenu, props));
    assert.match(plain, /aria-label="Search: Wide, Precomputed"/);
    const scenic = renderToStaticMarkup(React.createElement(SearchMenu, { ...props, routeMode: 'scenic' }));
    assert.match(scenic, /aria-label="Search: Wide, Precomputed · Scenic"/);
});

test('the open menu has a Routes row that shows the mode, with or without live scores', () => {
    for (const liveScores of [true, false]) {
        const { default: SearchMenu } = loadMenu({ open: true });
        const html = renderToStaticMarkup(React.createElement(SearchMenu, { ...props, liveScores, routeMode: 'scenic' }));
        assert.match(html, /<span>Routes<\/span><small>Scenic<\/small>/);
    }
});

test('the app starts on Standard, remembers the choice and sends it with the route search', () => {
    const page = readFileSync(new URL('../src/app/page.jsx', import.meta.url), 'utf8');
    assert.match(page, /useState\('standard'\);\s+\/\/ standard/);
    assert.match(page, /localStorage\.getItem\(ROUTE_MODE_KEY\) === 'scenic'/);
    assert.match(page, /DataService\.RouteStream\(\{[^}]*route_mode: routeMode/);
});
