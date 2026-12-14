'use strict';

const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {join} = require('node:path');
const {test} = require('node:test');
const {runInNewContext} = require('node:vm');

const read = name => readFileSync(join(__dirname, name), 'utf8');
const {generate} = runInNewContext(read('forge.js') + '\nSteelForge');
const {base, themes} = JSON.parse(read('themes.json'));

test('version 1 reproduces saved seeds and rejects invalid values', () => {
  for (const n of [0, 42, 117440879, 0xffffffff]) {
    assert.deepEqual(generate(n), generate(n));
  }
  const copper = generate(117440879);
  assert.deepEqual([copper.name, copper.board.field, copper.tokens.color_accent_primary],
    ['Copper Forge', '#4e2c1e', '#f7d350']);
  for (const bad of [-1, 2 ** 32, NaN, Infinity, .3, '42', null, true]) {
    assert.throws(() => generate(bad), /visual seed/);
  }
});

test('palette, layout and effects inherit independently and match the client vocabulary', () => {
  const expectedTokens = Object.keys({...base, ...themes.field.tokens}).sort();
  const expectedBoard = Object.keys(themes.field.board).sort();
  const original = generate(0);
  for (let byte = 0; byte < 256; byte++) {
    const layout = generate(byte << 16);
    assert.deepEqual(Object.keys(layout.tokens).sort(), expectedTokens);
    assert.deepEqual(Object.keys(layout.board).sort(), expectedBoard);
    for (const k of expectedTokens.filter(k => k.startsWith('color_'))) {
      assert.equal(layout.tokens[k], original.tokens[k]);
    }
    for (const k of expectedBoard.filter(k => k !== 'display')) {
      assert.equal(layout.board[k], original.board[k]);
    }
    assert.ok(['compact', 'standard'].includes(layout.density));
    assert.ok(['brass', 'slate', 'ceramic'].includes(layout.material));
    assert.equal(layout.motion, original.motion);
    assert.equal(layout.sound, original.sound);
    const effects = generate(byte * 2 ** 24);
    assert.ok(['dash', 'pulse', 'still'].includes(effects.motion));
    assert.ok(['bell', 'pluck', 'reed'].includes(effects.sound));
    assert.deepEqual({...effects, motion:original.motion, sound:original.sound}, {...original});
  }
});

function luminance(hex) {
  assert.match(hex, /^#[0-9a-f]{6}$/);
  const [r, g, b] = [1, 3, 5].map(i => {
    const c = parseInt(hex.slice(i, i + 2), 16) / 255;
    return c <= .04045 ? c / 12.92 : ((c + .055) / 1.055) ** 2.4;
  });
  return .2126 * r + .7152 * g + .0722 * b;
}

test('every palette passes 4.5:1 for text, teams and accents against all six surfaces', () => {
  const seen = new Set();
  let light = 0;
  for (let n = 0; n < 65536; n++) {
    const {tokens, board, name, scheme} = generate(n);
    assert.match(name, /^[A-Za-z ]{1,28}$/);
    assert.ok(scheme === 'dark' || scheme === 'light');
    if (scheme === 'light') light++;
    const surfaces = [board.field, board['field-alt'], board.base].map(luminance);
    const ink = [];
    for (const [role, color] of Object.entries(tokens)) {
      if (role.startsWith('color_background_')) surfaces.push(luminance(color));
      if (/^color_(text|accent|status)_/.test(role)) ink.push(luminance(color));
    }
    const [lo, hi] = scheme === 'dark' ? [surfaces, ink] : [ink, surfaces];
    assert.ok((Math.min(...hi) + .05) / (Math.max(...lo) + .05) >= 4.5, 'seed ' + n);
    assert.notEqual(tokens.color_status_error, tokens.color_status_info);
    seen.add([...Object.values(tokens), ...Object.values(board)].filter(v => v.startsWith('#')).join(''));
  }
  assert.equal(light, 32768);
  assert.equal(seen.size, 65536);
});
