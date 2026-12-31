import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import vm from 'node:vm';

const read = name => readFileSync(new URL(`../tallyboard/static/${name}`, import.meta.url), 'utf8');
const source = read('console.js');
const sandbox = { module: { exports: {} } };
vm.runInNewContext(source, sandbox);
const fc = sandbox.module.exports;
fc.setLang('pt-BR');  // the assertions below were written against the Portuguese wording

test('the page stays inside what an Android 5.1 WebView parses', () => {
  const code = source.replace(/\/\*[\s\S]*?\*\//g, '').replace(/'(?:[^'\\\n]|\\.)*'/g, "''");
  for (const [name, pattern] of Object.entries({
    'arrow function': /=>/, 'let/const': /\b(?:let|const)\s/, 'template string': /`/, class: /\bclass\s/,
    'async/await': /\b(?:async|await)\s/, spread: /\.\.\./, fetch: /\bfetch\(/, 'optional chaining': /\?\./,
    'nullish coalescing': /\?\?/, 'for-of': /\bfor\s*\([^)]*\bof\b/,
  })) assert.equal(pattern.test(code), false, `${name} is not supported by the tablet`);
  const css = read('console.css').replace(/\/\*[\s\S]*?\*\//g, '');
  for (const pattern of [/var\(--/, /display:\s*grid/, /\bgap:/, /clamp\(/, /position:\s*sticky/, /\binset:/])
    assert.equal(pattern.test(css), false, `${pattern} is not supported by the tablet`);
});

test('the page is read-only and loads nothing from the internet', () => {
  // the only writes: a tap brings a session forward, a hold waves one off the list
  assert.deepEqual(source.match(/\.open\('[A-Z]+', [^)]*/g), [".open('GET', '/api/state?t=' + Date.now(", ".open('POST', path + '?id=' + encodeURIComponent(id"]);
  assert.deepEqual(source.match(/send\('\/api\/[a-z]+'/g), ["send('/api/dismiss'", "send('/api/dismiss'", "send('/api/focus'"]);
  assert.equal(/https?:\/\//.test(source + read('index.html') + read('console.css')), false);
});

test('the page formats time for reading at a distance', () => {
  assert.equal(fc.timer(754), '12:34');
  assert.equal(fc.timer(3 * 3600 + 5 * 60), '3h 05m');
  assert.equal(fc.timer(-4), '00:00');
  assert.deepEqual([30, 150, 7300, 200000].map(fc.ago), ['agora', 'há 2 min', 'há 2 h', 'há 2 d']);
  assert.deepEqual([45, 1085, 3900].map(fc.duration), ['45 s', '18 min', '1 h 05']);
  const noonUtc = Date.UTC(2026, 9, 5, 12, 7);
  assert.equal(fc.clock(noonUtc), '12:07');
  assert.equal(fc.dateLine(noonUtc), 'segunda-feira, 5 de outubro');
  assert.equal(fc.isNight(Date.UTC(2026, 9, 5, 23, 30)), true);
  assert.equal(fc.isNight(noonUtc), false);
});

test('the page only shows facts the source reported', () => {
  const bare = { started_at: null, branch: null, checks: null, files_changed: null };
  assert.equal(fc.metaCells(bare, 'running', 0).length, 0);
  const cells = fc.metaCells({ started_at: 43200, branch: 'main', checks: { passed: 3, failed: 1, total: 4 }, files_changed: 2 }, 'running', 0);
  assert.deepEqual(Array.from(cells, c => `${c.k}=${c.v}`), ['Início=12:00', 'Branch=main', 'Checks=1 de 4 falharam', 'Arquivos=2']);
  assert.equal(fc.checksText({ passed: 4, failed: 0, total: 4 }), '4/4 ok');
  assert.equal(fc.focusClock({ blocked_since: 100 }, 'blocked', 352).text, '04:12');
  assert.equal(fc.focusClock({ started_at: null }, 'running', 352).text, '');
});

test('the page escapes agent-supplied text and counts down a finished job', () => {
  const html = fc.rowsHtml([{ state: 'running', agent_label: 'Claude', project: '<img onerror=x>', title: '"t"', started_at: 1 }], true);
  assert.equal(html.includes('<img'), false);
  assert.match(html, /&lt;img onerror=x&gt;/);
  assert.equal(fc.planHtml([{ t: '<b>x', s: 'now' }]).includes('<b>x'), false);
  assert.equal(fc.nextUpHtml({ events: [{ title: '<img>', start: 60 }] }, 0).includes('<img>'), false);
  assert.match(fc.agentsHtml([{ state: 'idle', label: 'Gemini', jobs: 0 }]), /s-idle.*ocioso.*Gemini/);
  assert.equal(fc.expireFraction({ focus: { ended_at: 100 }, focus_expires_at: 400 }, 250), 0.5);
  assert.equal(fc.expireFraction({ focus: { ended_at: 100 }, focus_expires_at: null }, 250), 0);
});

test('the page words server phrase codes in the chosen language and falls back to English', () => {
  assert.equal(fc.setLang('xx'), 'en');
  assert.equal(fc.say('@editing:state.py'), 'Editing state.py');
  assert.equal(fc.say('@permission'), 'Asks permission to use a tool');
  assert.equal(fc.say('@permission:Bash'), 'Asks permission to use Bash');
  assert.equal(fc.say('Run the tests'), 'Run the tests');
  assert.equal(fc.say('@never_heard_of:x'), 'x');
  assert.equal(fc.say(null), '');
  assert.equal(fc.ago(150), '2 min ago');
  assert.equal(fc.dateLine(Date.UTC(2026, 9, 5, 12, 7)), 'Monday, October 5');
  assert.equal(fc.setLang('pt-BR'), 'pt-BR');
  assert.equal(fc.say('@err_model:x-1'), 'Modelo x-1 não disponível nesta conta');
  assert.equal(fc.say('@week'), '');
  for (const [lang, table] of Object.entries(fc.LANG)) assert.deepEqual(Object.keys(table).sort(), Object.keys(fc.LANG.en).sort(), lang);
});

test('the page shows the step in progress and its neighbours', () => {
  const plan = 'done done now next next next'.split(' ').map((s, i) => ({ t: `step ${i + 1}`, s }));
  assert.equal(fc.stepNow(plan).n, 3);
  assert.equal(fc.stepNow([]), null);
  const html = fc.planHtml(plan);
  assert.equal(html.match(/class="ps/g).length, 4);
  assert.match(html, /class="ps now"><b>3<\/b>step 3/);
  assert.match(fc.rowsHtml([{ state: 'running', agent_label: 'Claude', plan, started_at: 1 }], true), /3 de 6 · step 3/);
});

test('the page names the conversation, never a made-up folder', () => {
  assert.equal(fc.headline({ session_title: 'Tablet', title: 'pedido', agent_label: 'Claude' }), 'Tablet');
  assert.equal(fc.headline({ title: 'pedido', project: 'scratch-2026-01-02-abc123', agent_label: 'Claude' }), 'pedido');
  assert.equal(fc.headline({ project: 'scratch-2026-01-02-abc123', agent_label: 'Claude' }), 'Claude');
});

test('the page counts down to the next appointment only inside the hour', () => {
  const at = min => fc.nextUpHtml({ events: [{ title: 'Entrevista', start: min * 60 }] }, 0);
  assert.equal(at(61), '');
  assert.match(at(25), /<b>em 25 min<\/b>Entrevista/);
  assert.match(at(5), /class="now">em 5 min/);
  assert.match(at(-2), /agora/);
  assert.equal(at(-6), '');
  assert.equal(fc.nextUpHtml(null, 0), '');
  assert.equal(fc.dayHtml(null, null, 0), '');
  assert.match(fc.dayHtml({ start: 0, spans: [[43200, 64800]] }, null, 64800000), /class="on" style="top:0.0vh;left:50.00%;width:25.00%"/);
});

test('the page draws one lane per agent and says who still has room', () => {
  const lane = (label, a, b) => ({ label, worked_s: b - a, spans: [[a, b]] });
  const day = { start: 0, worked_s: 7200, turns: 2, spans: [[0, 3600]], lanes: [lane('Claude', 0, 3600), lane('Gemini', 7200, 10800)] };
  assert.match(fc.dayHtml(day, null, 64800000), /<em style="top:2.9vh;">Gemini<\/em>/);
  assert.equal(fc.dayText(day), 'Trabalho de hoje: Claude 1 h 00 · Gemini 1 h 00');
  const strip = (used, other) => fc.usageHtml({ windows: [{ label: '5 h', used }], others: [{ agent: 'ChatGPT', used: other }] }, 0);
  assert.doesNotMatch(strip(50, 19), /free/);
  assert.match(strip(85, 19), /class="ot free">ChatGPT<b>19%<\/b><i>com folga/);
  assert.doesNotMatch(strip(85, 60), /free/);
  const row = fc.rowsHtml([{ state: 'done', agent: 'chatgpt', agent_label: 'ChatGPT', session_title: 'Roteiro', ended_at: 1 }], false);
  assert.match(row, /Roteiro<\/span><div class="rd">ChatGPT<\/div>/);
  assert.equal(Object.keys(fc.needs({ focus: null, queue: [], recent: [], awaiting: [{ id: 'a', state: 'done', quiet: true }] }).done).length, 0);
});

test('an old row moving up makes no sound; a new end or a second question does', () => {
  const at = 1791230000, seen = (now, ...awaiting) => fc.needs({ now, focus: null, queue: [], recent: [], awaiting });
  const done = (id, ended_at) => ({ id, state: 'done', ended_at }), asks = blocked_since => ({ id: 'z', state: 'blocked', blocked_since });
  const before = seen(at, done('a', at - 3600), done('b', at - 3700));
  assert.equal(fc.cue(before, seen(at + 3, done('b', at - 3700), done('c', at - 7200))), null);
  assert.equal(fc.cue(before, seen(at + 3, done('d', at + 1), done('a', at - 3600))), 'turn');
  assert.equal(fc.cue(before, seen(at + 3, done('a', at + 1), done('b', at - 3700))), 'turn');
  assert.equal(fc.cue(before, seen(at + 600, done('a', at - 3600), done('e', at + 200))), 'turn');
  assert.equal(fc.cue(seen(at, asks(at - 9)), seen(at + 3, asks(at + 1))), 'blocked');
  assert.equal(fc.cue(seen(at, asks(at - 9)), seen(at + 3, asks(at - 9))), null);
});

test('a row does not say the same thing twice', () => {
  const row = extra => fc.rowsHtml([{ id: 'a', agent: 'claude', agent_label: 'Claude', state: 'running', title: 'Fix the header', started_at: 1, ...extra }], true);
  assert.equal(row({}).match(/Fix the header/g).length, 1);
  assert.equal(row({ agent: 'codex', agent_label: 'Codex' }).match(/Fix the header/g).length, 1);
  assert.match(row({ agent: 'codex', agent_label: 'Codex' }), /class="rd">Codex</);
  assert.match(row({ project: 'shop' }), /class="rd">Fix the header</);
});

test('a failure rings, says why, and counts as your turn', () => {
  const at = 1791230000, seen = (now, ...awaiting) => fc.needs({ now, focus: null, queue: [], recent: [], awaiting });
  const broke = { id: 'x', state: 'failed', awaiting: true, agent: 'codex', agent_label: 'Codex', session_title: 'Scraper', title: 'fix the scraper', reason: '@err_limit', ended_at: at + 1 };
  assert.equal(fc.cue(seen(at), seen(at + 3, broke)), 'turn');
  assert.equal(fc.cue(seen(at + 3, broke), seen(at + 6, broke)), null);
  assert.match(fc.rowsHtml([broke], false), /class="rd">Codex · falhou · Limite de uso atingido</);
  assert.match(fc.rowsHtml([{ ...broke, reason: null }], false), /class="rd">Codex · falhou · fix the scraper</);
});

test('the whole list is two piles, newest first: what needs an answer, what only finished', () => {
  const done = (id, ended_at, extra) => ({ id, state: 'done', awaiting: true, ended_at, ...extra });
  const got = fc.piles({ mode: 'done', focus: done('new', 9, { ask: 'Ok?' }), awaiting: [done('a', 2, { ask: 'Go?' }), done('b', 5)], awaiting_more: [done('c', 7), done('d', 8, { state: 'failed' })] });
  assert.deepEqual([Array.from(got.needs, i => i.id), Array.from(got.done, i => i.id)], [['new', 'd', 'a'], ['c', 'b']]);
  assert.deepEqual(Array.from(fc.piles({ mode: 'idle', focus: null }).done), []);
  const asks = { id: 'perm', state: 'blocked', blocked_since: 6 };  // counted in the number, so it is in the list
  const blocked = fc.piles({ mode: 'blocked', focus: asks, queue: [{ id: 'p2', state: 'blocked', blocked_since: 3 }, { id: 'busy', state: 'running', started_at: 1 }], awaiting: [done('a', 4, { ask: 'Go?' })] });
  assert.deepEqual([Array.from(blocked.needs, i => i.id), blocked.done.length], [['perm', 'a', 'p2'], 0]);
  assert.match(fc.rowsHtml([asks], false), /data-live="0" data-at="6"/);
  const view = { v: 1, now: 1, rev: '1', build: 'b', mode: 'idle', counts: { active: 0, waiting: 0, done: 0, projects: 0 }, agents: [], queue: [], recent: [] };
  assert.equal(fc.validView({ ...view, awaiting_more: [done('a', 1)] }), true);
  for (const bad of [{}, [{ state: 'odd' }], Array(61).fill(done('a', 1))]) assert.equal(fc.validView({ ...view, awaiting_more: bad }), false);
});

test('a question older than a day is its own pile, makes no sound and is bounded', () => {
  const asks = (id, ended_at) => ({ id, state: 'done', awaiting: true, ended_at, ask: 'Ok?' });
  const base = { v: 1, now: 1000, rev: '1', build: 'b', mode: 'idle', focus: null, counts: { active: 0, waiting: 0, done: 0, projects: 0 }, agents: [], queue: [], recent: [], awaiting: [asks('new', 900)] };
  const view = { ...base, overdue: [asks('old', 5), asks('older', 3)] };
  const got = fc.piles(view);
  assert.deepEqual([got.needs, got.late, got.done].map(pile => Array.from(pile, i => i.id)), [['new'], ['old', 'older'], []]);
  assert.equal(fc.piles(base).late.length, 0);
  assert.equal(fc.cue(fc.needs(base), fc.needs({ ...view, overdue: [asks('back', 999)] })), null);
  assert.equal(fc.validView(view), true);
  for (const bad of [{}, [{ state: 'odd' }], Array(61).fill(asks('a', 1))]) assert.equal(fc.validView({ ...view, overdue: bad }), false);
});

test('without the agent\'s words a row still says that it waits', () => {
  const row = ask => fc.rowsHtml([{ id: 'a', state: 'done', awaiting: true, agent: 'claude', agent_label: 'Claude', session_title: 'Chat', ended_at: 1, ask }], false);
  fc.setLang('en');
  assert.match(row('@waiting'), /class="rd">Waiting for you</);
  assert.match(row('@maria said yes, go?'), /class="rd">@maria said yes, go\?</);
  fc.setLang('pt-BR');
  assert.match(row('@waiting'), /class="rd">Aguardando você</);
});

test('a session that finishes behind five questions still rings', () => {
  const q = n => ({ id: 'q' + n, state: 'done', ended_at: 100 + n, ask: 'Ok?' });
  const base = { now: 1000, queue: [], recent: [], awaiting: [1, 2, 3, 4, 5].map(q) };
  const before = fc.needs({ ...base, awaiting_more: [] });
  assert.equal(fc.cue(before, fc.needs({ ...base, now: 1002, awaiting_more: [{ id: 'new', state: 'done', ended_at: 1001 }] })), 'turn');
  assert.equal(fc.cue(before, fc.needs({ ...base, now: 1002, awaiting_more: [{ id: 'old', state: 'done', ended_at: 50 }] })), null);
});

test('what got done today names the conversation and says what came of it', () => {
  const row = extra => fc.finishedHtml([{ id: 'a', agent: 'claude', agent_label: 'Claude', title: 'Loja: página de ofertas', text: 'A página está no ar.', at: 43200, ...extra }], 0);
  assert.equal(row(), '<div class="fin"><i>12:00</i><b>Loja</b> A página está no ar.</div>');
  assert.match(row({ touch: true }), /class="fin" data-id="a"/);
  assert.match(row({ text: null }), /<b>Loja: página de ofertas<\/b><\/div>/);  // nothing else says what it was about: the whole name
  assert.match(row({ text: null, title: 'Loja (nova): ofertas (Opus 5.6)' }), /<b>Loja \(nova\): ofertas<\/b><\/div>/);
  assert.match(row({ text: null, title: '(rascunho)' }), /<b>\(rascunho\)<\/b><\/div>/);
  assert.match(row({ agent: 'chatgpt', agent_label: 'ChatGPT', text: null }), /<b>Loja: página de ofertas<\/b> ChatGPT</);
  assert.match(row({ agent: 'codex', agent_label: 'Codex' }), /<b>Loja<\/b> Codex · A página está no ar\.</);
  for (const [title, short] of [['🎸 Banda — PRINCIPAL (v2)', '🎸 Banda'], ['Painel – parte 2', 'Painel'], ['Nota (rascunho)', 'Nota'], ['Um título-comum', 'Um título-comum'], [': estranho', ': estranho']])
    assert.ok(row({ title }).includes(`<b>${short}</b>`), title);
  assert.equal(/<img|<b>x/.test(row({ title: '<img>', text: '<b>x' })), false);
  assert.equal(fc.finishedHtml([], 0), '');
});
