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
    press(attributes) { events.touchstart(on(attributes)); }, release() { events.touchend(); },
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

/* lets the board run for a while, the computer answering every two seconds */
const run = (b, from, seconds, answer) => { for (let s = 2; s <= seconds; s += 2) { b.advance(2000); b.answer(answer(from + s)); } };
const old = (id, extra) => row(id, { ask: id + '?', ended_at: 1791230000 - 200000, ...extra });
const quietDesk = extra => view({ mode: 'idle', focus: null, touch: true, counts: { active: 0, waiting: 0, done: 0, projects: 0, awaiting: 0, overdue: 3 },
  awaiting: [], awaiting_more: [], overdue: [old('o1'), old('o2'), old('o3')], ...extra });

test('the idle screen brings back one old question at a time, another one each minute', () => {
  const b = browser(), shown = () => b.nodes.get('idleLate').innerHTML.match(/data-aw="\w+"/g).join();
  b.answer(quietDesk());
  assert.equal(b.context.document.body.className, 'm-idle has-late');
  const seen = [], count = [];
  for (let minute = 0; minute < 4; minute++) { seen.push(shown()); count.push(b.nodes.get('lateCount').textContent); run(b, 1791230000 + minute * 60, 60, now => quietDesk({ now })); }
  assert.deepEqual(new Set(seen).size, 3);
  assert.equal(seen[3], seen[0]);
  assert.deepEqual(count.slice(0, 3).sort(), ['1 of 3', '2 of 3', '3 of 3']);
  b.answer(quietDesk({ rev: '2', overdue: [old('o1')] }));
  assert.equal(b.nodes.get('lateCount').textContent, '');
  b.answer(quietDesk({ rev: '3', overdue: [] }));
  assert.equal(b.context.document.body.className, 'm-idle');
  b.answer(quietDesk({ rev: '4', overdue: undefined }));  // a computer that was not updated yet
  assert.equal(b.context.document.body.className, 'm-idle');
});

test('the question under a finger does not change before the finger leaves', () => {
  const b = browser(), shown = () => b.nodes.get('idleLate').innerHTML.match(/data-aw="(\w+)"/)[1];
  b.answer(quietDesk({ now: 1791230039.5 }));  // half a second before the clock's next minute
  const first = shown();
  b.press({ 'data-aw': first });
  b.advance(700);
  assert.equal(shown(), first);
  b.release();
  b.advance(1000);
  assert.notEqual(shown(), first);
  assert.deepEqual(b.sent, []);
});

test('old questions leave room for three new ones, and the hint counts them all', () => {
  const b = browser(), rows = () => b.nodes.get('idleAwaiting').innerHTML.match(/data-aw=/g).length;
  const desk = extra => crowd({ mode: 'idle', focus: null, ...extra });
  b.answer(desk());
  assert.deepEqual([rows(), b.nodes.get('idleMore').textContent], [5, 'see all 7']);
  b.answer(desk({ rev: '2', overdue: [old('o1'), old('o2')] }));
  assert.deepEqual([rows(), b.nodes.get('idleMore').textContent], [3, 'see all 9']);
  assert.equal(b.context.document.body.className, 'm-idle has-wait has-late');
  b.answer(desk({ rev: '3', awaiting: [row('q1', { ask: 'Ship it?' })], awaiting_more: [], overdue: [old('o1')] }));
  assert.equal(b.nodes.get('idleMore').textContent, '');  // both are on screen
});

test('the whole list keeps old questions apart, and clearing never takes one', () => {
  const b = browser(); b.answer(crowd({ overdue: [old('o1'), old('o2', { ask: '@waiting' })] }));
  assert.match(b.nodes.get('late').innerHTML, /data-aw="o[12]"/);  // one of them beside an agent at work
  b.tap({ 'data-do': 'open' });
  const needs = b.nodes.get('allNeeds').innerHTML;
  assert.deepEqual(needs.match(/data-aw="\w+"|Still waiting for you · 2/g), ['data-aw="q1"', 'data-aw="x1"', 'Still waiting for you · 2', 'data-aw="o1"', 'data-aw="o2"']);
  assert.match(b.nodes.get('needsHead').textContent, / · 4$/);
  b.tap({ 'data-do': 'clear' }); b.tap({ 'data-do': 'clear' });
  assert.deepEqual(b.sent.map(url => url.split('id=')[1]).sort(), ['f1', 'f2', 'f3', 'f4', 'f5']);
  b.advance(2000);
  b.answer(crowd({ rev: '2', awaiting: [row('f1')], awaiting_more: [], overdue: [old('o1')] }));
  assert.doesNotMatch(b.nodes.get('allNeeds').innerHTML, /Nothing to answer/);
});

const job = (n, extra) => ({ id: 'j' + n, agent: 'claude', agent_label: 'Claude', title: 'Job ' + n, text: 'Did it', at: 1791230000 - n * 600, touch: true, ...extra });
const jobs = n => Array.from({ length: n }, (_, i) => job(i + 1));
const calm = extra => quietDesk({ overdue: [], ...extra });

