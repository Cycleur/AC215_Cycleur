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

test('the menu has no route mode (one search for every ride): no Routes row, and the pill names the range and the scores', () => {
    for (const liveScores of [true, false]) {
        const { default: SearchMenu, ROUTE_MODES } = loadMenu({ open: true });
        assert.equal(ROUTE_MODES, undefined);
        const html = renderToStaticMarkup(React.createElement(SearchMenu, { ...props, liveScores }));
        assert.doesNotMatch(html, /<span>Routes<\/span>|Scenic/);
        assert.match(html, /<span>Range<\/span>/);
    }
    const { default: SearchMenu } = loadMenu();
    assert.match(renderToStaticMarkup(React.createElement(SearchMenu, props)), /aria-label="Search: Wide, Precomputed"/);
});

test('the route search sends no route mode', () => {
    const page = readFileSync(new URL('../src/app/page.jsx', import.meta.url), 'utf8');
    assert.doesNotMatch(page, /route_mode|routeMode|ROUTE_MODE_KEY/);
    assert.match(page, /DataService\.RouteStream\(\{[^}]*region_id: kept\.region_id, \.\.\.settings/);
});
