'use strict';
(function () {
  var A = window.SkyAgg, $ = function (id) { return document.getElementById(id); };
  var CONC = 3;                       // frames analysed in parallel
  var MAX_SIDE = 768, JPEG_Q = 0.72;  // size of each frame sent for analysis
  var INTERVALS = [[0.5, '0.5 seconds'], [1, 'second'], [2, '2 seconds'], [5, '5 seconds'], [10, '10 seconds'],
                   [30, '30 seconds'], [60, 'minute']];
  var S = { file: null, url: null, duration: 0, interval: 1, frames: [], running: false, stop: false,
            fatal: null, cfg: { llm: true }, runId: 0, summary: '', summaryState: 'idle', shown: 100,
            started: 0, tab: 'alerts' };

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
  function seekTo(t) { var p = $('player'); p.currentTime = Math.max(0, t); p.scrollIntoView({ block: 'nearest', behavior: 'smooth' }); }
  function timeLink(t, label) { return el('button', { class: 'link', type: 'button', text: label || A.fmtT(t), onclick: function () { seekTo(t); } }); }

  async function postJSON(url, body) {
    var r = await fetch(url, { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(body) });
    var data = null; try { data = await r.json(); } catch (e) { /* non-JSON error page */ }
    if (!r.ok) {
      var msg = data && typeof data.detail === 'string' ? data.detail : 'Server error ' + r.status;
      var err = new Error(msg); err.status = r.status; throw err;
    }
    return data;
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
      S.file = null; $('chosen').hidden = true;
      banner("Your browser couldn't read that file as a video. It may use a codec browsers don't support " +
             '(some .mkv, .avi or HEVC files). Converting it to MP4 (H.264) or WebM will fix that.', true);
      return;
    }
    $('fName').textContent = file.name;
    $('fMeta').textContent = fmtDur(S.duration) + ' · ' + fmtBytes(file.size);
    var sel = $('interval'); clear(sel);
    var auto = A.autoInterval(S.duration);
    INTERVALS.forEach(function (o) {
      sel.appendChild(el('option', { value: o[0], text: o[1] === 'second' || o[1] === 'minute' ? 'Every ' + o[1] : o[1] }));
    });
    // wording: "Look at a frame every [second]" reads best without a second "Every"
    Array.prototype.forEach.call(sel.options, function (op) { op.textContent = op.textContent.replace(/^Every /, ''); });
    sel.value = String(auto); S.interval = auto;
    $('chosen').hidden = false; $('start').disabled = !S.cfg.llm;
    estimate();
  }
  function estimate() {
    S.interval = parseFloat($('interval').value);
    var n = Math.max(1, Math.ceil(S.duration / S.interval));
    var mins = Math.max(1, Math.round(n * 1.2 / CONC / 60));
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
    tcv.width = 160; tcv.height = Math.max(2, Math.round(160 * h / w));
    tcv.getContext('2d').drawImage(cv, 0, 0, tcv.width, tcv.height);
    return { image: cv.toDataURL('image/jpeg', JPEG_Q), thumb: tcv.toDataURL('image/jpeg', 0.6) };
  }

  // ------------------------------------------------------------------ analysing frames
  async function analyzeOne(f, image) {
    var prev = '';
    for (var j = f.i - 1; j >= 0 && j >= f.i - 6; j--) {
      var p = S.frames[j];
      if (p && p.status === 'ok') { prev = p.subjects.map(function (s) { return s.label + (s.activity ? ' (' + s.activity + ')' : ''); }).join('; '); break; }
    }
    for (var attempt = 0; attempt < 4; attempt++) {
      if (S.fatal) return;
      try {
        var r = await postJSON('/api/video/frame', { image: image, t: f.t, context: $('context').value.trim(), prev: prev });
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

  function launch(inflight, f, image) {
    var p = analyzeOne(f, image).then(function () { inflight.delete(p); paintSoon(); });
    inflight.add(p);
  }

  async function run(list) {
    var id = ++S.runId; S.running = true; S.stop = false; S.fatal = null; banner('');
    $('stop').hidden = false; $('stop').disabled = false; S.started = Date.now();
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
      launch(inflight, f, shot.image);
      if (inflight.size >= CONC) await Promise.race(Array.from(inflight));
    }
    await Promise.all(Array.from(inflight));
    if (id !== S.runId) return;
    S.running = false;
    S.frames.forEach(function (fr) { if (fr.status === 'busy' || fr.status === 'pending') { if (S.stop || S.fatal) { fr.status = 'skipped'; } } });
    if (S.fatal) banner(S.fatal, true);
    paint();
    if (S.frames.some(function (fr) { return fr.status === 'ok'; })) await writeSummary();
    paint();
  }

  async function start() {
    banner('');
    S.frames = []; S.summary = ''; S.summaryState = 'idle'; S.shown = 100;
    var n = Math.max(1, Math.ceil(S.duration / S.interval));
    for (var i = 0; i < n; i++) S.frames.push({ i: i, t: i * S.interval, status: 'pending' });
    $('pick').hidden = true; $('work').hidden = false; $('newVideo').hidden = false;
    var p = $('player'); p.src = S.url;
    clear($('chat'));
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
      var r = await postJSON('/api/video/summary', { frames: compact(), duration: S.duration, context: $('context').value.trim() });
      S.summary = r.summary; S.summaryState = 'done';
    } catch (e) { S.summaryState = 'err'; S.summary = e.message; }
    paintSummary();
  }

  // ------------------------------------------------------------------ painting
  function counts() {
    var c = { ok: 0, err: 0, done: 0 };
    S.frames.forEach(function (f) { if (f.status === 'ok') { c.ok++; c.done++; } else if (f.status === 'err' || f.status === 'skipped') { c.err++; c.done++; } });
    return c;
  }
  function paint() {
    var c = counts(), total = S.frames.length;
    $('barFill').style.width = (total ? c.done / total * 100 : 0) + '%';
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
    $('nAlerts').textContent = A.incidents(S.frames, S.interval).length;
    $('nSubjects').textContent = A.subjects(S.frames).length;
    $('nFrames').textContent = c.done;
    paintStrip(); paintSummary();
    if (S.tab === 'alerts') paintAlerts(); else if (S.tab === 'subjects') paintSubjects(); else if (S.tab === 'frames') paintFrames();
  }

  function paintSummary() {
    var p = $('summary');
    p.className = 'summary' + (S.summaryState === 'done' ? '' : ' sub');
    $('dl').disabled = S.summaryState !== 'done' && !S.frames.some(function (f) { return f.status === 'ok'; });
    if (S.summaryState === 'done') { p.textContent = S.summary; }
    else if (S.summaryState === 'busy') p.textContent = 'Writing the summary...';
    else if (S.summaryState === 'err') {
      clear(p); p.appendChild(document.createTextNode("Couldn't write the summary: " + S.summary + ' '));
      p.appendChild(el('button', { class: 'link', type: 'button', text: 'Try again', onclick: writeSummary }));
    } else p.textContent = 'The summary is written when the analysis finishes.';
  }

  var strip = $('strip'), SVGNS = 'http://www.w3.org/2000/svg', NB = 240;
  function paintStrip() {
    var b = A.buckets(S.frames, S.duration, NB), H = { '-1': 6, 0: 10, 1: 17, 2: 26, 3: 34, 4: 42 };
    strip.setAttribute('viewBox', '0 0 ' + NB + ' 44'); strip.setAttribute('preserveAspectRatio', 'none');
    clear(strip);
    b.forEach(function (r, i) {
      var h = H[r], rect = document.createElementNS(SVGNS, 'rect');
      rect.setAttribute('x', i); rect.setAttribute('width', 1.02); rect.setAttribute('y', 44 - h); rect.setAttribute('height', h);
      rect.setAttribute('class', 'b' + r); strip.appendChild(rect);
    });
    var ln = document.createElementNS(SVGNS, 'line'); ln.setAttribute('class', 'play'); ln.setAttribute('id', 'playhead');
    ln.setAttribute('y1', 0); ln.setAttribute('y2', 44); strip.appendChild(ln); movePlayhead();
  }
  function movePlayhead() {
    var ln = $('playhead'); if (!ln || !S.duration) return;
    var x = $('player').currentTime / S.duration * NB; ln.setAttribute('x1', x); ln.setAttribute('x2', x);
  }

  function paintAlerts() {
    var box = $('p-alerts'); clear(box);
    var inc = A.incidents(S.frames, S.interval).sort(function (a, b) { return A.RANK[b.sev] - A.RANK[a.sev] || a.start - b.start; });
    if (!inc.length) { box.appendChild(el('p', { class: 'empty', text: S.running ? 'Nothing concerning so far.' : 'No alerts. Nothing in this video was rated a warning or worse.' })); return; }
    inc.forEach(function (a) {
      var when = a.end > a.start ? A.fmtT(a.start) + ' to ' + A.fmtT(a.end) : A.fmtT(a.start);
      box.appendChild(el('div', { class: 'item s-' + a.sev }, [
        el('div', { class: 'top' }, [el('span', { class: 'sev', text: A.SEV_NAME[a.sev] }), timeLink(a.start, when),
          el('span', { text: a.n + ' frame' + (a.n === 1 ? '' : 's') })]),
        el('div', { class: 'title', text: a.title }),
        a.action ? el('div', { class: 'sub', text: 'Suggested action: ' + a.action }) : null,
        el('div', {}, [el('button', { class: 'link', type: 'button', text: 'Show frame', onclick: function () { S.tab = 'frames'; S.shown = Math.max(S.shown, a.i + 20); setTab('frames'); } })]),
      ]));
    });
  }

  function paintSubjects() {
    var box = $('p-subjects'); clear(box);
    var subs = A.subjects(S.frames);
    if (!subs.length) { box.appendChild(el('p', { class: 'empty', text: 'No people, vehicles or objects detected yet.' })); return; }
    var tb = el('tbody');
    subs.sort(function (a, b) { return a.first - b.first; }).forEach(function (s) {
      tb.appendChild(el('tr', {}, [
        el('td', {}, [el('strong', { text: s.label }), el('div', { class: 'sub', text: s.kind + (s.acts.length ? ' · ' + s.acts.join('; ') : '') })]),
        el('td', {}, [timeLink(s.first)]), el('td', {}, [timeLink(s.last)]),
        el('td', { text: String(s.n) }),
        el('td', {}, [el('span', { class: 'dot c-' + s.c }), document.createTextNode(s.c)]),
      ]));
    });
    box.appendChild(el('table', {}, [el('thead', {}, [el('tr', {}, ['Subject', 'First seen', 'Last seen', 'Frames', 'Max concern'].map(function (h) { return el('th', { text: h }); }))]), tb]));
    box.appendChild(el('p', { class: 'sub', text: 'Subjects are matched by their description, so two similar-looking people can merge and one person described differently can split.' }));
  }

  function paintFrames() {
    var box = $('p-frames'); clear(box);
    var list = S.frames.filter(function (f) { return f.status !== 'pending'; });
    if (!list.length) { box.appendChild(el('p', { class: 'empty', text: 'No frames yet.' })); return; }
    list.slice(0, S.shown).forEach(function (f) {
      var meta = f.status === 'ok' ? [el('div', {}, [el('span', { class: 'dot c-' + f.c }), timeLink(f.t), document.createTextNode(f.c === 'none' ? '' : ' · ' + f.c)]),
          el('div', { text: f.d }), f.r ? el('div', { class: 'sub', text: f.r }) : null]
        : [el('div', {}, [timeLink(f.t)]), el('div', { text: f.status === 'busy' ? 'Analyzing...' : f.status === 'skipped' ? 'Not analyzed (stopped before this frame).' : 'Failed: ' + (f.error || 'unknown error') })];
      box.appendChild(el('div', { class: 'frame' + (f.status === 'err' ? ' err' : '') }, [
        f.thumb ? el('img', { src: f.thumb, alt: 'Frame at ' + A.fmtT(f.t), loading: 'lazy', onclick: function () { seekTo(f.t); } }) : el('div'),
        el('div', { class: 'meta' }, meta)]));
    });
    if (list.length > S.shown) box.appendChild(el('button', { class: 'btn', type: 'button', text: 'Show more (' + (list.length - S.shown) + ' left)', onclick: function () { S.shown += 200; paintFrames(); } }));
  }

  function setTab(name) {
    S.tab = name;
    Array.prototype.forEach.call($('tabs').children, function (b) { b.setAttribute('aria-selected', String(b.dataset.tab === name)); });
    ['alerts', 'subjects', 'frames', 'ask'].forEach(function (n) { $('p-' + n).hidden = n !== name; });
    if (name === 'alerts') paintAlerts(); else if (name === 'subjects') paintSubjects(); else if (name === 'frames') paintFrames();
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
  async function ask(q) {
    q = q.trim(); if (!q) return;
    var chat = $('chat'), a = el('div', { class: 'a sub', text: 'Thinking...' });
    chat.insertBefore(a, chat.firstChild); chat.insertBefore(el('div', { class: 'q', text: q }), a);
    $('askIn').value = '';
    var frames = compact();
    if (!frames.length) { a.textContent = 'Nothing has been analysed yet.'; return; }
    try {
      var r = await postJSON('/api/video/ask', { question: q, frames: frames, context: $('context').value.trim() });
      a.className = 'a'; clear(a); a.appendChild(linkify(r.answer));
    } catch (e) { a.textContent = "Couldn't answer: " + e.message; }
  }

  // ------------------------------------------------------------------ report download
  function report() {
    var L = ['# SkyWatch video report', '', 'File: ' + (S.file ? S.file.name : '') + ' (' + A.fmtT(S.duration) + ')',
             'Frames analyzed: ' + counts().ok + ' of ' + S.frames.length + ', one every ' + S.interval + 's', ''];
    L.push('## Summary', '', S.summaryState === 'done' ? S.summary : '(not written)', '', '## Alerts', '');
    var inc = A.incidents(S.frames, S.interval);
    if (!inc.length) L.push('None.');
    inc.forEach(function (a) { L.push('- [' + A.SEV_NAME[a.sev] + '] ' + A.fmtT(a.start) + (a.end > a.start ? '-' + A.fmtT(a.end) : '') + ': ' + a.title + (a.action ? ' Action: ' + a.action : '')); });
    L.push('', '## Subjects', '');
    A.subjects(S.frames).forEach(function (s) { L.push('- ' + s.label + ' (' + s.kind + '): ' + A.fmtT(s.first) + ' to ' + A.fmtT(s.last) + ', ' + s.n + ' frames'); });
    L.push('', '## Frame log', '');
    S.frames.forEach(function (f) { if (f.status === 'ok') L.push(A.fmtT(f.t) + (f.c !== 'none' ? ' [' + f.c + ']' : '') + ' ' + f.d); });
    var blob = new Blob([L.join('\n')], { type: 'text/markdown' }), a = el('a', { href: URL.createObjectURL(blob), download: 'skywatch-report.md' });
    document.body.appendChild(a); a.click(); a.remove();
  }

  // ------------------------------------------------------------------ wiring
  function reset() {
    S.runId++; S.stop = true; S.running = false;
    if (S.url) URL.revokeObjectURL(S.url);
    S.file = null; S.url = null; S.frames = []; S.summary = ''; S.summaryState = 'idle';
    $('player').removeAttribute('src'); $('player').load();
    $('work').hidden = true; $('pick').hidden = false; $('chosen').hidden = true; $('newVideo').hidden = true;
    $('file').value = ''; banner(''); setTab('alerts');
  }

  var drop = $('drop');
  $('file').addEventListener('change', function (e) { chooseFile(e.target.files[0]); });
  ['dragenter', 'dragover'].forEach(function (n) { drop.addEventListener(n, function (e) { e.preventDefault(); drop.classList.add('over'); }); });
  ['dragleave', 'drop'].forEach(function (n) { drop.addEventListener(n, function (e) { e.preventDefault(); drop.classList.remove('over'); }); });
  drop.addEventListener('drop', function (e) { chooseFile(e.dataTransfer.files[0]); });
  drop.addEventListener('keydown', function (e) { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); $('file').click(); } });
  $('interval').addEventListener('change', estimate);
  $('start').addEventListener('click', start);
  $('newVideo').addEventListener('click', function () { if (!S.running || confirm('Stop the current analysis and start over?')) reset(); });
  $('dl').addEventListener('click', report);
  $('player').addEventListener('timeupdate', movePlayhead);
  $('player').addEventListener('seeked', movePlayhead);
  strip.addEventListener('click', function (e) { var r = strip.getBoundingClientRect(); seekTo((e.clientX - r.left) / r.width * S.duration); });
  $('tabs').addEventListener('click', function (e) { var b = e.target.closest('button'); if (b) setTab(b.dataset.tab); });
  $('askForm').addEventListener('submit', function (e) { e.preventDefault(); ask($('askIn').value); });
  ['Summarize what happened', 'Was anyone on site?', 'Were there any vehicles?', 'What was the most serious moment?'].forEach(function (q) {
    $('askChips').appendChild(el('button', { class: 'chip', type: 'button', text: q, onclick: function () { ask(q); } }));
  });
  window.addEventListener('beforeunload', function (e) { if (S.running) { e.preventDefault(); e.returnValue = ''; } });

  if (window.__SKYWATCH_TEST__) window.__sw = { S: S, paint: paint, setTab: setTab, ask: ask, report: report };

  fetch('/api/config').then(function (r) { return r.json(); }).then(function (c) {
    S.cfg = c;
    if (!c.llm) banner('This server has no API key, so it cannot look at video frames yet. Set OPENAI_API_KEY (or ANTHROPIC_API_KEY) and restart the server.', true);
  }).catch(function () { /* server unreachable: the first analysis will say so */ });
})();
