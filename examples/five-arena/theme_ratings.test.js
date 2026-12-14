'use strict';
const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {join} = require('node:path');
const {test} = require('node:test');
const {runInNewContext} = require('node:vm');

const source = readFileSync(join(__dirname, 'theme_ratings.js'), 'utf8');
const {start, rank, evolve} = runInNewContext(source + '\nSteelRatings');

function checkPool(seeds) {
  assert.equal(seeds.length, 100);
  assert.equal(new Set(seeds).size, 100);
  assert.ok(seeds.every(n => n === (n >>> 0)));
}

test('100 distinct, reproducible choices with the requested visual seed first', () => {
  for (const base of [0, 42, 0xffffffff]) {
    const seeds = start(base);
    checkPool(seeds);
    assert.equal(seeds[0], base);
    assert.deepEqual(start(base), seeds);
    assert.ok(new Set(seeds.map(n => n >>> 24)).size > 80);
  }
  for (const input of [-1, 2 ** 32, '42', null, 1.5]) {
    assert.throws(() => start(input), {name: 'RangeError'});
  }
});

test('one editable vote per seed, ties retain pool order, malformed votes ignored', () => {
  const seeds = Object.freeze([7, 0, 5, 7, 1, 2, 3, 4, 6, 8, '9', -1]);
  const votes = Object.assign(Object.create({8: 5}), {
    7: 4, 0: 4, 5: 5, 1: '5', 2: 0, 3: 6, 4: 2.5, 6: true, 9: 5, '-1': 5, 42: 5,
  });
  assert.deepEqual([...rank(seeds, votes)], [5, 7, 0]);
  votes[5] = 1;
  assert.deepEqual([...rank(seeds, votes)], [7, 0, 5]);
  assert.equal(rank(seeds, null).length, 0);
  assert.equal(rank(seeds, [5]).length, 0);
  assert.throws(() => evolve([7, 7, 2], votes), {name: 'RangeError'});
  assert.throws(() => evolve([...start(0), 1], votes), {name: 'RangeError'});
});

test('children inherit intact traits from both parents without cloning any candidate', () => {
  const masks = [0xffff, 0xff0000, 0xff000000];
  for (const seeds of [[0, 0xffffffff], Array.from({length: 100}, (_, i) => i), start(42)]) {
    const [a, b] = seeds;
    const votes = Object.freeze({[a]: 5, [b]: 4});
    const children = evolve(Object.freeze(seeds), votes);
    checkPool(children);
    assert.deepEqual(children, evolve(seeds, votes));
    for (const n of children) {
      assert.ok(!seeds.includes(n));
      assert.ok(masks.some(x => masks.some(y =>
        x !== y && (n & x) === (a & x) && (n & y) === (b & y)
      )));
    }
  }
});

test('only the eight best ratings contribute traits', () => {
  const seeds = start(123);
  const votes = Object.fromEntries(seeds.map((n, i) => [n, i < 8 ? 5 : 1]));
  const first = evolve(seeds, votes);
  assert.deepEqual(first, evolve(seeds, Object.fromEntries(seeds.slice(0, 8).map(n => [n, 5]))));
  votes[seeds[0]] = 1;
  assert.notDeepEqual(first, evolve(seeds, votes));
});

test('five fully rated rounds never reintroduce any rated seed', () => {
  const votes = {};
  let seeds = start(42);
  for (let round = 1; round <= 5; round++) {
    for (const seed of seeds) votes[seed] = 5;
    assert.equal(Object.keys(votes).length, round * 100);
    seeds = evolve(seeds, votes);
    checkPool(seeds);
    for (const seed of seeds) assert.ok(!Object.hasOwn(votes, seed));
  }
});

test('a saturated event byte shifts the mutation to another field', () => {
  const seeds = [0, 0xffffffff];
  const votes = {0: 5, 4294967295: 4};
  for (let byte = 0; byte < 256; byte++) votes[((byte << 24) | 0xff0000) >>> 0] = 3;
  const children = evolve(seeds, votes);
  checkPool(children);
  for (const child of children) assert.ok(!Object.hasOwn(votes, child));
  assert.equal(children[0] >>> 16, 0xff00);
  assert.deepEqual(children, evolve(seeds, votes));
});

test('a fully exhausted crossover falls back to a fresh seed', () => {
  const votes = {};
  for (let byte = 0; byte < 256; byte++) {
    votes[(byte << 16) | 1] = 1;
    votes[(byte << 24) >>> 0] = 1;
  }
  for (let n = 0; n < 65536; n++) votes[n] = 1;
  const children = evolve([0, 1], votes);
  checkPool(children);
  for (const child of children) assert.ok(!Object.hasOwn(votes, child));
  assert.equal(children[0], 0x9e3779b9);
});
