import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { test } from 'node:test';

const require = createRequire(import.meta.url);
const { transformSync } = require('next/dist/build/swc');
const h3 = require('h3-js');

// HexField compiled like the app compiles it, with Leaflet, the springs and the palette stood in for (no canvas here)
function loadField() {
    const source = readFileSync(new URL('../src/components/HexField.js', import.meta.url), 'utf8');
    const { code } = transformSync(source, { jsc: { parser: { syntax: 'ecmascript' } }, module: { type: 'commonjs' } });
    const imports = {
        leaflet: { Renderer: { extend: proto => proto } },
        'h3-js': h3,
        './spring': { spring: () => 1, settleTime: () => 0.5, reducedMotion: () => true },
        './palette': { matchColor: v => (v === null || v === undefined ? 'none' : `c${v.toFixed(3)}`) },
        '@/lib/hex-merge.mjs': { groupLook: () => null, mergeLevel: () => 0 },
    };
    const loaded = { exports: {} };
    new Function('require', 'module', 'exports', code)(name => imports[name] ?? require(name), loaded, loaded.exports);
    const proto = loaded.exports.HexField;
    return fill => {
        const field = Object.assign(Object.create(proto), { options: { colorFor: proto.options.colorFor }, _cells: new Map(), _kick() {} });
        const center = h3.latLngToCell(42.373, -71.119, 9);
        const cells = h3.gridDisk(center, 8);
        field.setScan({ cells, fill, route: [[42.373, -71.119], [42.374, -71.11]] });
        return { field, cells };
    };
}

test('live scores (fill): a cell the front passed before its score is back shows its patch mean, then blends into its own', () => {
    const { field, cells } = loadField()(true);
    // half the scores back, from all over the area (as the GPUs send them)
    const back = cells.filter((_, i) => i % 2 === 0);
    field.setValues(Object.fromEntries(back.map((id, i) => [id, (i % 10) / 10])));
    const waiting = cells.filter((_, i) => i % 2 === 1).map(id => field._cells.get(id));
    for (const cell of waiting) {
        const stats = field._patchStats.get(cell.patch);
        const expected = stats?.[1] ? stats[0] / stats[1] : field._sum / field._count;
        assert.ok(Math.abs(field._fillValue(cell) - expected) < 1e-9);
    }
    // passed by the front, then its score comes: it blends from the mean it showed
    const cell = waiting[0];
    cell.reveal = 1;
    const shown = field._fillValue(cell);
    field.setValues({ [cell.id]: 0.9 });
    assert.equal(cell.from, shown);
    assert.notEqual(cell.recolorAt, null);
    assert.equal(cell.value, 0.9);
});

test('precomputed scores (no fill): nothing is made up for cells still waiting', () => {
    const { field, cells } = loadField()(false);
    field.setValues({ [cells[0]]: 0.5 });
    assert.equal(field._fillValue(field._cells.get(cells[1])), null);
});