test('the idle screen lists what got done today, three at a time and the newest first', () => {
  const b = browser(), shown = () => (b.nodes.get('todayRows').innerHTML.match(/Job \d+/g) || []).join() + ' ' + b.nodes.get('todayPage').textContent;
  b.answer(calm({ finished: jobs(7) }));
  assert.equal(b.context.document.body.className, 'm-idle has-done');
  assert.equal(b.nodes.get('todayHead').textContent, 'Finished today · 7');
  const seen = [];
  for (let minute = 0; minute < 5; minute++) { seen.push(shown()); run(b, 1791230000 + minute * 60, 60, now => calm({ now, finished: jobs(7) })); }
  assert.deepEqual(seen, ['Job 1,Job 2,Job 3 1 of 3', 'Job 1,Job 2,Job 3 1 of 3', 'Job 4,Job 5,Job 6 2 of 3', 'Job 5,Job 6,Job 7 3 of 3', 'Job 1,Job 2,Job 3 1 of 3']);
  b.tap({ 'data-do': 'next' });
  assert.equal(shown(), 'Job 5,Job 6,Job 7 3 of 3');
  b.answer(calm({ now: 1791230302, finished: [job(0), ...jobs(7)] }));  // just finished: it is what you see
  assert.equal(shown(), 'Job 0,Job 1,Job 2 1 of 3');
  b.tap({ 'data-do': 'next' });
  assert.equal(shown(), 'Job 3,Job 4,Job 5 2 of 3');
  b.answer(calm({ now: 1791230304, finished: jobs(2) }));
  assert.equal(shown(), 'Job 1,Job 2 ');
  for (const none of [[], undefined, null, 'x', [null, {}, { at: 'x', title: 'y' }, { at: 5 }]]) {  // also a computer that was not updated yet
    b.answer(calm({ now: 1791230306, finished: none }));
    assert.equal(b.context.document.body.className, 'm-idle', JSON.stringify(none));
    b.answer(calm({ now: 1791230306, finished: jobs(1) }));
  }
  b.advance(46000);
  assert.equal(b.context.document.body.className, 'm-idle lost');
});

test('the page of finished work stays while a finger is on it, and for a whole minute after a tap asked for it', () => {
  const b = browser(), page = () => b.nodes.get('todayPage').textContent, next = 1791230040;  // when the clock's next minute begins
  b.answer(calm({ now: next - 60, finished: jobs(9) }));
  b.answer(calm({ now: next + 59.5, finished: jobs(9) }));
  assert.equal(page(), '1 of 3');
  b.press({ 'data-id': 'j1' });
  b.advance(700);
  b.answer(calm({ now: next + 60.2, finished: jobs(9) }));
  assert.equal(page(), '1 of 3');
  b.release();
  b.advance(1000);
  assert.equal(page(), '2 of 3');
  b.answer(calm({ now: next + 119, finished: jobs(9) }));
  b.tap({ 'data-do': 'next' });
  assert.equal(page(), '3 of 3');
  b.answer(calm({ now: next + 179, finished: jobs(9) }));
  assert.equal(page(), '3 of 3');
  b.answer(calm({ now: next + 181, finished: jobs(9) }));
  assert.equal(page(), '1 of 3');
});

test('a screen that comes back to rest starts from the newest work', () => {
  const b = browser(), page = () => b.nodes.get('todayPage').textContent, at = minutes => 1791230000 + minutes * 60;
  b.answer(view({ now: at(0), finished: jobs(9) }));  // the work that just finished has the whole screen for a while
  b.answer(view({ now: at(3), finished: jobs(9) }));
  b.answer(calm({ now: at(4), rev: '2', finished: jobs(9) }));
  assert.equal(page(), '1 of 3');
  b.answer(calm({ now: at(5.5), rev: '2', finished: jobs(9) }));
  assert.equal(page(), '1 of 3');
  b.answer(calm({ now: at(6), rev: '2', finished: jobs(9) }));
  assert.equal(page(), '2 of 3');
});

test('work listed as done today is not repeated under "your turn", but a question or a failure is', () => {
  const b = browser(), rows = () => (b.nodes.get('idleAwaiting').innerHTML.match(/data-aw="\w+/g) || []).map(x => x.slice(9)).join();
  const desk = extra => crowd({ mode: 'idle', focus: null, ...extra }), done = (...ids) => ids.map((id, n) => job(n, { id }));
  b.answer(desk({ finished: done('q1', 'x1') }));
  assert.equal(rows() + b.nodes.get('idleMore').textContent, 'q1,f1,f2,f3,f4see all 7');
  b.answer(desk({ finished: done('q1', 'x1', 'f1', 'f3') }));  // the same waiting sessions: only the list on the left grew
  assert.equal(rows() + b.nodes.get('idleMore').textContent, 'q1,f2,f4,f5,x1');
  b.answer(desk({ rev: '2', finished: done('f1', 'f3'), overdue: [old('o1')] }));
  assert.equal(rows() + b.nodes.get('idleMore').textContent, 'q1,f2,f4see all 8');
  b.answer(desk({ rev: '3', awaiting: [row('f1')], awaiting_more: [], finished: done('f1') }));
  assert.equal(b.context.document.body.className, 'm-idle has-done');
  b.tap({ 'data-id': 'f1' });
  assert.equal(b.sent.pop(), '/api/focus?id=f1');
});
