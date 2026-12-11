'use strict';
(function () {
  var A = window.SkyAgg, $ = function (id) { return document.getElementById(id); };
  var MAX_SIDE = 768, JPEG_Q = 0.72;  // size of each frame sent for analysis
  var INTERVALS = [[0.5, '0.5 seconds'], [1, 'second'], [2, '2 seconds'], [5, '5 seconds'], [10, '10 seconds'],
                   [30, '30 seconds'], [60, 'minute']];
  var VIEWS = [['overview', 'Overview', 'Where the footage stands right now'],
               ['video', 'Video Analysis', 'Load footage, watch it and follow the analysis'],
               ['events', 'Event Logs', 'Everything notable, in video order'],
               ['alerts', 'Security Alerts', 'Warnings and worse, plus your rule hits'],
               ['frames', 'Frame Explorer', 'Every analyzed frame, one by one'],
               ['subjects', 'Subjects', 'People, vehicles and objects that appeared'],
               ['ask', 'Agent Chat', 'Ask questions about the footage'],
               ['rules', 'Zones & Rules', 'Decide what counts as an alert'],
               ['reports', 'Reports', 'Export what was found'],
               ['settings', 'Settings', 'Defaults and appearance']];
  var CONCERN = { none: 'Routine', low: 'Note', medium: 'Warning', high: 'High', critical: 'Critical' };
  var KINDS = { person: ['person', 'people'], vehicle: ['vehicle', 'vehicles'], animal: ['animal', 'animals'], object: ['object', 'objects'], hazard: ['hazard', 'hazards'] };
  var RULE_KIND = { any: 'a frame', person: 'a person', vehicle: 'a vehicle', animal: 'an animal', object: 'an object', hazard: 'a hazard' };
  var DEF_RULES = [
    { id: 'd1', name: 'Weapon, fire or smoke', kind: 'any', words: 'gun, firearm, weapon, knife, fire, flames, smoke', zone: '', sev: 'critical', on: true },
    { id: 'd2', name: 'Climbing or forced entry', kind: 'person', words: 'climb, scale, break in, forced, pry, crowbar, bolt cutters', zone: '', sev: 'high', on: true },
    { id: 'd3', name: 'Any vehicle in view', kind: 'vehicle', words: '', zone: '', sev: 'medium', on: false }
  ];
  var STORE = 'skywatch.v1';

  // ------------------------------------------------------------------ saved settings, zones, rules
  function loadSaved() { try { var j = JSON.parse(localStorage.getItem(STORE) || 'null'); return j && typeof j === 'object' ? j : {}; } catch (e) { return {}; } }
  function save() { try { localStorage.setItem(STORE, JSON.stringify({ rules: S.rules, zones: S.zones, set: S.set })); } catch (e) { /* storage blocked: settings last for this visit only */ } }
  function uid() { return 'x' + Math.random().toString(36).slice(2, 8); }
  var saved = loadSaved();
  var S = { file: null, url: null, duration: 0, interval: 1, frames: [], running: false, stop: false,
            fatal: null, cfg: { llm: true }, runId: 0, summary: '', summaryState: 'idle', shown: 100, shownEv: 150,
            started: 0, view: 'overview', inc: [], reviewed: {}, sys: [], focus: -1,
            f: { alerts: 'open', events: 'all', frames: 'all', subjects: 'all' },
            rules: Array.isArray(saved.rules) ? saved.rules : JSON.parse(JSON.stringify(DEF_RULES)),
            zones: Array.isArray(saved.zones) ? saved.zones : [],
            set: Object.assign({ theme: 'dark', gap: 'auto', conc: 3, context: '' }, saved.set || {}) };

  // ------------------------------------------------------------------ small helpers
  function el(tag, props, kids) {
    var e = document.createElement(tag);
    Object.keys(props || {}).forEach(function (k) {
      if (k === 'class') e.className = props[k];
      else if (k === 'text') e.textContent = props[k];
      else if (k.slice(0, 2) === 'on') e.addEventListener(k.slice(2), props[k]);
      else e.setAttribute(k, props[k]);
    });
    (kids || []).forEach(function (c) { if (c) e.appendChild(typeof c === 'string' ? document.createTextNode(c) : c); });
    return e;
  }
  function clear(n) { while (n.firstChild) n.removeChild(n.firstChild); }
  function banner(msg, isErr) {
    var b = $('banner');
    if (!msg) { b.hidden = true; return; }
    b.hidden = false; b.className = 'banner' + (isErr ? ' err' : ''); b.textContent = msg;
  }
  function sleep(ms) { return new Promise(function (r) { setTimeout(r, ms); }); }
  function fmtBytes(n) { return n > 1e9 ? (n / 1e9).toFixed(2) + ' GB' : n > 1e6 ? (n / 1e6).toFixed(1) + ' MB' : Math.round(n / 1e3) + ' KB'; }
  function fmtDur(s) { s = Math.round(s); return s >= 3600 ? Math.floor(s / 3600) + 'h ' + Math.round((s % 3600) / 60) + 'm' : s >= 60 ? Math.floor(s / 60) + 'm ' + (s % 60) + 's' : s + 's'; }
  function plural(n, one, many) { return n + ' ' + (n === 1 ? one : many); }
  function sevLabel(s) { return A.SEV_NAME[s] || CONCERN[s] || s; }
  function seekTo(t) {
    setView('video');
    if ($('work').hidden) return;
    var p = $('player'); p.currentTime = Math.max(0, t); p.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
  }
  function timeLink(t, label) { return el('button', { class: 'link', type: 'button', text: label || A.fmtT(t), onclick: function () { seekTo(t); } }); }
  function sys(text) { S.sys.unshift({ ts: Date.now(), text: text }); if (S.view === 'events') paintEvents(); }
  function emptyMsg(title, text) { return el('div', { class: 'empty' }, [title ? el('b', { text: title }) : null, text]); }
  // The operator's description plus any zones, kept inside the 500 characters the server uses.
  function ctx() {
    var base = $('context').value.trim();
    var z = S.zones.map(function (x) { return x.name + (x.words ? ' (' + x.words + ')' : ''); }).join('; ');
    return z ? (base.slice(0, 300) + ' Areas of interest: ' + z.slice(0, 160)).trim() : base;
  }

  async function postJSON(url, body) {
    var r = await fetch(url, { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(body) });
    var data = null; try { data = await r.json(); } catch (e) { /* non-JSON error page */ }
    if (!r.ok) {
      var msg = data && typeof data.detail === 'string' ? data.detail : 'Server error ' + r.status;
      var err = new Error(msg); err.status = r.status; throw err;
    }
    return data;
  }

  // ------------------------------------------------------------------ views
  function setView(name, fromHash) {
    var meta = VIEWS.filter(function (v) { return v[0] === name; })[0];
    if (!meta) { name = 'overview'; meta = VIEWS[0]; }
    S.view = name;
    VIEWS.forEach(function (v) { $('p-' + v[0]).hidden = v[0] !== name; });
    Array.prototype.forEach.call($('nav').querySelectorAll('button[data-view]'), function (b) {
      if (b.dataset.view === name) b.setAttribute('aria-current', 'page'); else b.removeAttribute('aria-current');
    });
    $('viewTitle').textContent = meta[1]; $('viewSub').textContent = meta[2];
    document.title = meta[1] + ' | SkyWatch';
    document.body.classList.remove('nav-open');
    if (!fromHash && location.hash !== '#' + name) location.hash = name;
    paintView(name);
    if (!fromHash) window.scrollTo(0, 0);
  }
  function paintView(name) {
    if (name === 'overview') paintOverview();
    else if (name === 'events') paintEvents();
    else if (name === 'alerts') paintAlerts();
    else if (name === 'frames') paintFrames();
    else if (name === 'subjects') paintSubjects();
    else if (name === 'ask') paintChatEmpty();
    else if (name === 'reports') paintReports();
  }

  // ------------------------------------------------------------------ choosing a video
  function loadVideo(url) {
    return new Promise(function (resolve, reject) {
      var v = document.createElement('video');
      v.muted = true; v.playsInline = true; v.preload = 'auto';
      var t = setTimeout(function () { reject(new Error('timeout')); }, 30000);
      v.onerror = function () { clearTimeout(t); reject(new Error('decode')); };
      v.onloadeddata = function () {
        clearTimeout(t);
        if (v.duration === Infinity) {      // some recorded webm files report no length until you seek to the end
          v.ontimeupdate = function () { v.ontimeupdate = null; v.currentTime = 0; setTimeout(function () { resolve(v); }, 50); };
          v.currentTime = 1e101;
        } else resolve(v);
      };
      v.src = url;
    });
  }

  function handleFile(file) {
    if (!file) return;
    if (S.running) { banner('Stop the current analysis before loading another video.', true); return; }
    if (S.frames.length) reset();
    setView('video');
    chooseFile(file);
  }

  async function chooseFile(file) {
    if (!file) return;
    banner('');
    if (S.url) URL.revokeObjectURL(S.url);
    S.file = file; S.url = URL.createObjectURL(file);
    try {
      var v = await loadVideo(S.url);
      if (!isFinite(v.duration) || v.duration <= 0 || !v.videoWidth) throw new Error('decode');
      S.duration = v.duration;
    } catch (e) {
      S.file = null; $('chosen').hidden = true; paintChrome();
      banner("Your browser couldn't read that file as a video. It may use a codec browsers don't support " +
             '(some .mkv, .avi or HEVC files). Converting it to MP4 (H.264) or WebM will fix that.', true);
      return;
    }
    $('fName').textContent = file.name;
    $('fMeta').textContent = fmtDur(S.duration) + ' · ' + fmtBytes(file.size);
    var sel = $('interval'); clear(sel);
    INTERVALS.forEach(function (o) { sel.appendChild(el('option', { value: o[0], text: o[1] })); });
    var pref = parseFloat(S.set.gap), auto = A.autoInterval(S.duration);
    var use = INTERVALS.some(function (o) { return o[0] === pref; }) ? pref : auto;
    sel.value = String(use); S.interval = use;
    if (!$('context').value && S.set.context) $('context').value = S.set.context;
    $('chosen').hidden = false; $('start').disabled = !S.cfg.llm;
    estimate(); paintChrome();
    sys('Loaded ' + file.name + ' (' + fmtDur(S.duration) + ')');
  }
  function estimate() {
    S.interval = parseFloat($('interval').value);
    var n = Math.max(1, Math.ceil(S.duration / S.interval));
    var mins = Math.max(1, Math.round(n * 1.2 / S.set.conc / 60));
    $('estimate').textContent = n + ' frame' + (n === 1 ? '' : 's') + ' to analyze (one model call each), roughly ' +
      mins + ' minute' + (mins === 1 ? '' : 's') + '. A shorter gap catches quicker events but takes longer.';
  }

  // ------------------------------------------------------------------ extracting frames
  function seek(v, t) {
    return new Promise(function (resolve, reject) {
      if (Math.abs(v.currentTime - t) < 0.001 && v.readyState >= 2) return resolve();
      var to = setTimeout(function () { done(); reject(new Error('seek timeout')); }, 20000);
      function ok() { done(); resolve(); }
      function bad() { done(); reject(new Error('decode error')); }
      function done() { clearTimeout(to); v.removeEventListener('seeked', ok); v.removeEventListener('error', bad); }
      v.addEventListener('seeked', ok); v.addEventListener('error', bad);
      v.currentTime = t;
    });
  }
  var cv = document.createElement('canvas'), tcv = document.createElement('canvas');
  async function grab(v, t) {
    await seek(v, Math.min(t, Math.max(0, S.duration - 0.05)));
    var w = v.videoWidth, h = v.videoHeight, k = Math.min(1, MAX_SIDE / Math.max(w, h));
    cv.width = Math.max(2, Math.round(w * k)); cv.height = Math.max(2, Math.round(h * k));
    var g = cv.getContext('2d'); g.drawImage(v, 0, 0, cv.width, cv.height);
    tcv.width = 240; tcv.height = Math.max(2, Math.round(240 * h / w));
    tcv.getContext('2d').drawImage(cv, 0, 0, tcv.width, tcv.height);
    return { image: cv.toDataURL('image/jpeg', JPEG_Q), thumb: tcv.toDataURL('image/jpeg', 0.6) };
  }

  // ------------------------------------------------------------------ analysing frames
  async function analyzeOne(f, image, context) {
    var prev = '';
    for (var j = f.i - 1; j >= 0 && j >= f.i - 6; j--) {
      var p = S.frames[j];
      if (p && p.status === 'ok') { prev = p.subjects.map(function (s) { return s.label + (s.activity ? ' (' + s.activity + ')' : ''); }).join('; '); break; }
    }
    for (var attempt = 0; attempt < 4; attempt++) {
      if (S.fatal) return;
      try {
        var r = await postJSON('/api/video/frame', { image: image, t: f.t, context: context, prev: prev });
        f.d = r.description; f.subjects = r.subjects; f.c = r.concern; f.r = r.concern_reason; f.a = r.recommended_action;
        f.status = 'ok'; f.error = ''; return;
      } catch (e) {
        if (e.status === 503) { S.fatal = e.message; return; }           // no / bad API key: nothing will work
        var retry = !e.status || e.status === 429 || e.status >= 500;
        if (!retry || attempt === 3) { f.status = 'err'; f.error = e.message; return; }
        await sleep((e.status === 429 ? 6000 : 1500) * (attempt + 1));
      }
    }
  }

  var paintTimer = null;
  function paintSoon() { if (!paintTimer) paintTimer = setTimeout(function () { paintTimer = null; paint(); }, 200); }

  function launch(inflight, f, image, context) {
    var p = analyzeOne(f, image, context).then(function () { inflight.delete(p); paintSoon(); });
    inflight.add(p);
  }

  async function run(list) {
    var id = ++S.runId; S.running = true; S.stop = false; S.fatal = null; banner('');
    $('stop').hidden = false; $('stop').disabled = false; S.started = Date.now();
    var context = ctx();
    sys('Analysis started: ' + plural(list.length, 'frame', 'frames'));
    var ex = await loadVideo(S.url).catch(function () { return null; });
    if (!ex) { S.fatal = 'The browser stopped being able to read the video.'; }
    var inflight = new Set();
    for (var k = 0; k < list.length && ex; k++) {
      var f = list[k];
      if (S.stop || S.fatal || id !== S.runId) break;
      f.status = 'busy'; paintSoon();
      var shot;
      try { shot = await grab(ex, f.t); } catch (e) { f.status = 'err'; f.error = 'Could not read this part of the video.'; continue; }
      f.thumb = shot.thumb;
      launch(inflight, f, shot.image, context);
      if (inflight.size >= S.set.conc) await Promise.race(Array.from(inflight));
    }
    await Promise.all(Array.from(inflight));
    if (id !== S.runId) return;
    S.running = false;
    S.frames.forEach(function (fr) { if (fr.status === 'busy' || fr.status === 'pending') { if (S.stop || S.fatal) { fr.status = 'skipped'; } } });
    if (S.fatal) banner(S.fatal, true);
    sys(S.stop ? 'Analysis stopped' : S.fatal ? 'Analysis halted: ' + S.fatal : 'Analysis finished');
    paint();
    if (S.frames.some(function (fr) { return fr.status === 'ok'; })) await writeSummary();
    paint();
  }

  async function start() {
    banner('');
    S.frames = []; S.summary = ''; S.summaryState = 'idle'; S.shown = 100; S.reviewed = {};
    var n = Math.max(1, Math.ceil(S.duration / S.interval));
    for (var i = 0; i < n; i++) S.frames.push({ i: i, t: i * S.interval, status: 'pending' });
    $('pick').hidden = true; $('work').hidden = false;
    var p = $('player'); p.src = S.url;
    clear($('chat')); paintChatEmpty();
    paint();
    await run(S.frames);
  }

  async function retryFailed() {
    var bad = S.frames.filter(function (f) { return f.status === 'err' || f.status === 'skipped'; });
    if (!bad.length) return;
    bad.forEach(function (f) { f.status = 'pending'; });
    S.summary = ''; S.summaryState = 'idle';
    paint();
    await run(bad);
  }

  function compact() {
    return S.frames.filter(function (f) { return f.status === 'ok'; })
      .map(function (f) { return { t: f.t, d: f.d, c: f.c, r: f.r || '' }; });
  }

  async function writeSummary() {
    S.summaryState = 'busy'; paintSummary();
    try {
      var r = await postJSON('/api/video/summary', { frames: compact(), duration: S.duration, context: ctx() });
      S.summary = r.summary; S.summaryState = 'done';
    } catch (e) { S.summaryState = 'err'; S.summary = e.message; }
    paintSummary();
  }

  // ------------------------------------------------------------------ painting: shared
  function counts() {
    var c = { ok: 0, err: 0, done: 0 };
    S.frames.forEach(function (f) { if (f.status === 'ok') { c.ok++; c.done++; } else if (f.status === 'err' || f.status === 'skipped') { c.err++; c.done++; } });
    return c;
  }
  // Model-rated alerts, plus rule hits. A rule hit that overlaps a model alert of the same or higher
  // level is folded into that alert as a tag, so one real event does not show up twice.
  function incidentsAll() {
    var m = A.incidents(S.frames, S.interval).map(function (a) { a.key = a.start + '|model'; return a; });
    var gap = Math.max(S.interval * 2.5, 3), extra = [];
    A.ruleIncidents(S.frames, S.rules, S.zones, S.interval).forEach(function (r) {
      r.key = r.start + '|' + r.rule;
      var host = m.filter(function (a) { return A.RANK[a.sev] >= A.RANK[r.sev] && r.start <= a.end + gap && r.end >= a.start - gap; })[0];
      if (host) (host.rules = host.rules || []).push(r.rule); else extra.push(r);
    });
    return m.concat(extra);
  }
  function openInc() { return S.inc.filter(function (a) { return !S.reviewed[a.key]; }); }
  function byRank(a, b) { return A.RANK[b.sev] - A.RANK[a.sev] || a.start - b.start; }
  function setBadge(id, n) { var b = $(id); b.textContent = n; b.setAttribute('data-n', n); }

  function paint() {
    var c = counts(), total = S.frames.length;
    S.inc = incidentsAll();
    var pct = total ? c.done / total * 100 : 0;
    $('barFill').style.width = pct + '%';
    $('topProg').style.width = pct + '%'; $('topProg').style.opacity = S.running ? 1 : 0;
    $('miniWrap').hidden = !S.running; $('miniFill').style.width = pct + '%';
    var st = $('statusText'), retry = $('stop');
    if (S.running) {
      var cur = S.frames.filter(function (f) { return f.status === 'busy' || f.status === 'ok' || f.status === 'err'; }).length;
      st.textContent = 'Analyzing frame ' + Math.min(cur, total) + ' of ' + total + ' (' + A.fmtT(Math.min(cur, total) * S.interval) + ' of ' + A.fmtT(S.duration) + ')';
      retry.textContent = 'Stop'; retry.onclick = function () { S.stop = true; retry.disabled = true; st.textContent = 'Stopping...'; };
    } else {
      var secs = Math.round((Date.now() - S.started) / 1000);
      var stopped = c.err > 0 || c.ok < total;
      st.textContent = (S.stop ? 'Stopped. ' : S.fatal ? 'Halted. ' : 'Done. ') + c.ok + ' of ' + total + ' frames analyzed' + (S.started ? ' in ' + fmtDur(secs) : '') +
        (c.err ? ' · ' + c.err + ' not analyzed' : '') + '.';
      if (stopped) { retry.hidden = false; retry.disabled = false; retry.textContent = c.ok === 0 ? 'Try again' : 'Analyze the rest'; retry.onclick = retryFailed; }
      else retry.hidden = true;
    }
    setBadge('nAlerts', openInc().length);
    setBadge('nSubjects', A.subjects(S.frames).length);
    setBadge('nFrames', c.done);
    paintChrome(); paintStrips(); paintSummary(); paintLive();
    paintView(S.view);
  }

  function paintChrome() {
    var has = !!S.file;
    $('fileChip').hidden = !has;
    if (has) $('fileChip').textContent = S.file.name + ' (' + fmtDur(S.duration) + ')';
    $('newVideo').hidden = !S.frames.length;
    setBadge('nRules', S.rules.filter(function (r) { return r.on; }).length);
  }

  var SVGNS = 'http://www.w3.org/2000/svg', NB = 240;
  var HFRAC = { '-1': 0.14, 0: 0.23, 1: 0.39, 2: 0.59, 3: 0.77, 4: 0.95 };
  function nbNow() { return S.frames.length ? Math.max(1, Math.min(NB, S.frames.length)) : NB; }   // one bar per frame on short clips
  function drawStrip(svg, H) {
    var n = nbNow(), b = A.buckets(S.frames, S.duration, n), c = counts(), gap = n <= 120;
    svg.setAttribute('viewBox', '0 0 ' + n + ' ' + H); svg.setAttribute('preserveAspectRatio', 'none');
    clear(svg);
    b.forEach(function (r, i) {
      var h = HFRAC[r] * H, rect = document.createElementNS(SVGNS, 'rect');
      rect.setAttribute('x', gap ? i + 0.07 : i); rect.setAttribute('width', gap ? 0.86 : 1.02); rect.setAttribute('y', H - h); rect.setAttribute('height', h);
      rect.setAttribute('class', 'b' + r); svg.appendChild(rect);
    });
    function line(cls, x) {
      var ln = document.createElementNS(SVGNS, 'line'); ln.setAttribute('class', cls);
      ln.setAttribute('x1', x); ln.setAttribute('x2', x); ln.setAttribute('y1', 0); ln.setAttribute('y2', H); svg.appendChild(ln);
    }
    if (S.running && S.frames.length) line('scan', c.done / S.frames.length * n);
    line('play', 0);
  }
  function paintStrips() { drawStrip($('strip'), 44); drawStrip($('heroStrip'), 112); movePlayhead(); }
  function movePlayhead() {
    if (!S.duration) return;
    var x = $('player').currentTime / S.duration * nbNow();
    Array.prototype.forEach.call(document.querySelectorAll('.strip .play'), function (ln) { ln.setAttribute('x1', x); ln.setAttribute('x2', x); });
  }

  function paintSummary() {
    var p = $('summary'), o = $('ovSummary');
    p.className = 'summary' + (S.summaryState === 'done' ? '' : ' sub');
    o.className = p.className;
    var anyOk = S.frames.some(function (f) { return f.status === 'ok'; });
    $('dl').disabled = S.summaryState !== 'done' && !anyOk;
    if (S.summaryState === 'done') { p.textContent = S.summary; o.textContent = S.summary; }
    else if (S.summaryState === 'busy') { p.textContent = 'Writing the summary...'; o.textContent = 'Writing the summary...'; }
    else if (S.summaryState === 'err') {
      clear(p); p.appendChild(document.createTextNode("Couldn't write the summary: " + S.summary + ' '));
      p.appendChild(el('button', { class: 'link', type: 'button', text: 'Try again', onclick: writeSummary }));
      o.textContent = "Couldn't write the summary. Try again from Video Analysis.";
    } else { p.textContent = 'The summary is written when the analysis finishes.'; o.textContent = p.textContent; }
    if (S.view === 'reports') paintReports();
  }

  function paintLive() {
    var box = $('liveFeed'); clear(box);
    var ok = S.frames.filter(function (f) { return f.status === 'ok'; }).slice(-6).reverse();
    if (!ok.length) { box.appendChild(emptyMsg('', S.running ? 'The first results will appear here in a moment.' : 'Analyzed frames appear here.')); return; }
    ok.forEach(function (f) {
      box.appendChild(el('div', { class: 'lf' }, [
        f.thumb ? el('img', { src: f.thumb, alt: 'Frame at ' + A.fmtT(f.t), onclick: function () { seekTo(f.t); } }) : el('div'),
        el('div', {}, [el('div', { class: 'sub' }, [el('span', { class: 'dot c-' + f.c }), timeLink(f.t), document.createTextNode(f.c === 'none' ? '' : ' ' + CONCERN[f.c])]),
                       el('div', { class: 'd', text: f.d })])
      ]));
    });
  }

  // ------------------------------------------------------------------ painting: overview
  function paintOverview() {
    var c = counts(), total = S.frames.length, open = openInc(), worst = 0;
    open.forEach(function (a) { worst = Math.max(worst, A.RANK[a.sev]); });
    var hs = $('heroState'), sub = $('heroSub');
    var names = { 0: 'All quiet', 2: 'Warnings raised', 3: 'High-risk activity', 4: 'Critical event' };
    hs.className = 'hero-state' + (worst >= 2 ? ' s-' + ['', '', 'medium', 'high', 'critical'][worst] : '');
    $('heroCta').hidden = total > 0; $('heroStripWrap').hidden = total === 0;
    if (!total) {
      hs.textContent = 'No footage loaded';
      sub.textContent = 'Load a video and SkyWatch will log who and what appears, raise alerts and answer questions about it.';
    } else if (S.running && !c.ok) {
      hs.textContent = 'Scanning'; sub.textContent = 'The first frames are being analyzed.';
    } else {
      hs.textContent = (S.running ? 'Scanning: ' : '') + names[worst];
      var tail = open.length ? plural(open.length, 'open alert', 'open alerts') + ', the worst rated ' + sevLabel(open.slice().sort(byRank)[0].sev) + '.' :
        S.inc.length ? 'Every alert has been reviewed.' : 'Nothing so far was rated a warning or worse.';
      sub.textContent = (S.running ? 'Frame ' + c.done + ' of ' + total + '. ' : c.ok + ' of ' + total + ' frames analyzed. ') + tail;
    }
    var ax = $('heroAxis').children; ax[0].textContent = '0:00'; ax[1].textContent = S.duration ? A.fmtT(S.duration / 2) : ''; ax[2].textContent = S.duration ? A.fmtT(S.duration) : '';

    // stat band
    $('stAlerts').textContent = open.length;
    var parts = [['critical', 'critical'], ['high', 'high'], ['medium', 'warning']].map(function (p) {
      var n = open.filter(function (a) { return a.sev === p[0]; }).length; return n ? n + ' ' + p[1] : '';
    }).filter(Boolean);
    $('stAlertsSub').textContent = parts.length ? parts.join(', ') : total ? 'Nothing open' : 'None raised';
    var subs = A.subjects(S.frames), kc = {};
    subs.forEach(function (s) { kc[s.kind] = (kc[s.kind] || 0) + 1; });
    $('stSubjects').textContent = subs.length;
    var kp = Object.keys(KINDS).filter(function (k) { return kc[k]; }).map(function (k) { return plural(kc[k], KINDS[k][0], KINDS[k][1]); });
    $('stSubjectsSub').textContent = kp.length ? kp.join(', ') : 'Nothing tracked yet';
    $('stFrames').textContent = c.ok;
    $('stFramesSub').textContent = total ? 'of ' + total + (c.err ? ', ' + c.err + ' failed' : '') + ', one every ' + S.interval + 's' : 'No analysis yet';
    var peak = -1, peakT = 0;
    S.frames.forEach(function (f) { if (f.status === 'ok' && A.RANK[f.c] > peak) { peak = A.RANK[f.c]; peakT = f.t; } });
    var pk = $('stPeak'), pname = ['none', 'low', 'medium', 'high', 'critical'][Math.max(0, peak)];
    pk.textContent = peak < 0 ? 'Routine' : CONCERN[pname];
    pk.style.color = peak >= 2 ? 'var(--c-' + pname + ')' : '';
    $('stPeakSub').textContent = peak < 0 ? 'Nothing rated yet' : peak === 0 ? 'Everything looked routine' : 'First reached at ' + A.fmtT(peakT);

    // needs attention
    var box = $('ovAlerts'); clear(box);
    var top = open.slice().sort(byRank).slice(0, 3);
    if (!top.length) box.appendChild(emptyMsg(total ? 'Nothing needs attention' : '', total ? 'No open alerts for this video.' : 'Alerts show up here as frames are analyzed.'));
    top.forEach(function (a) {
      var fr = S.frames[a.i], when = a.end > a.start ? A.fmtT(a.start) + ' to ' + A.fmtT(a.end) : A.fmtT(a.start);
      box.appendChild(el('div', { class: 'mini-alert s-' + a.sev }, [
        fr && fr.thumb ? el('img', { src: fr.thumb, alt: '' }) : el('div', { class: 'noimg' }),
        el('div', {}, [el('div', { class: 'sub' }, [el('span', { class: 'dot c-' + a.sev }), el('b', { text: sevLabel(a.sev) + ' ' }), timeLink(a.start, when)]),
                       el('div', { class: 't', text: a.title })])
      ]));
    });

    // kinds and concern mix
    var kb = $('ovKinds'); clear(kb);
    var maxk = Math.max.apply(null, Object.keys(kc).map(function (k) { return kc[k]; }).concat([1]));
    var any = false;
    Object.keys(KINDS).forEach(function (k) {
      if (!kc[k]) return; any = true;
      kb.appendChild(el('div', { class: 'barrow' }, [el('span', { text: KINDS[k][1].charAt(0).toUpperCase() + KINDS[k][1].slice(1) }),
        el('span', { class: 'track' }, [el('i', { style: 'width:' + Math.round(kc[k] / maxk * 100) + '%' })]), el('span', { text: String(kc[k]) })]));
    });
    if (!any) kb.appendChild(el('p', { class: 'sub', text: 'No people, vehicles or objects detected yet.' }));
    var mb = $('ovMix'); clear(mb);
    var mix = { none: 0, low: 0, medium: 0, high: 0, critical: 0 };
    S.frames.forEach(function (f) { if (f.status === 'ok') mix[f.c] = (mix[f.c] || 0) + 1; });
    if (!c.ok) mb.appendChild(el('p', { class: 'sub', text: 'Appears once frames are analyzed.' }));
    else {
      var bar = el('div', { class: 'mixbar' }), key = el('div', { class: 'mixkey sub' });
      Object.keys(mix).forEach(function (k) {
        if (!mix[k]) return;
        bar.appendChild(el('i', { class: 'c-' + k, style: 'width:' + (mix[k] / c.ok * 100) + '%' }));
        key.appendChild(el('span', {}, [el('span', { class: 'dot c-' + k }), CONCERN[k] + ' ' + mix[k]]));
      });
      mb.appendChild(bar); mb.appendChild(key);
    }
  }

  // ------------------------------------------------------------------ painting: events
  function clock(ts) { return new Date(ts).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' }); }
  function paintEvents() {
    var box = $('evList'); clear(box);
    var f = S.f.events, rows;
    if (f === 'session') {
      if (!S.sys.length) { box.appendChild(emptyMsg('Nothing yet', 'Loading and analyzing a video is logged here.')); return; }
      S.sys.forEach(function (e) { box.appendChild(el('div', { class: 'evrow' }, [el('span', { class: 'sub', text: clock(e.ts) }), el('span', { class: 'kind', text: 'Session' }), el('span', { class: 'tx', text: e.text })])); });
      return;
    }
    rows = A.events(S.frames, S.inc).filter(function (e) { return f === 'all' || e.type === f; });
    if (!rows.length) { box.appendChild(emptyMsg(S.frames.length ? 'No matching events' : 'No events yet', S.frames.length ? 'Try another filter.' : 'Events are logged here as frames are analyzed.')); return; }
    var kindName = { alert: 'Alert', rule: 'Rule hit', subject: 'Subject', error: 'Failed' };
    rows.slice(0, S.shownEv).forEach(function (e) {
      box.appendChild(el('div', { class: 'evrow' }, [
        el('span', {}, [timeLink(e.t, e.end > e.t ? A.fmtT(e.t) + ' to ' + A.fmtT(e.end) : A.fmtT(e.t))]),
        el('span', { class: 'kind' }, [el('span', { class: 'dot c-' + (e.type === 'error' ? 'critical' : e.sev) }), kindName[e.type]]),
        el('span', { class: 'tx', text: e.text })]));
    });
    if (rows.length > S.shownEv) box.appendChild(el('div', { class: 'row', style: 'justify-content:center;padding:12px' }, [el('button', { class: 'btn', type: 'button', text: 'Show more (' + (rows.length - S.shownEv) + ' left)', onclick: function () { S.shownEv += 300; paintEvents(); } })]));
  }

  // ------------------------------------------------------------------ painting: alerts
  function paintAlerts() {
    var box = $('alertsList'); clear(box);
    var f = S.f.alerts;
    var list = S.inc.slice().sort(byRank).filter(function (a) {
      var rv = !!S.reviewed[a.key];
      return f === 'all' ? true : f === 'reviewed' ? rv : f === 'open' ? !rv : !rv && a.sev === f;
    });
    if (!list.length) {
      var none = !S.inc.length;
      box.appendChild(emptyMsg(none ? (S.running ? 'Nothing concerning so far' : 'No alerts') : 'Nothing in this view',
        none ? (S.running ? 'Alerts appear here the moment a frame is rated a warning or worse.' : 'Nothing in this video was rated a warning or worse.') : 'Try another filter.'));
      return;
    }
    list.forEach(function (a) {
      var fr = S.frames[a.i], when = a.end > a.start ? A.fmtT(a.start) + ' to ' + A.fmtT(a.end) : A.fmtT(a.start), rv = !!S.reviewed[a.key];
      box.appendChild(el('div', { class: 'item s-' + a.sev + (rv ? ' done' : '') + (fr && fr.thumb ? '' : ' noimg') }, [
        fr && fr.thumb ? el('img', { src: fr.thumb, alt: 'Frame at ' + A.fmtT(fr.t), onclick: function () { seekTo(a.start); } }) : null,
        el('div', {}, [
          el('div', { class: 'top2' }, [el('span', { class: 'sev', text: sevLabel(a.sev) }), timeLink(a.start, when),
            el('span', { text: plural(a.n, 'frame', 'frames') }), a.rule ? el('span', { class: 'tag', text: 'Rule' }) : null].concat((a.rules || []).map(function (n) { return el('span', { class: 'tag', text: 'Rule: ' + n }); }), [rv ? el('span', { class: 'tag', text: 'Reviewed' }) : null])),
          el('div', { class: 'title', text: a.title }),
          a.action ? el('div', { class: 'sub', text: 'Suggested action: ' + a.action }) : null,
          el('div', { class: 'acts' }, [
            el('button', { class: 'link', type: 'button', text: 'Show frame', onclick: function () { goFrame(a.i); } }),
            el('button', { class: 'link', type: 'button', text: rv ? 'Reopen' : 'Mark reviewed', onclick: function () { if (rv) delete S.reviewed[a.key]; else S.reviewed[a.key] = 1; paint(); } })])
        ])
      ]));
    });
  }
  function goFrame(i) {
    S.f.frames = 'all'; syncChips('frames');
    var list = S.frames.filter(function (f) { return f.status !== 'pending'; });
    var pos = list.findIndex(function (f) { return f.i === i; });
    S.shown = Math.max(S.shown, pos + 20); S.focus = i;
    setView('frames');
  }

  // ------------------------------------------------------------------ painting: frames
  function paintFrames() {
    var box = $('framesList'); clear(box);
    var f = S.f.frames;
    var list = S.frames.filter(function (x) {
      if (x.status === 'pending') return false;
      if (f === 'all') return true;
      if (f === 'fail') return x.status === 'err' || x.status === 'skipped';
      return x.status === 'ok' && A.RANK[x.c] >= (f === 'note' ? 1 : 2);
    });
    if (!list.length) { box.appendChild(el('div', { style: 'grid-column:1/-1' }, [emptyMsg(S.frames.length ? 'No matching frames' : 'No frames yet', S.frames.length ? 'Try another filter.' : 'Analyzed frames show up here.')])); return; }
    var focusEl = null;
    list.slice(0, S.shown).forEach(function (x) {
      var ok = x.status === 'ok';
      var meta = ok ? [el('div', { class: 'meta' }, [el('span', { class: 'dot c-' + x.c }), document.createTextNode(CONCERN[x.c])]),
          el('div', { text: x.d }), x.r ? el('div', { class: 'sub', text: x.r }) : null]
        : [el('div', { text: x.status === 'busy' ? 'Analyzing...' : x.status === 'skipped' ? 'Not analyzed (stopped before this frame).' : 'Failed: ' + (x.error || 'unknown error') })];
      var card = el('div', { class: 'frame' + (x.status === 'err' ? ' err' : '') + (x.i === S.focus ? ' hit' : ''), 'data-i': x.i }, [
        el('div', { class: 'fimg' }, [
          ok ? el('i', { class: 'cc c-' + x.c }) : null,
          x.thumb ? el('img', { src: x.thumb, alt: 'Frame at ' + A.fmtT(x.t), loading: 'lazy', onclick: function () { seekTo(x.t); } }) : document.createTextNode(x.status === 'busy' ? 'Analyzing' : 'No image'),
          el('button', { class: 'tm', type: 'button', text: A.fmtT(x.t), 'aria-label': 'Jump to ' + A.fmtT(x.t), onclick: function () { seekTo(x.t); } })]),
        el('div', { class: 'fbody' }, meta)]);
      if (x.i === S.focus) focusEl = card;
      box.appendChild(card);
    });
    if (list.length > S.shown) box.appendChild(el('button', { class: 'btn more', type: 'button', text: 'Show more (' + (list.length - S.shown) + ' left)', onclick: function () { S.shown += 200; paintFrames(); } }));
    if (focusEl) { focusEl.scrollIntoView({ block: 'center' }); S.focus = -1; }
  }

  // ------------------------------------------------------------------ painting: subjects
  function paintSubjects() {
    var box = $('subjectsList'); clear(box);
    var subs = A.subjects(S.frames).filter(function (s) { return S.f.subjects === 'all' || s.kind === S.f.subjects; });
    if (!subs.length) { box.appendChild(emptyMsg(S.frames.length ? 'No matching subjects' : 'No subjects yet', S.frames.length ? 'Try another filter.' : 'People, vehicles and objects are listed here as they are detected.')); return; }
    var tb = el('tbody');
    subs.sort(function (a, b) { return a.first - b.first; }).forEach(function (s) {
      tb.appendChild(el('tr', {}, [
        el('td', {}, [el('strong', { text: s.label }), el('div', { class: 'sub', text: s.kind + (s.acts.length ? ' · ' + s.acts.join('; ') : '') })]),
        el('td', {}, [timeLink(s.first)]), el('td', {}, [timeLink(s.last)]),
        el('td', { text: String(s.n) }),
        el('td', {}, [el('span', { class: 'dot c-' + s.c }), document.createTextNode(CONCERN[s.c])]),
      ]));
    });
    box.appendChild(el('div', { class: 'tablewrap' }, [el('table', {}, [el('thead', {}, [el('tr', {}, ['Subject', 'First seen', 'Last seen', 'Frames', 'Max concern'].map(function (h) { return el('th', { text: h }); }))]), tb])]));
    box.appendChild(el('p', { class: 'sub', text: 'Subjects are matched by their description, so two similar-looking people can merge and one person described differently can split.' }));
  }

  // ------------------------------------------------------------------ ask
  function linkify(text) {
    var frag = document.createDocumentFragment(), re = /\b(\d{1,2}:\d{2}(?::\d{2})?)\b/g, last = 0, m;
    while ((m = re.exec(text))) {
      var t = A.parseT(m[1]);
      frag.appendChild(document.createTextNode(text.slice(last, m.index)));
      if (t !== null && t <= S.duration + 1) frag.appendChild(timeLink(t, m[1])); else frag.appendChild(document.createTextNode(m[1]));
      last = m.index + m[1].length;
    }
    frag.appendChild(document.createTextNode(text.slice(last)));
    return frag;
  }
  function paintChatEmpty() {
    var has = S.frames.some(function (f) { return f.status === 'ok'; });
    $('chatEmpty').hidden = $('chat').children.length > 0;
    $('chatEmptyTitle').textContent = has ? 'Ask about this video' : 'Analyze a video first';
    $('chatEmptySub').textContent = has ? 'Try "when did the person in the hoodie appear?" or pick a suggestion below.' : 'Once frames are analyzed you can ask things like "when did the person in the hoodie appear?"';
  }
  function addMsg(role, content) {
    var m = el('div', { class: 'msg ' + role }, [content]);
    $('chat').appendChild(m); $('chatEmpty').hidden = true;
    m.scrollIntoView({ block: 'end', behavior: 'smooth' });
    return m;
  }
  async function ask(q) {
    q = q.trim(); if (!q) return;
    addMsg('user', q); $('askIn').value = '';
    var frames = compact();
    if (!frames.length) { addMsg('bot', 'Nothing has been analyzed yet. Load a video and run an analysis first.'); return; }
    var a = addMsg('bot', el('span', { class: 'typing', 'aria-label': 'Thinking' }, [el('i'), el('i'), el('i')]));
    try {
      var r = await postJSON('/api/video/ask', { question: q, frames: frames, context: ctx() });
      clear(a); a.appendChild(linkify(r.answer));
    } catch (e) { clear(a); a.textContent = "Couldn't answer: " + e.message; }
    a.scrollIntoView({ block: 'end', behavior: 'smooth' });
  }

  // ------------------------------------------------------------------ zones and rules
  function ruleText(r) {
    var z = S.zones.filter(function (x) { return x.id === r.zone; })[0];
    return 'Raises ' + sevLabel(r.sev) + ' when ' + RULE_KIND[r.kind || 'any'] + (z ? ' in ' + z.name : '') + (r.words ? ' mentions ' + r.words : r.kind === 'any' ? ' matches' : ' appears');
  }
  function paintRules() {
    var zl = $('zoneList'); clear(zl);
    if (!S.zones.length) zl.appendChild(el('p', { class: 'sub', text: 'No zones yet.' }));
    S.zones.forEach(function (z) {
      zl.appendChild(el('div', { class: 'rl' }, [el('span', { class: 'dot c-low' }), el('div', {}, [el('b', { text: z.name }), el('span', { class: 'sub', text: z.words || 'No extra words' })]),
        el('button', { class: 'x', type: 'button', 'aria-label': 'Delete zone ' + z.name, text: 'Delete', onclick: function () {
          S.zones = S.zones.filter(function (x) { return x.id !== z.id; });
          S.rules.forEach(function (r) { if (r.zone === z.id) { r.zone = ''; if ((!r.kind || r.kind === 'any') && !r.words) r.on = false; } });
          save(); paintRules(); paint(); } })]));
    });
    var sel = $('rZone'), cur = sel.value; clear(sel);
    sel.appendChild(el('option', { value: '', text: 'Anywhere' }));
    S.zones.forEach(function (z) { sel.appendChild(el('option', { value: z.id, text: z.name })); });
    sel.value = S.zones.some(function (z) { return z.id === cur; }) ? cur : '';

    var rl = $('ruleList'); clear(rl);
    if (!S.rules.length) rl.appendChild(el('p', { class: 'sub', text: 'No rules yet. The model still rates every frame on its own.' }));
    S.rules.forEach(function (r) {
      var cb = el('input', { type: 'checkbox', 'aria-label': 'Rule ' + r.name + ' on', onchange: function () { r.on = cb.checked; save(); paintRules(); paint(); } });
      cb.checked = !!r.on;
      rl.appendChild(el('div', { class: 'rl' + (r.on ? '' : ' off') }, [el('label', { class: 'sw' }, [cb, el('i')]),
        el('div', {}, [el('b', { text: r.name }), el('span', { class: 'sub', text: ruleText(r) })]),
        el('button', { class: 'x', type: 'button', 'aria-label': 'Delete rule ' + r.name, text: 'Delete', onclick: function () { S.rules = S.rules.filter(function (x) { return x.id !== r.id; }); save(); paintRules(); paint(); } })]));
    });
    paintChrome();
  }

  // ------------------------------------------------------------------ reports
  function download(name, text, type) {
    var blob = new Blob([text], { type: type }), a = el('a', { href: URL.createObjectURL(blob), download: name });
    document.body.appendChild(a); a.click(); a.remove(); setTimeout(function () { URL.revokeObjectURL(a.href); }, 2000);
  }
  function exportMd() {
    var L = ['# SkyWatch video report', '', 'File: ' + (S.file ? S.file.name : '') + ' (' + A.fmtT(S.duration) + ')',
             'Frames analyzed: ' + counts().ok + ' of ' + S.frames.length + ', one every ' + S.interval + 's', ''];
    L.push('## Summary', '', S.summaryState === 'done' ? S.summary : '(not written)', '', '## Alerts', '');
    var inc = S.inc.slice().sort(function (a, b) { return a.start - b.start; });
    if (!inc.length) L.push('None.');
    inc.forEach(function (a) { L.push('- [' + sevLabel(a.sev) + (a.rule ? ', rule' : '') + '] ' + A.fmtT(a.start) + (a.end > a.start ? '-' + A.fmtT(a.end) : '') + ': ' + a.title + (a.action ? ' Action: ' + a.action : '') + (S.reviewed[a.key] ? ' (reviewed)' : '')); });
    L.push('', '## Subjects', '');
    A.subjects(S.frames).forEach(function (s) { L.push('- ' + s.label + ' (' + s.kind + '): ' + A.fmtT(s.first) + ' to ' + A.fmtT(s.last) + ', ' + s.n + ' frames'); });
    L.push('', '## Frame log', '');
    S.frames.forEach(function (f) { if (f.status === 'ok') L.push(A.fmtT(f.t) + (f.c !== 'none' ? ' [' + f.c + ']' : '') + ' ' + f.d); });
    download('skywatch-report.md', L.join('\n'), 'text/markdown');
  }
  function csvCell(v) {
    v = String(v == null ? '' : v);
    if (/^[=+\-@]/.test(v)) v = "'" + v;           // stop spreadsheets from running model text as a formula
    return /[",\n\r]/.test(v) ? '"' + v.replace(/"/g, '""') + '"' : v;
  }
  function exportCsv() {
    var rows = [['time_seconds', 'time', 'status', 'concern', 'description', 'reason', 'recommended_action', 'subjects']];
    S.frames.forEach(function (f) {
      if (f.status === 'pending') return;
      rows.push([f.t, A.fmtT(f.t), f.status, f.c || '', f.d || f.error || '', f.r || '', f.a || '',
        (f.subjects || []).map(function (s) { return s.kind + ': ' + s.label + (s.activity ? ' (' + s.activity + ')' : ''); }).join('; ')]);
    });
    download('skywatch-events.csv', rows.map(function (r) { return r.map(csvCell).join(','); }).join('\n'), 'text/csv');
  }
  function exportJson() {
    var out = { file: S.file ? S.file.name : '', duration: S.duration, interval: S.interval, summary: S.summaryState === 'done' ? S.summary : '',
      alerts: S.inc.map(function (a) { return { start: a.start, end: a.end, severity: a.sev, title: a.title, action: a.action, frames: a.n, rule: a.rule || null, reviewed: !!S.reviewed[a.key] }; }),
      subjects: A.subjects(S.frames),
      frames: S.frames.filter(function (f) { return f.status !== 'pending'; }).map(function (f) { return { t: f.t, status: f.status, concern: f.c, description: f.d, reason: f.r, action: f.a, subjects: f.subjects, error: f.error }; }) };
    download('skywatch-analysis.json', JSON.stringify(out, null, 2), 'application/json');
  }
  function paintReports() {
    var c = counts(), has = c.ok > 0;
    $('repInfo').textContent = has ? (S.file ? S.file.name + ': ' : '') + plural(c.ok, 'frame', 'frames') + ' analyzed, ' + plural(openInc().length, 'open alert', 'open alerts') + ', ' + plural(A.subjects(S.frames).length, 'subject', 'subjects') + '.' : 'Nothing to export yet. Analyze a video first.';
    ['exMd', 'exCsv', 'exJson'].forEach(function (id) { $(id).disabled = !has; });
    $('exCopy').disabled = S.summaryState !== 'done';
  }

  // ------------------------------------------------------------------ settings
  function applyTheme() {
    document.documentElement.setAttribute('data-theme', S.set.theme);
    var m = document.querySelector('meta[name=theme-color]'); if (m) m.setAttribute('content', S.set.theme === 'light' ? '#edf2f8' : '#07111b');
    Array.prototype.forEach.call(document.querySelectorAll('[data-theme].chip'), function (b) { b.setAttribute('aria-pressed', String(b.dataset.theme === S.set.theme)); });
  }
  function paintSettings() {
    var g = $('sGap'); clear(g);
    g.appendChild(el('option', { value: 'auto', text: 'Automatic, based on the video length' }));
    INTERVALS.forEach(function (o) { g.appendChild(el('option', { value: o[0], text: 'Every ' + o[1] })); });
    g.value = String(S.set.gap);
    $('sConc').value = S.set.conc; $('sConcVal').textContent = plural(S.set.conc, 'frame', 'frames') + ' at a time';
    $('sContext').value = S.set.context || '';
    applyTheme();
  }

  // ------------------------------------------------------------------ chips, nav and wiring
  function syncChips(bar) {
    var b = document.querySelector('.toolbar[data-bar=' + bar + ']'); if (!b) return;
    Array.prototype.forEach.call(b.querySelectorAll('.chip'), function (c) { c.setAttribute('aria-pressed', String(c.dataset.f === S.f[bar])); });
  }
  function reset() {
    S.runId++; S.stop = true; S.running = false;
    if (S.url) URL.revokeObjectURL(S.url);
    S.file = null; S.url = null; S.frames = []; S.summary = ''; S.summaryState = 'idle'; S.reviewed = {}; S.inc = []; S.duration = 0;
    $('player').removeAttribute('src'); $('player').load();
    $('work').hidden = true; $('pick').hidden = false; $('chosen').hidden = true;
    clear($('chat')); $('file').value = ''; banner('');
    paint();
  }

  $('file').addEventListener('change', function (e) { handleFile(e.target.files[0]); });
  $('drop').addEventListener('keydown', function (e) { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); $('file').click(); } });
  $('heroPick').addEventListener('click', function () { setView('video'); $('file').click(); });
  var depth = 0;
  function hasFiles(e) { return !!e.dataTransfer && Array.prototype.indexOf.call(e.dataTransfer.types || [], 'Files') >= 0; }
  window.addEventListener('dragenter', function (e) { if (!hasFiles(e)) return; e.preventDefault(); depth++; $('veil').hidden = false; });
  window.addEventListener('dragover', function (e) { if (hasFiles(e)) e.preventDefault(); });
  window.addEventListener('dragleave', function (e) { if (!hasFiles(e)) return; depth = Math.max(0, depth - 1); if (!depth) $('veil').hidden = true; });
  window.addEventListener('drop', function (e) { if (!hasFiles(e)) return; e.preventDefault(); depth = 0; $('veil').hidden = true; handleFile(e.dataTransfer.files[0]); });

  $('interval').addEventListener('change', estimate);
  $('start').addEventListener('click', start);
  $('newVideo').addEventListener('click', function () { if (!S.running || confirm('Stop the current analysis and start over?')) { reset(); setView('video'); } });
  $('dl').addEventListener('click', exportMd);
  $('exMd').addEventListener('click', exportMd); $('exCsv').addEventListener('click', exportCsv); $('exJson').addEventListener('click', exportJson);
  $('exCopy').addEventListener('click', function () {
    var b = $('exCopy'); function ok() { b.textContent = 'Copied'; setTimeout(function () { b.textContent = 'Copy summary'; }, 1600); }
    if (navigator.clipboard) navigator.clipboard.writeText(S.summary).then(ok, function () { b.textContent = 'Copy failed'; }); else b.textContent = 'Copy not available';
  });
  $('player').addEventListener('timeupdate', movePlayhead);
  $('player').addEventListener('seeked', movePlayhead);
  ['strip', 'heroStrip'].forEach(function (id) {
    $(id).addEventListener('click', function (e) { if (!S.duration || !S.file) return; var r = $(id).getBoundingClientRect(); seekTo((e.clientX - r.left) / r.width * S.duration); });
  });
  $('nav').addEventListener('click', function (e) { var b = e.target.closest('button[data-view]'); if (b) setView(b.dataset.view); });
  document.addEventListener('click', function (e) { var g = e.target.closest('[data-go]'); if (g) setView(g.dataset.go); });
  Array.prototype.forEach.call(document.querySelectorAll('.toolbar'), function (bar) {
    bar.addEventListener('click', function (e) {
      var c = e.target.closest('.chip'); if (!c) return;
      S.f[bar.dataset.bar] = c.dataset.f; syncChips(bar.dataset.bar); paintView(S.view);
    });
  });
  $('askForm').addEventListener('submit', function (e) { e.preventDefault(); ask($('askIn').value); });
  ['Summarize what happened', 'Was anyone on site?', 'Were there any vehicles?', 'What was the most serious moment?'].forEach(function (q) {
    $('askChips').appendChild(el('button', { class: 'chip', type: 'button', text: q, onclick: function () { ask(q); } }));
  });

  // mobile menu
  $('burger').addEventListener('click', function () { document.body.classList.toggle('nav-open'); });
  $('scrim').addEventListener('click', function () { document.body.classList.remove('nav-open'); });
  // number keys jump between pages, in sidebar order
  document.addEventListener('keydown', function (e) {
    if (e.key === 'Escape') document.body.classList.remove('nav-open');
    if (e.metaKey || e.ctrlKey || e.altKey || e.key.length !== 1) return;
    var t = e.target; if (t && (/^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName) || t.isContentEditable)) return;
    var i = '1234567890'.indexOf(e.key); if (i >= 0) setView(VIEWS[i][0]);
  });
  window.addEventListener('hashchange', function () { var n = location.hash.slice(1); if (n && n !== S.view) setView(n, true); });

  // zone and rule forms
  $('zoneForm').addEventListener('submit', function (e) {
    e.preventDefault();
    var name = $('zName').value.trim(); if (!name) { $('zName').focus(); return; }
    S.zones.push({ id: uid(), name: name, words: $('zWords').value.trim() });
    $('zName').value = ''; $('zWords').value = ''; save(); paintRules(); paint();
  });
  $('ruleForm').addEventListener('submit', function (e) {
    e.preventDefault();
    var kind = $('rKind').value, words = $('rWords').value.trim(), zone = $('rZone').value, err = $('ruleErr');
    if (kind === 'any' && !words && !zone) { err.textContent = 'Pick what to watch for, a zone, or at least one word, so the rule has something to match.'; return; }
    err.textContent = '';
    var name = $('rName').value.trim() || (RULE_KIND[kind] === 'a frame' ? 'Words: ' + words : RULE_KIND[kind].replace(/^an? /, '').replace(/^./, function (c) { return c.toUpperCase(); }) + (words ? ' and ' + words : ''));
    S.rules.push({ id: uid(), name: name.slice(0, 50), kind: kind, words: words, zone: zone, sev: $('rSev').value, on: true });
    $('rName').value = ''; $('rWords').value = ''; save(); paintRules(); paint();
  });

  // settings
  $('sGap').addEventListener('change', function (e) { S.set.gap = e.target.value; save(); });
  $('sConc').addEventListener('input', function (e) { S.set.conc = parseInt(e.target.value, 10) || 3; $('sConcVal').textContent = plural(S.set.conc, 'frame', 'frames') + ' at a time'; save(); if (S.file) estimate(); });
  $('sContext').addEventListener('change', function (e) { S.set.context = e.target.value.trim(); save(); });
  Array.prototype.forEach.call(document.querySelectorAll('[data-theme].chip'), function (b) {
    b.addEventListener('click', function () { S.set.theme = b.dataset.theme; save(); applyTheme(); });
  });
  $('sReset').addEventListener('click', function () {
    if (!confirm('Reset all zones, rules and settings on this device?')) return;
    S.rules = JSON.parse(JSON.stringify(DEF_RULES)); S.zones = []; S.set = { theme: 'dark', gap: 'auto', conc: 3, context: '' };
    save(); paintSettings(); paintRules(); paint();
  });
  window.addEventListener('beforeunload', function (e) { if (S.running) { e.preventDefault(); e.returnValue = ''; } });

  if (window.__SKYWATCH_TEST__) window.__sw = { S: S, paint: paint, setTab: setView, ask: ask, report: exportMd };

  // ------------------------------------------------------------------ start up
  function engine(on, title, sub) {
    $('led').className = 'led ' + (on ? 'on' : 'off'); $('engineTitle').textContent = title; $('engineSub').textContent = sub;
  }
  paintSettings(); paintRules(); paintChrome(); paintStrips();
  setView(location.hash.slice(1) || 'overview', true);

  fetch('/api/config').then(function (r) { return r.json(); }).then(function (c) {
    S.cfg = c;
    if (c.llm) engine(true, 'Vision model ready', [c.provider, c.model].filter(Boolean).join(', '));
    else {
      engine(false, 'No API key', 'Set OPENAI_API_KEY or ANTHROPIC_API_KEY');
      banner('This server has no API key, so it cannot look at video frames yet. Set OPENAI_API_KEY (or ANTHROPIC_API_KEY) and restart the server.', true);
    }
    if (S.file) $('start').disabled = !c.llm;
  }).catch(function () { engine(false, 'Server unreachable', 'The first analysis will say more'); });
})();
