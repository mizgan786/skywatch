/* SkyWatch dashboard: plain JS, no build step. Talks to the FastAPI backend in skywatch/server.py. */
(() => {
'use strict';

const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const pad2 = n => String(n).padStart(2, '0');
const fmt = m => `${pad2(Math.floor(m / 60))}:${pad2(m % 60)}`;
const SEV = ['info', 'warning', 'high', 'critical'];
const RANK = { info: 0, warning: 1, high: 2, critical: 3 };
const SEV_LABEL = { info: 'Info', warning: 'Warning', high: 'High', critical: 'Critical' };
const PERIOD = { business: 'Business hours', after_hours: 'After hours', night: 'Night' };
const THREAT = { clear: 'All clear', watch: 'Watch', elevated: 'Elevated', critical: 'Critical' };
const SPEEDS = [{ n: 1, ms: 420 }, { n: 1, ms: 130 }, { n: 4, ms: 90 }];
const sleep = ms => new Promise(r => setTimeout(r, ms));
const store = {
  get(k) { try { return localStorage.getItem(k); } catch (e) { return null; } },
  set(k, v) { try { localStorage.setItem(k, v); } catch (e) { /* storage blocked: fine */ } },
};

function getSid() {
  let s = store.get('skywatch.sid');
  if (!s) {
    const raw = (window.crypto && crypto.randomUUID) ? crypto.randomUUID() : Math.random().toString(36).slice(2) + Date.now().toString(36);
    s = raw.replace(/[^A-Za-z0-9_-]/g, '').slice(0, 40);
    store.set('skywatch.sid', s);
  }
  return s || 'anon' + Math.random().toString(36).slice(2, 10);
}

const S = {
  sid: getSid(), zones: null, rules: null, state: null,
  alerts: [], logs: [], tel: [],
  playing: false, looping: false, speed: 1, pauseCrit: false,
  view: 'overview', cam: { boxes: true, zones: true, scan: true },
  sev: 'all', openOnly: false, selAlert: null, newIds: new Set(),
  logKind: 'all', logQ: '',
  fx: { rows: [], total: 0, entity: null, entityLabel: '', loaded: false },
  entities: [], chat: [], summaryKey: '', summaryTimer: null, dlgFrame: null, iTimeDirty: false,
  lastEntFetch: -99, epoch: null, sound: false, evalData: null, scenarios: [], scenario: 'standard',
};

/* ------------------------------------------------------------------ api */
async function api(path, opts = {}) {
  const url = path + (path.includes('?') ? '&' : '?') + 'sid=' + encodeURIComponent(S.sid);
  const r = await fetch(url, {
    method: opts.method || 'GET',
    headers: opts.body ? { 'content-type': 'application/json' } : undefined,
    body: opts.body ? JSON.stringify(opts.body) : undefined,
  });
  if (!r.ok) {
    let msg = r.statusText;
    try { const j = await r.json(); msg = typeof j.detail === 'string' ? j.detail : JSON.stringify(j.detail); } catch (e) { /* keep status text */ }
    throw new Error(msg);
  }
  return r.json();
}

/* --------------------------------------------------------------- helpers */
function glyph(sev) {
  const ink = 'stroke="#12202a"';
  const p = {
    critical: '<path d="M8 1.4 14.6 8 8 14.6 1.4 8z" fill="currentColor"/><path d="M8 4.8v4M8 10.9v.2" stroke="#fff" stroke-width="1.7" stroke-linecap="round"/>',
    high: `<path d="M8 1.8 15 14.2H1z" fill="currentColor"/><path d="M8 6.2v4M8 11.9v.2" ${ink} stroke-width="1.7" stroke-linecap="round"/>`,
    warning: '<path d="M8 2.2 14.6 13.8H1.4z" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round"/><path d="M8 6.6v3.3M8 11.5v.1" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"/>',
    info: '<circle cx="8" cy="8" r="6" fill="none" stroke="currentColor" stroke-width="1.6"/><path d="M8 7.3v3.5M8 5v.1" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"/>',
    clear: '<circle cx="8" cy="8" r="6.2" fill="none" stroke="currentColor" stroke-width="1.6"/><path d="M5 8.2 7.1 10.3 11 5.8" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/>',
  }[sev];
  return `<svg class="glyph" viewBox="0 0 16 16" aria-hidden="true">${p}</svg>`;
}
const sevTag = sev => `<span class="sev sev-${sev}">${glyph(sev)}<b>${SEV_LABEL[sev]}</b></span>`;
const zname = id => { const z = S.zones && S.zones.zones.find(z => z.id === id); return z ? z.name : ''; };
const parseTime = v => {
  const m = /^\s*(\d{1,2}):(\d{2})\s*$/.exec(v || '');
  if (!m) return null;
  const h = +m[1], mi = +m[2];
  return h < 24 && mi < 60 ? h * 60 + mi : null;
};

let toastTimer = 0;
function toast(msg, ms = 4800) {
  const el = document.createElement('div');
  el.className = 'toast';
  el.textContent = msg;
  $('#toast').appendChild(el);
  setTimeout(() => el.remove(), ms);
}

const tipEl = $('#tip');
function tip(html, e) {
  tipEl.innerHTML = html;
  tipEl.classList.add('on');
  const w = tipEl.offsetWidth, h = tipEl.offsetHeight;
  let x = e.clientX + 14, y = e.clientY + 16;
  if (x + w > innerWidth - 8) x = e.clientX - w - 14;
  if (y + h > innerHeight - 8) y = e.clientY - h - 14;
  tipEl.style.left = Math.max(6, x) + 'px';
  tipEl.style.top = Math.max(6, y) + 'px';
}
const untip = () => tipEl.classList.remove('on');

/* ------------------------------------------------------------- playback */
function setPlaying(v) { S.playing = v; renderControls(); }
async function play() {
  if (S.state && S.state.done) await resetDay();
  setPlaying(true);
  loop();
}
function pause() { setPlaying(false); }
function net(msg) {
  const el = $('#net');
  if (!el) return;
  el.hidden = !msg;
  if (msg) el.textContent = msg;
}
async function loop() {
  if (S.looping) return;
  S.looping = true;
  let fails = 0;
  try {
    while (S.playing && S.state && !S.state.done) {
      const sp = SPEEDS[S.speed];
      try {
        await doStep({ n: sp.n });
        if (fails) { fails = 0; net(null); }
      } catch (e) {
        if (++fails > 8) throw e;
        const wait = Math.min(8000, 600 * 2 ** fails);
        net(`Connection problem (${e.message}). Retrying in ${Math.round(wait / 1000)} s…`);
        await sleep(wait);
        continue;
      }
      await sleep(sp.ms);
    }
  } catch (e) {
    toast('Playback stopped: ' + e.message);
    S.playing = false;
  } finally {
    S.looping = false;
    if (S.state && S.state.done) { S.playing = false; fetchSummary(true); }
    renderControls();
  }
}
async function doStep(body) {
  const res = await api('/api/step', { method: 'POST', body });
  if (S.epoch && res.state.epoch !== S.epoch) { await resync(res.state); return; }   // server restarted or session was reset elsewhere
  applyTicks(res.ticks, res.state);
  renderAll();
}
async function resync(state) {
  S.state = state; S.epoch = state.epoch;
  const [al, lg, tl] = await Promise.all([api('/api/alerts?limit=2000'), api('/api/logs?limit=2000'), api('/api/telemetry?max_points=1500')]);
  S.alerts = al.alerts; S.logs = lg.logs; S.tel = tl.telemetry; S.entities = []; S.chat = []; S.summaryKey = '';
  S.fx = { rows: [], total: 0, entity: null, entityLabel: '', loaded: false };
  M.snap = true;
  renderAll(true); fetchSummary(true);
}
function applyTicks(ticks, state, quiet) {
  const fresh = [];
  for (const t of ticks) {
    if (t.tel) S.tel.push(t.tel);
    for (const l of t.logs) S.logs.push(l);
    for (const a of t.alerts) { S.alerts.push(a); fresh.push(a); }
  }
  S.state = state;
  if (quiet) return fresh;
  for (const a of fresh) {
    S.newIds.add(a.id);
    setTimeout(() => { S.newIds.delete(a.id); }, 2000);
    pulseZone(a.zone, a.severity);
  }
  if (S.sound) { if (fresh.some(a => a.severity === 'critical')) beep(2); else if (fresh.some(a => a.severity === 'high')) beep(1); }
  const worst = fresh.reduce((w, a) => (RANK[a.severity] > RANK[w.severity] ? a : w), fresh[0] || { severity: 'info' });
  if (fresh.length && RANK[worst.severity] >= RANK.high) $('#live').textContent = `${SEV_LABEL[worst.severity]} alert at ${worst.time}: ${worst.message}`;
  if (S.pauseCrit && fresh.some(a => a.severity === 'critical')) {
    pause();
    const c = fresh.find(a => a.severity === 'critical');
    toast(`Paused on a critical alert: ${c.message}`, 7000);
    S.selAlert = c.id;
    go('alerts');
  }
  return fresh;
}
async function resetDay() {
  pause();
  const st = await api('/api/reset', { method: 'POST' });
  S.state = st; S.epoch = st.epoch; M.snap = true; S.alerts = []; S.logs = []; S.tel = []; S.entities = []; S.chat = [];
  S.selAlert = null; S.fx = { rows: [], total: 0, entity: null, entityLabel: '', loaded: false }; S.summaryKey = '';
  $('#summary').textContent = 'Press play to start the patrol. The summary writes itself as the drone reports in.';
  $('#summaryMeta').textContent = '';
  renderAll(true);
}
async function seek(minute) {
  pause();
  const wasBefore = minute < (S.state.minute ?? -1);
  if (wasBefore) await resetDayQuiet();
  const res = await api('/api/step', { method: 'POST', body: { n: 1, until: fmt(minute) } });
  applyTicks(res.ticks, res.state, true);
  M.snap = true;
  renderAll(true);
  fetchSummary(true);
  toast(`Showing the day up to ${S.state.time}`, 2200);
}
async function resetDayQuiet() {
  const st = await api('/api/reset', { method: 'POST' });
  S.state = st; S.epoch = st.epoch; S.alerts = []; S.logs = []; S.tel = []; S.entities = []; S.summaryKey = '';
}

/* --------------------------------------------------------------- render */
let rafQueued = false;
function renderAll(force) {
  if (force) { renderNow(true); return; }
  if (rafQueued) return;
  rafQueued = true;
  requestAnimationFrame(() => { rafQueued = false; renderNow(false); });
}
function renderNow(force) {
  const v = S.view;
  renderControls();
  renderHeader();
  renderTabBadges();
  if (v === 'overview') { renderKpis(); renderStrip(); renderOverviewLists(); }
  if (v === 'overview' || v === 'zones') renderPlan();
  syncMotion(force);
  if (v === 'drone') renderDrone();
  if (v === 'video') renderVideoSide();
  if (v === 'zones') renderZones();
  renderActivePanel(force);
  updateWaits();
  maybeSummary();
  if (!S.iTimeDirty && S.state && S.state.minute >= 0) $('#iTime').value = fmt(S.state.minute);
}

function renderControls() {
  const done = S.state && S.state.done;
  $('#play').innerHTML = S.playing
    ? '<svg viewBox="0 0 14 14" aria-hidden="true"><path d="M3 2h3v10H3zM8 2h3v10H8z" fill="currentColor"/></svg>Pause'
    : `<svg viewBox="0 0 14 14" aria-hidden="true"><path d="M3 1.8 12 7 3 12.2z" fill="currentColor"/></svg>${done ? 'Replay' : (S.state && S.state.pos > 0 ? 'Resume' : 'Play')}`;
  $$('#speed button').forEach(b => b.setAttribute('aria-pressed', String(+b.dataset.speed === S.speed)));
  $('#skip').disabled = !!done;
}

function setHtml(el, html) {
  if (!el || el._h === html) return;
  el._h = html;
  el.innerHTML = html;
}
const DRONE_STATUS = { docked: 'Docked', airborne: 'Flying', hovering: 'Hovering', returning: 'Returning', tracking: 'Tracking a target' };

function renderHeader() {
  const st = S.state;
  if (!st) return;
  $('#site').textContent = st.site;
  $('#clock').textContent = st.time;
  $('#period').textContent = `${new Date(st.date + 'T12:00:00').toLocaleDateString('en-GB', { weekday: 'long', day: 'numeric', month: 'long' })}, ${st.period ? PERIOD[st.period].toLowerCase() : 'waiting for the first patrol'}`;
  document.body.dataset.threat = st.threat;
  const t = $('#threat');
  t.dataset.level = st.threat;
  const g = st.threat === 'clear' ? 'clear' : st.threat === 'watch' ? 'warning' : st.threat === 'elevated' ? 'high' : 'critical';
  const colour = { clear: 'var(--c-good)', warning: 'var(--c-warning)', high: 'var(--c-high)', critical: 'var(--c-critical)' }[g];
  setHtml(t, `<span style="color:${colour};display:inline-flex">${glyph(g)}</span><span class="t">${THREAT[st.threat]}</span>`);
  t.setAttribute('aria-label', `Threat level: ${THREAT[st.threat]}`);
  // drone status card at the foot of the sidebar
  const d = st.drone, ss = $('#sideStat');
  const live = !!d && d.status !== 'docked';
  ss.dataset.s = live ? 'live' : 'idle';
  setHtml(ss, `<i></i><span><b>Drone ${d ? (DRONE_STATUS[d.status] || d.status).toLowerCase() : 'docked'}</b>${d ? `Battery ${Math.round(d.battery)}%${d.zone_name ? ' · ' + esc(d.zone_name) : ''}` : 'Waiting for the first patrol'}</span>`);
}

function renderTabBadges() {
  const open = S.alerts.filter(a => !a.acked);
  const n = $('#n-alerts');
  n.textContent = open.length || '';
  if (open.some(a => a.severity === 'critical')) { n.dataset.crit = ''; delete n.dataset.hot; }
  else { delete n.dataset.crit; if (open.some(a => a.severity === 'high')) n.dataset.hot = ''; else delete n.dataset.hot; }
  $('#n-log').textContent = S.logs.length || '';
  $('#n-objects').textContent = S.state && S.state.entities ? S.state.entities : '';
}

/* -------- overview: KPI tiles and short lists -------- */
function renderKpis() {
  const st = S.state;
  if (!st) return;
  const c = st.counts, a = st.alerts, op = st.open_alerts, d = st.drone;
  const tot = a.critical + a.high + a.warning + a.info;
  const openN = op.critical + op.high + op.warning + op.info;
  const bat = d ? Math.round(d.battery) : 100;
  const cls = bat <= 15 ? 'crit' : bat <= 25 ? 'warn' : '';
  const bar = tot ? ['critical', 'high', 'warning', 'info'].filter(k => a[k]).map(k => `<i class="${k}" style="flex:${a[k]}"></i>`).join('') : '';
  setHtml($('#kpis'),
    `<div class="kpi"><div class="v num">${c.frames}</div><div class="l">Frames indexed</div><div class="s">${c.detections} detections found</div></div>` +
    `<div class="kpi"><div class="v num">${st.entities}</div><div class="l">Objects tracked</div><div class="s">${st.present.length} on site now</div></div>` +
    `<div class="kpi"><div class="v num">${tot}</div><div class="l">Alerts raised${a.critical ? `, ${a.critical} critical` : ''}</div><div class="s">${openN ? `${openN} not acknowledged` : 'None waiting'}</div><div class="bar" role="img" aria-label="Alerts by severity: ${a.critical} critical, ${a.high} high, ${a.warning} warning, ${a.info} info">${bar}</div></div>` +
    `<div class="kpi"><div class="v num">${st.flights}</div><div class="l">${st.flights === 1 ? 'Patrol' : 'Patrols'} flown</div><div class="s">${d ? (DRONE_STATUS[d.status] || d.status) : 'Docked'} now</div></div>` +
    `<div class="kpi"><div class="v num">${bat}<small>%</small></div><div class="l">Drone battery</div><div class="s">${bat <= 15 ? 'Critical, return to dock' : bat <= 25 ? 'Low' : 'Healthy'}</div><div class="gauge"><i class="${cls}" style="width:${bat}%"></i></div></div>`);
}

function kindIcon(kind, rank) {
  const col = rank >= 1 ? `var(--c-${SEV[rank]})` : 'currentColor';
  const p = { person: '<circle cx="7" cy="7" r="3.6"/>', vehicle: '<rect x="1.5" y="3.6" width="11" height="6.8" rx="1.8"/>', animal: '<path d="M7 1.5l5.5 5.5L7 12.5 1.5 7z"/>' }[kind] || '<path d="M7 1.6l6 10.4H1z"/>';
  return `<svg class="ic" viewBox="0 0 14 14" aria-hidden="true" fill="${col}" style="color:${col}">${p}</svg>`;
}
function presentHtml(limit) {
  const st = S.state;
  const rows = st.present.slice().sort((a, b) => b.alert_rank - a.alert_rank || b.last_seen - a.last_seen).slice(0, limit || 99);
  if (!rows.length) return `<p class="empty" style="padding:6px 0">${st.minute < 0 ? 'Nothing yet. Objects appear here as the drone sees them.' : 'No one and nothing in view for the last 10 minutes.'}</p>`;
  return `<ul class="mini">${rows.map(e => `<li class="obj" data-ent="${esc(e.id)}" data-label="${esc(e.label)}" tabindex="0">${kindIcon(e.kind, e.alert_rank)}<span class="mt">${esc(e.label)}</span><span class="ms">${esc(e.zone_name || 'Outside the zones')}, seen ${e.time}</span>${e.alert_rank >= 1 ? sevTag(SEV[e.alert_rank]) : ''}</li>`).join('')}</ul>`;
}
function logHtml(limit) {
  const rows = S.logs.slice().sort((a, b) => b.minute - a.minute || b.id - a.id).slice(0, limit);
  if (!rows.length) return '<p class="empty" style="padding:6px 0">The log fills as objects are first seen, enter or leave the property, or do something notable.</p>';
  return `<ul class="mini">${rows.map(l => `<li data-frame="${l.frame_id || ''}" tabindex="0"><time class="num">${fmt(l.minute)}</time><span class="mt">${esc(l.text)}</span></li>`).join('')}</ul>`;
}
function renderOverviewLists() {
  const al = S.alerts.slice().sort((a, b) => b.minute - a.minute || b.id - a.id).slice(0, 5);
  setHtml($('#ovAlerts'), al.length
    ? `<ul class="mini">${al.map(a => `<li data-alert="${a.id}" tabindex="0"><time class="num">${fmt(a.minute)}</time><span class="mt">${esc(a.message)}</span><span class="ms">${sevTag(a.severity)}${a.zone_name || zname(a.zone) ? ', ' + esc(a.zone_name || zname(a.zone)) : ''}</span></li>`).join('')}</ul>`
    : '<p class="empty" style="padding:6px 0">No alerts yet. They appear the moment the drone sees something that needs attention.</p>');
  setHtml($('#ovPresent'), presentHtml(6));
  setHtml($('#ovLog'), logHtml(6));
}
function renderVideoSide() {
  const st = S.state;
  $('#vidCount').textContent = st.minute >= 0 ? `${st.present.length} in the last 10 min` : '';
  setHtml($('#vidPresent'), presentHtml(12));
  setHtml($('#vidLog'), logHtml(7));
}

/* -------- zones page: per-zone activity -------- */
function renderZones() {
  const z = S.zones, st = S.state;
  if (!z || !st) return;
  setHtml($('#zoneList'), z.zones.map(zn => {
    const now = st.present.filter(p => p.zone === zn.id).length;
    const al = S.alerts.filter(a => a.zone === zn.id).length;
    const tag = zn.restricted ? '<span class="tag restricted">Restricted</span>' : zn.boundary ? '<span class="tag">Boundary</span>' : '<span class="tag">Open</span>';
    return `<div class="zrow"><div><b>${esc(zn.name)}</b> ${tag}</div><div class="zn"><b>${now}</b>on site now</div><div class="zn"><b>${al}</b>${al === 1 ? 'alert' : 'alerts'}</div></div>`;
  }).join(''));
}

/* -------- 24h strip -------- */
const STRIP = { padL: 16, padR: 16 };
function flights() {
  const out = []; let cur = null;
  for (const t of S.tel) {
    if (t.status !== 'docked') { if (!cur) cur = { a: t.minute, b: t.minute }; cur.b = t.minute; }
    else if (cur) { cur.b = t.minute; out.push(cur); cur = null; }
  }
  if (cur) out.push(cur);
  return out;
}
function renderStrip() {
  const el = $('#strip');
  const W = el.clientWidth || 900, H = 138;
  const { padL, padR } = STRIP;
  const x = m => padL + (W - padL - padR) * m / 1440;
  const now = S.state ? Math.max(S.state.minute, 0) : 0;
  const started = S.state && S.state.minute >= 0;
  const done = S.state && S.state.done;
  const bands = [[0, 300, 'night', 'Night'], [300, 420, 'after', 'After hours'], [420, 1140, 'day', 'Business hours'], [1140, 1320, 'after', 'After hours'], [1320, 1440, 'night', 'Night']];
  let h = '';
  for (const [a, b, k, name] of bands) {
    h += `<rect class="b-${k}" x="${x(a)}" y="22" width="${x(b) - x(a)}" height="98"/>`;
    const w = x(b) - x(a);
    if (w > 70 || (w > 46 && name === 'Night')) h += `<text class="s-label" x="${x(a) + 6}" y="117">${name}</text>`;
  }
  const hours = W < 560 ? [0, 6, 12, 18, 24] : [0, 3, 6, 9, 12, 15, 18, 21, 24];
  for (let i = 0; i <= 24; i++) h += `<line class="s-hour" x1="${x(i * 60)}" x2="${x(i * 60)}" y1="${i % 3 === 0 ? 18 : 22}" y2="120" opacity="${i % 3 === 0 ? 0.9 : 0.45}"/>`;
  for (const hh of hours) h += `<text class="s-label" x="${x(hh * 60)}" y="12" text-anchor="${hh === 0 ? 'start' : hh === 24 ? 'end' : 'middle'}">${pad2(hh % 24 === 0 && hh ? 0 : hh)}:00</text>`;
  for (const f of flights()) h += `<rect class="s-flight" x="${x(f.a)}" y="100" width="${Math.max(3, x(f.b) - x(f.a))}" height="5" rx="2"/>`;
  const heights = { info: 9, warning: 18, high: 30, critical: 44 };
  const base = 96;
  const list = S.alerts.slice().sort((a, b) => RANK[a.severity] - RANK[b.severity] || a.minute - b.minute);
  for (const a of list) {
    const tx = x(a.minute), ht = heights[a.severity];
    h += `<g class="tick ${S.selAlert === a.id ? 'is-selected' : ''}" data-id="${a.id}" tabindex="-1">` +
      `<line x1="${tx}" x2="${tx}" y1="${base}" y2="${base - ht}" stroke="var(--c-${a.severity})" stroke-width="2.2" stroke-linecap="round"/>` +
      `<circle cx="${tx}" cy="${base - ht}" r="3.4" fill="var(--c-${a.severity})" stroke="var(--panel)" stroke-width="1.5"/>` +
      `<rect class="tick-hit" x="${tx - 6}" y="${base - ht - 8}" width="12" height="${ht + 10}"/></g>`;
  }
  STRIP.x = x;
  if (started) {
    const px = x(M.ph == null ? now : M.ph);
    if (!done) h += `<rect class="s-future" id="phFut" x="0" y="20" width="${W}" height="102" transform="translate(${px} 0)"/>`;
    h += `<g id="ph" transform="translate(${px} 0)"><line class="s-play" x1="0" x2="0" y1="18" y2="122"/><path d="M-5 18h10l-5 7z" fill="var(--ink)"/></g>`;
  }
  el.setAttribute('viewBox', `0 0 ${W} ${H}`);
  el.innerHTML = h;
  const nAl = S.alerts.length, nCr = S.alerts.filter(a => a.severity === 'critical').length;
  el.setAttribute('aria-label', `Timeline of the day. ${started ? `Showing up to ${S.state.time}.` : 'Not started.'} ${nAl} alerts so far, ${nCr} critical. Full list in the Alerts tab.`);
}
function stripMinute(e) {
  const r = $('#strip').getBoundingClientRect();
  const { padL, padR } = STRIP;
  return Math.max(0, Math.min(1439, Math.round((e.clientX - r.left - padL) / (r.width - padL - padR) * 1440)));
}

/* -------- site plan -------- */
const mx = X => X + 92, my = Y => 68 - Y;
function shape(kind, cx, cy, fill) {
  const f = `fill="${fill}"`;
  if (kind === 'person') return `<circle class="ent" cx="${cx}" cy="${cy}" r="2.4" ${f}/>`;
  if (kind === 'vehicle') return `<rect class="ent" x="${cx - 3}" y="${cy - 1.8}" width="6" height="3.6" rx="0.9" ${f}/>`;
  if (kind === 'animal') return `<path class="ent" d="M${cx} ${cy - 2.7}l2.6 2.7-2.6 2.7-2.6-2.7z" ${f}/>`;
  return `<path class="ent" d="M${cx} ${cy - 2.9}l3 5.4h-6z" ${f}/>`;
}
function renderPlan() {
  const z = S.zones, st = S.state;
  if (!z || !st) return;
  const recent = new Map();
  for (const a of S.alerts) {
    if (a.zone && a.category !== 'drone' && st.minute - a.minute <= 3) {
      const r = RANK[a.severity];
      if (!recent.has(a.zone) || recent.get(a.zone) < r) recent.set(a.zone, r);
    }
  }
  const [gx0, gx1, gy0, gy1] = z.geofence;
  let h = `<rect class="geofence" x="${mx(gx0)}" y="${my(gy1)}" width="${gx1 - gx0}" height="${gy1 - gy0}"/>`;
  for (const zn of z.zones) {
    const r = recent.get(zn.id);
    const style = r !== undefined ? `style="stroke:var(--c-${SEV[r]})"` : '';
    h += `<rect class="z${zn.restricted ? ' restricted' : ''}${r !== undefined ? ' alerting' : ''}" ${style} x="${mx(zn.x - zn.w / 2)}" y="${my(zn.y + zn.h / 2)}" width="${zn.w}" height="${zn.h}" rx="0.6"/>`;
    const ly = zn.id === 'main_building' ? my(zn.y - zn.h / 2) - 1.8 : zn.id === 'dock_station' ? my(zn.y - zn.h / 2) + 4.2 : my(zn.y + zn.h / 2) + 4.1;
    h += `<text class="z-label" x="${mx(zn.x - zn.w / 2) + 1.6}" y="${ly}">${esc(zn.name)}</text>`;
  }
  // north arrow and scale bar
  h += `<g class="north"><path d="M176 14 178.6 21H176z M176 14 173.4 21H176z" fill="var(--ink2)" opacity="0.9"/><text class="scale-t" x="176" y="26" text-anchor="middle">N</text></g>`;
  h += `<g class="scale"><line x1="8" x2="28" y1="128" y2="128"/><line x1="8" x2="8" y1="126" y2="130"/><line x1="28" x2="28" y1="126" y2="130"/><text class="scale-t" x="18" y="124.5" text-anchor="middle">20 m</text></g>`;
  $('#planBody').innerHTML = h;
  const nPres = st.present.length;
  const sub = st.minute >= 0 ? `${nPres} object${nPres === 1 ? '' : 's'} in view in the last 10 min` : '';
  $('#planSub').textContent = sub; $('#planSub2').textContent = sub;
}
function shortLabel(s) { s = String(s); return s.length > 19 ? s.slice(0, 18) + '…' : s; }
function pulseZone(zid, sev) {
  if (!zid || !S.zones || matchMedia('(prefers-reduced-motion: reduce)').matches) return;
  const zn = S.zones.zones.find(q => q.id === zid);
  const layer = $('#pulses');
  if (!zn || !layer) return;
  const r = document.createElementNS('http://www.w3.org/2000/svg', 'rect');
  r.setAttribute('class', 'pulse');
  r.setAttribute('x', mx(zn.x - zn.w / 2) - 1); r.setAttribute('y', my(zn.y + zn.h / 2) - 1);
  r.setAttribute('width', zn.w + 2); r.setAttribute('height', zn.h + 2); r.setAttribute('rx', 1.2);
  r.style.stroke = `var(--c-${sev})`;
  layer.appendChild(r);
  setTimeout(() => r.remove(), 1400);
}

/* -------- drone vitals + charts -------- */
function gaugeCls(v, warn, crit, low = true) { return low ? (v <= crit ? 'crit' : v <= warn ? 'warn' : '') : (v >= crit ? 'crit' : v >= warn ? 'warn' : ''); }
function renderDrone() {
  const st = S.state, d = st && st.drone;
  const g = (pct, cls) => `<span class="gauge"><i class="${cls}" style="width:${Math.max(2, Math.min(100, pct))}%"></i></span>`;
  const cells = d ? [
    ['Status', DRONE_STATUS[d.status] || d.status, ''], ['Over', d.zone_name || 'Outside the site', ''],
    ['Altitude', `${Math.round(d.alt)}<small>m</small>`, d.alt > 0 ? g(d.alt / 80 * 100, d.alt > 60 ? 'crit' : '') : ''],
    ['Speed', `${d.speed.toFixed(1)}<small>m/s</small>`, ''],
    ['Battery', `${Math.round(d.battery)}<small>%</small>`, g(d.battery, gaugeCls(d.battery, 25, 15))],
    ['GPS', `${d.sats}<small>satellites</small>`, g(d.sats / 16 * 100, gaugeCls(d.sats, 8, 5))],
    ['Link', `${Math.round(d.link)}<small>%</small>`, g(d.link, gaugeCls(d.link, 40, 15))],
    ['Wind', `${d.wind.toFixed(1)}<small>m/s</small>`, g(d.wind / 20 * 100, d.wind > 12 ? 'warn' : '')],
  ] : [['Status', 'Docked', ''], ['Over', 'Drone dock', ''], ['Altitude', '0<small>m</small>', ''], ['Speed', '0<small>m/s</small>', ''],
    ['Battery', '100<small>%</small>', g(100, '')], ['GPS', 'Not reporting', ''], ['Link', 'Not reporting', ''], ['Wind', 'Not reporting', '']];
  setHtml($('#readout'), cells.map(([k, v, gg]) => `<div class="vital"><dt>${k}</dt><dd>${v}${gg}</dd></div>`).join(''));
  $('#droneSub').textContent = d ? `Last report at ${fmt(d.minute)}.` : '';
  renderCharts();
}
const CH = { H: 180, pl: 34, pr: 12, pt: 10, pb: 22 };
const CHARTS = {
  battery: { key: 'battery', step: 25, max: 100, unit: '%', thr: [[25, 'warning'], [15, 'critical']], label: 'Battery' },
  alt: { key: 'alt', step: 20, max: 80, unit: ' m', thr: [[60, 'warning']], label: 'Altitude' },
  link: { key: 'link', step: 25, max: 100, unit: '%', thr: [[40, 'warning'], [15, 'critical']], label: 'Link strength' },
  wind: { key: 'wind', step: 5, max: 20, unit: ' m/s', thr: [[12, 'warning']], label: 'Wind' },
};
function chartTop(c) {
  const dm = S.tel.reduce((m, t) => Math.max(m, t[c.key] || 0), 0);
  return dm > c.max ? Math.ceil(dm / c.step) * c.step : c.max;
}
function renderCharts() {
  for (const [id, c] of Object.entries(CHARTS)) {
    const el = $('#ch-' + id);
    if (!el) continue;
    const W = el.clientWidth || 480, { H, pl, pr, pt, pb } = CH, top = chartTop(c);
    const x = m => pl + (W - pl - pr) * m / 1440, y = v => pt + (H - pt - pb) * (1 - v / top);
    let h = '';
    for (let v = 0; v <= top; v += c.step) h += `<line class="ax" x1="${pl}" x2="${W - pr}" y1="${y(v)}" y2="${y(v)}"/><text class="ax-t" x="${pl - 7}" y="${y(v) + 4}" text-anchor="end">${v}</text>`;
    [0, 6, 12, 18, 24].forEach(hh => { h += `<text class="ax-t" x="${x(hh * 60)}" y="${H - 4}" text-anchor="${hh === 0 ? 'start' : hh === 24 ? 'end' : 'middle'}">${pad2(hh)}:00</text>`; });
    for (const [v, sev] of c.thr) h += `<line class="thr" x1="${pl}" x2="${W - pr}" y1="${y(v)}" y2="${y(v)}" stroke="var(--c-${sev})"/>`;
    if (S.tel.length) {
      const pts = S.tel.map(t => `${x(t.minute).toFixed(1)} ${y(t[c.key] || 0).toFixed(1)}`);
      h += `<path class="ch-area" d="M${pts[0].split(' ')[0]} ${y(0)} L${pts.join('L')} L${x(S.tel[S.tel.length - 1].minute).toFixed(1)} ${y(0)}z"/><path class="ch-line" d="M${pts.join('L')}"/>`;
      const last = S.tel[S.tel.length - 1];
      h += `<circle cx="${x(last.minute)}" cy="${y(last[c.key] || 0)}" r="4" fill="var(--drone)" stroke="var(--panel)" stroke-width="2"/>`;
    }
    el.setAttribute('viewBox', `0 0 ${W} ${H}`);
    el.innerHTML = h;
    const now = S.tel.length ? `${Math.round(S.tel[S.tel.length - 1][c.key])}${c.unit.trim() === '%' ? ' percent' : c.unit}` : 'no data yet';
    el.setAttribute('aria-label', `${c.label} through the day, now ${now}`);
  }
}
function chartTip(el, e) {
  const c = CHARTS[el.dataset.chart];
  if (!c || !S.tel.length) return;
  const r = el.getBoundingClientRect();
  const m = (e.clientX - r.left - CH.pl) / (r.width - CH.pl - CH.pr) * 1440;
  let best = S.tel[0];
  for (const t of S.tel) if (Math.abs(t.minute - m) < Math.abs(best.minute - m)) best = t;
  tip(`<b>${fmt(best.minute)}</b> ${c.label.toLowerCase()} ${c.key === 'wind' ? best.wind.toFixed(1) : Math.round(best[c.key])}${c.unit}<br>${esc(best.status)}, ${Math.round(best.alt)} m, battery ${Math.round(best.battery)}%`, e);
}

/* --------------------------------------------------------------- router */
const VIEWS = { overview: 'Overview', video: 'Video analysis', drone: 'Drone health', log: 'Event logs', alerts: 'Security alerts', frames: 'Frame explorer',
  objects: 'Tracked objects', ask: 'Agent chat', zones: 'Zones & rules', lab: 'Scenario lab', eval: 'Model accuracy', settings: 'Settings' };
const SLOTS = { plan: '#planBox', cam: '#camBox' };   // shared widgets, moved into whichever page shows them
const viewFromHash = () => { const h = location.hash.replace(/^#\/?/, ''); return Object.prototype.hasOwnProperty.call(VIEWS, h) ? h : 'overview'; };
function go(v) {
  if (location.hash === '#/' + v) show(v); else location.hash = '#/' + v;
}
function show(v, first) {
  S.view = v;
  $$('.view').forEach(sec => { sec.hidden = sec.id !== 'v-' + v; });
  $$('.nav-item').forEach(a => { if (a.dataset.view === v) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current'); });
  for (const [slot, sel] of Object.entries(SLOTS)) {
    const host = $(`#v-${v} [data-slot="${slot}"]`);
    if (host) host.appendChild($(sel));
  }
  document.title = `${VIEWS[v]} · SkyWatch`;
  setMenu(false);
  if (!first) scrollTo(0, 0);
  if (S.state && S.zones) renderNow(true);
}
function setMenu(open) {
  $('#side').classList.toggle('is-open', open);
  $('#scrim').hidden = !open;
  $('#menu').setAttribute('aria-expanded', String(open));
}
function renderActivePanel(force) {
  const f = { alerts: renderAlerts, log: renderLog, frames: renderFrames, objects: renderObjects, ask: renderAsk, eval: renderEval }[S.view];
  if (f) f(force);
}
function focusAlert(id) {
  S.selAlert = id;
  go('alerts');
  requestAnimationFrame(() => { const el = $('#alert-' + id); if (el) el.scrollIntoView({ block: 'center', behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' }); });
}

/* -- alerts -- */
let alertsSig = '';
function renderAlerts(force) {
  const el = $('#p-alerts');
  const sig = [S.alerts.length, S.alerts.filter(a => a.acked).length, S.sev, S.openOnly, S.selAlert, S.newIds.size].join('|');
  if (!force && sig === alertsSig) return;
  alertsSig = sig;
  const counts = { all: S.alerts.length, info: 0, warning: 0, high: 0, critical: 0 };
  S.alerts.forEach(a => counts[a.severity]++);
  const list = S.alerts.filter(a => (S.sev === 'all' || a.severity === S.sev) && (!S.openOnly || !a.acked))
    .sort((a, b) => b.minute - a.minute || b.id - a.id);
  const chip = (k, label) => `<button class="chip" type="button" data-sev="${k}" aria-pressed="${S.sev === k}">${label} <span class="num">${counts[k]}</span></button>`;
  const keep = el.querySelector('.alerts') ? el.scrollTop : 0;
  el.innerHTML = `<div class="toolbar"><div class="chips" role="group" aria-label="Filter by severity">${chip('all', 'All')}${['critical', 'high', 'warning', 'info'].map(k => chip(k, SEV_LABEL[k])).join('')}</div>` +
    `<label class="check"><input type="checkbox" id="openOnly" ${S.openOnly ? 'checked' : ''}> Hide acknowledged</label></div>` +
    (list.length ? `<div class="alerts">${list.map(alertHtml).join('')}</div>` :
      `<p class="empty">${S.alerts.length ? 'No alerts match this filter.' : 'No alerts yet. When the drone sees something that needs attention it appears here the moment it is detected.'}</p>`);
  el.scrollTop = keep;
}
function alertHtml(a) {
  const zn = a.zone_name || zname(a.zone);
  return `<article class="alert lvl-${a.severity}${a.acked ? ' is-acked' : ''}${S.selAlert === a.id ? ' is-selected' : ''}${S.newIds.has(a.id) ? ' is-new' : ''}" id="alert-${a.id}" data-id="${a.id}">` +
    `<time class="a-time num">${fmt(a.minute)}</time><span class="a-node">${glyph(a.severity)}</span><div class="a-card">` +
    `<header>${sevTag(a.severity)}${zn ? `<span>${esc(zn)}</span>` : ''}<span>${esc(a.title)}</span><span>${esc(a.rule_id)}</span>` +
    (!a.acked && RANK[a.severity] >= RANK.high ? `<span class="wait" data-min="${a.minute}"></span>` : '') + `</header>` +
    `<p class="msg">${esc(a.message)}</p>` +
    (a.detail ? `<p class="detail">${esc(a.detail)}</p>` : '') +
    (a.recommendation ? `<p class="rec"><b>Suggested action:</b> ${esc(a.recommendation)}</p>` : '') +
    `<footer>${a.frame_id ? `<button class="linkbtn" type="button" data-act="frame" data-frame="${a.frame_id}">View frame</button>` : ''}` +
    `${a.acked ? '' : `<button class="linkbtn" type="button" data-act="ack" data-id="${a.id}">Acknowledge</button>`}</footer></div></article>`;
}

/* -- activity log -- */
let logSig = '';
function renderLog(force) {
  const el = $('#p-log');
  const sig = [S.logs.length, S.logKind, S.logQ].join('|');
  if (!force && sig === logSig) return;
  logSig = sig;
  const q = S.logQ.trim().toLowerCase();
  const rows = S.logs.filter(l => (S.logKind === 'all' || (S.logKind === 'other' ? !['person', 'vehicle'].includes(l.kind) : l.kind === S.logKind)) && (!q || l.text.toLowerCase().includes(q)))
    .sort((a, b) => b.minute - a.minute || b.id - a.id);
  const seg = (k, label) => `<button type="button" data-kind="${k}" aria-pressed="${S.logKind === k}">${label}</button>`;
  const hadFocus = document.activeElement && document.activeElement.id === 'logQ';
  el.innerHTML = `<div class="toolbar"><span class="seg" role="group" aria-label="Filter by object type">${seg('all', 'Everything')}${seg('person', 'People')}${seg('vehicle', 'Vehicles')}${seg('other', 'Other')}</span>` +
    `<input class="in" id="logQ" type="search" placeholder="Filter the log" value="${esc(S.logQ)}" style="max-width:240px" aria-label="Filter the log"></div>` +
    (rows.length ? `<ul class="logs">${rows.map(l => `<li data-frame="${l.frame_id || ''}" tabindex="0"><time class="num">${fmt(l.minute)}</time>${kindIcon(l.kind, -1).replace('class="ic"', 'class="k"')}<span>${esc(l.text)}</span></li>`).join('')}</ul>` :
      `<p class="empty">${S.logs.length ? 'Nothing in the log matches.' : 'The log fills as objects are first seen, enter or leave the property, or do something notable.'}</p>`);
  if (hadFocus) { const i = $('#logQ'); i.focus(); i.setSelectionRange(i.value.length, i.value.length); }
}

/* -- frame index -- */
const FX_EXAMPLES = [['show all truck events', { obj: 'truck' }], ['people', { obj: 'people' }], ['fire', { obj: 'fire' }], ['00:00 to 00:30', { start: '00:00', end: '00:30' }], ['hoodie', { obj: 'hoodie' }], ['ladder', { q: 'ladder' }]];
let fxBuilt = false;
function renderFrames(force) {
  const el = $('#p-frames');
  if (!fxBuilt) {
    fxBuilt = true;
    el.innerHTML = `<form class="form card" id="fxForm" autocomplete="off">` +
      `<div class="row"><div class="field" style="flex:2;min-width:180px"><label for="fxObj">Object</label><input class="in" id="fxObj" placeholder="truck, blue ford f150, person, fire"></div>` +
      `<div class="field" style="flex:2;min-width:160px"><label for="fxQ">Words in the description</label><input class="in" id="fxQ" placeholder="gate, ladder, unloading"></div>` +
      `<div class="field" style="width:88px"><label for="fxFrom">From</label><input class="in num" id="fxFrom" placeholder="00:00" maxlength="5"></div>` +
      `<div class="field" style="width:88px"><label for="fxTo">To</label><input class="in num" id="fxTo" placeholder="23:59" maxlength="5"></div></div>` +
      `<div class="row"><label class="check"><input type="checkbox" id="fxDet"> Only frames where something was detected</label>` +
      `<button class="btn primary" type="submit">Search index</button><button class="btn quiet" type="button" id="fxClear">Clear</button></div>` +
      `<div class="chips" id="fxEx" aria-label="Examples">${FX_EXAMPLES.map(([l], i) => `<button type="button" class="chip" data-ex="${i}">${esc(l)}</button>`).join('')}</div></form>` +
      `<div id="fxBanner"></div><div id="fxRes" aria-live="polite"></div>`;
    runFrameQuery(true);
  }
  renderFrameResults();
}
async function runFrameQuery(reset) {
  const p = new URLSearchParams();
  const v = id => ($(id) ? $(id).value.trim() : '');
  if (v('#fxObj')) p.set('obj', v('#fxObj'));
  if (v('#fxQ')) p.set('q', v('#fxQ'));
  const a = v('#fxFrom'), b = v('#fxTo');
  if (a) { if (parseTime(a) === null) return toast('From must be a time like 09:30'); p.set('start', a); }
  if (b) { if (parseTime(b) === null) return toast('To must be a time like 17:00'); p.set('end', b); }
  if ($('#fxDet') && $('#fxDet').checked) p.set('has_detections', 'true');
  if (S.fx.entity) p.set('entity_id', S.fx.entity);
  p.set('limit', '40'); p.set('offset', reset ? '0' : String(S.fx.rows.length));
  try {
    const r = await api('/api/frames?' + p.toString());
    S.fx.rows = reset ? r.frames : S.fx.rows.concat(r.frames);
    S.fx.total = r.total; S.fx.loaded = true; S.fx.error = '';
  } catch (e) { S.fx.error = e.message; S.fx.rows = []; S.fx.total = 0; }
  renderFrameResults();
}
function renderFrameResults() {
  const res = $('#fxRes'), ban = $('#fxBanner');
  if (!res) return;
  ban.innerHTML = S.fx.entity ? `<p class="sub" style="margin:10px 0 0">Frames showing ${esc(S.fx.entityLabel)}. <button class="linkbtn" type="button" id="fxUnent">Show all objects</button></p>` : '';
  if (S.fx.error) { res.innerHTML = `<p class="empty">${esc(S.fx.error)}</p>`; return; }
  if (!S.fx.loaded) { res.innerHTML = ''; return; }
  if (!S.fx.rows.length) { res.innerHTML = '<p class="empty">No frames match yet. Frames appear here as the drone reports them; widen the time range or clear a filter.</p>'; return; }
  res.innerHTML = `<p class="sub" style="margin:16px 0 8px">${S.fx.total} frame${S.fx.total === 1 ? '' : 's'} found${S.fx.total > S.fx.rows.length ? `, showing ${S.fx.rows.length}` : ''}</p>` +
    `<div class="tblwrap"><table class="tbl"><thead><tr><th>Time</th><th>Drone over</th><th>What the frame says and how it was indexed</th></tr></thead><tbody>` +
    S.fx.rows.map(f => `<tr class="click" data-frame="${f.id}" tabindex="0"><td class="t">${f.time}</td><td>${esc(f.zone_name || '')}</td><td>${esc(f.text)}<div class="dim">${f.summary === 'nothing notable' ? 'Nothing notable detected' : 'Indexed: ' + esc(f.summary)}</div></td></tr>`).join('') +
    `</tbody></table></div>` + (S.fx.total > S.fx.rows.length ? `<div class="pager"><button class="btn" type="button" id="fxMore">Show more</button></div>` : '');
}

/* -- objects -- */
async function fetchEntities() {
  try { S.entities = (await api('/api/entities')).entities; S.lastEntFetch = S.state ? S.state.counts.frames : 0; } catch (e) { /* keep old list */ }
}
let objSig = '';
async function renderObjects(force) {
  const frames = S.state ? S.state.counts.frames : 0;
  if (force || frames - S.lastEntFetch >= 8) await fetchEntities();
  if (S.view !== 'objects') return;
  const el = $('#p-objects');
  const sig = JSON.stringify(S.entities.map(e => [e.id, e.last_seen, e.sightings, e.status, e.entries, e.alert_rank]));
  if (!force && sig === objSig) return;
  objSig = sig;
  const flag = r => (r >= 0 ? `<span class="sev sev-${SEV[Math.max(r, 0)]}">${glyph(SEV[Math.max(r, 0)])}<b>${SEV_LABEL[SEV[Math.max(r, 0)]]}</b></span>` : '<span class="dim">None</span>');
  const status = { on_site: '<span class="status-on">On site</span>', off_site: 'Left the property', unknown: 'Not known' };
  el.innerHTML = S.entities.length ? `<div class="tblwrap"><table class="tbl"><thead><tr><th>Object</th><th>Status</th><th>First seen</th><th>Last seen</th><th>Seen</th><th>Entries</th><th>Highest alert</th></tr></thead><tbody>` +
    S.entities.map(e => `<tr class="click" data-ent="${e.id}" data-label="${esc(e.label)}" tabindex="0"><td><b>${esc(e.label)}</b><div class="dim">${esc(e.kind)}${e.role && e.role !== 'unknown' ? ', ' + esc(e.role) : ''}${e.plate ? ', plate ' + esc(e.plate) : ''}</div></td>` +
      `<td>${status[e.status] || ''}<div class="dim">${esc(e.zone_name || '')}</div></td><td class="t">${e.first_time}</td><td class="t">${e.last_time}</td><td class="num">${e.sightings}</td><td class="num">${e.entries}</td><td>${flag(e.alert_rank)}</td></tr>`).join('') + '</tbody></table></div>' :
    '<p class="empty">No objects yet. Each person, vehicle, animal or hazard gets one identity that is remembered for the whole day.</p>';
}

/* -- ask -- */
const ASK_SUGGEST = ['Summarize the day', 'What objects were in the video?', 'Show all truck events', 'What alerts were raised at midnight?', 'How many times did the blue Ford F150 enter?', 'Is the person in the dark hoodie still on site?', 'What is the drone battery?'];
let askBuilt = false;
function renderAsk() {
  const el = $('#p-ask');
  if (!askBuilt) {
    askBuilt = true;
    el.innerHTML = `<div class="chat" id="chat" aria-live="polite"></div><div class="askdock"><div class="chips" id="askSug">${ASK_SUGGEST.map((q, i) => `<button class="chip" type="button" data-q="${i}">${esc(q)}</button>`).join('')}</div>` +
      `<form class="askbar" id="askForm"><input class="in" id="askQ" maxlength="400" placeholder="Ask about vehicles, people, alerts, a place or a time" aria-label="Question"><button class="btn primary" type="submit">Ask</button></form></div>`;
  }
  const chat = $('#chat');
  chat.innerHTML = S.chat.length ? S.chat.map(m => m.q ? `<div class="msg-q">${esc(m.q)}</div>` : answerHtml(m)).join('') :
    '<p class="empty" style="padding:6px 0">Ask a question about what the drone has seen so far. Follow-ups work: try "when did it leave?" after asking about a vehicle.</p>';
}
function answerHtml(m) {
  const rows = (m.results || []).slice(0, 10).map(r => {
    const text = r.text || r.label || '';
    const time = r.time || (r.last_seen != null ? fmt(r.last_seen) : '');
    const attr = r.type === 'entity' ? `data-ent="${esc(r.id)}" data-label="${esc(r.label)}"` : `data-frame="${r.frame_id || ''}"`;
    return `<li ${attr} tabindex="0"><span class="num">${esc(time)}</span><span>${r.severity ? sevTag(r.severity) + ' ' : ''}${esc(text)}</span></li>`;
  }).join('');
  const more = (m.results || []).length > 10 ? `<div class="meta">${m.results.length - 10} more matching rows</div>` : '';
  return `<div class="msg-a"><p class="ans">${esc(m.answer)}</p>${rows ? `<ul class="src">${rows}</ul>${more}` : ''}<div class="meta">${esc(m.window && m.window !== 'whole day' ? 'Time scope: ' + m.window + '. ' : '')}Answered by ${m.engine === 'llm' ? 'Claude over the retrieved log' : 'the index'}.</div></div>`;
}
async function ask(q) {
  q = q.trim();
  if (!q) return;
  S.chat.push({ q });
  S.chat.push({ answer: 'Looking through the index…', results: [], pending: true });
  renderAsk();
  try {
    const r = await api('/api/ask', { method: 'POST', body: { question: q } });
    S.chat[S.chat.length - 1] = r;
  } catch (e) { S.chat[S.chat.length - 1] = { answer: 'Could not answer that: ' + e.message, results: [] }; }
  renderAsk();
  const c = $('#chat'); if (c && c.lastElementChild) c.lastElementChild.scrollIntoView({ block: 'nearest' });
}

/* -- rules -- */
function renderRules() {
  const el = $('#p-rules');
  if (!S.rules || el.dataset.built) return;
  el.dataset.built = '1';
  const t = S.rules.thresholds;
  el.innerHTML = `<p class="sub rulesnote">Severity depends on context. The same loitering is a warning at noon and high at midnight, and goes up one more level in a restricted area. ` +
    `Business hours are ${t.business_hours[0]} to ${t.business_hours[1]}. Loitering counts after ${t.loiter_minutes.business} min by day, ${t.loiter_minutes.after_hours} min after hours and ${t.loiter_minutes.night} min at night. ` +
    `One incident raises one alert; it is raised again only if it gets more serious or a new reason appears.</p>` +
    `<div style="overflow-x:auto"><table class="tbl rules"><thead><tr><th>Rule</th><th>Name</th><th>Severity</th><th>When it fires</th></tr></thead><tbody>` +
    S.rules.rules.map(r => `<tr><td>${esc(r.id)}</td><td>${esc(r.name)}</td><td>${SEV.includes(r.severity) ? sevTag(r.severity) : esc(r.severity)}</td><td class="dim">${esc(r.description)}</td></tr>`).join('') + '</tbody></table></div>';
}

/* -------------------------------------------------------- frame dialog */
async function openFrame(id) {
  if (!id) return;
  const dlg = $('#dlg');
  try {
    const f = await api('/api/frame/' + id);
    S.dlgFrame = f;
    $('#dlgT').textContent = `Frame at ${f.time}`;
    const det = f.detections.length ? `<table class="tbl"><thead><tr><th>Detected</th><th>Kind</th><th>Role</th><th>Doing</th><th>Details</th></tr></thead><tbody>` +
      f.detections.map(d => `<tr><td><b>${esc(d.label)}</b><div class="dim">${esc(d.entity_id || '')}</div></td><td>${esc(d.kind)}, ${esc(d.type)}</td><td>${esc(d.role)}</td><td>${esc((d.activities || []).join(', ') || '-')}</td><td class="dim">${esc([d.plate && 'plate ' + d.plate, ...(d.attrs || [])].filter(Boolean).join(', ') || '-')}</td></tr>`).join('') + '</tbody></table>' : '<p class="sub">Nothing notable was detected in this frame.</p>';
    $('#dlgB').innerHTML = `<p class="cap">${esc(f.text)}</p>` +
      `<p class="sub">Drone over ${esc(f.zone_name || 'unknown')} at ${f.alt != null ? Math.round(f.alt) + ' m' : 'unknown altitude'}. Indexed ${f.id} of the day.</p>` +
      `<h4>Detections in the index</h4>${det}` +
      `<h4>Alerts raised on this frame</h4>${f.alerts.length ? f.alerts.map(a => `<p style="margin:4px 0">${sevTag(a.severity)} ${esc(a.message)}<br><span class="sub">${esc(a.detail || '')}</span></p>`).join('') : '<p class="sub">None.</p>'}` +
      `<h4>Log entries</h4>${f.logs.length ? f.logs.map(l => `<p style="margin:3px 0">${esc(l.text)}</p>`).join('') : '<p class="sub">None.</p>'}`;
    $('#dPrev').disabled = !f.prev; $('#dNext').disabled = !f.next;
    if (!dlg.open) dlg.showModal();
  } catch (e) { toast('Could not open the frame: ' + e.message); }
}

/* ------------------------------------------------------------- summary */
function maybeSummary() {
  if (!S.state || S.state.minute < 0) return;
  const key = `${S.state.counts.alerts}:${Math.floor(S.state.counts.frames / 20)}`;
  if (key !== S.summaryKey) fetchSummary();
}
function fetchSummary(force) {
  if (!force && S.summaryTimer) return;
  clearTimeout(S.summaryTimer);
  S.summaryTimer = setTimeout(async () => {
    S.summaryTimer = null;
    if (!S.state || S.state.minute < 0) return;
    const key = `${S.state.counts.alerts}:${Math.floor(S.state.counts.frames / 20)}`;
    try {
      const r = await api('/api/summary');
      S.summaryKey = key;
      $('#summary').textContent = r.summary;
      $('#summaryMeta').textContent = `Written at ${r.time} by ${r.engine === 'llm' ? 'Claude, from the logged facts' : 'the rules engine, from the logged facts'}.`;
    } catch (e) { /* keep the last sentence */ }
  }, force ? 0 : 700);
}

/* -------------------------------------------------------------- inject */
const SCENES = [
  ['Climbing the rear fence', 'Person in dark hoodie at rear fence, carrying ladder. Person climbing rear fence.', 'rear fence'],
  ['Unattended bag at the gate', 'Unattended black backpack near main gate.', 'main gate'],
  ['Fire in the garage', 'Flames visible inside garage, smoke spreading.', 'garage'],
  ['Worker collapsed', 'Worker lying on the ground near the loading dock.', 'loading dock'],
  ['Unmarked truck at the gate', 'Unmarked white truck parked at main gate.', 'main gate'],
  ['Garage door left open', 'Garage door open at garage.', 'garage'],
];
const FAULTS = [['Battery 12%', { battery: 12 }], ['GPS lost', { sats: 3 }], ['Leaves geofence', { x: 120, y: 0 }], ['Weak link', { link: 8 }], ['Strong wind', { wind: 15 }], ['Flying too high', { alt: 75 }]];
function buildInject() {
  $('#sceneChips').innerHTML = SCENES.map(([l], i) => `<button class="chip" type="button" data-scene="${i}">${esc(l)}</button>`).join('');
  $('#faultChips').innerHTML = FAULTS.map(([l], i) => `<button class="chip" type="button" data-fault="${i}">${esc(l)}</button>`).join('');
  $('#iLoc').innerHTML = '<option value="">Keep current</option>' + S.zones.zones.filter(z => z.id !== 'dock_station').map(z => `<option value="${esc(z.name.toLowerCase())}">${esc(z.name)}</option>`).join('');
}
async function inject(body) {
  const msg = $('#injectMsg');
  const t = parseTime($('#iTime').value);
  if (t === null) { msg.textContent = 'Enter the time as HH:MM, for example 14:30.'; return; }
  if (S.state && !S.state.done && S.state.minute >= 0 && t > S.state.minute) { msg.textContent = `The patrol is at ${S.state.time}. Use a time up to then, or skip to the end first.`; return; }
  msg.textContent = 'Sending…';
  try {
    const r = await api('/api/ingest', { method: 'POST', body: { time: $('#iTime').value.trim(), ...body } });
    const fresh = applyTicks([r.tick], r.state);
    renderAll(true);
    const n = fresh.length;
    msg.textContent = n ? `${n} alert${n === 1 ? '' : 's'} raised.` : 'Logged. No alert was needed.';
    toast(n ? `${n} alert${n === 1 ? '' : 's'}: ${fresh[0].message}` : 'Frame logged, no alert needed.');
    if (n) go('alerts');
    fetchSummary(true);
  } catch (e) { msg.textContent = e.message; }
}

/* -------------------------------------------------------------- events */
function bind() {
  $('#play').addEventListener('click', () => (S.playing ? pause() : play()));
  $('#speed').addEventListener('click', e => { const b = e.target.closest('button'); if (b) { S.speed = +b.dataset.speed; renderControls(); } });
  $('#skip').addEventListener('click', async () => {
    pause();
    try { while (!S.state.done) { const r = await api('/api/step', { method: 'POST', body: { n: 400 } }); applyTicks(r.ticks, r.state, true); } } catch (e) { toast(e.message); }
    renderAll(true); fetchSummary(true);
  });
  $('#reset').addEventListener('click', async () => { await resetDay(); play(); });
  $('#pauseCrit').addEventListener('change', e => { S.pauseCrit = e.target.checked; store.set('skywatch.pausecrit', S.pauseCrit ? '1' : '0'); });
  $('#sound').addEventListener('change', e => { S.sound = e.target.checked; store.set('skywatch.sound', S.sound ? '1' : '0'); if (S.sound) beep(1); });
  $('#themeSeg').addEventListener('click', e => { const b = e.target.closest('[data-theme-set]'); if (b) applyTheme(b.dataset.themeSet); });
  addEventListener('hashchange', () => show(viewFromHash()));
  $('#menu').addEventListener('click', () => setMenu(!$('#side').classList.contains('is-open')));
  $('#scrim').addEventListener('click', () => setMenu(false));
  addEventListener('keydown', e => {
    if (e.key === 'Escape') setMenu(false);
    if (e.code === 'Space' && !/^(INPUT|TEXTAREA|SELECT|BUTTON|SUMMARY|A)$/.test(e.target.tagName) && !e.target.isContentEditable && !$('#dlg').open) { e.preventDefault(); S.playing ? pause() : play(); }
  });
  let rz = 0;
  addEventListener('resize', () => { clearTimeout(rz); rz = setTimeout(() => { if (S.view === 'overview') renderStrip(); if (S.view === 'drone') renderCharts(); }, 120); });

  // strip
  const strip = $('#strip');
  strip.addEventListener('click', e => {
    const tk = e.target.closest('.tick');
    if (tk) { focusAlert(+tk.dataset.id); return; }
    seek(stripMinute(e)).catch(err => toast(err.message));
  });
  strip.addEventListener('pointermove', e => {
    const tk = e.target.closest('.tick');
    if (tk) { const a = S.alerts.find(x => x.id === +tk.dataset.id); if (a) return tip(`<b>${sevTag(a.severity).replace(/<[^>]+>/g, '')} at ${fmt(a.minute)}</b><br>${esc(a.message)}`, e); }
    const m = stripMinute(e), past = S.state && m <= S.state.minute;
    tip(`${fmt(m)}${past ? '' : ' (not yet reviewed, click to jump here)'}`, e);
  });
  strip.addEventListener('pointerleave', untip);

  // drone charts
  $$('.chart').forEach(el => { el.addEventListener('pointermove', e => chartTip(el, e)); el.addEventListener('pointerleave', untip); });

  // plan
  $('#plan').addEventListener('click', e => { const g = e.target.closest('[data-ent]'); if (g) openEntityFrames(g.dataset.ent); });
  $('#plan').addEventListener('pointermove', e => {
    const g = e.target.closest('[data-ent]');
    if (!g) return untip();
    const en = S.state.present.find(p => p.id === g.dataset.ent);
    if (en) tip(`<b>${esc(en.label)}</b><br>${esc(en.zone_name || '')}, last seen ${en.time}`, e);
  });
  $('#plan').addEventListener('pointerleave', untip);

  // delegated panel clicks
  document.addEventListener('click', e => {
    const t = e.target;
    const al = t.closest('[data-alert]'); if (al) return focusAlert(+al.dataset.alert);
    const cm = t.closest('[data-cam]'); if (cm) { const k = cm.dataset.cam; S.cam[k] = !S.cam[k]; cm.setAttribute('aria-pressed', String(S.cam[k])); return; }
    const sn = t.closest('[data-scen]'); if (sn) return changeScenario(sn.dataset.scen).catch(err => toast(err.message));
    const sevb = t.closest('[data-sev]'); if (sevb) { S.sev = sevb.dataset.sev; return renderAlerts(true); }
    if (t.id === 'openOnly') { S.openOnly = t.checked; return renderAlerts(true); }
    const act = t.closest('[data-act]');
    if (act && act.dataset.act === 'frame') return openFrame(+act.dataset.frame);
    if (act && act.dataset.act === 'ack') return ackAlert(+act.dataset.id);
    const kb = t.closest('[data-kind]'); if (kb) { S.logKind = kb.dataset.kind; return renderLog(true); }
    const ex = t.closest('[data-ex]'); if (ex) return runExample(+ex.dataset.ex);
    if (t.id === 'fxClear') { ['#fxObj', '#fxQ', '#fxFrom', '#fxTo'].forEach(i => { $(i).value = ''; }); $('#fxDet').checked = false; S.fx.entity = null; return runFrameQuery(true); }
    if (t.id === 'fxMore') return runFrameQuery(false);
    if (t.id === 'fxUnent') { S.fx.entity = null; return runFrameQuery(true); }
    const ent = t.closest('tr[data-ent], li[data-ent]'); if (ent) return openEntityFrames(ent.dataset.ent, ent.dataset.label);
    const row = t.closest('[data-frame]'); if (row && row.dataset.frame && !row.matches('button')) return openFrame(+row.dataset.frame);
    const q = t.closest('[data-q]'); if (q) { return ask(ASK_SUGGEST[+q.dataset.q]); }
    const sc = t.closest('[data-scene]'); if (sc) { const s = SCENES[+sc.dataset.scene]; $('#iText').value = s[1]; $('#iLoc').value = s[2]; return; }
    const fl = t.closest('[data-fault]'); if (fl) { return inject({ telemetry: FAULTS[+fl.dataset.fault][1] }); }
  });
  document.addEventListener('keydown', e => {
    if ((e.key === 'Enter' || e.key === ' ') && e.target.matches('tr[data-frame], li[data-frame], tr[data-ent], li[data-ent]')) { e.preventDefault(); e.target.click(); }
  });
  document.addEventListener('input', e => { if (e.target.id === 'logQ') { S.logQ = e.target.value; renderLog(true); } if (e.target.id === 'iTime') S.iTimeDirty = true; });
  document.addEventListener('submit', e => {
    e.preventDefault();
    if (e.target.id === 'fxForm') runFrameQuery(true);
    if (e.target.id === 'askForm') { const i = $('#askQ'); const q = i.value; i.value = ''; ask(q); }
    if (e.target.id === 'injectForm') {
      const text = $('#iText').value.trim(), loc = $('#iLoc').value;
      if (!text && !loc) { $('#injectMsg').textContent = 'Describe what the camera sees, pick a scene, or choose a fault.'; return; }
      inject({ text: text || null, location: loc || null });
    }
  });

  // dialog
  $('#dClose').addEventListener('click', () => $('#dlg').close());
  $('#dPrev').addEventListener('click', () => S.dlgFrame && S.dlgFrame.prev && openFrame(S.dlgFrame.prev));
  $('#dNext').addEventListener('click', () => S.dlgFrame && S.dlgFrame.next && openFrame(S.dlgFrame.next));
  $('#dlg').addEventListener('click', e => { if (e.target === $('#dlg')) $('#dlg').close(); });
}
function runExample(i) {
  const [, p] = FX_EXAMPLES[i];
  $('#fxObj').value = p.obj || ''; $('#fxQ').value = p.q || ''; $('#fxFrom').value = p.start || ''; $('#fxTo').value = p.end || '';
  S.fx.entity = null;
  runFrameQuery(true);
}
function openEntityFrames(id, label) {
  const e = S.entities.find(x => x.id === id);
  S.fx.entity = id; S.fx.entityLabel = label || (e && e.label) || id;
  fxBuilt = false;
  go('frames');
}
async function ackAlert(id) {
  try { await api(`/api/alerts/${id}/ack`, { method: 'POST', body: { acked: true } }); const a = S.alerts.find(x => x.id === id); if (a) a.acked = true; renderAlerts(true); renderTabBadges(); } catch (e) { toast(e.message); }
}

/* --------------------------------------------------------------- theme */
function applyTheme(mode) {
  store.set('skywatch.theme', mode);
  document.documentElement.dataset.theme = mode;
  $$('#themeSeg button').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.themeSet === mode)));
  const mc = document.querySelector('meta[name="theme-color"]');
  if (mc) mc.content = mode === 'light' ? '#07121d' : '#07121d';
}

/* ------------------------------------------------- waiting badge, sound */
function updateWaits() {
  if (!S.state) return;
  $$('.wait').forEach(el => {
    const m = S.state.minute - (+el.dataset.min);
    el.textContent = m <= 0 ? 'just raised' : m < 60 ? `unacknowledged for ${m} min` : `unacknowledged for ${Math.floor(m / 60)} h ${m % 60} min`;
  });
}
let actx = null;
function beep(level) {
  try {
    actx = actx || new (window.AudioContext || window.webkitAudioContext)();
    if (actx.state === 'suspended') actx.resume();
    const t0 = actx.currentTime;
    (level >= 2 ? [880, 660, 880] : [660]).forEach((f, i) => {
      const o = actx.createOscillator(), g = actx.createGain();
      o.type = 'sine'; o.frequency.value = f;
      g.gain.setValueAtTime(0.0001, t0 + i * 0.16);
      g.gain.exponentialRampToValueAtTime(0.18, t0 + i * 0.16 + 0.02);
      g.gain.exponentialRampToValueAtTime(0.0001, t0 + i * 0.16 + 0.14);
      o.connect(g); g.connect(actx.destination); o.start(t0 + i * 0.16); o.stop(t0 + i * 0.16 + 0.15);
    });
  } catch (e) { /* audio blocked: silent */ }
}

/* -------------------------------------------------------------- accuracy tab */
async function renderEval() {
  const el = $('#p-eval');
  if (S.evalData) return;
  if (el.dataset.loading) return;
  el.dataset.loading = '1';
  el.innerHTML = '<p class="empty">Running the evaluation set…</p>';
  try {
    const r = await api('/api/eval');
    S.evalData = r;
    const pct = v => (v == null ? 'n/a' : Math.round(v * 100) + '%');
    const f = r.frames, a = r.alerts, fm = f.metrics, am = a.metrics;
    const fails = [...f.cases.filter(c => !c.ok).map(c => ({ what: c.text, why: [...c.missing.map(m => 'missed ' + m), ...c.extra.map(m => 'extra ' + m), ...c.wrong].join('; '), hard: c.tags.includes('known-hard') })),
      ...a.cases.filter(c => !c.ok).map(c => ({ what: c.name, why: [...c.missing.map(m => 'missing ' + m), ...c.extra.map(m => 'unexpected ' + m)].join('; '), hard: false }))];
    el.innerHTML = `<p class="sub" style="max-width:78ch;margin:0 0 14px">The detector and the alert rules are tested on ${fm.cases} hand-written captions and ${am.cases} small scenarios that were written separately from the simulator. ` +
      `Captions include paraphrases, negatives ("the parking lot is empty"), typos and several things in one frame. The failures below are shown, not hidden.</p>` +
      `<dl class="evalgrid"><div><dt>Caption cases passing</dt><dd>${fm.passed} of ${fm.cases}</dd></div><div><dt>Object precision</dt><dd>${pct(fm.precision)}</dd></div><div><dt>Object recall</dt><dd>${pct(fm.recall)}</dd></div>` +
      `<div><dt>Zone correct</dt><dd>${pct(fm.attribute_accuracy.zone)}</dd></div><div><dt>Role correct</dt><dd>${pct(fm.attribute_accuracy.role)}</dd></div><div><dt>Activity correct</dt><dd>${pct(fm.attribute_accuracy.activity)}</dd></div>` +
      `<div><dt>Alert scenarios passing</dt><dd>${am.passed} of ${am.cases}</dd></div><div><dt>Alert precision</dt><dd>${pct(am.precision)}</dd></div><div><dt>Alert recall</dt><dd>${pct(am.recall)}</dd></div>` +
      `<div><dt>Speed per caption</dt><dd>${fm.ms_per_caption.toFixed(2)} ms</dd></div></dl>` +
      `<h3 class="h3">Where it does well and where it does not</h3><table class="tbl"><thead><tr><th>Kind of caption</th><th>Passing</th></tr></thead><tbody>` +
      Object.entries(f.by_tag).map(([k, v]) => `<tr><td>${esc(k)}</td><td class="num">${v.passed} of ${v.total}</td></tr>`).join('') + '</tbody></table>' +
      `<h3 class="h3">Failures (${fails.length})</h3>` + (fails.length ? `<ul class="fails">${fails.map(x => `<li><b>${esc(x.what)}</b><br><span class="dim">${esc(x.why)}${x.hard ? ' (known limitation: needs real sentence parsing or a vision model)' : ''}</span></li>`).join('')}</ul>` : '<p class="empty">No failures.</p>') +
      `<p class="sub" style="max-width:78ch">Run it yourself with <code>python -m skywatch.evaluate</code>. The captions live in <code>skywatch/evalset.py</code>.</p>`;
  } catch (e) {
    el.innerHTML = `<p class="empty">Could not run the evaluation: ${esc(e.message)}</p>`;
  } finally { delete el.dataset.loading; }
}

/* ------------------------------------------------------------------ motion */
/* The server sends one position per simulated minute. Everything that moves is eased toward its
   latest target every animation frame (exponential smoothing), so motion stays continuous whatever
   the playback speed or network latency. Seeks and resets snap instead of gliding across the map. */
const REDUCED = matchMedia('(prefers-reduced-motion: reduce)').matches;
const NS = 'http://www.w3.org/2000/svg';
const M = { snap: true, last: 0, ph: null, phT: null,
  drone: { x: 0, y: 0, h: 0, alt: 0, fly: 0, tx: 0, ty: 0, th: 0, talt: 0, tfly: 0 },
  ents: new Map(), trail: [], camLast: 0, camDpr: 1 };
const ease = (dt, k) => (REDUCED ? 1 : 1 - Math.exp(-dt * k));
const angDiff = (a, b) => ((b - a + 540) % 360) - 180;
function svgEl(tag, attrs, parent) {
  const n = document.createElementNS(NS, tag);
  for (const k in attrs) n.setAttribute(k, attrs[k]);
  if (parent) parent.appendChild(n);
  return n;
}
function initMotion() {
  const plan = $('#plan');
  const dyn = svgEl('g', { id: 'dyn' }, plan);
  svgEl('polyline', { id: 'trailLine', class: 'trail', points: '' }, dyn);
  svgEl('g', { id: 'entLayer' }, dyn);
  const dg = svgEl('g', { id: 'droneG' }, dyn);
  svgEl('circle', { id: 'fov', class: 'fov', r: 10, cx: 0, cy: 0 }, dg);
  svgEl('circle', { id: 'halo', class: 'drone-halo', r: 5.6, cx: 0, cy: 0 }, dg);
  svgEl('path', { id: 'arrow', class: 'drone', d: 'M0 -3.8 2.8 3 0 1.7-2.8 3z' }, dg);
  svgEl('rect', { id: 'dockSq', class: 'drone', x: -2.2, y: -2.2, width: 4.4, height: 4.4, rx: 1 }, dg);
  requestAnimationFrame(frame);
}
function syncMotion(force) {
  const st = S.state, z = S.zones;
  if (!st || !z) return;
  const d = st.drone, D = M.drone;
  if (d) {
    D.tx = mx(d.x); D.ty = my(d.y); D.th = d.heading || 0; D.talt = d.alt || 0;
    D.tfly = d.status === 'docked' ? 0 : 1;
  } else {
    D.tx = mx(z.home[0]); D.ty = my(z.home[1]); D.tfly = 0; D.talt = 0;
  }
  if (force && st.minute < 0) { M.snap = true; }
  M.phT = Math.max(st.minute, 0);
  // objects: create, retarget, or mark as leaving
  const seen = new Set();
  for (const e of st.present) {
    seen.add(e.id);
    let o = M.ents.get(e.id);
    const tx = mx(e.x), ty = my(e.y);
    if (!o) {
      const g = svgEl('g', { 'data-ent': e.id, opacity: 0 }, $('#entLayer'));
      o = { g, x: tx, y: ty, tx, ty, op: 0, top: 1, key: '' };
      M.ents.set(e.id, o);
    }
    o.tx = tx; o.ty = ty; o.top = 1; o.e = e;
    const key = `${e.kind}|${e.alert_rank}|${e.label}`;
    if (o.key !== key) {
      o.key = key;
      const fill = e.alert_rank >= 1 ? `var(--c-${SEV[e.alert_rank]})` : 'var(--ink)';
      o.g.innerHTML = shape(e.kind, 0, 0, fill) + `<text class="ent-label" x="0" y="6.2" text-anchor="middle">${esc(shortLabel(e.label))}</text>`;
    }
  }
  for (const [id, o] of M.ents) if (!seen.has(id)) o.top = 0;
  if (M.snap) {
    for (const o of M.ents.values()) { o.x = o.tx; o.y = o.ty; o.op = o.top; }
  }
}
function frame(ts) {
  const dt = Math.min(0.1, (ts - (M.last || ts)) / 1000);
  M.last = ts;
  const D = M.drone;
  if (M.snap) {
    D.x = D.tx; D.y = D.ty; D.h = D.th; D.alt = D.talt; D.fly = D.tfly; M.trail = []; M.ph = M.phT; M.snap = false;
    for (const o of M.ents.values()) { o.x = o.tx; o.y = o.ty; o.op = o.top; }
  } else {
    const kp = ease(dt, 7);
    D.x += (D.tx - D.x) * kp; D.y += (D.ty - D.y) * kp;
    D.h += angDiff(D.h, D.th) * ease(dt, 9);
    D.alt += (D.talt - D.alt) * ease(dt, 4);
    D.fly += (D.tfly - D.fly) * ease(dt, 6);
    if (M.phT != null) M.ph = M.ph == null ? M.phT : M.ph + (M.phT - M.ph) * ease(dt, 8);
    for (const [id, o] of M.ents) {
      o.x += (o.tx - o.x) * ease(dt, 5); o.y += (o.ty - o.y) * ease(dt, 5);
      o.op += (o.top - o.op) * ease(dt, 6);
      if (!o.top && o.op < 0.03) { o.g.remove(); M.ents.delete(id); }
    }
  }
  const dg = $('#droneG');
  if (dg) {
    dg.setAttribute('transform', `translate(${D.x.toFixed(2)} ${D.y.toFixed(2)})`);
    const arrow = $('#arrow'), sq = $('#dockSq'), halo = $('#halo'), fov = $('#fov');
    arrow.setAttribute('transform', `rotate(${D.h.toFixed(1)})`);
    arrow.style.opacity = D.fly.toFixed(2); halo.style.opacity = (D.fly * 0.5).toFixed(2);
    sq.style.opacity = (1 - D.fly).toFixed(2);
    fov.setAttribute('r', Math.max(2, D.alt * 0.5).toFixed(1)); fov.style.opacity = (D.fly * 0.9).toFixed(2);
    // trail
    const tr = M.trail, last = tr[tr.length - 1];
    if (D.fly > 0.5 && (!last || Math.hypot(last[0] - D.x, last[1] - D.y) > 1.1)) { tr.push([D.x, D.y]); if (tr.length > 80) tr.shift(); }
    else if (D.fly < 0.5 && tr.length) tr.shift();
    $('#trailLine').setAttribute('points', tr.map(p => p[0].toFixed(1) + ',' + p[1].toFixed(1)).join(' '));
  }
  for (const o of M.ents.values()) {
    o.g.setAttribute('transform', `translate(${o.x.toFixed(2)} ${o.y.toFixed(2)})`);
    o.g.setAttribute('opacity', Math.max(0, Math.min(1, o.op)).toFixed(2));
  }
  if (STRIP.x && M.ph != null) {
    const ph = $('#ph'), fut = $('#phFut');
    const px = STRIP.x(M.ph).toFixed(1);
    if (ph) ph.setAttribute('transform', `translate(${px} 0)`);
    if (fut) fut.setAttribute('transform', `translate(${px} 0)`);
  }
  if (ts - M.camLast > 33) { M.camLast = ts; drawCam(ts); }
  requestAnimationFrame(frame);
}

/* ------------------------------------------------------------- live camera */
const CAM_RANK = ['#8fe3d6', '#8fe3d6', '#fbb315', '#f18a59', '#ff5a5c'];   // idx = alert_rank + 1
let scan = null;
function drawCam(ts) {
  const c = $('#cam');
  if (!c || !S.state || !S.zones) return;
  const w = c.clientWidth;
  if (!w) return;
  const h = Math.round(w * 0.58), dpr = Math.min(2, window.devicePixelRatio || 1);
  if (c.width !== Math.round(w * dpr) || c.height !== Math.round(h * dpr)) { c.width = Math.round(w * dpr); c.height = Math.round(h * dpr); c.style.height = h + 'px'; scan = null; }
  const g = c.getContext('2d');
  g.setTransform(dpr, 0, 0, dpr, 0, 0);
  const D = M.drone, st = S.state, flying = D.fly > 0.5;
  const night = st.period === 'night', dusk = st.period === 'after_hours';
  const vw = flying ? Math.max(38, Math.min(84, D.alt * 1.8)) : 34;
  const sc = w / vw;
  const sway = flying && !REDUCED ? [Math.sin(ts / 950) * 0.22, Math.cos(ts / 1130) * 0.18] : [0, 0];
  const cx = (D.x - 92) + sway[0], cy = (68 - D.y) + sway[1];
  const X = wx => w / 2 + (wx - cx) * sc, Y = wy => h / 2 - (wy - cy) * sc;
  // ground
  g.fillStyle = night ? '#07140d' : dusk ? '#1a2225' : '#232d31';
  g.fillRect(0, 0, w, h);
  const [gx0, gx1, gy0, gy1] = S.zones.geofence;
  g.save();
  g.beginPath(); g.rect(0, 0, w, h); g.clip();
  // faint ground texture: tarmac joints
  g.strokeStyle = night ? 'rgba(80,200,120,0.07)' : 'rgba(255,255,255,0.045)'; g.lineWidth = 1;
  const step = 8;
  g.beginPath();
  for (let gx = Math.ceil((cx - vw / 2) / step) * step; gx < cx + vw / 2; gx += step) { g.moveTo(X(gx), 0); g.lineTo(X(gx), h); }
  for (let gy = Math.ceil((cy - h / sc / 2) / step) * step; gy < cy + h / sc / 2; gy += step) { g.moveTo(0, Y(gy)); g.lineTo(w, Y(gy)); }
  g.stroke();
  for (const z of (S.cam.zones ? S.zones.zones : [])) {
    const x0 = X(z.x - z.w / 2), y0 = Y(z.y + z.h / 2), zw = z.w * sc, zh = z.h * sc;
    if (x0 > w || y0 > h || x0 + zw < 0 || y0 + zh < 0) continue;
    g.fillStyle = night ? 'rgba(60,160,100,0.10)' : 'rgba(255,255,255,0.055)';
    g.fillRect(x0, y0, zw, zh);
    if (z.restricted) {
      g.save(); g.beginPath(); g.rect(x0, y0, zw, zh); g.clip();
      g.strokeStyle = 'rgba(241,138,89,0.35)'; g.lineWidth = 1.2; g.beginPath();
      for (let k = -zh; k < zw; k += 9) { g.moveTo(x0 + k, y0 + zh); g.lineTo(x0 + k + zh, y0); }
      g.stroke(); g.restore();
    }
    g.strokeStyle = z.restricted ? 'rgba(241,138,89,0.8)' : (night ? 'rgba(120,230,160,0.5)' : 'rgba(255,255,255,0.35)');
    g.setLineDash(z.boundary ? [6, 4] : []); g.lineWidth = 1.2; g.strokeRect(x0, y0, zw, zh); g.setLineDash([]);
    g.fillStyle = night ? 'rgba(160,255,190,0.75)' : 'rgba(255,255,255,0.7)';
    g.font = '600 10.5px system-ui,sans-serif'; g.textBaseline = 'top';
    g.fillText(z.name, Math.max(4, x0 + 5), Math.max(4, y0 + 4));
  }
  // objects
  const boxes = [];
  for (const o of M.ents.values()) {
    const e = o.e;
    if (!e || o.op < 0.05) continue;
    const wx = o.x - 92, wy = 68 - o.y, px = X(wx), py = Y(wy);
    if (px < -30 || px > w + 30 || py < -30 || py > h + 30) continue;
    g.globalAlpha = Math.min(1, o.op);
    let bw = 14, bh = 14;
    g.fillStyle = 'rgba(0,0,0,0.35)';
    if (e.kind === 'vehicle') {
      bw = Math.max(26, 4.6 * sc); bh = Math.max(13, 2.1 * sc);
      g.fillRect(px - bw / 2 + 2, py - bh / 2 + 3, bw, bh);
      g.fillStyle = night ? '#9bd9b0' : '#cfd6d9'; roundRect(g, px - bw / 2, py - bh / 2, bw, bh, 3); g.fill();
      g.fillStyle = 'rgba(20,30,35,0.75)'; g.fillRect(px + bw * 0.1, py - bh / 2 + 2, bw * 0.22, bh - 4);
    } else if (e.kind === 'person') {
      const r = Math.max(3.6, 0.5 * sc); bw = bh = r * 2.4 + 4;
      g.beginPath(); g.arc(px + 1.5, py + 2, r, 0, 7); g.fill();
      g.fillStyle = night ? '#b6f0c7' : '#f3e6c8'; g.beginPath(); g.arc(px, py, r, 0, 7); g.fill();
    } else if (e.kind === 'animal') {
      bw = bh = 18; g.fillStyle = night ? '#b6f0c7' : '#d7b98a'; g.beginPath(); g.ellipse(px, py, 7, 4.2, 0.3, 0, 7); g.fill();
    } else {
      bw = bh = 18; g.fillStyle = '#ff7a4a'; g.beginPath(); g.moveTo(px, py - 8); g.lineTo(px + 8, py + 6); g.lineTo(px - 8, py + 6); g.closePath(); g.fill();
    }
    boxes.push({ px, py, bw: bw + 8, bh: bh + 8, e, a: g.globalAlpha });
    g.globalAlpha = 1;
  }
  g.restore();
  // detection boxes and labels (drawn above the scene)
  g.font = '600 10.5px system-ui,sans-serif'; g.textBaseline = 'middle';
  for (const b of (S.cam.boxes ? boxes : [])) {
    const col = CAM_RANK[Math.max(0, (b.e.alert_rank ?? -1) + 1)];
    g.globalAlpha = b.a; g.strokeStyle = col; g.lineWidth = 1.6;
    const x0 = b.px - b.bw / 2, y0 = b.py - b.bh / 2, L = Math.min(8, b.bw / 3);
    g.beginPath();
    [[x0, y0, 1, 1], [x0 + b.bw, y0, -1, 1], [x0, y0 + b.bh, 1, -1], [x0 + b.bw, y0 + b.bh, -1, -1]].forEach(([qx, qy, sx, sy]) => { g.moveTo(qx, qy + sy * L); g.lineTo(qx, qy); g.lineTo(qx + sx * L, qy); });
    g.stroke();
    const tag = `${b.e.id} ${shortLabel(b.e.label)}`;
    const tw = g.measureText(tag).width + 10;
    const tx = Math.max(2, Math.min(w - tw - 2, x0)), ty = Math.max(2, y0 - 16);
    g.fillStyle = 'rgba(8,14,18,0.82)'; g.fillRect(tx, ty, tw, 14);
    g.fillStyle = col; g.fillText(tag, tx + 5, ty + 7.5);
    g.globalAlpha = 1;
  }
  // camera look: tint, scanlines, vignette
  if (night) { g.fillStyle = 'rgba(30,255,110,0.06)'; g.fillRect(0, 0, w, h); }
  if (!scan || scan.w !== w) {
    scan = document.createElement('canvas'); scan.w = w; scan.width = w; scan.height = h;
    const s = scan.getContext('2d'); s.fillStyle = 'rgba(0,0,0,0.10)';
    for (let y = 0; y < h; y += 3) s.fillRect(0, y, w, 1);
  }
  if (S.cam.scan) g.drawImage(scan, 0, 0, w, h);
  const vg = g.createRadialGradient(w / 2, h / 2, h * 0.35, w / 2, h / 2, h * 0.9);
  vg.addColorStop(0, 'rgba(0,0,0,0)'); vg.addColorStop(1, 'rgba(0,0,0,0.5)');
  g.fillStyle = vg; g.fillRect(0, 0, w, h);
  if (!flying) { g.fillStyle = `rgba(6,10,13,${(0.62 * (1 - D.fly)).toFixed(2)})`; g.fillRect(0, 0, w, h); }
  // crosshair
  g.strokeStyle = 'rgba(255,255,255,0.4)'; g.lineWidth = 1;
  g.beginPath(); g.moveTo(w / 2 - 9, h / 2); g.lineTo(w / 2 + 9, h / 2); g.moveTo(w / 2, h / 2 - 9); g.lineTo(w / 2, h / 2 + 9); g.stroke();
  // HUD
  const tel = st.drone, hudCol = night ? '#a8ffc4' : '#f1f5f6';
  g.font = '600 11.5px system-ui,sans-serif'; g.fillStyle = hudCol; g.textBaseline = 'top';
  const blink = REDUCED || Math.floor(ts / 600) % 2 === 0;
  if (flying) {
    if (blink) { g.fillStyle = '#ff4d4f'; g.beginPath(); g.arc(14, 15, 4, 0, 7); g.fill(); }
    g.fillStyle = hudCol; g.fillText('REC', 24, 9); g.fillText(st.time, 56, 9);
    g.textAlign = 'right'; g.fillText(`ALT ${Math.round(D.alt)} m   HDG ${String(Math.round((D.h + 360) % 360)).padStart(3, '0')}°`, w - 10, 9);
    g.textBaseline = 'bottom'; g.textAlign = 'left'; g.fillText(tel && tel.zone_name ? tel.zone_name : 'Outside site', 10, h - 8);
    g.textAlign = 'right'; g.fillText(`BAT ${tel ? Math.round(tel.battery) : '-'}%   ${night ? 'NIGHT MODE' : ''}`, w - 10, h - 8);
    g.textAlign = 'left';
  } else {
    g.textAlign = 'center'; g.textBaseline = 'middle'; g.font = '650 13px system-ui,sans-serif';
    g.globalAlpha = 1 - D.fly; g.fillText('Standby: drone is docked', w / 2, h / 2 - 12);
    g.font = '500 11.5px system-ui,sans-serif'; g.fillText(`${tel ? 'Battery ' + Math.round(tel.battery) + '%' : 'Waiting for the first patrol'}`, w / 2, h / 2 + 8);
    g.globalAlpha = 1; g.textAlign = 'left';
  }
  g.textAlign = 'left';
  const nvis = boxes.length;
  const t = flying ? `${nvis} in view` : 'standby';
  for (const sub of $$('.cam-sub')) if (sub.textContent !== t) sub.textContent = t;
}
function roundRect(g, x, y, w, h, r) {
  g.beginPath(); g.moveTo(x + r, y); g.arcTo(x + w, y, x + w, y + h, r); g.arcTo(x + w, y + h, x, y + h, r); g.arcTo(x, y + h, x, y, r); g.arcTo(x, y, x + r, y, r); g.closePath();
}

/* ------------------------------------------------------------ scenarios */
async function loadScenarios() {
  const r = await api('/api/scenarios');
  S.scenarios = r.scenarios; S.scenario = r.current;
  renderScenarioCards();
}
function renderScenarioCards() {
  setHtml($('#scenarioCards'), S.scenarios.map(x => `<button type="button" role="radio" aria-checked="${x.id === S.scenario}" data-scen="${esc(x.id)}"><b>${esc(x.label)}</b><span>${esc(x.blurb)}</span></button>`).join(''));
}
async function changeScenario(name) {
  pause();
  const st = await api('/api/scenario', { method: 'POST', body: { name } });
  S.scenario = name; S.state = st; S.epoch = st.epoch; M.snap = true;
  S.alerts = []; S.logs = []; S.tel = []; S.entities = []; S.chat = []; S.summaryKey = ''; S.evalData = null;
  renderScenarioCards();
  S.fx = { rows: [], total: 0, entity: null, entityLabel: '', loaded: false };
  $('#summary').textContent = 'Press play to start the patrol. The summary writes itself as the drone reports in.';
  $('#summaryMeta').textContent = '';
  renderAll(true);
  const info = S.scenarios.find(x => x.id === name);
  toast(info ? `${info.label}: ${info.blurb}` : 'Scenario changed', 4200);
  play();
}

/* ---------------------------------------------------------------- boot */
async function boot() {
  applyTheme(store.get('skywatch.theme') || 'dark');
  S.sound = store.get('skywatch.sound') === '1'; S.pauseCrit = store.get('skywatch.pausecrit') === '1';
  $('#sound').checked = S.sound; $('#pauseCrit').checked = S.pauseCrit;
  $('#legend').innerHTML = [
    ['<svg viewBox="0 0 14 14"><circle cx="7" cy="7" r="3.6" fill="currentColor"/></svg>', 'Person'],
    ['<svg viewBox="0 0 14 14"><rect x="2" y="4" width="10" height="6" rx="1.5" fill="currentColor"/></svg>', 'Vehicle'],
    ['<svg viewBox="0 0 14 14"><path d="M7 2l5 5-5 5-5-5z" fill="currentColor"/></svg>', 'Animal'],
    ['<svg viewBox="0 0 14 14"><path d="M7 2l6 10H1z" fill="currentColor"/></svg>', 'Hazard or item'],
    ['<svg viewBox="0 0 14 14"><path d="M7 1.5 11 12 7 10 3 12z" fill="var(--drone)"/></svg>', 'Drone'],
    ['<svg viewBox="0 0 14 14"><rect x="1.5" y="1.5" width="11" height="11" fill="none" stroke="currentColor" stroke-width="1.2"/><path d="M2 12 12 2M2 8l6-6M6 12l6-6" stroke="currentColor" stroke-width="0.9"/></svg>', 'Restricted zone'],
  ].map(([i, l]) => `<li>${i}${l}</li>`).join('');
  $('#plan').innerHTML = '<defs><pattern id="hatch" width="3.2" height="3.2" patternUnits="userSpaceOnUse" patternTransform="rotate(45)"><rect width="3.2" height="3.2" fill="var(--map-zone)"/><line x1="0" y1="0" x2="0" y2="3.2" stroke="var(--map-edge)" stroke-width="0.6" opacity="0.75"/></pattern></defs><g id="planBody"></g><g id="pulses"></g>';
  initMotion();
  bind();
  const [zones, rules] = await Promise.all([api('/api/zones'), api('/api/rules')]);
  S.zones = zones; S.rules = rules;
  buildInject();
  let st = await api('/api/state');
  S.state = st; S.epoch = st.epoch;
  loadScenarios().catch(() => {});
  const sid = encodeURIComponent(S.sid);
  $('#report').href = '/api/report?sid=' + sid; $('#report2').href = '/api/report?sid=' + sid; $('#export').href = '/api/export?sid=' + sid;
  if (st.pos > 0) {
    const [al, lg, tl] = await Promise.all([api('/api/alerts?limit=2000'), api('/api/logs?limit=2000'), api('/api/telemetry?max_points=1500')]);
    S.alerts = al.alerts; S.logs = lg.logs; S.tel = tl.telemetry;
  }
  renderRules();
  M.snap = true;
  show(viewFromHash(), true);
  renderAll(true);
  fetchSummary(true);
  if (!st.done) { setPlaying(true); loop(); }
}
boot().catch(e => { toast('Could not load the dashboard: ' + e.message, 12000); });
})();
