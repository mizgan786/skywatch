const assert = require('assert');
const A = require('../static/aggregate.js');
const ok = (i, t, c, extra) => Object.assign({ i, t, status: 'ok', c, d: 'd' + i, r: c === 'none' ? '' : 'r' + i, a: '', subjects: [] }, extra);

// time formatting both ways
assert.deepStrictEqual([0, 54, 61, 3725].map(A.fmtT), ['0:00', '0:54', '1:01', '1:02:05']);
assert.strictEqual(A.parseT('1:02:05'), 3725); assert.strictEqual(A.parseT('0:54'), 54); assert.strictEqual(A.parseT('x:1'), null);

// incidents: consecutive concerning frames merge, escalation takes the worst, a gap splits
let fr = [ok(0, 0, 'none'), ok(1, 1, 'medium'), ok(2, 2, 'high'), ok(3, 3, 'medium'), ok(4, 4, 'none'), ok(5, 20, 'critical'),
          { i: 6, t: 21, status: 'err', c: undefined }];
let inc = A.incidents(fr, 1);
assert.strictEqual(inc.length, 2);
assert.deepStrictEqual([inc[0].start, inc[0].end, inc[0].sev, inc[0].title, inc[0].n], [1, 3, 'high', 'r2', 3]);
assert.strictEqual(inc[1].sev, 'critical');
assert.strictEqual(A.incidents([ok(0, 0, 'low'), ok(1, 1, 'none')], 1).length, 0, 'low concern is not an alert');
assert.strictEqual(A.incidents([], 1).length, 0);

// subjects: merged by normalised label, counts, max concern, activities capped at 3
fr = [ok(0, 0, 'none', { subjects: [{ kind: 'person', label: 'Person in dark hoodie', activity: 'walking' }] }),
      ok(1, 5, 'high', { subjects: [{ kind: 'person', label: 'person  in dark hoodie', activity: 'at gate' }, { kind: 'vehicle', label: 'white van', activity: '' }] })];
let s = A.subjects(fr);
assert.strictEqual(s.length, 2);
assert.deepStrictEqual([s[0].n, s[0].first, s[0].last, s[0].c, s[0].acts], [2, 0, 5, 'high', ['walking', 'at gate']]);

// buckets: -1 until analysed, max wins within a slice
let b = A.buckets([ok(0, 0, 'low'), ok(1, 1, 'high'), ok(2, 99, 'medium')], 100, 10);
assert.deepStrictEqual(b, [3, -1, -1, -1, -1, -1, -1, -1, -1, 2]);
assert.deepStrictEqual(A.buckets([], 0, 3), [-1, -1, -1]);

// auto interval never refuses long videos, it just samples more sparsely
assert.deepStrictEqual([54, 300, 1800, 14400].map(A.autoInterval), [1, 2, 5, 10]);
console.log('aggregate tests passed');
