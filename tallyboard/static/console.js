/* Tallyboard: tablet client.
   ES5 only (Fire OS 5 / Android 5.1 WebView): no let/const, arrows, template
   strings, fetch, classList tricks or Intl. Read-only: it only ever GETs. */
(function (root) {
  'use strict';

  /* Every word on screen lives here. The server sends phrase codes ("@editing:state.py")
     and the page words them, so adding a language is adding one table. */
  var LANG = {
    'en': {
      week: ['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday'],
      month: ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'],
      days: ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'],
      date: '{w}, {m} {d}', today: 'today', tomorrow: 'tomorrow', until: 'until',
      now: 'now', ago_min: '{n} min ago', ago_h: '{n} h ago', ago_d: '{n} d ago',
      checks_failed: '{a} of {b} failed',
      tag_running: 'Running', tag_blocked: 'Needs you', tag_done: 'Done', tag_failed: 'Failed', tag_interrupted: 'Interrupted',
      tag_question: 'Question for you', tag_permission: 'Asks permission',
      r_running: 'running', r_blocked: 'needs you', r_done: 'done', r_failed: 'failed', r_idle: 'idle', r_none: 'not set up',
      k_approval: 'Approval', k_input: 'Answer', k_recovery: 'Recovery',
      c_duration: 'Duration', c_ended: 'Ended', c_started: 'Started', c_request: 'Request', c_branch: 'Branch', c_checks: 'Checks', c_files: 'Files',
      l_running: 'running', l_waiting: 'waiting', l_duration: 'duration',
      failed: 'failed', interrupted: 'interrupted',
      lost: 'no connection to the computer · reconnecting', connecting: 'connecting', online: 'online',
      s_active: 'active', s_agents: 'Agents', s_queue: 'Also in progress', s_recent: 'Recent', s_turn: 'Your turn',
      see_all: 'see all {n}', needs: 'Need an answer', only_done: 'Only finished', no_needs: 'Nothing to answer', no_done: 'Nothing here',
      s_done: 'Finished today', late: 'Still waiting for you', clear: 'Clear {n}', clear_sure: 'Tap again to clear {n}', close: 'Close', all_hint: 'Tap to open on the computer, hold to take off the list',
      thinking: 'Thinking', command: 'Running a command', editing: 'Editing {a}', editing_files: 'Editing files', reading: 'Reading {a}', reading_files: 'Reading files',
      searching: 'Searching', web: 'Searching the web', subagent: 'Handing off to a sub-agent', connector: 'Using a connector', using: 'Using {a}',
      browser: 'Using the browser', chrome: 'Using Chrome', computer: 'Using the computer',
      question: 'Has a question for you', permission: 'Asks permission to use {a}', permission_: 'Asks permission to use a tool', waiting: 'Waiting for you', agy_waiting: 'Antigravity is waiting for you',
      err_model: 'Model {a} is not available on this account', err_model_: 'Model not available on this account', err_auth: 'The agent could not sign in', err_limit: 'Usage limit reached',
      err_context: 'Too much context for the model', err_timeout: 'Timed out', err_network: 'Connection failed', err_denied: 'Permission denied by the environment',
      err_service: 'The model service is unavailable', err_unknown: 'Failed with no error detail', err_generic: 'The agent stopped with an error',
      u_5h: '5 h', u_week: 'Week', u_free: 'has room',
      asks: '{a} wants to know', step: '{a} of {b}', tap_answer: 'Tap here to answer on the computer', in_min: 'in {n} min', s_today: 'today',
      day_all: 'Worked today: {a}', day_one: '{a} worked {b} today', turn_one: '1 reply', turn_many: '{n} replies',
      subagents: 'Waiting for its sub-agents', permission_for: 'Asks permission: {a}'
    },
    'pt-BR': {
      week: ['domingo', 'segunda-feira', 'terça-feira', 'quarta-feira', 'quinta-feira', 'sexta-feira', 'sábado'],
      month: ['janeiro', 'fevereiro', 'março', 'abril', 'maio', 'junho', 'julho', 'agosto', 'setembro', 'outubro', 'novembro', 'dezembro'],
      days: ['dom', 'seg', 'ter', 'qua', 'qui', 'sex', 'sáb'],
      date: '{w}, {d} de {m}', today: 'hoje', tomorrow: 'amanhã', until: 'até',
      now: 'agora', ago_min: 'há {n} min', ago_h: 'há {n} h', ago_d: 'há {n} d',
      checks_failed: '{a} de {b} falharam',
      tag_running: 'Executando', tag_blocked: 'Precisa de você', tag_done: 'Concluído', tag_failed: 'Falhou', tag_interrupted: 'Interrompido',
      tag_question: 'Pergunta para você', tag_permission: 'Pede permissão',
      r_running: 'executando', r_blocked: 'aguarda você', r_done: 'concluído', r_failed: 'falhou', r_idle: 'ocioso', r_none: 'sem fonte',
      k_approval: 'Aprovação', k_input: 'Resposta', k_recovery: 'Recuperação',
      c_duration: 'Duração', c_ended: 'Terminou', c_started: 'Início', c_request: 'Pedido', c_branch: 'Branch', c_checks: 'Checks', c_files: 'Arquivos',
      l_running: 'em execução', l_waiting: 'esperando', l_duration: 'duração',
      failed: 'falhou', interrupted: 'interrompido',
      lost: 'sem conexão com o computador · reconectando', connecting: 'conectando', online: 'online',
      s_active: 'ativos', s_agents: 'Agentes', s_queue: 'Também em andamento', s_recent: 'Recentes', s_turn: 'Sua vez',
      see_all: 'ver as {n}', needs: 'Precisam de resposta', only_done: 'Só terminaram', no_needs: 'Nada para responder', no_done: 'Nada aqui',
      s_done: 'Entregas de hoje', late: 'Ainda esperam você', clear: 'Limpar {n}', clear_sure: 'Toque de novo para limpar {n}', close: 'Fechar', all_hint: 'Toque para abrir no computador, segure para tirar da lista',
      thinking: 'Pensando', command: 'Rodando um comando', editing: 'Editando {a}', editing_files: 'Editando arquivos', reading: 'Lendo {a}', reading_files: 'Lendo arquivos',
      searching: 'Procurando', web: 'Pesquisando na web', subagent: 'Delegando a um subagente', connector: 'Usando um conector', using: 'Usando {a}',
      browser: 'Usando o navegador', chrome: 'Usando o Chrome', computer: 'Usando o computador',
      question: 'Tem uma pergunta para você', permission: 'Pede permissão para usar {a}', permission_: 'Pede permissão para usar uma ferramenta', waiting: 'Aguardando você', agy_waiting: 'O Antigravity espera você',
      err_model: 'Modelo {a} não disponível nesta conta', err_model_: 'Modelo não disponível nesta conta', err_auth: 'Falha de autenticação do agente', err_limit: 'Limite de uso atingido',
      err_context: 'Contexto grande demais para o modelo', err_timeout: 'Tempo esgotado', err_network: 'Falha de conexão', err_denied: 'Permissão negada no ambiente',
      err_service: 'Serviço do modelo indisponível', err_unknown: 'Falhou sem detalhe de erro', err_generic: 'O agente parou com um erro',
      u_5h: '5 h', u_week: 'Semana', u_free: 'com folga',
      asks: '{a} quer saber', step: '{a} de {b}', tap_answer: 'Toque aqui para responder no computador', in_min: 'em {n} min', s_today: 'hoje',
      day_all: 'Trabalho de hoje: {a}', day_one: '{a} trabalhou {b} hoje', turn_one: '1 resposta', turn_many: '{n} respostas',
      subagents: 'Esperando os subagentes', permission_for: 'Pede permissão: {a}'
    }
  };
  var L = LANG.en, langCode = 'en';
  function setLang(code) { langCode = LANG.hasOwnProperty(code) ? code : 'en'; L = LANG[langCode]; return langCode; }
  function fill(pattern, values) {
    return String(pattern).replace(/\{(\w)\}/g, function (all, name) { return values[name] == null ? '' : values[name]; });
  }
  /* A phrase code from the server ("@key" or "@key:argument") -> words; anything else is the agent's own text. */
  function say(value) {
    var text = value == null ? '' : String(value), cut, key, arg;
    if (text.charAt(0) !== '@') return text;
    cut = text.indexOf(':');
    key = cut < 0 ? text.slice(1) : text.slice(1, cut);
    arg = cut < 0 ? '' : text.slice(cut + 1);
    if (!arg && L.hasOwnProperty(key + '_')) key += '_';
    return L.hasOwnProperty(key) && typeof L[key] === 'string' ? fill(L[key], { a: arg }) : arg;
  }
  var POLL_MS = 3000, BACKOFF_MS = [3000, 5000, 8000, 15000], LOST_MS = 45000, XHR_TIMEOUT_MS = 15000;  /* a busy computer can take several seconds to answer: do not call that a lost link */

  function pad(n) { return (n < 10 ? '0' : '') + n; }

  function esc(text) {
    return String(text == null ? '' : text).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  }

  /* All wall-clock helpers take "display ms": server time already shifted by
     the Mac's UTC offset, so a tablet with a wrong clock or zone still agrees. */
  function clock(ms) { var d = new Date(ms); return pad(d.getUTCHours()) + ':' + pad(d.getUTCMinutes()); }

  function dateLine(ms) {
    var d = new Date(ms);
    return fill(L.date, { w: L.week[d.getUTCDay()], d: d.getUTCDate(), m: L.month[d.getUTCMonth()] });
  }

  function timer(seconds) {
    var s = Math.max(0, Math.floor(seconds));
    if (s < 3600) return pad(Math.floor(s / 60)) + ':' + pad(s % 60);
    return Math.floor(s / 3600) + 'h ' + pad(Math.floor((s % 3600) / 60)) + 'm';
  }

  function ago(seconds) {
    var s = Math.max(0, Math.floor(seconds));
    if (s < 60) return L.now;
    if (s < 3600) return fill(L.ago_min, { n: Math.floor(s / 60) });
    if (s < 86400) return fill(L.ago_h, { n: Math.floor(s / 3600) });
    return fill(L.ago_d, { n: Math.floor(s / 86400) });
  }

  function duration(seconds) {
    var s = Math.max(0, Math.floor(seconds));
    if (s < 60) return s + ' s';
    if (s < 3600) return Math.floor(s / 60) + ' min';
    return Math.floor(s / 3600) + ' h ' + pad(Math.floor((s % 3600) / 60));
  }

  function shortHours(seconds) { var m = Math.floor(Math.max(0, seconds) / 60); return Math.floor(m / 60) + 'h' + pad(m % 60); }

  function checksText(checks) {
    if (!checks || !checks.total) return null;
    if (checks.failed) return fill(L.checks_failed, { a: checks.failed, b: checks.total });
    return checks.passed + '/' + checks.total + ' ok';
  }

  function isNight(ms) { var h = new Date(ms).getUTCHours(); return h >= 23 || h < 7; }

  /* Only facts the source really reported become cells; nothing is invented. */
  function metaCells(item, mode, tzMs) {
    var cells = [], checks = checksText(item.checks);
    function add(k, v) { if (v !== null && v !== undefined && v !== '') cells.push({ k: k, v: String(v) }); }
    if (mode === 'failed') add(L.c_duration, item.duration_s != null ? duration(item.duration_s) : null);
    if (mode === 'done' && item.ended_at) add(L.c_ended, clock(item.ended_at * 1000 + tzMs));
    else if (item.started_at) add(L.c_started, clock(item.started_at * 1000 + tzMs));
    if (mode === 'blocked') add(L.c_request, L['k_' + item.reason_kind] || null);
    add(L.c_branch, item.branch);
    add(L.c_checks, checks);
    if (item.files_changed) add(L.c_files, item.files_changed);
    return cells;
  }

  /* -> {text, label, live}: the one big number of the focus panel. */
  function focusClock(item, mode, nowS) {
    if (mode === 'running' && item.started_at) return { text: timer(nowS - item.started_at), label: L.l_running };
    if (mode === 'blocked' && item.blocked_since) return { text: timer(nowS - item.blocked_since), label: L.l_waiting };
    if (mode === 'done' && item.duration_s != null) return { text: duration(item.duration_s), label: L.l_duration };
    if (mode === 'failed' && item.ended_at) return { text: ago(nowS - item.ended_at), label: '' };
    return { text: '', label: '' };
  }

  function expireFraction(view, nowS) {
    var f = view.focus, end = view.focus_expires_at;
    if (!f || !end || !f.ended_at || end <= f.ended_at) return 0;
    return Math.max(0, Math.min(1, (end - nowS) / (end - f.ended_at)));
  }

  /* "scratch-2026-12-21-ab12cd" is a folder the app made up, not a name anyone knows. */
  function projectName(item) { return item.project && !/^scratch-\d{4}-/.test(item.project) ? item.project : ''; }
  function who(item) { return item.agent_label + (projectName(item) ? ' · ' + projectName(item) : ''); }

  /* The big line answers "what is this about?": the conversation's own name,
     else what the person asked for, else the project. */
  function headline(item) { return item.session_title || item.title || item.summary || projectName(item) || item.agent_label; }

  function stepNow(plan) {
    var i, done = 0;
    if (!plan || !plan.length) return null;
    for (i = 0; i < plan.length; i++) if (plan[i].s === 'done') done++;
    for (i = 0; i < plan.length; i++) if (plan[i].s === 'now') return { at: i, n: i + 1, of: plan.length, done: done, t: plan[i].t };
    for (i = 0; i < plan.length; i++) if (plan[i].s !== 'done') return { at: i, n: i + 1, of: plan.length, done: done, t: plan[i].t };
    return { at: plan.length - 1, n: plan.length, of: plan.length, done: done, t: plan[plan.length - 1].t };
  }

  /* One block per step, then the step in progress with its neighbours: never a list to read. */
  function planHtml(plan) {
    var step = stepNow(plan), html = '', i, from, to, w;
    if (!step) return '';
    w = 100 / plan.length;
    html += '<div class="pb">';
    for (i = 0; i < plan.length; i++) html += '<i class="' + esc(plan[i].s) + '" style="left:' + (i * w).toFixed(2) + '%;width:' + (w - 0.8).toFixed(2) + '%"></i>';
    html += '</div>';
    from = Math.max(0, Math.min(step.at - 1, plan.length - 4)); to = Math.min(plan.length, from + 4);
    for (i = from; i < to; i++) {
      html += '<div class="ps ' + esc(plan[i].s) + '"><b>' + (plan[i].s === 'done' ? '✓' : i + 1) + '</b>' + esc(plan[i].t) + '</div>';
    }
    return html;
  }

  /* data-id marks what a finger can open on the Mac; only the server decides if it may. */
  function touchAttr(item) { return item.touch ? ' data-id="' + esc(item.id) + '"' : ''; }

  function agentsHtml(agents) {
    var html = '', quiet = [], i, a;
    for (i = 0; i < agents.length; i++) {
      a = agents[i];
      if (a.state === 'idle' && a.available !== false) { quiet.push(a.label); continue; }
      html += '<div class="ag s-' + esc(a.state) + '"><i class="dot"></i><span class="as">' + esc(a.available === false ? L.r_none : L['r_' + a.state] || a.state) +
        '</span><span class="an">' + esc(a.label) + (a.jobs > 1 ? ' ×' + a.jobs : '') + '</span>' +
        (a.state !== 'idle' && a.detail ? '<div class="ad">' + esc(say(a.detail)) + '</div>' : '') + '</div>';
    }
    if (quiet.length) html += '<div class="ag s-idle"><i class="dot"></i>' + (quiet.length > 2 ? '' : '<span class="as">' + esc(L.r_idle) + '</span>') + '<span class="an">' + esc(quiet.join(', ')) + '</span></div>';
    return html;
  }

  /* A row's first line: which conversation. */
  function rowName(it) { return it.session_title || (projectName(it) ? who(it) : headline(it)); }

  function dotted(lead, rest) { return lead + (rest ? ' · ' + rest : ''); }

  /* What it asks. "@waiting" is all the server says when the agent's words must stay on the computer. */
  function asked(it) { return it.ask === '@waiting' ? L.waiting : it.ask; }

  /* Its second line: what is going on there, without repeating the first. */
  function rowSub(it, name) {
    var step = it.state === 'running' ? stepNow(it.plan) : null, sub = it.title === name ? '' : it.title;
    if (it.state === 'blocked') sub = say(it.reason);
    else if (it.state === 'running' && it.detail) sub = say(it.detail);
    else if (it.state === 'failed') sub = dotted(L.failed, it.reason ? say(it.reason) : sub);
    else if (it.state === 'interrupted') sub = dotted(L.interrupted, sub);
    if (step) sub = dotted(fill(L.step, { a: step.n, b: step.of }), step.t);
    else if (it.ask || it.said) sub = asked(it) || it.said;
    else if (it.session_title && projectName(it)) sub = dotted(projectName(it), sub);
    if (it.agent !== 'claude' && it.agent_label && it.agent_label !== name && (it.session_title || !projectName(it))) sub = dotted(it.agent_label, sub);
    return sub;
  }

  /* Everything that waits for you: what needs an answer, what only finished, and the questions older than a day. */
  function piles(v) {
    var all = (v.awaiting || []).concat(v.awaiting_more || []), live = [v.focus].concat(v.queue || []), out = { needs: [], done: [], late: v.overdue || [] }, i;
    function since(item) { return (item.state === 'blocked' ? item.blocked_since : item.ended_at) || 0; }
    for (i = 0; i < live.length; i++) if (live[i] && (live[i].awaiting || live[i].state === 'blocked')) all.push(live[i]);
    all.sort(function (a, b) { return since(b) - since(a); });
    for (i = 0; i < all.length; i++) out[all[i].state === 'done' && !all[i].ask ? 'done' : 'needs'].push(all[i]);
    return out;
  }

  function rowsHtml(items, live) {
    var html = '', i, it, at, name, sub;
    for (i = 0; i < items.length; i++) {
      it = items[i]; name = rowName(it); sub = rowSub(it, name);
      at = it.state === 'blocked' ? it.blocked_since : live ? it.started_at : it.ended_at;
      html += '<div class="row s-' + esc(it.state) + (it.state === 'blocked' && it.reason_kind === 'input' ? ' q' : '') + (it.awaiting ? ' aw' : '') + (it.ask ? ' ask' : '') + '"' + touchAttr(it) + (it.awaiting ? ' data-aw="' + esc(it.id) + '"' : '') + '><i class="dot"></i><span class="rt" data-live="' + (live ? 1 : 0) +
        '" data-at="' + (at || '') + '"></span><span class="rn">' + esc(name) + '</span>' +
        (sub ? '<div class="rd">' + esc(sub) + '</div>' : '') + '</div>';
    }
    return html;
  }

  /* Sound on the tablet itself: two synthesized cues, nothing like a messaging app.
     "turn" = two rising notes; "blocked" = four alternating notes. */
  var audio = null, heard = null, lastUsage = '', lastAgenda = '';
  function chime(kind) {
    try {
      var C = window.AudioContext || window.webkitAudioContext, notes, i, osc, gain, at;
      if (!C) return;
      if (!audio) audio = new C();
      if (audio.resume) audio.resume();
      notes = kind === 'blocked' ? [[784, 0], [587, 0.2], [784, 0.4], [587, 0.6]] : [[392, 0], [587, 0.22]];
      for (i = 0; i < notes.length; i++) {
        osc = audio.createOscillator(); gain = audio.createGain();
        osc.type = 'triangle'; osc.frequency.value = notes[i][0];
        at = audio.currentTime + 0.05 + notes[i][1];
        gain.gain.setValueAtTime(0.0001, at);
        gain.gain.exponentialRampToValueAtTime(0.9, at + 0.02);
        gain.gain.exponentialRampToValueAtTime(0.0001, at + 0.5);
        osc.connect(gain); gain.connect(audio.destination);
        osc.start(at); osc.stop(at + 0.55);
      }
    } catch (e) {}
  }
  function needs(v) {
    var out = { at: v.now, blocked: {}, done: {} }, lists = [[v.focus], v.queue, v.recent, v.awaiting || [], v.awaiting_more || []], i, j, it;
    for (i = 0; i < lists.length; i++) for (j = 0; j < lists[i].length; j++) {
      it = lists[i][j];
      if (!it || !it.id || it.quiet) continue;
      if (it.state === 'blocked') out.blocked[it.id] = it.blocked_since || 1;
      else if (it.state === 'done' || it.state === 'failed') out.done[it.id] = it.ended_at || 1;
    }
    return out;
  }
  /* Only the top of each list arrives: when a row leaves, an old one moves up. That one ended
     long before the last look (60 s of slack for an app that reports late), so it is not news. */
  function cue(before, after) {
    var id;
    if (!before) return null;
    for (id in after.blocked) if (before.blocked[id] !== after.blocked[id]) return 'blocked';
    for (id in after.done) if (before.done[id] !== after.done[id] && !(after.done[id] < before.at - 60)) return 'turn';
    return null;
  }

  /* Plan usage, straight from the Mac: "5 h 50% · 18:10". Amber from 80%, red from 95%.
     The other agents get one number each, and turn green when Claude is nearly out and they are not. */
  function usageHtml(usage, tz) {
    var html = '', i, w, cls, tight = false, others;
    if (!usage || !Array.isArray(usage.windows)) return '';
    for (i = 0; i < usage.windows.length && i < 3; i++) {
      w = usage.windows[i];
      if (!w || typeof w.used !== 'number' || !isFinite(w.used)) continue;
      cls = w.used >= 95 ? 'top' : w.used >= 80 ? 'hi' : '';
      tight = tight || !!cls;
      html += '<span class="' + cls + '">' + esc(say(w.label)) + '<b>' + Math.round(w.used) + '%</b>' +
        (i === 0 && typeof w.resets_at === 'number' && isFinite(w.resets_at) ? '<i>' + esc(L.until) + ' ' + clock((w.resets_at + 30) * 1000 + tz) + '</i>' : '') + '</span>';
    }
    others = Array.isArray(usage.others) ? usage.others : [];
    if (html && others.length) html = '<em>Claude</em>' + html;
    for (i = 0; i < others.length && i < 3; i++) {
      w = others[i];
      if (!w || typeof w.used !== 'number' || !isFinite(w.used)) continue;
      cls = w.used >= 95 ? 'top' : w.used >= 80 ? 'hi' : tight && w.used < 50 ? 'free' : '';
      html += '<span class="ot ' + cls + '">' + esc(w.agent) + '<b>' + Math.round(w.used) + '%</b>' + (cls === 'free' ? '<i>' + esc(L.u_free) + '</i>' : '') + '</span>';
    }
    return html;
  }

  /* Next appointments under the idle clock: "today 11:00  Interview". Amber inside the hour. */
  function whenLabel(startS, nowMs, tz) {
    var at = new Date(startS * 1000 + tz), today = new Date(nowMs + tz);
    var days = Math.round((Date.UTC(at.getUTCFullYear(), at.getUTCMonth(), at.getUTCDate()) -
      Date.UTC(today.getUTCFullYear(), today.getUTCMonth(), today.getUTCDate())) / 86400000);
    var day = days === 0 ? L.today : days === 1 ? L.tomorrow : L.days[at.getUTCDay()] + ' ' + at.getUTCDate();
    return day + ' ' + clock(startS * 1000 + tz);
  }
  /* "em 12 min" is something you can feel; "11:00" is not. Only inside the last hour. */
  function untilLabel(startS, nowMs) {
    var min = Math.ceil((startS * 1000 - nowMs) / 60000);
    return min > 60 ? '' : min > 0 ? fill(L.in_min, { n: min }) : L.now;
  }
  /* The next appointment while an agent is on screen, when there is no idle clock to say it. */
  function nextUpHtml(agenda, nowMs) {
    var i, e, left;
    if (!agenda || !Array.isArray(agenda.events)) return '';
    for (i = 0; i < agenda.events.length; i++) {
      e = agenda.events[i];
      if (!e || typeof e.start !== 'number' || !isFinite(e.start) || typeof e.title !== 'string') continue;
      left = e.start * 1000 - nowMs;
      if (left > 3600000 || left < -300000) continue;
      return '<b' + (left < 600000 ? ' class="now"' : '') + '>' + untilLabel(e.start, nowMs) + '</b>' + esc(e.title);
    }
    return '';
  }

  /* The day as one line per agent: blue where it was working, amber where you have an appointment. */
  function dayHtml(day, agenda, nowMs) {
    var html = '', i, j, a, b, top, spans, nowS = nowMs / 1000, lanes, events = agenda && Array.isArray(agenda.events) ? agenda.events : [];
    if (!day || !Array.isArray(day.spans) || typeof day.start !== 'number' || !isFinite(day.start)) return '';
    function at(s) { return Math.max(0, Math.min(100, (s - day.start) / 864)); }
    lanes = Array.isArray(day.lanes) && day.lanes.length > 1 ? day.lanes.slice(0, 3) : [{ spans: day.spans }];
    for (j = 0; j < lanes.length; j++) {
      top = 'top:' + (j * 2.9).toFixed(1) + 'vh;'; spans = Array.isArray(lanes[j].spans) ? lanes[j].spans : [];
      html += '<i class="all" style="' + top + '"></i><i class="past" style="' + top + 'width:' + at(nowS).toFixed(2) + '%"></i>';
      if (lanes[j].label) html += '<em style="' + top + '">' + esc(lanes[j].label) + '</em>';
      for (i = 0; i < spans.length; i++) {
        a = at(spans[i][0]); b = at(spans[i][1]);
        if (isFinite(a) && isFinite(b)) html += '<i class="on" style="' + top + 'left:' + a.toFixed(2) + '%;width:' + Math.max(0.25, b - a).toFixed(2) + '%"></i>';
      }
    }
    for (i = 0; i < 24; i += 3) html += '<span style="left:' + at(day.start + i * 3600).toFixed(2) + '%">' + pad(i) + '</span>';
    for (i = 0; i < events.length; i++) {
      if (events[i] && events[i].start > nowS && events[i].start < day.start + 86400) html += '<i class="ev" style="left:' + at(events[i].start).toFixed(2) + '%"></i>';
    }
    return html + '<i class="nw" style="left:' + at(nowS).toFixed(2) + '%"></i>';
  }
  function dayText(day) {
    var parts = [], i, lanes = day && Array.isArray(day.lanes) ? day.lanes : [];
    if (!day || typeof day.worked_s !== 'number' || !isFinite(day.worked_s)) return '';
    if (lanes.length > 1) {
      for (i = 0; i < lanes.length && i < 3; i++) parts.push(lanes[i].label + ' ' + duration(lanes[i].worked_s));
      return fill(L.day_all, { a: parts.join(' · ') });
    }
    return fill(L.day_one, { a: lanes.length ? lanes[0].label : 'Claude', b: duration(day.worked_s) }) + (day.turns ? ' · ' + fill(day.turns === 1 ? L.turn_one : L.turn_many, { n: day.turns }) : '');
  }

  function agendaHtml(agenda, nowMs, tz) {
    var html = '', i, e;
    if (!agenda || !Array.isArray(agenda.events)) return '';
    for (i = 0; i < agenda.events.length && i < 3; i++) {
      e = agenda.events[i];
      if (!e || typeof e.start !== 'number' || !isFinite(e.start) || typeof e.title !== 'string') continue;
      html += '<div' + (e.start * 1000 - nowMs < 3600000 ? ' class="soon"' : '') + '><b>' + esc(untilLabel(e.start, nowMs) || whenLabel(e.start, nowMs, tz)) + '</b>' + esc(e.title) + '</div>';
    }
    return html;
  }

  /* What got done today: when, which conversation, and what came of it. Beside a result the part of
     a long name before its colon or dash is enough; alone it says it all, but for a closing "(v2)". */
  function finishedHtml(rows, tz) {
    var html = '', i, r, said;
    for (i = 0; i < rows.length; i++) {
      r = rows[i]; said = r.agent === 'claude' ? r.text || '' : dotted(r.agent_label || '', r.text);
      html += '<div class="fin"' + touchAttr(r) + '><i>' + clock(r.at * 1000 + tz) + '</i><b>' + esc(r.text && r.title.split(/: | [\u2014\u2013-] | \(/)[0] || r.title.replace(/ \([^()]*\)?$/, '')) + '</b>' + (said ? ' ' + esc(said) : '') + '</div>';
    }
    return html;
  }
  function finishedOk(r) { return !!r && typeof r.title === 'string' && typeof r.at === 'number' && isFinite(r.at); }

  function validView(next) {
    if (!next || next.v !== 1 || !isFinite(next.now) || typeof next.now !== 'number' ||
        typeof next.rev !== 'string' || typeof next.build !== 'string' ||
        !next.counts ||
        !Array.isArray(next.agents) || !Array.isArray(next.queue) || !Array.isArray(next.recent)) return false;
    if (['idle', 'running', 'blocked', 'done', 'failed'].indexOf(next.mode) < 0) return false;
    var keys = ['active', 'waiting', 'done', 'projects'], i, lists = [next.queue, next.recent], j;
    for (i = 0; i < keys.length; i++) if (typeof next.counts[keys[i]] !== 'number' || !isFinite(next.counts[keys[i]]) || next.counts[keys[i]] < 0) return false;
    function itemOk(item) {
      if (!item || typeof item !== 'object' || ['running', 'blocked', 'done', 'failed', 'interrupted'].indexOf(item.state) < 0) return false;
      var names = ['started_at', 'ended_at', 'blocked_since', 'duration_s'], k;
      for (k = 0; k < names.length; k++) if (item[names[k]] != null && (typeof item[names[k]] !== 'number' || !isFinite(item[names[k]]))) return false;
      return true;
    }
    if (next.mode !== 'idle' && !itemOk(next.focus)) return false;
    if (next.awaiting != null) { if (!Array.isArray(next.awaiting) || next.awaiting.length > 5) return false; lists.push(next.awaiting); }
    if (next.awaiting_more != null) { if (!Array.isArray(next.awaiting_more) || next.awaiting_more.length > 60) return false; lists.push(next.awaiting_more); }
    if (next.overdue != null) { if (!Array.isArray(next.overdue) || next.overdue.length > 60) return false; lists.push(next.overdue); }
    if (next.agents.length > 32 || next.queue.length > 5 || next.recent.length > 4) return false;
    for (i = 0; i < next.agents.length; i++) if (!next.agents[i] || typeof next.agents[i].state !== 'string') return false;
    for (i = 0; i < lists.length; i++) for (j = 0; j < lists[i].length; j++) if (!itemOk(lists[i][j])) return false;
    return true;
  }

  var api = {
    validView: validView, pad: pad, esc: esc, clock: clock, dateLine: dateLine, timer: timer, ago: ago, duration: duration,
    checksText: checksText, isNight: isNight, cue: cue, needs: needs, usageHtml: usageHtml, agendaHtml: agendaHtml, whenLabel: whenLabel, setLang: setLang, LANG: LANG, say: say, metaCells: metaCells, focusClock: focusClock,
    headline: headline, stepNow: stepNow, planHtml: planHtml, nextUpHtml: nextUpHtml, finishedHtml: finishedHtml, dayHtml: dayHtml, dayText: dayText, untilLabel: untilLabel,
    expireFraction: expireFraction, agentsHtml: agentsHtml, rowsHtml: rowsHtml, piles: piles
  };
  root.Tallyboard = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  if (typeof document === 'undefined') return;

  /* ------------------------------------------------------------------ DOM */
  var el = {}, ids = ['idleClock', 'idleDate', 'idleLinkText', 'drift', 'topClock', 'demoTag', 'fTagText', 'fDetail', 'usage', 'idleAgenda',
    'fHead', 'fWho', 'fTitle', 'fAsk', 'fPlan', 'nextUp', 'dayLine', 'dayText', 'dayBar', 'fReason', 'fRaw', 'fTime', 'fTimeLabel', 'fMeta', 'cActive', 'cWaiting', 'cWaitingCell', 'cDay',
    'agents', 'queue', 'queueHead', 'recent', 'recentHead', 'expireBar', 'rail', 'brand', 'awaiting', 'awaitHead',
    'idleAwaiting', 'idleLate', 'lateCount', 'late', 'lateHead', 'lateMore', 'focus', 'idle', 'idleMore', 'awaitMore', 'allHint', 'needsHead', 'allNeeds', 'doneHead', 'allDone', 'allClear',
    'todayHead', 'todayPage', 'todayRows'];
  var opened = false, openTimer = null, armed = null;  /* the whole list; what a second tap would clear */
  var today = [], todayIds = '', todayTop = 0, todayFrom = 0;  /* what got done today; its page on show, and until which minute */
  var view = null, rev = null, build = null, offsetMs = 0, tzMs = 0, lastOk = 0, failures = 0, lost = false;
  function localTime() { return root.performance && typeof root.performance.now === 'function' ? root.performance.now() : Date.now(); }
  var loadedAt = localTime(), driftMinute = -1, lateMinute = -1, lastBrightness = null, bodyClass = '', xhr = null;
  var demo = (/[?&]demo=([a-z]+)/.exec(location.search) || [])[1] || '';

  function text(node, value) {
    value = value == null ? '' : String(value);
    if (node._t !== value) { node._t = value; node.textContent = value; }
  }
  function html(node, value) { if (node._h !== value) { node._h = value; node.innerHTML = value; } }
  function show(node, on) { var v = on ? '' : 'none'; if (node._d !== v) { node._d = v; node.style.display = v; } }
  function nowMs() { return localTime() + offsetMs; }
  function minuteNow() { return Math.floor((nowMs() + tzMs) / 60000); }

  /* Fixed labels carry data-t="key" in the markup and are worded here. */
  var shownLang = null;
  function labels() {
    var nodes = document.querySelectorAll('[data-t]'), i;
    for (i = 0; i < nodes.length; i++) nodes[i].textContent = L[nodes[i].getAttribute('data-t')] || '';
    document.documentElement.lang = langCode;
  }

  function paintBody() {
    var mode = lost || !view ? 'idle' : view.mode;
    var cls = opened && view && !lost ? 'm-all' : 'm-' + (mode === 'blocked' && view.alert === 'ambient' ? 'wait' : mode) + (lost ? ' lost' : !view ? ' boot' : '') +
      (view && view.demo ? ' demo' : '') + (view && isNight(nowMs() + tzMs) ? ' night' : '') + (view && !lost && idleNew().length ? ' has-wait' : '') +
      (view && !lost && view.overdue && view.overdue.length ? ' has-late' : '') + (!lost && today.length ? ' has-done' : '') +
      (mode === 'blocked' && view.focus && view.focus.reason_kind === 'input' ? ' k-input' : '') +
      (mode === 'done' && view.focus && view.focus.ask ? ' k-ask' : '') + (mode === 'running' && view.focus && view.focus.plan ? ' k-plan' : '');
    if (cls !== bodyClass) { bodyClass = cls; document.body.className = cls; }
    return mode;
  }

  function brightness(mode) {
    var b = view && view.brightness, level;
    if (!b || !root.fully || typeof root.fully.setScreenBrightness !== 'function') return;
    level = mode === 'blocked' && view.alert === 'ambient' && b.ambient != null ? b.ambient : b[mode] != null ? b[mode] : b.active;
    if (typeof level !== 'number' || level === lastBrightness) return;  /* strong -> ambient changes rev, so this re-runs */
    lastBrightness = level;
    try { root.fully.setScreenBrightness(Math.max(0, Math.min(255, level))); } catch (e) {}
  }

  function render() {
    var f = view.focus, mode = view.mode, cells, i, meta = '';
    text(el.demoTag, view.demo ? 'demo · ' + view.demo : '');
    text(el.cActive, view.counts.active);
    i = view.counts.waiting + (view.counts.awaiting || 0) + ((mode === 'done' || mode === 'failed') && f && f.awaiting ? 1 : 0);
    text(el.cWaiting, i);
    el.cWaitingCell.className = i ? 'on' : '';
    html(el.agents, agentsHtml(view.agents));
    el.queue.innerHTML = rowsHtml(view.queue, true);
    el.recent.innerHTML = rowsHtml(view.recent, false);
    el.awaiting.innerHTML = rowsHtml(view.awaiting || [], false);
    el.idleAwaiting.innerHTML = rowsHtml(idleNew(), false);
    el.late.innerHTML = paintLate();
    if (f && f.touch && view.touch) el.focus.setAttribute('data-id', f.id); else el.focus.removeAttribute('data-id');
    if (!f) return;
    text(el.fTagText, mode === 'done' && f.ask ? fill(L.asks, { a: f.agent_label }) : f.state === 'blocked' ? (f.reason_kind === 'input' ? L.tag_question : f.reason_kind === 'approval' ? L.tag_permission : L.tag_blocked) : L['tag_' + f.state] || L['tag_' + mode]);
    text(el.fDetail, mode === 'running' ? say(f.detail) : '');
    text(el.fHead, headline(f));
    text(el.fWho, who(f));
    text(el.fTitle, headline(f) === f.title ? '' : f.title || f.summary || '');
    text(el.fAsk, mode === 'done' ? asked(f) || f.said || '' : '');
    html(el.fPlan, mode === 'running' ? planHtml(f.plan) : '');
    text(el.fReason, say(f.reason));
    text(el.fRaw, mode === 'failed' ? f.reason_raw : '');
    cells = metaCells(f, mode, tzMs);
    for (i = 0; i < cells.length; i++) meta += '<span class="cell"><span class="k">' + esc(cells[i].k) + '</span><span class="v">' + esc(cells[i].v) + '</span></span>';
    if (mode === 'done' && f.ask && f.touch && view.touch) meta = '<span class="cell"><span class="v">' + esc(L.tap_answer) + '</span></span>';
    html(el.fMeta, meta);
  }

  /* Already on the left, among what got done today: no need to say it twice. A question or a failure is other news. */
  function told(item) {
    return item.state === 'done' && !item.ask && today.some(function (r) { return r.id === item.id; });
  }

  /* The idle screen has room for five new rows, or for three and an old question. */
  function idleNew() {
    return (view.awaiting || []).concat(view.awaiting_more || []).filter(function (item) { return !told(item); }).slice(0, view.overdue && view.overdue.length ? 3 : 5);
  }

  /* Three at a time, because nobody reads a long list in passing: the newest, and the next three each
     minute. The last page is filled up from the one before, so the screen does not jump. */
  function pageNow() { return todayTop + Math.max(0, minuteNow() - todayFrom); }
  function turnTo(page) { todayTop = page; todayFrom = minuteNow() + 1; }  /* stays for at least a whole minute */
  function paintToday() {
    var n = today.length, pages = Math.ceil(n / 3) || 1, page = pageNow() % pages, from = Math.max(0, Math.min(page * 3, n - 3));
    html(el.todayRows, finishedHtml(today.slice(from, from + 3), tzMs));
    text(el.todayHead, n ? L.s_done + ' · ' + n : '');
    text(el.todayPage, pages > 1 ? fill(L.step, { a: page + 1, b: pages }) : '');
  }

  /* A question nobody answered in a day comes back alone, and the next one a minute later:
     one can be read in passing, a list of ten is furniture. */
  function paintLate() {
    var late = view.overdue || [], i = late.length ? minuteNow() % late.length : 0, row = rowsHtml(late.slice(i, i + 1), false);
    html(el.idleLate, row);
    text(el.lateCount, late.length > 1 ? fill(L.step, { a: i + 1, b: late.length }) : '');
    text(el.lateMore, el.lateCount.textContent);
    return row;
  }

  /* The rail never scrolls: when the overview is taller than the screen, drop
     old results first, then waiting sessions, then live work, but keep one of
     each for as long as possible. An emptied list gives back its heading too. */
  function fitRail() {
    var lists = [[el.recent, el.recentHead, 0], [el.late, el.lateHead, 0], [el.awaiting, el.awaitHead, 1], [el.queue, el.queueHead, 1], [el.awaiting, el.awaitHead, 0], [el.queue, el.queueHead, 0]], i, guard = 24;
    for (i = 0; i < lists.length; i++) show(lists[i][1], lists[i][0].firstChild);
    for (i = 0; i < lists.length; i++) {
      while (guard-- > 0 && lists[i][0].childNodes && lists[i][0].childNodes.length > lists[i][2] && el.rail.scrollHeight > el.rail.clientHeight + 1) {
        lists[i][0].removeChild(lists[i][0].lastChild);
        show(lists[i][1], lists[i][0].firstChild);
      }
    }
  }

  /* The rail has room for a few: say how many there are when some do not fit. */
  function countMore() {
    var all = piles(view), n = all.needs.length + all.done.length + all.late.length, hint = fill(L.see_all, { n: n });
    text(el.awaitMore, el.awaiting.childNodes && el.awaiting.childNodes.length + el.late.childNodes.length < n ? hint : '');
    text(el.idleMore, idleNew().length + Math.min(1, all.late.length) + all.done.filter(told).length < n ? hint : '');
  }

  function paintList() {
    var all = piles(view), n = armed ? armed.ids.length : all.done.length, late = all.late.length;
    text(el.allHint, view.touch ? L.all_hint : '');
    text(el.needsHead, L.needs + ' · ' + (all.needs.length + late));
    text(el.doneHead, L.only_done + ' · ' + all.done.length);
    html(el.allNeeds, (rowsHtml(all.needs, false) || (late ? '' : '<div class="none">' + esc(L.no_needs) + '</div>')) +
      (late ? '<div class="rh">' + esc(L.late + ' · ' + late) + '</div>' + rowsHtml(all.late, false) : ''));
    html(el.allDone, rowsHtml(all.done, false) || '<div class="none">' + esc(L.no_done) + '</div>');
    text(el.allClear, fill(armed ? L.clear_sure : L.clear, { n: n }));
    el.allClear.className = armed ? 'sure' : '';
    show(el.allClear, view.touch && n);
  }

  function disarm() { if (armed) { clearTimeout(armed.timer); armed = null; } }

  /* It closes by itself: the board must not stay on a list nobody is reading. */
  function keepOpen() { clearTimeout(openTimer); openTimer = setTimeout(function () { openList(false); }, 60000); }

  function openList(on) {
    disarm();
    clearTimeout(openTimer);
    opened = !!(on && view && !lost);
    if (opened) { paintList(); keepOpen(); }
    tick();
    if (!opened && view) { render(); if (view.mode !== 'idle') fitRail(); countMore(); }  /* what is hidden cannot be measured */
  }

  /* Clears what only finished, never a question; the second tap takes exactly what the first one counted. */
  function clearDone() {
    var done, i, ids = [], counted;
    if (!opened || !view.touch) return;
    done = piles(view).done;
    if (armed) {
      counted = armed.ids;
      disarm();
      for (i = 0; i < done.length; i++) if (counted.indexOf(done[i].id + ' ' + done[i].ended_at) >= 0) send('/api/dismiss', done[i].id);
      html(el.allDone, '');
      text(el.allClear, '');
      return;
    }
    for (i = 0; i < done.length; i++) ids.push(done[i].id + ' ' + done[i].ended_at);
    if (!ids.length) return;
    armed = { ids: ids, timer: setTimeout(function () { armed = null; if (opened) paintList(); }, 5000) };
    paintList();
  }

  function tick() {
    var ms = nowMs(), shown = ms + tzMs, nowS = ms / 1000, mode, fc, nodes, i, at, minute;
    if (!lost && localTime() - (lastOk || loadedAt) > LOST_MS) lost = true;
    if (lost && opened) { opened = false; rev = null; disarm(); }  /* draw it all again when the computer is back */
    mode = paintBody();
    if (view) {  /* the time comes from the computer: before its first answer there is none to show */
      text(el.idleClock, clock(shown));
      text(el.topClock, clock(shown));
      text(el.idleDate, dateLine(shown).replace(/([^,]) /g, '$1\u00a0'));  /* beside a small clock it breaks after the comma, nowhere else */
    }
    text(el.idleLinkText, lost ? L.lost : !view ? L.connecting : L.online);

    minute = minuteNow();
    if (minute !== driftMinute) {  /* nudge the idle clock so no pixel sits lit for days */
      driftMinute = minute;
      el.drift.style.webkitTransform = el.drift.style.transform =
        'translate(' + Math.round((minute * 7 % 9 - 4) * root.innerWidth / 200) + 'px,' + Math.round((minute * 5 % 7 - 3) * root.innerHeight / 200) + 'px)';
    }
    if (view && localTime() - downAt >= 3000 && minute !== lateMinute) { lateMinute = minute; paintLate(); paintToday(); }  /* never under a finger */
    nodes = document.getElementsByClassName('rt');
    for (i = 0; i < nodes.length; i++) {
      at = parseFloat(nodes[i].getAttribute('data-at'));
      text(nodes[i], isNaN(at) ? '' : nodes[i].getAttribute('data-live') === '1' ? timer(nowS - at) : ago(nowS - at));
    }
    if (mode === 'idle') {
      /* old WebViews leak: start fresh once a night, only while nothing is on screen */
      if (!lost && localTime() - loadedAt > 72e6 && new Date(shown).getUTCHours() === 4) location.reload();
      return;
    }
    fc = focusClock(view.focus, mode, nowS);
    text(el.fTime, fc.text);
    text(el.fTimeLabel, fc.label);
    el.expireBar.style.webkitTransform = el.expireBar.style.transform = 'scaleX(' + expireFraction(view, nowS).toFixed(4) + ')';
  }

  function accept(next) {
    if (!validView(next)) return false;
    if (build && next.build && next.build !== build) { location.reload(); return; }  /* new deploy: pick it up unattended */
    build = next.build || build;
    offsetMs = next.now * 1000 - localTime();
    tzMs = (next.tz_offset_min || 0) * 60000;
    lastOk = localTime(); failures = 0; lost = false;
    var rested = next.mode === 'idle' && !(view && view.mode === 'idle');
    view = next;
    if (next.lang !== shownLang) { shownLang = next.lang; setLang(next.lang); labels(); rev = null; lastUsage = lastAgenda = null; }
    var strip = usageHtml(next.usage, tzMs);
    if (strip !== lastUsage) { lastUsage = strip; el.usage.innerHTML = strip; }
    var plans = agendaHtml(next.agenda, nowMs(), tzMs);
    if (plans !== lastAgenda) { lastAgenda = plans; el.idleAgenda.innerHTML = plans; }
    today = Array.isArray(next.finished) ? next.finished.filter(finishedOk) : [];
    var listed = today.map(function (r) { return r.id; }).join();
    if (listed !== todayIds || rested) { todayIds = listed; turnTo(0); rev = null; }  /* news, or back at rest: the first page, and "your turn" drawn again without it */
    lateMinute = -1;  /* tick() draws it */
    html(el.nextUp, nextUpHtml(next.agenda, nowMs()));
    html(el.dayBar, dayHtml(next.day, next.agenda, nowMs()));
    el.idle.className = next.day && next.day.lanes ? 'l' + Math.min(3, next.day.lanes.length) : '';
    text(el.dayText, dayText(next.day));
    show(el.dayLine, !!next.day);
    text(el.cDay, next.day && isFinite(next.day.worked_s) ? shortHours(next.day.worked_s) : '–');
    var now = needs(next), ring = cue(heard, now);
    heard = now;
    if (ring === 'blocked' && opened) { opened = false; disarm(); }  /* something needs you now: show that instead */
    if (ring && next.chime && !isNight(nowMs() + tzMs)) chime(ring);
    var fresh = next.rev !== rev;
    if (fresh) { rev = next.rev; render(); if (opened) paintList(); }
    tick();
    if (fresh && next.mode !== 'idle') fitRail();
    if (fresh) countMore();
    brightness(next.mode);
    return true;
  }

  function schedule() {
    setTimeout(poll, failures ? BACKOFF_MS[Math.min(failures, BACKOFF_MS.length) - 1] : POLL_MS);
  }

  function poll() {
    var done = false, watchdog = null, x = xhr = new XMLHttpRequest();
    function finish(ok) { if (done) return; done = true; if (watchdog !== null) clearTimeout(watchdog); xhr = null; if (!ok) failures++; schedule(); }
    x.open('GET', '/api/state?t=' + Date.now() + (demo ? '&demo=' + demo : ''), true);
    x.timeout = XHR_TIMEOUT_MS;
    x.onload = function () {
      var ok = false;
      if (x.status === 200) { try { ok = accept(JSON.parse(x.responseText)) === true; } catch (e) {} }
      finish(ok);
    };
    x.onerror = x.ontimeout = x.onabort = function () { finish(false); };
    try { x.send(); } catch (e) { finish(false); }
    /* belt and braces: some old WebViews never fire ontimeout after Wi-Fi sleep */
    watchdog = setTimeout(function () { if (!done) { try { x.abort(); } catch (e) {} finish(false); } }, XHR_TIMEOUT_MS + 2000);
  }

  function send(path, id) {
    var x = new XMLHttpRequest();
    x.open('POST', path + '?id=' + encodeURIComponent(id), true);
    x.setRequestHeader('X-Tallyboard', '1');
    x.timeout = XHR_TIMEOUT_MS;
    try { x.send(); } catch (e) {}
  }

  /* Hold a "Sua vez" row to wave it away: it only leaves the list, nothing else changes. */
  var holdTimer = null, heldAt = -1200, downAt = -3000;  /* a finger the tablet forgot to lift counts as lifted after three seconds */
  function holdEnd() { downAt = -3000; if (holdTimer) { clearTimeout(holdTimer); holdTimer = null; } }
  function holdStart(event) {
    var node = event.target, id = null;
    holdEnd();
    downAt = localTime();
    if (opened) keepOpen();
    while (node && node !== document.body && !(id = node.getAttribute && node.getAttribute('data-aw'))) node = node.parentNode;
    if (!id || !view || !view.touch) return;
    holdTimer = setTimeout(function () {
      holdTimer = null; heldAt = localTime();
      node.style.display = 'none';
      send('/api/dismiss', id);
    }, 800);
  }

  /* A tap brings that session forward on the computer, or opens the whole list. */
  function onTap(event) {
    var node = event.target, id = null, act = null;
    if (localTime() - heldAt < 1200) return;  /* the click that ends a hold is not a tap */
    while (node && node !== document.body && !(id = node.getAttribute && node.getAttribute('data-id')) && !(act = node.getAttribute && node.getAttribute('data-do'))) node = node.parentNode;
    if (act === 'clear') return clearDone();
    if (act === 'next') { turnTo(pageNow() + 1); return paintToday(); }
    if (act) return openList(act === 'open');
    if (!id || !view || !view.touch) return;
    node.className += ' tap';
    setTimeout(function () { node.className = node.className.replace(' tap', ''); }, 700);
    send('/api/focus', id);
  }

  (function boot() {
    var i;
    for (i = 0; i < ids.length; i++) el[ids[i]] = document.getElementById(ids[i]);
    tick();
    setInterval(tick, 1000);
    document.addEventListener('click', onTap);
    document.addEventListener('touchstart', holdStart);
    document.addEventListener('touchend', holdEnd);
    document.addEventListener('touchmove', holdEnd);
    document.addEventListener('touchcancel', holdEnd);
    document.addEventListener('visibilitychange', function () { if (!document.hidden) { tick(); if (xhr) { try { xhr.abort(); } catch (e) {} } } });
    poll();
  })();
})(typeof window !== 'undefined' ? window : this);
