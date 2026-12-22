import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import vm from 'node:vm';

const source = readFileSync(new URL('../tallyboard/static/console.js', import.meta.url), 'utf8');
function browser() {
  let now = 1000, nextId = 0;
  const timers = new Map(), nodes = new Map(), requests = [], events = {};
  const node = () => ({ style: {}, textContent: '', innerHTML: '', className: '', scrollHeight: 0, clientHeight: 800,
    getElementsByClassName: () => [], removeChild: () => {}, setAttribute() {}, removeAttribute() {} });
  const document = { body: node(), getElementById(id) { if (!nodes.has(id)) nodes.set(id,node()); return nodes.get(id); }, addEventListener(name, fn) { events[name] = fn; }, getElementsByClassName: () => [], querySelectorAll: () => [], documentElement: {} };
  let reloads = 0;
  class XHR {
    constructor() { requests.push(this); }
    open(method,url) { this.method=method;this.url=url; }
    setRequestHeader() {}
    send() {}
    abort() { this.onabort(); }
    respond(value, status=200) { this.status=status;this.responseText=typeof value==='string'?value:JSON.stringify(value);this.onload(); }
  }
  const context = { document, innerWidth: 1280, innerHeight: 800, location: { search:'', reload() { reloads++; } },
    performance: { now: () => now }, Date, XMLHttpRequest: XHR,
    setTimeout(fn,delay) { const id=++nextId;timers.set(id,{fn,at:now+delay});return id; },
    clearTimeout(id) { timers.delete(id); }, setInterval(fn, delay) { context.tick=fn; }, module:{exports:{}} };
  context.window=context;
  vm.runInNewContext(source,context);
  /* a finger on something that carries these attributes */
  const on = attributes => { const target = node(); target.getAttribute = name => attributes[name] || null; return { target }; };
  const answer = value => { const asked = requests.filter(x => x.method === 'GET').pop(); asked.respond(value); };
  return { context, requests, timers, nodes, answer, tap: attributes => { events.touchstart(on(attributes)); events.touchend(); events.click(on(attributes)); },
    get sent() { return requests.filter(x => x.method === 'POST').map(x => decodeURIComponent(x.url)); }, get reloads() {return reloads;},
    advance(ms) {now+=ms;for (const [id,t] of Array.from(timers)) if(t.at<=now && timers.has(id)){timers.delete(id);t.fn();}context.tick();} };
}
const view = (extra={}) => ({ v:1,now:1791230000,rev:'1',build:'a',mode:'running',alert:null,
  focus:{state:'running',agent_label:'Codex',project:'p',title:'work',started_at:1791229900},
  counts:{active:1,waiting:0,done:0,projects:1},agents:[],queue:[],recent:[], ...extra });

test('malformed payload never refreshes freshness; returns through one retry', () => {
  const b=browser();
  b.requests[0].respond(view());
  assert.equal(b.context.document.body.className,'m-running');
  assert.equal(b.timers.size,1,'successful request clears watchdog');
  b.advance(3000);
  b.requests[1].respond(view({v:2}));
  b.advance(3000);
  b.requests[2].respond(view({focus:null}));
  b.advance(5000);
  b.requests[3].respond(view({queue:[null]}));
  b.advance(8000);
  assert.doesNotMatch(b.context.document.body.className,/lost/,'a few bad answers are not a lost link yet');
  b.requests[4].respond(view({queue:[null]}));
  b.advance(15000);
  b.requests[5].respond(view({queue:[null]}));
  b.advance(12000);
  assert.match(b.context.document.body.className,/lost/);
  b.advance(3000);
  b.requests[6].respond(view({rev:'2'}));
  assert.equal(b.context.document.body.className,'m-running');
  assert.equal(b.timers.size,1);
});

test('hung old WebView request aborts, goes offline, and recovers without manual reload', () => {
  const b=browser();
  b.advance(17001);
  assert.equal(b.requests.length,1);
  assert.equal(b.timers.size,1);
  b.advance(3000);
  assert.equal(b.requests.length,2);
  assert.doesNotMatch(b.context.document.body.className,/lost/,'one slow answer is not a lost link');
  b.advance(17001);
  b.advance(5000);
  assert.equal(b.requests.length,3);
  b.advance(4000);
  assert.match(b.context.document.body.className,/lost/);
  b.requests[2].respond(view());
  assert.equal(b.context.document.body.className,'m-running');
});

test('build change triggers unattended reload; repeated success has bounded timers', () => {
  const b=browser();
  b.requests[0].respond(view());
  for(let i=1;i<=100;i++) {b.advance(3000);b.requests[i].respond(view());assert.equal(b.timers.size,1);}
  b.advance(3000);b.requests[101].respond(view({build:'b'}));
  assert.equal(b.reloads,1);
});

