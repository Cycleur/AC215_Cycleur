import assert from 'node:assert/strict';
import { existsSync, readFileSync, readdirSync } from 'node:fs';
import { createRequire } from 'node:module';
import { test } from 'node:test';

const at = path => new URL(`../${path}`, import.meta.url);
const pages = readdirSync(at('public/site')).filter(name => name.endsWith('.html'));

test('every link and file of the marketing site exists', async () => {
    const config = createRequire(import.meta.url)('../next.config.js');
    const served = Object.fromEntries((await config.rewrites()).map(({ source, destination }) => [source, destination]));
    const ids = name => new Set([...readFileSync(at(`public${name}`), 'utf8').matchAll(/\bid="([^"]+)"/g)].map(m => m[1]));
    assert.equal(pages.length, 5);
    for (const page of pages) {
        const html = readFileSync(at(`public/site/${page}`), 'utf8');
        assert.doesNotMatch(html, /try\.js|run\.app"|unsplash/);
        for (const [, link] of html.matchAll(/(?:href|src|poster)="([^"]+)"/g)) {
            if (/^(https?:|mailto:)/.test(link)) continue;
            const [path, part] = link.split('#');
            const name = path.split('?')[0];
            if (name.startsWith('/site/')) assert.ok(existsSync(at(`public${name}`)), `${page}: ${link}`);
            else if (name) assert.ok(served[name] || existsSync(at(`src/app${name}`)), `${page}: ${link}`);
            const target = name ? served[name] : `/site/${page}`;
            if (part && target) assert.ok(ids(target).has(part), `${page}: ${link}`);
        }
    }
});
