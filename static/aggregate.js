/* Pure helpers: turn per-frame analyses into alerts, subjects and timeline buckets.
   Loaded by the page and by the node tests (module.exports). */
(function (root) {
  'use strict';
  var RANK = { none: 0, low: 1, medium: 2, high: 3, critical: 4 };
  var SEV_NAME = { medium: 'Warning', high: 'High', critical: 'Critical' };

  function fmtT(s) {
    s = Math.max(0, Math.round(s));
    var h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), sec = s % 60;
    var p2 = function (n) { return (n < 10 ? '0' : '') + n; };
    return h ? h + ':' + p2(m) + ':' + p2(sec) : m + ':' + p2(sec);
  }

  function parseT(str) {
    var p = String(str).split(':').map(Number);
    if (p.some(isNaN)) return null;
    return p.length === 3 ? p[0] * 3600 + p[1] * 60 + p[2] : p[0] * 60 + p[1];
  }

  /* Consecutive concerning frames (medium or worse) form one alert. */
  function incidents(frames, interval) {
    var gap = Math.max(interval * 2.5, 3), out = [], cur = null;
    frames.forEach(function (f) {
      if (!f || f.status !== 'ok' || RANK[f.c] < 2) return;
      if (cur && f.t - cur.end <= gap) {
        cur.end = f.t; cur.n++;
      } else {
        cur = { start: f.t, end: f.t, n: 1, sev: f.c, title: f.r || f.d, action: f.a || '', i: f.i };
        out.push(cur);
      }
      if (RANK[f.c] > RANK[cur.sev]) { cur.sev = f.c; cur.title = f.r || f.d; cur.action = f.a || ''; cur.i = f.i; }
    });
    return out;
  }

  /* One row per distinct (kind, label). Identity is by label only. */
  function subjects(frames) {
    var map = {}, order = [];
    frames.forEach(function (f) {
      if (!f || f.status !== 'ok') return;
      (f.subjects || []).forEach(function (s) {
        var key = s.kind + '|' + s.label.toLowerCase().replace(/\s+/g, ' ').trim();
        var e = map[key];
        if (!e) { e = map[key] = { kind: s.kind, label: s.label, first: f.t, last: f.t, n: 0, c: 'none', acts: [] }; order.push(key); }
        e.last = f.t; e.n++;
        if (RANK[f.c] > RANK[e.c]) e.c = f.c;
        if (s.activity && e.acts.indexOf(s.activity) < 0 && e.acts.length < 3) e.acts.push(s.activity);
      });
    });
    return order.map(function (k) { return map[k]; });
  }

  /* Timeline: highest concern seen in each of n slices of the video; -1 = not analysed yet. */
  function buckets(frames, duration, n) {
    var b = []; for (var i = 0; i < n; i++) b.push(-1);
    if (!duration) return b;
    frames.forEach(function (f) {
      if (!f || f.status !== 'ok') return;
      var k = Math.min(n - 1, Math.floor(f.t / duration * n));
      b[k] = Math.max(b[k], RANK[f.c]);
    });
    return b;
  }

  function autoInterval(duration) {
    return duration <= 120 ? 1 : duration <= 600 ? 2 : duration <= 3600 ? 5 : 10;
  }

  var api = { RANK: RANK, SEV_NAME: SEV_NAME, fmtT: fmtT, parseT: parseT, incidents: incidents,
              subjects: subjects, buckets: buckets, autoInterval: autoInterval };
  if (typeof module !== 'undefined' && module.exports) module.exports = api; else root.SkyAgg = api;
})(typeof window !== 'undefined' ? window : this);