test('before the first answer the page shows no time of its own', () => {
  const b=browser(), text=id=>b.nodes.get(id).textContent;
  assert.equal(text('idleClock'),'');  /* the markup's --:-- stays */
  assert.equal(b.context.document.body.className,'m-idle boot');
  b.advance(46000);
  assert.match(b.context.document.body.className,/lost/);
  assert.doesNotMatch(b.context.document.body.className,/night/);
  assert.equal(text('idleClock')+text('idleDate')+text('topClock'),'');
  b.requests.at(-1).respond(view({tz_offset_min:0}));
  assert.match(text('topClock'),/^\d\d:\d\d$/);
  assert.doesNotMatch(b.context.document.body.className,/boot|lost/);
});

const row = (id, extra) => ({ id, state: 'done', awaiting: true, touch: true, agent: 'claude', agent_label: 'Claude', session_title: id, ended_at: 1791229000, ...extra });
const crowd = extra => view({ touch: true, counts: { active: 1, waiting: 0, done: 7, projects: 1, awaiting: 7 },
  awaiting: [row('q1', { ask: 'Ship it?' }), row('f1'), row('f2'), row('f3'), row('f4')], awaiting_more: [row('f5'), row('x1', { state: 'failed', reason: 'Timed out' })], ...extra });

test('a tap on the count opens the whole list; it closes itself, and gives way to an alarm', () => {
  const b = browser(); b.answer(crowd());
  assert.match(b.context.document.body.className, /m-running/);
  b.tap({ 'data-do': 'open' });
  assert.equal(b.context.document.body.className.split(' ')[0], 'm-all');
  const [needs, done] = ['allNeeds', 'allDone'].map(id => b.nodes.get(id).innerHTML);
  assert.deepEqual(needs.match(/data-aw="\w+"/g), ['data-aw="q1"', 'data-aw="x1"']);
  assert.equal(done.match(/data-aw=/g).length, 5);
  b.tap({ 'data-do': 'close' });
  assert.match(b.context.document.body.className, /m-running/);
  b.tap({ 'data-do': 'open' });
  for (let s = 0; s < 58; s += 2) { b.advance(2000); b.answer(crowd({ now: 1791230000 + s })); }
  assert.match(b.context.document.body.className, /m-all/);
  b.tap({});  // still being read
  for (let s = 58; s < 80; s += 2) { b.advance(2000); b.answer(crowd({ now: 1791230000 + s })); }
  assert.match(b.context.document.body.className, /m-all/);
  for (let s = 80; s < 122; s += 2) { b.advance(2000); b.answer(crowd({ now: 1791230000 + s })); }
  assert.match(b.context.document.body.className, /m-running/);
  b.tap({ 'data-do': 'open' });
  b.advance(2000);
  b.answer(crowd({ rev: '2', mode: 'blocked', focus: { id: 'z', state: 'blocked', blocked_since: 1791230121, started_at: 1791230000, agent_label: 'Claude' } }));
  assert.match(b.context.document.body.className, /m-blocked/);
});

test('clearing takes two taps, only what was on screen, and never a question', () => {
  const b = browser(); b.answer(crowd());
  b.tap({ 'data-do': 'open' });
  b.tap({ 'data-do': 'clear' });
  assert.deepEqual(b.sent, []);
  assert.match(b.nodes.get('allClear').textContent, /again/);
  b.advance(2000);
  b.answer(crowd({ rev: '2', awaiting_more: [row('f5'), row('late')] }));  // finished between the two taps
  b.tap({ 'data-do': 'clear' });
  assert.deepEqual(b.sent.map(url => url.split('id=')[1]).sort(), ['f1', 'f2', 'f3', 'f4', 'f5']);
  b.tap({ 'data-do': 'clear' });
  b.advance(6000);  // a second tap that never came
  b.tap({ 'data-do': 'clear' });
  assert.equal(b.sent.length, 5);
});

test('a session that comes back with a question between the two taps is kept', () => {
  const b = browser(); b.answer(crowd());
  b.tap({ 'data-do': 'open' });
  b.tap({ 'data-do': 'clear' });
  b.advance(2000);
  b.answer(crowd({ rev: '2', awaiting: [row('q1', { ask: 'Ship it?' }), row('f1', { ask: 'Which one?', ended_at: 1791230001 }), row('f2', { ended_at: 1791230001 }), row('f3'), row('f4')] }));
  b.tap({ 'data-do': 'clear' });
  assert.deepEqual(b.sent.map(url => url.split('id=')[1]).sort(), ['f3', 'f4', 'f5']);  // f2 finished again: news, not what was counted
});

test('a display-only board opens the list but offers nothing to press in it', () => {
  const b = browser(); b.answer(crowd({ touch: false }));
  b.tap({ 'data-do': 'open' });
  assert.match(b.context.document.body.className, /m-all/);
  assert.equal(b.nodes.get('allClear').style.display, 'none');
  b.tap({ 'data-do': 'clear' }); b.tap({ 'data-do': 'clear' });
  assert.deepEqual(b.sent, []);
});
