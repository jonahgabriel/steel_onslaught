// Each ballot is local to a viewer. No game random stream or clock is consulted.
const SteelRatings = (() => {
  'use strict';
  const size = 100;
  const step = 0x9e3779b9;
  const valid = n => Number.isInteger(n) && n >= 0 && n < 2 ** 32;

  function start(base) {
    if (!valid(base)) throw new RangeError('Expected a 32-bit visual seed');
    // The odd stride visits every unsigned 32-bit value before repeating.
    return Array.from({length: size}, (_, i) => (base + Math.imul(i, step)) >>> 0);
  }

  function rated(seed, ratings) {
    if (!valid(seed) || !Object.hasOwn(ratings, seed)) return false;
    const stars = ratings[seed];
    return Number.isInteger(stars) && stars >= 1 && stars <= 5;
  }

  function rank(seeds, ratings) {
    if (!Array.isArray(seeds) || !ratings || typeof ratings !== 'object' || Array.isArray(ratings)) return [];
    return [...new Set(seeds)].filter(seed => rated(seed, ratings))
      .sort((a, b) => ratings[b] - ratings[a]);
  }

  function offspring(a, b, i, used) {
    // Rotate the mutation among palette, material/type and event/shape.
    const masks = [0xffff, 0xff0000, 0xff000000];
    const variation = a + Math.imul(i + 1, step);
    for (let k = i; k < i + 3; k++) {
      const left = masks[k % 3], right = masks[(k + 1) % 3];
      const inherited = (a & left) | (b & right);
      const mutable = ~(left | right);
      const first = variation & mutable;
      let bits = first;
      // Exhausting a whole field moves the mutation to the next group.
      do {
        const child = (inherited | bits) >>> 0;
        if (!used.has(child)) return child;
        bits = (bits + (mutable & -mutable)) & mutable;
      } while (bits !== first);
    }
    // If every crossover is taken, an odd stride finds an unused full seed.
    for (let k = 0; k <= used.size; k++) {
      const child = (variation + Math.imul(k, step)) >>> 0;
      if (!used.has(child)) return child;
    }
    throw new RangeError('No unused visual seed remains');
  }

  function evolve(seeds, ratings) {
    const parents = rank(seeds, ratings).slice(0, 8);
    const count = parents.length;
    if (count < 2 || seeds.length > size) throw new RangeError('Rate at least two themes in a pool of up to 100');
    const used = new Set(seeds);
    for (const key of Object.keys(ratings)) {
      if (rated(Number(key), ratings)) used.add(Number(key));
    }
    return Array.from({length: size}, (_, i) => {
      const pair = Math.floor(i / 3);
      const offset = 1 + Math.floor(pair / count) % (count - 1);
      const a = parents[pair % count], b = parents[(pair + offset) % count];
      const child = offspring(a, b, i, used);
      used.add(child);
      return child;
    });
  }

  return Object.freeze({start, rank, evolve});
})();
