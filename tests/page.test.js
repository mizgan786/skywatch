// Loads the real page in jsdom, feeds synthetic analysis results and renders every tab.
const assert = require('assert'); const fs = require('fs'); const path = require('path');
const { JSDOM } = require(process.env.JSDOM_PATH || 'jsdom');
const root = path.join(__dirname, '..', 'static');
const html = fs.readFileSync(path.join(root, 'index.html'), 'utf8')
  .replace(/<script src="[^"]+"><\/script>/g, '');
(async () => {
  const dom = new JSDOM(html, { runScripts: 'outside-only', url: 'http://localhost/' });
  const w = dom.window; w.__SKYWATCH_TEST__ = true;
  w.fetch = async (u, o) => {
    const body = o && o.body ? JSON.parse(o.body) : null;
    const j = u.includes('config') ? { llm: false } : u.endsWith('/ask') ? { answer: 'The person appears at 0:12 and leaves around 0:40. It never reaches 9:59.' } : {};
    return { ok: true, status: 200, json: async () => j };
  };
  w.HTMLMediaElement.prototype.load = () => {}; w.HTMLElement.prototype.scrollIntoView = () => {};
  ['aggregate.js', 'app.js'].forEach(f => w.eval(fs.readFileSync(path.join(root, f), 'utf8')));
  await new Promise(r => setTimeout(r, 20));
  const $ = id => w.document.getElementById(id);
  assert(!$('banner').hidden && /ANTHROPIC_API_KEY/.test($('banner').textContent), 'missing-key banner');
  assert(!$('pick').hidden && $('work').hidden, 'opens on the picker');

  const { S, paint, setTab, ask } = w.__sw;
  S.duration = 54; S.interval = 1; S.summaryState = 'done'; S.summary = 'A person tests the gate.\nKey moments:\n- 0:12 gate tampering';
  $('pick').hidden = true; $('work').hidden = false;
  const evil = '<img src=x onerror=alert(1)>';
  S.frames = Array.from({ length: 54 }, (_, i) => ({ i, t: i, status: 'ok', c: i >= 12 && i <= 15 ? 'high' : 'none',
    d: i === 12 ? evil : 'Empty yard', r: i === 12 ? evil : '', a: 'Call security', thumb: 'data:image/jpeg;base64,AA==',
    subjects: i >= 10 && i < 20 ? [{ kind: 'person', label: i === 12 ? evil : 'person in hoodie', activity: 'walking' }] : [] }));
  S.frames[30] = { i: 30, t: 30, status: 'err', error: 'Server error 502' };
  paint();
  assert.strictEqual($('nAlerts').textContent, '1');
  assert.strictEqual($('nSubjects').textContent, '2');
  assert(/Done\. 53 of 54 frames analyzed/.test($('statusText').textContent), $('statusText').textContent);
  assert.strictEqual($('stop').textContent, 'Analyze the rest', 'offers to retry the failed frame');
  assert($('p-alerts').textContent.includes('High') && $('p-alerts').textContent.includes('0:12 to 0:15'));
  setTab('subjects'); assert($('p-subjects').querySelectorAll('tr').length === 3);
  setTab('frames'); assert($('p-frames').querySelectorAll('.frame').length === 54 && $('p-frames').textContent.includes('Failed: Server error 502'));
  assert.strictEqual(w.document.querySelectorAll('img[onerror], #work img[src="x"]').length, 0, 'model text is never parsed as HTML');
  assert($('p-frames').textContent.includes(evil), 'shown as plain text');
  assert.strictEqual($('strip').querySelectorAll('rect').length, 240);
  setTab('ask'); await ask('When?'); await new Promise(r => setTimeout(r, 10));
  assert.strictEqual($('chat').querySelectorAll('button.link').length, 2, 'timestamps in answers become links');
  assert.strictEqual($('summary').textContent.startsWith('A person tests the gate.'), true);
  console.log('page tests passed');
})().catch(e => { console.error(e); process.exit(1); });
