import contextlib
import importlib.util
import json
import os
import sqlite3
import sys
import tempfile
import threading
import time
import types
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
APP = HERE.parent / 'tallyboard'
sys.path.insert(0, str(APP))

import claude_app  # noqa: E402
import day  # noqa: E402
import demo  # noqa: E402
import server  # noqa: E402
import sources  # noqa: E402
from sources import Collector, DropinSource  # noqa: E402
from state import build_view, clean, error_summary, from_dropin, humanize_error, parse_time  # noqa: E402

NOW = 1_800_000_000.0


def work(state, session=None, **extra):
    """A session as the Claude Code hook would report it -> the item the board works with."""
    record = {'agent': 'codex', 'session': session or state, 'project': 'shop', 'title': 'Do the thing', 'state': state,
              'started_at': NOW - 600, 'updated_at': NOW - 60}
    if state == 'blocked':
        record.update(blocked_since=NOW - 60, reason='Asks permission to use Bash', reason_kind='approval')
    if state in ('done', 'failed'):
        record['ended_at'] = extra.pop('ended', NOW - 60)
        record['updated_at'] = record['ended_at']
    record.update(extra)
    return from_dropin(record, NOW)


class StateTest(unittest.TestCase):
    def test_parse_time_accepts_iso_and_epoch(self):
        self.assertAlmostEqual(parse_time('2027-01-15T08:00:00.000Z'), NOW)
        self.assertEqual(parse_time(NOW * 1000), NOW)
        self.assertIsNone(parse_time('soon'))
        self.assertIsNone(parse_time(None))

    def test_clean_removes_paths_controls_and_bounds_length(self):
        self.assertEqual(clean('run\n/home/someone/secret/x.py now'), 'run [local] now')
        self.assertEqual(len(clean('x' * 500, 40)), 40)
        self.assertIsNone(clean('  \n '))

    def test_error_summary_unwraps_nested_engine_json(self):
        raw = '{"type":"error","error":{"message":"{\\"error\\":{\\"message\\":\\"Model not supported.\\"}}"}}'
        self.assertEqual(error_summary(raw), 'Model not supported.')
        self.assertEqual(error_summary('plain failure'), 'plain failure')

    def view(self, *items, **config):
        return build_view(list(items), NOW, config)

    def test_idle_when_nothing_is_live(self):
        view = self.view(work('done', ended=NOW - 4000))
        self.assertEqual((view['mode'], view['focus']), ('idle', None))
        self.assertEqual(view['counts']['done'], 1)
        self.assertEqual([(a['id'], a['state']) for a in view['agents']], [('claude', 'idle'), ('codex', 'idle')])

    def test_blocked_outranks_everything_and_oldest_wait_wins(self):
        view = self.view(work('running'), work('failed'), work('blocked', 'new', blocked_since=NOW - 10),
                         work('blocked', 'old', blocked_since=NOW - 500, reason_kind='input'))
        self.assertEqual(view['mode'], 'blocked')
        self.assertEqual(view['focus']['id'], 'dropin:codex:old')
        self.assertEqual(view['counts'], {'active': 1, 'waiting': 2, 'done': 0, 'failed': 1, 'awaiting': 0, 'overdue': 0, 'projects': 1})
        self.assertEqual([i['state'] for i in view['queue']], ['blocked', 'running'])

    def test_fresh_failure_headlines_over_running_then_yields(self):
        self.assertEqual(self.view(work('running'), work('failed', ended=NOW - 30))['mode'], 'failed')
        self.assertEqual(self.view(work('running'), work('failed', ended=NOW - 400))['mode'], 'running')
        self.assertEqual(self.view(work('failed', ended=NOW - 400))['mode'], 'failed')
        self.assertEqual(self.view(work('failed', ended=NOW - 4000))['mode'], 'idle')

    def test_done_is_temporary_and_announces_its_expiry(self):
        view = self.view(work('done', ended=NOW - 60))
        self.assertEqual(view['mode'], 'done')
        self.assertEqual(view['focus_expires_at'], NOW - 60 + 300)
        self.assertEqual(self.view(work('done', ended=NOW - 301))['mode'], 'idle')

    def test_roster_is_multi_agent_and_includes_unlisted_agents(self):
        items = [work('running'), from_dropin({'agent': 'gemini', 'state': 'blocked', 'updated_at': NOW - 5, 'reason': 'Need input'}, NOW)]
        view = build_view(items, NOW, {'roster': ['claude', 'codex']})
        self.assertEqual([(a['id'], a['state']) for a in view['agents']],
                         [('claude', 'idle'), ('codex', 'running'), ('gemini', 'blocked')])

    def test_rev_ignores_the_clock_but_tracks_content(self):
        a, b = self.view(work('running')), build_view([work('running')], NOW + 5)
        self.assertEqual(a['rev'], b['rev'])
        self.assertNotEqual(a['rev'], self.view(work('running', title='Other'))['rev'])

    def test_dropin_without_heartbeat_expires(self):
        record = {'agent': 'claude', 'session': 's', 'state': 'running', 'started_at': NOW - 9000, 'updated_at': NOW - 3000}
        self.assertIsNone(from_dropin(record, NOW))
        self.assertEqual(from_dropin(dict(record, updated_at=NOW - 30), NOW)['state'], 'running')
        self.assertIsNone(from_dropin({'agent': 'claude', 'state': 'dancing', 'updated_at': NOW}, NOW))

    def test_failure_gets_a_human_headline_and_keeps_the_raw_text_secondary(self):
        raw = "The 'gpt-6.1-sol' model is not supported when using Codex with a ChatGPT account."
        self.assertEqual(humanize_error(raw), ('@err_model:gpt-6.1-sol', raw))
        self.assertEqual(humanize_error('Request failed: 429 Too Many Requests from upstream provider, retry later please')[0], '@err_limit')
        self.assertEqual(humanize_error('connect ECONNREFUSED 127.0.0.1:8787 while calling the engine endpoint for a turn')[0], '@err_network')
        self.assertEqual(humanize_error('boom'), ('boom', None))
        self.assertEqual(humanize_error(None), ('@err_unknown', None))
        self.assertEqual(humanize_error('x' * 100), ('@err_generic', 'x' * 100))
        item = from_dropin({'agent': 'codex', 'state': 'failed', 'updated_at': NOW, 'reason': '{"error":{"message":"%s"}}' % raw}, NOW)
        self.assertEqual((item['reason'], item['reason_raw']), ('@err_model:gpt-6.1-sol', raw))
        own = from_dropin({'agent': 'claude', 'state': 'failed', 'updated_at': NOW, 'summary': 'Testes quebraram', 'reason': 'exit 1'}, NOW)
        self.assertEqual((own['reason'], own['reason_raw']), ('Testes quebraram', 'exit 1'))

    def test_action_required_starts_strong_then_settles_into_ambient(self):
        blocked = lambda seconds, **extra: work('blocked', started_at=NOW - 5000, blocked_since=NOW - seconds, **extra)
        self.assertEqual(self.view(blocked(30))['alert'], 'strong')
        self.assertEqual(self.view(blocked(900))['alert'], 'ambient')
        self.assertEqual(self.view(blocked(900), alert_strong_s=1200)['alert'], 'strong')
        self.assertIsNone(self.view(work('running'))['alert'])
        # anything new happening next to an old wait makes it loud again
        self.assertEqual(self.view(blocked(900), work('running', started_at=NOW - 20))['alert'], 'strong')
        self.assertEqual(self.view(blocked(900), work('done', ended=NOW - 20))['alert'], 'strong')

    def test_a_change_without_a_new_timestamp_still_rearms_the_alert(self):
        memory = {}
        old = work('blocked', 'a', started_at=NOW - 5000, blocked_since=NOW - 900)
        other = work('blocked', 'b', started_at=NOW - 5000, blocked_since=NOW - 800, reason_kind='input')
        build = lambda at, *items: build_view(list(items), at, memory=memory)
        self.assertEqual(build(NOW, old, other)['alert'], 'ambient')
        self.assertEqual(build(NOW + 3, old, other)['alert'], 'ambient')
        self.assertEqual(build(NOW + 6, old)['alert'], 'strong')          # the other request was answered
        self.assertEqual(build(NOW + 100, old)['alert'], 'strong')
        self.assertEqual(build(NOW + 6 + 181, old)['alert'], 'ambient')   # and it settles again
        build(NOW + 200, work('running'))
        self.assertEqual(memory, {})

    def test_every_demo_scenario_builds(self):
        modes = {name: build_view(demo.scenario(name, NOW)[1], NOW)['mode'] for name in demo.SCENARIOS}
        self.assertEqual(modes, {'team': 'running', 'plan': 'running', 'asks': 'done', 'idle': 'idle', 'running': 'running', 'blocked': 'blocked', 'question': 'blocked', 'ambient': 'blocked',
                                 'waiting': 'idle', 'overdue': 'idle', 'finished': 'idle', 'done': 'done', 'failed': 'failed', 'multi': 'blocked'})
        agenda, usage = demo.extras('idle', NOW)
        started = lambda at: demo.scenario('running', at)[1][0]['started_at']
        self.assertEqual(started(NOW + 1), started(NOW + 30))  # pinned to the minute: the timer ticks instead of snapping back
        self.assertEqual((len(agenda['events']), len(usage['windows'])), (3, 3))
        rows = demo.finished('finished', NOW)
        self.assertTrue(rows and all(row['at'] < NOW and row['title'] for row in rows))
        self.assertIsNone(demo.finished('idle', NOW))


class SourcesTest(unittest.TestCase):
    def test_dropin_directory_ignores_garbage_and_oversized_files(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / 'ok.json').write_text(json.dumps({'agent': 'claude', 'state': 'running', 'updated_at': NOW}))
            (root / 'bad.json').write_text('{not json')
            (root / 'big.json').write_text(json.dumps({'agent': 'x', 'state': 'running', 'updated_at': NOW, 'pad': 'x' * 20000}))
            (root / 'note.txt').write_text('ignored')
            self.assertEqual([i['agent'] for i in DropinSource(root).read(NOW)], ['claude'])
        self.assertEqual(DropinSource(root).read(NOW), [])

    def test_collector_merges_sources(self):
        class Fixed:
            def __init__(self, value): self.value = value
            def read(self): return self.value
        self.assertEqual(Collector(Fixed(['a']), extra=[Fixed(['b'])]).snapshot(), ['a', 'b'])


class ServerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        class Empty:
            def snapshot(self): return []
        cls.httpd = ThreadingHTTPServer(('127.0.0.1', 0), server.make_handler(server.Console(Empty(), allow_demo=True), server.make_logger('/nonexistent')))
        cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def get(self, path, method='GET', headers=None):
        request = urllib.request.Request('http://127.0.0.1:%d%s' % (self.port, path), method=method, headers=headers or {})
        try:
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=5) as response:
                return response.status, response.headers, response.read()
        except urllib.error.HTTPError as error:
            with error:
                return error.code, error.headers, error.read()

    def test_serves_the_console_and_its_assets(self):
        status, headers, body = self.get('/')
        self.assertEqual(status, 200)
        self.assertIn(b'/console.js', body)
        self.assertEqual(headers['Cache-Control'], 'no-store')
        self.assertIn("default-src 'self'", headers['Content-Security-Policy'])
        self.assertEqual(self.get('/console.css')[0], 200)
        self.assertEqual(self.get('/console.js')[0], 200)

    def test_state_is_idle_without_sources(self):
        view = json.loads(self.get('/api/state')[2])
        self.assertEqual((view['v'], view['mode'], view['demo']), (1, 'idle', None))
        self.assertTrue(view['build'])
        self.assertIn('tz_offset_min', view)

    def test_demo_scenarios_are_labelled_and_bring_sample_extras(self):
        view = json.loads(self.get('/api/state?demo=blocked')[2])
        self.assertEqual((view['mode'], view['demo']), ('blocked', 'blocked'))
        self.assertEqual((len(view['agenda']['events']), view['usage']['windows'][0]['label']), (3, '@u_5h'))

    def test_status_probe_answers(self):
        self.assertIn('uptime_seconds', json.loads(self.get('/status')[2]))

    def test_read_only_and_closed_by_default(self):
        for method in ('POST', 'PUT', 'DELETE', 'PATCH'):
            self.assertEqual(self.get('/api/state', method=method)[0], 405, method)
        self.assertEqual(self.get('/static/../server.py')[0], 404)
        self.assertEqual(self.get('/server.py')[0], 404)
        self.assertEqual(self.get('/', headers={'Host': 'evil.example.com'})[0], 403)

    def test_only_private_ipv4_clients_and_hosts(self):
        self.assertTrue(server.is_private('192.168.0.132'))
        self.assertTrue(server.is_private('::ffff:10.0.0.4'))
        for outside in ('8.8.8.8', '2001:db8::1', 'not-an-ip'):
            self.assertFalse(server.is_private(outside))
        self.assertTrue(server.host_allowed('192.168.0.20:5199'))
        self.assertTrue(server.host_allowed('my-laptop.local:5199'))
        self.assertFalse(server.host_allowed(None))

    def test_broken_config_never_takes_the_display_down(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'config.json'
            path.write_text('{oops')
            self.assertEqual(server.load_config(path), {})
            path.write_text(json.dumps({'done_ttl': 60, 'surprise': 1}))
            self.assertEqual(server.load_config(path), {'done_ttl': 60})


class TabletTest(unittest.TestCase):
    """The minder drives ADB; here ADB is a script of canned answers."""

    def make(self, answers, view=None, seen=None):
        import tablet
        calls = []

        class Done:
            def __init__(self, out, code=0): self.stdout, self.returncode = out, code

        def run(command, **_):
            args = command[1:]
            calls.append(args)
            for prefix, out in answers:
                if args[:len(prefix)] == prefix:
                    return Done(out)
            return Done('', 1)

        class FakeConsole:
            tablet_seen = seen
            def state(self): return view or {'mode': 'idle', 'alert': None}

        with tempfile.TemporaryDirectory() as folder:
            cfg = Path(folder) / 'config.json'
            cfg.write_text(json.dumps({'tablet': {'serial': 'G000TEST01', 'recover_after_s': 60}}))
            minder = tablet.Tablet(tablet.load(cfg), FakeConsole(), 5199, folder, run=run, clock=lambda: 1000.0)
        minder.adb_path = 'adb'
        minder.mac_address_for = lambda transport: '192.168.0.9'
        return minder, calls

    WIFI = [(['devices'], 'List of devices attached\n192.168.0.50:5555\tdevice\nother:5555\tdevice\nPHONE1\tdevice'),
            (['-s', '192.168.0.50:5555', 'shell', 'getprop'], 'G000TEST01')]

    def test_config_must_name_one_valid_device(self):
        import tablet
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'config.json'
            for bad in ({}, {'tablet': {}}, {'tablet': {'serial': 'x; reboot'}}, {'tablet': 'G000TEST01'}):
                path.write_text(json.dumps(bad))
                self.assertIsNone(tablet.load(path), bad)
            path.write_text(json.dumps({'tablet': {'serial': 'G000TEST01', 'brightness': {'idle': 30, 'blocked': 999, 'nope': 5}}}))
            loaded = tablet.load(path)
            self.assertEqual((loaded['levels']['idle'], loaded['levels']['blocked'], loaded['package']), (30, 255, 'de.ozerov.fully'))

    def test_backlight_follows_the_screen(self):
        import tablet
        levels = tablet.DEFAULT_LEVELS
        self.assertEqual(tablet.level_for({'mode': 'idle'}, levels, 14), levels['idle'])
        self.assertEqual(tablet.level_for({'mode': 'idle'}, levels, 2), levels['night'])
        self.assertEqual(tablet.level_for({'mode': 'blocked', 'alert': 'strong'}, levels, 2), levels['blocked'])
        self.assertEqual(tablet.level_for({'mode': 'blocked', 'alert': 'ambient'}, levels, 14), levels['ambient'])
        self.assertEqual(tablet.level_for({'mode': 'running'}, levels, 14), levels['active'])

    def test_only_the_configured_tablet_is_touched_and_a_silent_one_is_brought_back(self):
        minder, calls = self.make(self.WIFI + [(['-s', '192.168.0.50:5555', 'shell', 'settings'], '')], seen=900.0)
        result = minder.step(hour=14)
        self.assertIn('brightness=170', result)
        self.assertIn('recover=http://192.168.0.9:5199/', result)
        self.assertTrue(all(c[:2] != ['-s', 'PHONE1'] and c[:2] != ['-s', 'other:5555'] or c[2:4] == ['shell', 'getprop'] for c in calls))
        self.assertFalse(any(c[:2] == ['-s', 'PHONE1'] for c in calls))
        start = [c for c in calls if 'am' in c][0]
        self.assertEqual(start[-6:], ['-n', 'de.ozerov.fully/.MainActivity', '-a', 'android.intent.action.VIEW', '-d', 'http://192.168.0.9:5199/'])

    def test_a_tablet_that_left_the_kiosk_is_brought_back_after_a_grace_period(self):
        import tablet
        away = self.WIFI + [(['-s', '192.168.0.50:5555', 'shell', 'settings'], ''),
                            (['-s', '192.168.0.50:5555', 'shell', 'dumpsys'], '  mCurrentFocus=Window{1 u0 com.launcher/com.launcher.Home}')]
        now = [1000.0]
        minder, calls = self.make(away, seen=1000.0)
        minder.clock = lambda: now[0]
        minder.console.tablet_seen = 1000.0
        self.assertNotIn('recover', minder.step(hour=14))      # just left: maybe someone is using the tablet
        now[0] = 1070.0
        minder.console.tablet_seen = 1069.0                     # still polling from the background
        self.assertIn('recover=http://192.168.0.9:5199/', minder.step(hour=14))
        home, calls = self.make(self.WIFI + [(['-s', '192.168.0.50:5555', 'shell', 'settings'], ''),
                                             (['-s', '192.168.0.50:5555', 'shell', 'dumpsys'], '  mCurrentFocus=Window{1 u0 de.ozerov.fully/de.ozerov.fully.FullyActivity}')], seen=995.0)
        home.step(hour=14)
        self.assertIsNone(home.away_since)

    def test_a_silent_kiosk_is_reloaded_fast_then_restarted_and_refreshed_nightly(self):
        front = self.WIFI + [(['-s', '192.168.0.50:5555', 'shell', 'settings'], ''),
                             (['-s', '192.168.0.50:5555', 'shell', 'dumpsys'], '  mCurrentFocus=Window{1 u0 de.ozerov.fully/de.ozerov.fully.FullyActivity}')]
        now = [1000.0]
        minder, calls = self.make(front, seen=990.0)
        minder.clock = lambda: now[0]
        self.assertNotIn('recover', minder.step(hour=14))       # 10 s of silence is just a slow poll
        results = []
        for _ in range(3):                                      # silent for good: an error page never retries
            now[0] += 45
            results.append(minder.step(hour=14))
        self.assertTrue(all('recover=' in r for r in results))
        self.assertEqual(['restart' in r for r in results], [False, False, True])
        self.assertIn(['-s', '192.168.0.50:5555', 'shell', 'am', 'force-stop', 'de.ozerov.fully'], calls)
        minder.console.tablet_seen = now[0]                     # healthy again
        self.assertNotIn('recover', minder.step(hour=14))
        self.assertIn('recover=', minder.step(hour=5))          # hygiene reload, once a night
        self.assertNotIn('recover', minder.step(hour=5))

    def test_a_polling_tablet_is_left_alone_and_an_unreachable_one_is_harmless(self):
        minder, calls = self.make(self.WIFI + [(['-s', '192.168.0.50:5555', 'shell', 'settings'], '')], seen=990.0)
        self.assertEqual(minder.step(hour=14), 'brightness=170')
        self.assertEqual(minder.step(hour=14), 'ok')
        self.assertFalse(any('am' in c for c in calls))
        gone, calls = self.make([(['devices'], 'List of devices attached\n')])
        self.assertEqual(gone.step(hour=14), 'unreachable')
        self.assertTrue(all(c[0] in ('devices', 'connect') for c in calls))


class HookTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location('claude_code_hook', str(APP / 'hooks' / 'claude_code_hook.py'))
        cls.hook = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.hook)

    def test_claude_session_lifecycle(self):
        event = lambda name, **extra: dict({'hook_event_name': name, 'session_id': 's1', 'cwd': str(HERE)}, **extra)
        record = self.hook.apply(event('UserPromptSubmit', prompt='Build the console\nmore'), None, NOW)
        self.assertEqual((record['state'], record['title'], record['agent']), ('running', 'Build the console', 'claude'))
        record = self.hook.apply(event('Notification', notification_type='permission_prompt', message='Claude needs your permission to use Bash'), record, NOW + 5)
        self.assertEqual((record['state'], record['blocked_since']), ('blocked', NOW + 5))
        record = self.hook.apply(event('PostToolUse'), record, NOW + 9)
        self.assertEqual(record['state'], 'running')
        record = self.hook.apply(event('Stop'), record, NOW + 20)
        self.assertEqual((record['state'], record['ended_at']), ('done', NOW + 20))
        self.assertEqual(self.hook.apply(event('Notification', message='waiting for input'), record, NOW + 90)['state'], 'done')
        self.assertEqual(from_dropin(record, NOW + 21)['duration_s'], 20)
        self.assertIsNone(self.hook.apply(event('SessionEnd'), record, NOW + 99))

    def test_claude_waits_are_reported_from_every_signal_it_may_send(self):
        event = lambda name, **extra: dict({'hook_event_name': name, 'session_id': 's2', 'cwd': str(HERE)}, **extra)
        running = self.hook.apply(event('UserPromptSubmit', prompt='Go'), None, NOW)
        asked = self.hook.apply(event('PermissionRequest', tool_name='Bash'), running, NOW + 3)
        self.assertEqual((asked['state'], asked['reason'], asked['reason_kind']), ('blocked', '@permission:Bash', 'approval'))
        again = self.hook.apply(event('Notification', notification_type='permission_prompt', message='Claude needs your permission to use Bash'), asked, NOW + 4)
        self.assertEqual(again['blocked_since'], NOW + 3)
        question = self.hook.apply(event('PreToolUse', tool_name='AskUserQuestion'), running, NOW + 3)
        self.assertEqual((question['state'], question['reason_kind']), ('blocked', 'input'))
        self.assertEqual(self.hook.apply(event('PreToolUse', tool_name='Bash'), running, NOW + 3)['state'], 'running')
        self.assertEqual(self.hook.apply(event('PostToolUse', tool_name='AskUserQuestion'), question, NOW + 9)['state'], 'running')
        self.assertIsNone(self.hook.apply(event('PermissionRequest', tool_name='Bash'), None, NOW))

    def test_hook_says_what_the_session_is_doing_without_leaking_commands(self):
        event = lambda name, **extra: dict({'hook_event_name': name, 'session_id': 's3', 'cwd': str(HERE)}, **extra)
        running = self.hook.apply(event('UserPromptSubmit', prompt='Go'), None, NOW)
        self.assertEqual(running['detail'], '@thinking')
        doing = lambda tool, **given: self.hook.apply(event('PreToolUse', tool_name=tool, tool_input=given), running, NOW + 1)['detail']
        self.assertEqual(doing('Bash', command='curl -H "Authorization: secret" x', description='Run the  tests'), 'Run the tests')
        self.assertEqual(doing('Bash', command='rm x'), '@command')
        self.assertEqual(doing('Edit', file_path='/home/x/private/state.py'), '@editing:state.py')
        self.assertEqual(doing('Read', file_path='/a/b.md'), '@reading:b.md')
        self.assertEqual(doing('mcp__Claude_Browser__navigate'), '@browser')
        self.assertEqual(doing('mcp__d06d04ad-389a-4dcd-b114-7100dcaf6f86__reply'), '@connector')
        long_name = {'hook_event_name': 'PreToolUse', 'cwd': '/tmp', 'tool_name': 'mcp__a_connector_with_quite_a_long_server_name__do'}
        with mock.patch.object(self.hook, 'project_of', side_effect=AssertionError('the project is known: do not run git again')):
            after = self.hook.apply(long_name, {'state': 'running', 'project': 'shop'}, NOW)
        self.assertEqual((after['project'], after['detail']), ('shop', '@using:a connector with quite a long server nam'))
        self.assertEqual(doing('SomethingNew'), '@thinking')
        asked = self.hook.apply(event('PermissionRequest', tool_name='Bash'), running, NOW + 2)
        self.assertEqual(self.hook.apply(event('PreToolUse', tool_name='Read', tool_input={}), asked, NOW + 3)['state'], 'running')
        self.assertIsNone(self.hook.apply(event('Stop'), running, NOW + 9)['detail'])
        # seen live: a question fires PreToolUse, then PermissionRequest, then a permission_prompt notice
        question = self.hook.apply(event('PreToolUse', tool_name='AskUserQuestion'), running, NOW + 3)
        question = self.hook.apply(event('PermissionRequest', tool_name='AskUserQuestion'), question, NOW + 3)
        question = self.hook.apply(event('Notification', notification_type='permission_prompt', message='Claude needs your permission to use AskUserQuestion'), question, NOW + 9)
        self.assertEqual((question['reason_kind'], question['reason'], question['blocked_since']), ('input', '@question', NOW + 3))

    def test_the_board_lists_the_agents_it_is_wired_to(self):
        self.assertEqual(server.Console(Collector(DropinSource('/nonexistent'))).state()['mode'], 'idle')
        idle = build_view([], NOW, {'roster': ['claude'], 'available_agents': ['claude']})
        self.assertEqual([(a['id'], a['available']) for a in idle['agents']], [('claude', True)])

    def test_finished_claude_turns_are_listed_as_your_turn_until_answered(self):
        app = 'local_d1bfe26a-6531-4d1d-b507-09dc7ba9bf93'
        record = {'agent': 'claude', 'session': 's9', 'state': 'done', 'awaiting': True, 'project': 'p', 'title': 'last prompt',
                  'session_title': 'My session', 'app_session': app, 'started_at': NOW - 900, 'updated_at': NOW - 600, 'ended_at': NOW - 600}
        item = from_dropin(record, NOW)
        self.assertEqual((item['awaiting'], item['touch'], item['session_title']), (True, True, 'My session'))
        view = build_view([item], NOW)
        self.assertEqual((view['mode'], len(view['awaiting']), view['recent'], view['counts']['awaiting']), ('idle', 1, [], 1))
        fresh = build_view([from_dropin(dict(record, ended_at=NOW - 30, updated_at=NOW - 30), NOW)], NOW)
        self.assertEqual((fresh['mode'], fresh['awaiting']), ('done', []))  # still the green headline, not listed twice
        self.assertEqual(build_view([from_dropin(dict(record, ended_at=NOW - 30000, updated_at=NOW - 30000), NOW)], NOW)['awaiting'], [])
        self.assertFalse(from_dropin(dict(record, app_session='local_x; rm -rf /'), NOW)['touch'])
        self.assertFalse(from_dropin(dict(record, awaiting='yes'), NOW)['awaiting'])

    def test_a_tap_can_only_open_a_session_the_agent_reported(self):
        app = 'local_d1bfe26a-6531-4d1d-b507-09dc7ba9bf93'
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / 'a.json').write_text(json.dumps({'agent': 'claude', 'session': 's9', 'state': 'running', 'app_session': app,
                                                             'updated_at': __import__('time').time()}))
            opened = []
            console = server.Console(Collector(DropinSource(folder)), allow_focus=True, opener=opened.append)
            self.assertTrue(console.focus('dropin:claude:s9'))
            self.assertFalse(console.focus('dropin:claude:other'))
            self.assertFalse(console.focus(app))
            self.assertEqual(opened, ['claude://claude.ai/epitaxy/' + app])
            off = server.Console(Collector(DropinSource(folder)), opener=opened.append)
            self.assertFalse(off.focus('dropin:claude:s9'))
            self.assertEqual(len(opened), 1)

    def test_a_hold_waves_a_waiting_session_away_until_its_next_turn(self):
        import time as clock
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'a.json'
            ended = clock.time() - 600
            write = lambda at: path.write_text(json.dumps({'agent': 'claude', 'session': 's9', 'state': 'done', 'awaiting': True,
                                                          'started_at': at - 60, 'ended_at': at, 'updated_at': at}))
            write(ended)
            make = lambda **kw: server.Console(Collector(DropinSource(folder), min_interval=0), **kw)
            console = make(allow_focus=True)
            self.assertEqual(len(console.state()['awaiting']), 1)
            self.assertFalse(console.dismiss('dropin:claude:other'))
            self.assertTrue(console.dismiss('dropin:claude:s9'))
            self.assertEqual(console.state()['awaiting'], [])
            write(ended + 300)  # the session spoke again: it is the person's turn again
            self.assertEqual(len(console.state()['awaiting']), 1)
            self.assertFalse(make().dismiss('dropin:claude:s9'))

    def test_every_waiting_session_reaches_the_page_and_an_old_page_still_reads_the_answer(self):
        many = [from_dropin({'agent': 'claude', 'session': 's%d' % n, 'state': 'done', 'updated_at': NOW - 600 - n, 'awaiting': True, 'ask': 'Ok?' if n == 60 else None}, NOW) for n in range(70)]
        view = build_view(many, NOW)
        self.assertEqual((len(view['awaiting']), len(view['awaiting_more']), view['counts']['awaiting']), (5, 60, 70))  # a page loaded before an update takes 5 at most
        self.assertEqual((view['awaiting'][0]['ask'], view['awaiting_more'][0]['state']), ('Ok?', 'done'))
        self.assertNotIn(None, view['awaiting_more'][0].values())  # sent every few seconds: only what is filled in
        self.assertEqual(build_view([], NOW)['awaiting_more'], [])

    def test_a_question_waits_a_week_and_finished_work_six_hours(self):
        row = lambda n, hours, **extra: from_dropin(dict({'agent': 'claude', 'session': n, 'state': 'done', 'updated_at': NOW - hours * 3600, 'awaiting': True}, **extra), NOW)
        view = build_view([row('new', 1), row('old', 7), row('asks', 7, ask='Ok?'), row('asked', 30, ask='Ok?'), row('older', 100, ask='Go?'), row('gone', 200, ask='Ok?')], NOW)
        names = lambda key: [i['id'].split(':')[-1] for i in view[key]]
        self.assertEqual((names('awaiting'), names('overdue')), (['asks', 'new'], ['asked', 'older']))
        self.assertEqual((view['counts']['awaiting'], view['counts']['overdue'], view['mode']), (2, 2, 'idle'))  # the number on the board is today's
        self.assertNotIn(None, view['overdue'][0].values())
        self.assertEqual(len(build_view([row('q%d' % n, 30, ask='Ok?') for n in range(70)], NOW)['overdue']), 60)

    def test_a_row_waved_off_stays_off_after_a_restart_and_a_source_that_blinks(self):
        rows = lambda *ids: [from_dropin({'agent': 'claude', 'session': n, 'state': 'done', 'updated_at': NOW - 600, 'awaiting': True}, NOW) for n in ids]
        with tempfile.TemporaryDirectory() as folder:
            feed = [rows('a', 'b')]

            class Fixed:
                def snapshot(self): return feed[0]

            make = lambda: server.Console(Fixed(), config_path=Path(folder) / 'config.json', clock=lambda: NOW, allow_focus=True)
            shown = lambda console: [i['id'].split(':')[-1] for i in console.state()['awaiting']]
            console = make()
            self.assertTrue(console.dismiss('dropin:claude:a'))
            feed[0] = []
            console.state()
            feed[0] = rows('a', 'b')
            self.assertEqual((shown(console), shown(make())), (['b'], ['b']))
            (Path(folder) / 'dismissed.json').write_text('{"dropin:claude:a": "x", "y": [')
            self.assertEqual(shown(make()), ['a', 'b'])  # a damaged file only forgets
            (Path(folder) / 'dismissed.json').write_text(json.dumps({'old': NOW - 9 * 86400, 'odd': 'x', 'dropin:claude:a': NOW - 600}))
            console = make()
            self.assertEqual(shown(console), ['b'])
            console.dismiss('dropin:claude:b')
            self.assertEqual(sorted(json.loads((Path(folder) / 'dismissed.json').read_text())), ['dropin:claude:a', 'dropin:claude:b'])

    def test_a_question_waved_off_stays_off_for_as_long_as_it_could_be_listed(self):
        time = [NOW]
        row = lambda n, at: from_dropin({'agent': 'claude', 'session': n, 'state': 'done', 'updated_at': at, 'awaiting': True, 'ask': 'Ok?'}, time[0])
        with tempfile.TemporaryDirectory() as folder:
            feed = [[row('a', NOW - 600)]]

            class Fixed:
                def snapshot(self): return feed[0]

            make = lambda: server.Console(Fixed(), config_path=Path(folder) / 'config.json', clock=lambda: time[0], allow_focus=True)
            shown = lambda console: [i['id'].split(':')[-1] for name in ('awaiting', 'overdue') for i in console.state()[name]]
            self.assertTrue(make().dismiss('dropin:claude:a'))
            feed[0] = [row('a', NOW - 597)]  # the app's own record of the same end, read by its own clock
            self.assertEqual(shown(make()), [])
            time[0] = NOW + 5 * 86400
            feed[0] = [row('a', NOW - 597), row('b', NOW + 5 * 86400 - 60)]
            console = make()
            self.assertTrue(console.dismiss('dropin:claude:b'))
            self.assertEqual((shown(console), shown(make())), ([], []))
            feed[0] = [row('a', NOW - 500)]  # another turn ended: it is the person's turn again
            self.assertEqual(shown(make()), ['a'])

    def test_hook_marks_your_turn_and_finds_the_desktop_session(self):
        event = lambda name, **extra: dict({'hook_event_name': name, 'session_id': 'cli-1', 'cwd': str(HERE)}, **extra)
        done = self.hook.apply(event('Stop'), self.hook.apply(event('UserPromptSubmit', prompt='Go'), None, NOW), NOW + 5)
        self.assertTrue(done['awaiting'])
        self.assertFalse(self.hook.apply(event('UserPromptSubmit', prompt='Again'), done, NOW + 9)['awaiting'])
        noticed = self.hook.apply(event('UserPromptSubmit', prompt='<task-notification>\n<status>done</status>'), self.hook.apply(event('UserPromptSubmit', prompt='Real ask'), None, NOW), NOW + 50)
        self.assertEqual((noticed['title'], noticed['started_at'], noticed['state']), ('Real ask', NOW, 'running'))
        self.assertEqual(self.hook.apply(event('UserPromptSubmit', prompt='<pasted_content id="1">\nx\n</pasted_content>\nFaça isso'), None, NOW)['title'], 'Faça isso')
        self.assertEqual(self.hook.apply(event('UserPromptSubmit', prompt='<!-- reply -->\n> citação da resposta anterior\n\ntestei e funcionou'), None, NOW)['title'], 'testei e funcionou')
        with tempfile.TemporaryDirectory() as folder:
            nested = Path(folder) / 'a' / 'b'
            nested.mkdir(parents=True)
            (nested / 'local_1.json').write_text(json.dumps({'sessionId': 'local_1', 'cliSessionId': 'cli-1', 'title': 'Sidebar name'}))
            (nested / 'local_2.json').write_text(json.dumps({'sessionId': 'local_2', 'cliSessionId': 'cli-2', 'note': 'mentions cli-1'}))
            self.assertEqual(self.hook.desktop_session('cli-1', Path(folder)), ('local_1', 'Sidebar name'))
            self.assertEqual(self.hook.desktop_session('cli-9', Path(folder)), (None, None))

    def test_injected_blocks_never_become_the_task(self):
        event = lambda prompt: {'hook_event_name': 'UserPromptSubmit', 'session_id': 's4', 'cwd': str(HERE), 'prompt': prompt}
        reminder = '<system-reminder>\nThe user started this session without a folder.\n</system-reminder>'
        self.assertEqual(self.hook.apply(event(reminder + '\ntidy the shelf'), None, NOW)['title'], 'tidy the shelf')
        notice = '<side-sessions-event kind="turn">\nThe session "x" finished a turn.\n</side-sessions-event>\n' + reminder
        running = self.hook.apply(event('tidy the shelf'), None, NOW)
        self.assertEqual(self.hook.apply(event(notice), running, NOW + 9)['title'], 'tidy the shelf')
        self.assertIsNone(self.hook.apply(event(notice), None, NOW)['title'])

    def test_a_blocked_session_says_what_it_wants(self):
        event = lambda name, **extra: dict({'hook_event_name': name, 'session_id': 's7', 'cwd': str(HERE)}, **extra)
        running = self.hook.apply(event('UserPromptSubmit', prompt='Go'), None, NOW)
        questions = {'questions': [{'question': 'Which color?'}, {'question': 'And the name?'}]}
        self.assertEqual(self.hook.apply(event('PreToolUse', tool_name='AskUserQuestion', tool_input=questions), running, NOW + 1, answers=True)['reason'], 'Which color? (+1)')
        self.assertEqual(self.hook.apply(event('PreToolUse', tool_name='AskUserQuestion', tool_input=questions), running, NOW + 1)['reason'], '@question')
        wants = self.hook.apply(event('PermissionRequest', tool_name='Bash', tool_input={'command': 'rm -rf secret', 'description': 'Delete the build folder'}), running, NOW + 1)
        self.assertEqual(wants['reason'], '@permission_for:Delete the build folder')
        after = self.hook.apply(event('Notification', notification_type='permission_prompt', message='Claude needs your permission to use Bash'), wants, NOW + 2)
        self.assertEqual(after['reason'], wants['reason'])

    def test_plan_follows_the_agents_own_checklist(self):
        event = lambda name, **extra: dict({'hook_event_name': name, 'session_id': 's5', 'cwd': str(HERE)}, **extra)
        call = lambda record, **given: self.hook.apply(event('PreToolUse', tool_name='mcp__ccd_turn__update_plan', tool_input=given), record, NOW + 1)
        states = lambda record: [step['s'] for step in record['plan']]
        running = self.hook.apply(event('UserPromptSubmit', prompt='Go'), None, NOW)
        self.assertIsNone(call(running, advance=True)['plan'])
        planned = call(running, items=[{'content': 'a', 'status': 'in_progress'}, {'content': 'b', 'status': 'pending'}, {'content': 'c', 'status': 'pending'}, 'junk'])
        self.assertEqual((states(planned), planned['detail']), (['now', 'next', 'next'], '@thinking'))
        second = call(planned, advance=True)
        self.assertEqual(states(second), ['done', 'now', 'next'])
        self.assertEqual(states(call(second, done=[2], start=3)), ['done', 'done', 'now'])
        self.assertEqual(states(call(second, start=3)), ['done', 'next', 'now'])
        self.assertEqual(states(call(second, done=['x', 99, 0], start=True)), ['done', 'now', 'next'])
        last = call(call(second, advance=True), advance=True)
        self.assertEqual(states(last), ['done', 'done', 'now'])  # the turn's end closes the last step
        self.assertEqual(states(self.hook.apply(event('Stop'), last, NOW + 5)), ['done', 'done', 'done'])
        self.assertEqual(states(self.hook.apply(event('Stop', last_assistant_message='May I?'), last, NOW + 5)), ['done', 'done', 'now'])
        self.assertIsNone(self.hook.apply(event('UserPromptSubmit', prompt='Something else'), last, NOW + 9)['plan'])
        item = from_dropin(dict(planned, plan=[{'t': '/Users/x/secret y', 's': 'odd'}, 7]), NOW + 2)
        self.assertEqual(item['plan'], [{'t': '[local] y', 's': 'next'}])

    def test_the_closing_question_is_what_the_board_shows(self):
        closing = self.hook.closing
        self.assertEqual(closing('Done.\n\n**May I publish** [the page](http://x)?'), ('May I publish the page?', None))
        self.assertEqual(closing('## All good\n\n- item\n```bash\nrm x?\n```'), (None, 'All good'))
        self.assertEqual(closing('a ' * 150 + '. Go on?'), ('Go on?', None))
        for nothing in (None, '', '```\nx\n```'):
            self.assertEqual(closing(nothing), (None, None))
        event = lambda name, **extra: dict({'hook_event_name': name, 'session_id': 's6', 'cwd': str(HERE)}, **extra)
        running = self.hook.apply(event('UserPromptSubmit', prompt='Go'), None, NOW)
        asked = self.hook.apply(event('Stop', last_assistant_message='May I?'), running, NOW + 5, answers=True)
        silent = self.hook.apply(event('Stop', last_assistant_message='May I?'), running, NOW + 5)
        self.assertEqual((silent['ask'], silent['said'], silent['awaiting']), (None, None, True))  # off unless config.json says "answers": true
        self.assertEqual((asked['ask'], from_dropin(asked, NOW + 6)['ask']), ('May I?', 'May I?'))
        self.assertIsNone(self.hook.apply(event('UserPromptSubmit', prompt='Yes'), asked, NOW + 9)['ask'])
        busy = self.hook.apply(event('Stop', background_tasks=[{'type': 'subagent', 'status': 'running'}]), running, NOW + 5)
        self.assertEqual((busy['state'], busy['awaiting']), ('running', False))
        shell = self.hook.apply(event('Stop', background_tasks=[{'type': 'shell', 'status': 'running'}]), running, NOW + 5)
        self.assertEqual((shell['state'], shell['awaiting']), ('done', True))
        done = lambda sid, ended, ask: from_dropin({'agent': 'claude', 'session': sid, 'state': 'done', 'awaiting': True, 'ask': ask,
                                                    'updated_at': NOW - ended, 'ended_at': NOW - ended}, NOW)
        waiting = build_view([done('new', 600, None), done('old', 900, 'May I?')], NOW)['awaiting']
        self.assertEqual([i['id'][-3:] for i in waiting], ['old', 'new'])  # a direct question comes first

    def test_parallel_hooks_do_not_lose_the_plan(self):
        import subprocess
        with tempfile.TemporaryDirectory() as folder:
            script = str(APP / 'hooks' / 'claude_code_hook.py')
            env = dict(os.environ, TALLYBOARD_STATE_DIR=folder, HOME=folder)
            def fire(name, **extra):
                body = json.dumps(dict({'hook_event_name': name, 'session_id': 'par', 'cwd': folder}, **extra)).encode()
                process = subprocess.Popen([sys.executable, script], stdin=subprocess.PIPE, env=env)
                process.stdin.write(body); process.stdin.close()
                return process
            fire('UserPromptSubmit', prompt='Go').wait()
            plan = {'items': [{'content': str(n), 'status': 'pending'} for n in range(12)]}
            fire('PreToolUse', tool_name='mcp__ccd_turn__update_plan', tool_input=plan).wait()
            calls = [fire('PreToolUse', tool_name='mcp__ccd_turn__update_plan', tool_input={'done': [n]}) for n in range(1, 9)]
            calls += [fire('PreToolUse', tool_name='Bash', tool_input={}) for _ in range(4)]
            for process in calls:
                process.wait()
            path = Path(folder) / 'agents.d' / 'claude--par.json'
            self.assertEqual([s['s'] for s in json.loads(path.read_text())['plan']].count('done'), 8)
            fire('Stop').wait()
            row = json.loads((Path(folder) / 'turns.jsonl').read_text())
            self.assertEqual((sorted(row), row['id']), (['e', 'id', 's'], 'par'))

    def test_waiting_for_an_answer_is_not_work(self):
        turn = self.hook.stretch
        running = {'state': 'running', 'session': 'abc', 'started_at': NOW, 'active_since': NOW}
        blocked = dict(running, state='blocked')
        self.assertEqual(turn(running, blocked, NOW + 60), {'s': NOW, 'e': NOW + 60, 'id': 'abc', 'part': True})
        resumed = dict(blocked, state='running')
        self.assertIsNone(turn(blocked, resumed, NOW + 9000))
        self.assertEqual(turn(resumed, dict(resumed, state='done'), NOW + 9100), {'s': NOW + 9000, 'e': NOW + 9100, 'id': 'abc'})
        self.assertIsNone(turn(None, running, NOW))
        self.assertIsNone(turn(running, running, NOW))

    def test_day_line_merges_turns_and_counts_overlap_once(self):
        import day
        start = day.midnight(NOW)
        now = start + 50000
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'turns.jsonl'
            self.assertIsNone(day.view(path, now))
            rows = [(start - 600, start + 600), (start + 1000, start + 2000), (start + 1500, start + 2500), (start - 900, start - 100), (now + 500, now + 900)]
            path.write_text(''.join(json.dumps({'s': a, 'e': b, 'id': 'x'}) + '\n' for a, b in rows) + 'junk\n{"s": true, "e": 5}\n[]\n')
            view = day.view(path, now, [{'agent': 'claude', 'state': 'running', 'started_at': now - 100}])
            self.assertEqual((view['worked_s'], view['turns']), (600 + 1500 + 100, 3))
            self.assertEqual(view['spans'], [[int(start), int(start + 600)], [int(start + 1000), int(start + 2500)], [int(now - 100), int(now)]])

    def test_each_agent_gets_a_lane_and_hookless_turns_are_written_once(self):
        import day
        start = day.midnight(NOW)
        now = start + 50000
        item = lambda agent, a, b, **extra: dict({'id': 'dropin:%s:0123456789abcdef' % agent, 'source': 'dropin', 'agent': agent, 'state': 'done', 'started_at': a, 'ended_at': b}, **extra)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'turns.jsonl'
            path.write_text(json.dumps({'s': start + 1000, 'e': start + 2000, 'id': 'x'}) + '\n')
            items = [item('codex', start + 1500, start + 2500), item('gemini', None, start + 9), item('claude', start + 1, start + 2),
                     item('chatgpt', now - 60, None, state='running')]
            day.Recorder(path).note(items)
            again = day.Recorder(path)  # a restart must not write the same turn twice
            again.note(items); again.note(items)
            self.assertEqual(len(path.read_text().splitlines()), 2)
            view = day.view(path, now, items)
            self.assertEqual([(lane['id'], lane['worked_s']) for lane in view['lanes']], [('claude', 1000), ('chatgpt', 1060)])
            self.assertEqual((view['worked_s'], view['turns']), (1560, 2))


class FinishedTest(unittest.TestCase):
    """What got done today: turns.jsonl says which conversations worked and until when, the board's items say what came of it."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path, self.start, self.done = Path(folder.name) / 'turns.jsonl', day.dawn(NOW), day.Finished()

    def turn(self, session, start, end, **extra):
        """One line of the log, in seconds after the day began."""
        with self.path.open('a') as handle:
            handle.write(json.dumps(dict({'s': self.start + start, 'e': self.start + end, 'id': session}, **extra)) + '\n')

    def item(self, session, end=None, said=None, **extra):
        """That conversation as the board has it: finished at `end`, or at work right now."""
        at = self.start + 50000 if end is None else self.start + end
        return from_dropin(dict({'agent': 'claude', 'session': session, 'session_title': 'About ' + session, 'state': 'running' if end is None else 'done',
                                 'updated_at': at, 'said': said, 'awaiting': True}, **extra), self.start + 50000)

    def seen(self, *items):
        return [(line['title'], line['text'], line['at'] - self.start) for line in self.done.view(self.path, self.start + 50000, items)]

    def test_the_day_runs_from_six_to_six(self):
        at = lambda *when: time.mktime(when + (0, 0, 0, -1))
        self.assertEqual(day.dawn(at(2026, 12, 30, 3, 30)), at(2026, 12, 29, 6, 0))  # still the same evening for whoever is at the desk
        self.assertEqual(day.dawn(at(2026, 12, 30, 6, 0)), at(2026, 12, 30, 6, 0))
        self.assertEqual(day.dawn(at(2027, 1, 1, 0, 5)), at(2026, 12, 31, 6, 0))

    def test_real_work_is_one_line_per_conversation_newest_first(self):
        self.turn('early', -5000, -100)
        self.turn('menu', 100, 800)
        self.turn('chat', 900, 930)               # an answer, not a job
        self.turn('site', 1000, 1090, part=True)  # stopped to ask, then went on for another 40 s
        self.turn('site', 5000, 5040)
        self.turn('menu', 6000, 6020)             # "yes, publish it": the same job, with later news
        self.turn('nameless', 7000, 7900)
        self.turn('0123456789abc', 8000, 8900, a='codex')
        self.turn('later', 60000, 61000)
        items = [self.item('early', -100, 'x'), self.item('menu', 6020, 'Published.'), self.item('chat', 930, 'Noon.'), self.item('site', 5040),
                 self.item('0123456789abcdef', 8900, 'Moved the tests.', agent='codex')]
        self.assertEqual(self.seen(*items), [('About 0123456789abcdef', 'Moved the tests.', 8900), ('About menu', 'Published.', 6020), ('About site', None, 5040)])

    def test_a_result_outlives_the_turn_that_brought_it(self):
        ready = [('About menu', 'The menu is ready.', 800)]
        self.turn('menu', 100, 800)
        self.assertEqual(self.seen(self.item('menu', 800, 'The menu is ready.')), ready)
        self.assertEqual(self.seen(self.item('menu')), ready)  # at work again: the app has already forgotten what it said
        self.assertEqual(self.seen(), ready)                   # and now its session is closed
        self.turn('menu', 900, 1500)
        self.assertEqual(self.seen(self.item('menu', 1500, ask='Publish it?')), [('About menu', 'The menu is ready.', 1500)])
        self.done = day.Finished()                             # the board restarted: the name is what is left
        self.assertEqual(self.seen(self.item('menu')), [('About menu', None, 1500)])

    def test_the_words_of_an_earlier_turn_are_not_pinned_on_todays(self):
        old = self.item('menu', -4000, 'Old news.')
        self.turn('menu', -5000, -4000)
        self.assertEqual(len(self.done.view(self.path, self.start - 3000, [old])), 1)
        self.assertEqual(self.seen(old), [])
        self.turn('menu', 100, 800)
        self.assertEqual(self.seen(old), [('About menu', None, 800)])

    def test_a_turn_that_only_brought_a_question_is_not_done(self):
        self.turn('menu', 100, 800)
        self.turn('site', 900, 1800)
        asks = [self.item('menu', 800, ask='Which photo?'), self.item('site', 1800, 'The site is ready.', ask='Publish it?')]
        self.assertEqual(self.seen(*asks), [('About site', 'The site is ready.', 1800)])

    def test_scheduled_and_broken_turns_are_nobodys_finished_work(self):
        self.turn('daily', 100, 800)
        self.turn('broke', 900, 1800, a='codex')
        self.assertEqual(self.seen(self.item('daily', 800, 'Updated.', awaiting=False, quiet=True), self.item('broke', 1800, agent='codex', state='failed')), [])

    def test_the_board_names_and_opens_what_got_done_even_after_its_session_closed(self):
        class App:
            about = [{'id': 'dropin:claude:menu', 'agent': 'claude', 'session_title': 'Summer menu', 'said': 'The menu is ready.', 'ask': None, 'state': 'done',
                      'ended_at': self.start + 800, 'awaiting': True, 'quiet': False}]
            links = {'dropin:claude:menu': ('claude://x',)}
            def complete(self, items, links): return items
        self.turn('menu', 100, 800)
        self.turn('site', 900, 1800)
        hooked = self.path.parent / 'agents.d'
        hooked.mkdir()
        for name, end in (('menu', 800), ('site', 1800)):
            (hooked / (name + '.json')).write_text(json.dumps({'agent': 'claude', 'session': name, 'session_title': name, 'state': 'done', 'said': 'Do this now:', 'updated_at': self.start + end}))
        config = self.path.parent / 'config.json'
        with mock.patch('time.time', return_value=self.start + 50000):
            view = server.Console(Collector(DropinSource(hooked), app=App()), config, clock=lambda: self.start + 50000).state()
        self.assertEqual([(line['title'], line['text'], line['touch']) for line in view['finished']],
                         [('site', 'Do this now:', False), ('Summer menu', 'The menu is ready.', True)])  # the app's word replaces the hook's


class UsageTest(unittest.TestCase):
    SAMPLE = json.dumps([{'provider': 'claude', 'usage': {
        'accountEmail': 'someone@example.com',
        'primary': {'usedPercent': 50, 'windowMinutes': 300, 'resetsAt': '2026-11-20T02:10:00Z'},
        'secondary': {'usedPercent': 24.4, 'resetsAt': '2026-11-25T04:00:00Z'},
        'extraRateWindows': [{'id': 'claude-weekly-scoped-fable', 'window': {'usedPercent': 39, 'resetsAt': 'soon'}}]}}])

    def test_keeps_three_numbers_and_no_identity(self):
        import usage
        windows = usage.parse(self.SAMPLE)
        self.assertEqual([(w['label'], w['used']) for w in windows], [('@u_5h', 50), ('@u_week', 24), ('Fable', 39)])
        self.assertEqual((windows[0]['resets_at'], windows[2]['resets_at']), (1795140600, None))
        self.assertNotIn('example.com', json.dumps(windows))
        for junk in ('', 'not json', '{}', '[{"provider":"codex","usage":{}}]', '[{"provider":"claude","usage":{"primary":{"usedPercent":"9"}}}]'):
            self.assertEqual(usage.parse(junk), [])

    def test_stale_or_failed_reads_show_nothing(self):
        import usage
        now = [1000.0]

        class Done:
            def __init__(self, out, code=0): self.stdout, self.returncode = out, code

        answers = [Done(self.SAMPLE), Done('', 1)]
        meter = usage.Usage(run=lambda *a, **k: answers.pop(0), clock=lambda: now[0])
        meter.cli = '/bin/echo'
        self.assertIsNone(meter.view())
        self.assertTrue(meter.refresh())
        self.assertFalse(meter.refresh())  # a failed read keeps the last good numbers...
        self.assertEqual(len(meter.view()['windows']), 3)
        now[0] += usage.STALE_S + 1        # ...but not forever
        self.assertIsNone(meter.view())


    def test_other_agents_show_the_limit_closest_to_running_out(self):
        import usage
        codex = json.dumps([{'provider': 'codex', 'usage': {'primary': {'usedPercent': 7, 'windowMinutes': 300}, 'secondary': {'usedPercent': 19, 'windowMinutes': 10080}}}])
        gemini = json.dumps([{'provider': 'antigravity', 'usage': {'primary': {'usedPercent': 90}, 'extraRateWindows': [
            {'id': 'quota-gemini-weekly', 'window': {'usedPercent': 7.1, 'windowMinutes': 10080}}, {'id': 'quota-3p-weekly', 'window': {'usedPercent': 88, 'windowMinutes': 10080}}]}}])
        self.assertEqual([(w['label'], w['used']) for w in (usage.tightest(codex, 'codex'), usage.tightest(gemini, 'antigravity'))], [('@u_week', 19), ('@u_week', 7)])
        for junk in ('', '{}', '[{"provider":"codex","usage":3}]', '[{"provider":"gemini","error":{}}]'):
            self.assertIsNone(usage.tightest(junk, 'codex'))
        asked, now = [], [1000.0]

        class Done:
            returncode = 0
            def __init__(self, out): self.stdout = out

        def run(argv, **_):
            asked.append(argv[2])
            return Done({'claude': self.SAMPLE, 'codex': codex, 'antigravity': gemini}[argv[2]])
        meter = usage.Usage(run=run, clock=lambda: now[0], others=[('codex', 'ChatGPT'), ('antigravity', 'Gemini')])
        meter.cli = '/bin/echo'
        for _ in range(3):
            meter.refresh(); meter.refresh_others(); now[0] += 300
        self.assertEqual((asked.count('claude'), asked.count('codex')), (3, 1))
        self.assertEqual([(o['agent'], o['used']) for o in meter.view()['others']], [('ChatGPT', 19), ('Gemini', 7)])


class CodexTest(unittest.TestCase):
    def make(self, folder, rows, logs):
        import codex, sqlite3
        home = Path(folder)
        link = sqlite3.connect(str(home / 'state_5.sqlite'))
        link.execute('create table threads (id, rollout_path, updated_at, source, cwd, title, name, git_branch, archived, attached_thread_parent_id)')
        for ident, source, archived, parent in rows:
            path = home / (ident + '.jsonl')
            path.write_text(logs.get(ident, ''))
            os.utime(str(path), (NOW - 5, NOW - 5))
            link.execute('insert into threads values (?,?,?,?,?,?,?,?,?,?)',
                         (ident, str(path), int(NOW), source, '/home/x/proj-' + ident, 'Faça isso\nsegredo na segunda linha', 'Nome ' + ident, 'main', archived, parent))
        link.commit(); link.close()
        return codex.CodexSource(home=home)

    def test_reads_turn_markers_and_only_people_get_a_turn(self):
        line = lambda kind, **extra: json.dumps({'type': 'event_msg', 'payload': dict({'type': kind}, **extra)}) + '\n'
        logs = {'run': line('task_complete', completed_at=NOW - 500) + line('task_started', started_at=str(NOW - 60)),
                'mine': line('task_started', started_at=NOW - 900) + 'not json task_complete"\n' + line('task_complete', completed_at=str(NOW - 300)),
                'bot': line('task_complete', completed_at=NOW - 300), 'botrun': line('task_started', started_at=NOW - 30),
                'old': line('task_complete', completed_at=NOW - 300), 'kid': line('task_started', started_at=NOW - 30)}
        with tempfile.TemporaryDirectory() as folder:
            source = self.make(folder, [('run', 'vscode', 0, None), ('mine', 'cli', 0, None), ('bot', 'exec', 0, None),
                                        ('botrun', 'exec', 0, None), ('old', 'cli', 1, None), ('kid', 'vscode', 0, 'run')], logs)
            items = {i['id'].split(':')[-1]: i for i in source.read(NOW)}
            self.assertEqual(sorted(items), ['botrun', 'mine', 'run'])
            self.assertEqual((items['run']['state'], items['run']['started_at'], items['run']['agent']), ('running', NOW - 60, 'codex'))
            self.assertEqual((items['mine']['state'], items['mine']['awaiting'], items['mine']['ended_at']), ('done', True, NOW - 300))
            self.assertEqual((items['mine']['session_title'], items['mine']['project'], items['mine']['title']), ('Nome mine', 'proj-mine', 'Faça isso'))
            self.assertFalse(items['mine']['touch'])  # not a well-formed thread id: nothing to open
            self.assertEqual(source.links, {})
        with tempfile.TemporaryDirectory() as empty:
            import codex
            self.assertEqual(codex.CodexSource(home=empty).read(NOW), [])

    def test_closing_question_duration_and_automations(self):
        import sqlite3
        mine, timer = '01a0f1ef-5a5a-7000-8000-000000000001', '01a0f1ef-5a5a-7000-8000-000000000002'
        log = json.dumps({'type': 'event_msg', 'payload': {'type': 'task_complete', 'started_at': NOW - 900, 'completed_at': NOW - 300,
                                                           'last_agent_message': '**Done.** Fixed the copy.\n\nMay I publish?'}}) + '\n'
        with tempfile.TemporaryDirectory() as folder:
            source = self.make(folder, [(mine, 'vscode', 0, None), (timer, 'vscode', 0, None)], {mine: log, timer: log})
            (Path(folder) / 'sqlite').mkdir()
            link = sqlite3.connect(str(Path(folder) / 'sqlite' / 'codex.db'))
            link.execute('create table automations (target_thread_id)')
            link.executemany('insert into automations values (?)', [(timer,), (None,)])
            link.commit(); link.close()
            self.assertEqual([i['ask'] or i['said'] for i in source.read(NOW)], [None, None])  # replies stay unread unless asked for
            source = type(source)(home=folder, answers=True)
            items = {i['id'].split(':')[-1]: i for i in source.read(NOW)}
            self.assertEqual((items[mine]['ask'], items[mine]['said'], items[mine]['duration_s'], items[mine]['awaiting']), ('May I publish?', None, 600, True))
            self.assertEqual((items[timer]['awaiting'], items[timer]['quiet']), (False, True))  # a timer's result is nobody's turn
            self.assertEqual(source.links[items[mine]['id']], ('codex://threads/' + mine,))

    THREAD = '01a0f1ef-5a5a-7000-8000-000000000003'

    def event(self, kind, **extra):
        return json.dumps({'type': 'event_msg', 'payload': dict({'type': kind}, **extra)}) + '\n'

    def asks(self, *titles, at=NOW - 40):
        item = {'type': 'AgentMessage', 'delivery': 'async', 'questions': [{'title': title, 'options': ['Yes', 'No']} for title in titles]}
        return self.event('item_completed', completed_at_ms=int(at * 1000), item=item)

    def append(self, folder, text, at=NOW - 5):
        path = Path(folder) / (self.THREAD + '.jsonl')
        with path.open('a') as handle:
            handle.write(text)
        os.utime(str(path), (at, at))

    def one(self, source, now=NOW):
        found = source.read(now)
        return found[0] if found else None

    def test_an_open_question_waits_for_you_until_you_answer_however_much_work_follows(self):
        start = self.event('task_started', turn_id='t1', started_at=NOW - 600)
        with tempfile.TemporaryDirectory() as folder:
            source = self.make(folder, [(self.THREAD, 'vscode', 0, None)], {self.THREAD: start + self.asks('Ship it?', 'And when?')})
            item = self.one(source)
            self.assertEqual((item['state'], item['reason_kind'], item['reason'], item['blocked_since']), ('blocked', 'input', '@question', NOW - 40))
            self.append(folder, self.event('token_count', filler='x' * 1000) * 6000)  # it goes on working: 6 MB more
            self.assertEqual(self.one(source)['state'], 'blocked')
            self.assertEqual(self.one(type(source)(home=folder, answers=True))['state'], 'running')  # a restart sees only the tail
            self.append(folder, self.event('item_completed', item={'type': 'UserMessage'}))
            self.assertEqual((self.one(source)['state'], self.one(source)['started_at']), ('running', NOW - 600))
            source.answers = True
            half = self.asks('Ship it?', 'And when?', at=NOW - 9)
            self.append(folder, half[:50])
            self.assertEqual(self.one(source)['state'], 'running')
            self.append(folder, half[50:])  # a line caught half-written is read whole the next time
            self.assertEqual((self.one(source)['reason'], self.one(source)['blocked_since']), ('Ship it? (+1)', NOW - 9))
            self.append(folder, self.event('task_complete', turn_id='t1', started_at=NOW - 600, completed_at=NOW - 6))
            item = self.one(source)  # the turn ended with the question still open
            self.assertEqual((item['state'], item['awaiting'], item['ask']), ('done', True, 'Ship it? (+1)'))

    def test_only_a_live_thread_with_a_person_on_it_can_ask(self):
        log = self.event('task_started', started_at=NOW - 600) + self.asks('Ship it?')
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(self.one(self.make(folder, [(self.THREAD, 'exec', 0, None)], {self.THREAD: log}))['state'], 'running')
        with tempfile.TemporaryDirectory() as folder:
            source = self.make(folder, [(self.THREAD, 'vscode', 0, None)], {self.THREAD: log})
            self.append(folder, '', at=NOW - 3600)  # it works on after asking, so an hour of silence means it is gone
            self.assertIsNone(self.one(source))

    def test_a_question_quoted_inside_a_message_is_not_a_question(self):
        quoted = json.dumps({'type': 'response_item', 'payload': {'type': 'item_completed', 'item': {'questions': [{'title': 'x'}]}}}) + '\n'
        odd = self.event('item_completed', item='"questions"') + self.event('item_completed', item={'questions': 'x'}) + self.event('item_completed', item={'questions': []})
        with tempfile.TemporaryDirectory() as folder:
            source = self.make(folder, [(self.THREAD, 'vscode', 0, None)], {self.THREAD: self.event('task_started', started_at=NOW - 60) + quoted + odd + '[]\n"questions"\n'})
            self.assertEqual(self.one(source)['state'], 'running')

    def history(self, folder, status, error):
        import sqlite3
        link = sqlite3.connect(str(Path(folder) / 'thread_history_1.sqlite'))
        link.execute('create table thread_turns (thread_id, turn_id, status, error_json, primary key (thread_id, turn_id))')
        link.execute('insert into thread_turns values (?,?,?,?)', (self.THREAD, 't1', status, json.dumps(error) if error else None))
        link.commit(); link.close()

    def test_a_turn_that_broke_off_is_not_a_finished_one(self):
        import sqlite3
        log = self.event('task_started', turn_id='t1', started_at=NOW - 600) + self.event('task_complete', turn_id='t1', started_at=NOW - 600, completed_at=NOW - 60)
        limit = {'message': 'You\u2019ve hit your usage limit. Try again at 5 PM.', 'codexErrorInfo': 'usageLimitExceeded', 'additionalDetails': None}
        with tempfile.TemporaryDirectory() as folder:
            source = self.make(folder, [(self.THREAD, 'vscode', 0, None)], {self.THREAD: log})
            self.assertEqual(self.one(source)['state'], 'done')  # an older Codex keeps no history
            self.history(folder, 'failed', limit)
            item = self.one(source)
            self.assertEqual((item['state'], item['awaiting'], item['reason'], item['ended_at'], item['duration_s']), ('failed', True, '@err_limit', NOW - 60, 540))
            self.assertIn('Try again at 5 PM', item['reason_raw'])
            with mock.patch('codex.read_index', side_effect=lambda path, ask, real=sources.read_index: self.busy() if 'history' in str(path) else real(path, ask)):
                self.assertRaises(sqlite3.OperationalError, source.read, NOW)  # the caller keeps its last answer: no flicker to "done"
        with tempfile.TemporaryDirectory() as folder:
            source = self.make(folder, [(self.THREAD, 'vscode', 0, None)], {self.THREAD: log})
            self.history(folder, 'completed', None)
            self.assertEqual(self.one(source)['state'], 'done')
        with tempfile.TemporaryDirectory() as folder:
            source = self.make(folder, [(self.THREAD, 'vscode', 0, None)], {self.THREAD: log})
            sqlite3.connect(str(Path(folder) / 'thread_history_1.sqlite')).execute('create table other (x)').connection.close()
            self.assertEqual(self.one(source)['state'], 'done')  # a layout we do not know: say what the log says

    def busy(self):
        import sqlite3
        raise sqlite3.OperationalError('database is locked')

    def test_a_failure_stays_listed_as_your_turn_and_rings_once(self):
        import sound
        broke = from_dropin({'agent': 'codex', 'session': 'x', 'state': 'failed', 'started_at': NOW - 100, 'ended_at': NOW, 'updated_at': NOW, 'awaiting': True, 'reason': 'usage limit'}, NOW)
        self.assertEqual(build_view([broke], NOW + 60)['mode'], 'failed')
        later = build_view([broke], NOW + 3600)
        self.assertEqual((later['mode'], [i['state'] for i in later['awaiting']]), ('idle', ['failed']))
        before, after = sound.needs(build_view([], NOW - 3)), sound.needs(build_view([broke], NOW))
        self.assertEqual((sound.cue(before, after), sound.cue(after, sound.needs(later))), ('turn', None))
        self.assertEqual(from_dropin({'agent': 'codex', 'state': 'failed', 'updated_at': NOW, 'reason': 'Selected model is at capacity. Please try a different model.'}, NOW)['reason'], '@err_service')

    def test_the_hours_of_a_turn_that_broke_off_still_count(self):
        import day
        with tempfile.TemporaryDirectory() as folder:
            record = {'agent': 'codex', 'session': 'x', 'state': 'failed', 'started_at': NOW - 100, 'ended_at': NOW, 'updated_at': NOW, 'reason': 'usage limit'}
            day.Recorder(Path(folder) / 'turns.jsonl').note([from_dropin(record, NOW)])
            self.assertEqual([(row['s'], row['e'], row['a']) for row in day.read_lines(Path(folder) / 'turns.jsonl')], [(NOW - 100, NOW, 'codex')])

    def test_closing_is_the_same_code_as_the_hook(self):
        import inspect
        import state
        self.assertIn(inspect.getsource(state.closing), (APP / 'hooks' / 'claude_code_hook.py').read_text(encoding='utf-8'))


class ClaudeAppTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        (self.root / 'account' / 'org').mkdir(parents=True)

    def chat(self, n, ago=600, need=None, **extra):
        """The file the app keeps for conversation n, whose last turn ended `ago` seconds ago."""
        ident = 'local_%08d-0000-0000-0000-000000000000' % n
        raw = {'sessionId': ident, 'cliSessionId': 'cli-%d' % n, 'title': 'Chat %d' % n, 'originCwd': '/work/shop', 'lastAssistantUuid': 'last',
               'lastTurnEdgeAt': (NOW - ago) * 1000, 'connectors': {'note': 'private setting'}, 'turnWrapUp': {'description': 'Wrapped up %d' % n},
               'postTurnSummary': {'status_category': 'blocked' if need else 'completed', 'status_detail': 'detail', 'needs_action': need or '', 'summarizes_uuid': 'last'}}
        raw.update(extra)
        path = self.root / 'account' / 'org' / (ident + '.json')
        path.write_text(json.dumps(raw))
        os.utime(str(path), (NOW - 5, NOW - 5))
        return path

    def hooked(self, n, **extra):
        return from_dropin(dict({'agent': 'claude', 'session': 'cli-%d' % n, 'state': 'done', 'awaiting': True, 'updated_at': NOW - 601, 'said': 'All set.'}, **extra), NOW)

    def read(self, *items, answers=True):
        self.app = claude_app.ClaudeApp(root=self.root, answers=answers)
        return self.app.complete(list(items), {}, NOW)

    def test_a_question_outlives_the_session_that_asked_it(self):
        self.chat(1, ago=2 * 86400, need='Can I delete the old backups?')
        item, = self.read()
        self.assertEqual((item['id'], item['state'], item['awaiting'], item['quiet'], item['touch']), ('dropin:claude:cli-1', 'done', True, True, True))
        self.assertEqual((item['session_title'], item['project'], item['ask'], item['ended_at']), ('Chat 1', 'shop', 'Can I delete the old backups?', NOW - 2 * 86400))
        self.assertEqual(self.app.links, {item['id']: ('claude://claude.ai/epitaxy/local_00000001-0000-0000-0000-000000000000',)})
        view = build_view([item], NOW)
        self.assertEqual((view['mode'], len(view['overdue']), view['awaiting'], view['recent']), ('idle', 1, [], []))

    def test_finished_work_is_still_listed_after_the_app_restarts(self):
        self.chat(1)
        self.chat(2, ago=7 * 3600)
        item, = self.read()
        self.assertEqual((item['id'], item['ask'], item['said'], item['awaiting']), ('dropin:claude:cli-1', None, 'Wrapped up 1', True))
        self.assertEqual(build_view([item], NOW)['mode'], 'idle')  # listed, never announced a second time

    def test_what_it_needs_is_shown_even_when_its_last_line_was_no_question(self):
        self.chat(1, need='plug the printer in and say "ready"')
        self.chat(2, need='pick a colour')
        first, second = self.read(self.hooked(1), self.hooked(2, ask='Blue or green?'))
        self.assertEqual((first['ask'], first['quiet'], first['ended_at']), ('plug the printer in and say "ready"', False, NOW - 601))
        self.assertEqual(second['ask'], 'Blue or green?')  # its own words are better than a summary of them

    def test_the_question_on_the_apps_own_answer_box_comes_first(self):
        self.chat(1, need='choose', answerBox={'afterUuid': 'last', 'ask': 'Tea or coffee?'})
        self.chat(2, need='choose', answerBox={'afterUuid': 'earlier', 'ask': 'Answered long ago?'})
        self.assertEqual([i['ask'] for i in self.read()], ['Tea or coffee?', 'choose'])

    def test_what_is_working_archived_stale_or_too_old_does_not_wait(self):
        self.chat(1, need='x', turnOpenAt=NOW * 1000)
        self.chat(2, need='x', isArchived=True)
        self.chat(3, need='x', lastAssistantUuid='newer')
        self.chat(4, need='x', ago=8 * 86400)
        self.chat(5, postTurnSummary=None)
        self.assertEqual(self.read(), [])
        self.assertEqual(self.read(self.hooked(2)), [])  # archived while its row was still up
        running = from_dropin({'agent': 'claude', 'session': 'cli-1', 'state': 'running', 'updated_at': NOW}, NOW)
        self.assertEqual(self.read(running), [dict(running, session_title='Chat 1')])  # at work: named, nothing else

    def test_a_scheduled_task_that_only_finished_is_nobodys_turn(self):
        self.chat(1, scheduledTaskId='daily')
        self.chat(2, scheduledTaskId='daily', need='Which calendar?')
        self.assertEqual([(i['id'], i['awaiting'], i['quiet']) for i in self.read(self.hooked(1), self.hooked(2))],
                         [('dropin:claude:cli-1', False, True), ('dropin:claude:cli-2', True, False)])
        self.assertEqual([i['id'] for i in self.read()], ['dropin:claude:cli-2'])

    def test_work_that_goes_on_by_itself_is_nobodys_turn(self):
        self.chat(1, postTurnSummary={'status_category': 'completed', 'goes_on': True, 'summarizes_uuid': 'last'})
        self.assertEqual([(i['awaiting'], i['quiet']) for i in self.read(self.hooked(1))], [(False, True)])
        self.assertEqual(self.read(), [])
        self.assertTrue(self.read(self.hooked(1, ask='Blue or green?'))[0]['awaiting'])

    def test_a_row_carries_the_name_the_conversation_has_now(self):
        self.chat(1, title='Renamed since')
        self.chat(2, title=None)
        self.assertEqual([i['session_title'] for i in self.read(self.hooked(1, session_title='Old name'), self.hooked(2, session_title='Kept'))], ['Renamed since', 'Kept'])

    def test_two_files_of_one_session_are_one_row(self):
        for n in (1, 2):
            self.chat(n, need='Ok?', cliSessionId='cli-1')
        self.assertEqual((len(self.read()), len(self.read(self.hooked(1)))), (1, 1))

    def test_a_conversation_the_app_moved_to_a_new_session_is_one_row(self):
        self.chat(1, need='Ok?', cliSessionId='cli-new')
        app = claude_app.ClaudeApp(root=self.root, answers=True)
        link = {'dropin:claude:cli-1': ('claude://claude.ai/epitaxy/local_00000001-0000-0000-0000-000000000000',)}
        self.assertEqual([i['id'] for i in app.complete([self.hooked(1)], link, NOW)], ['dropin:claude:cli-1'])

    def test_without_answers_only_the_name_reaches_the_board(self):
        self.chat(1, need='send the contract to Maria')
        self.chat(2)
        items = self.read(answers=False)
        self.assertEqual([(i['session_title'], i['ask'], i['said']) for i in items], [('Chat 1', '@waiting', None), ('Chat 2', None, None)])
        self.assertEqual(self.read(self.hooked(1), answers=False)[0]['ask'], '@waiting')
        for word in ('contract', 'Wrapped', 'private setting'):
            self.assertNotIn(word, json.dumps(items) + repr(self.app.files))

    def test_only_a_changed_file_is_read_again_and_a_half_written_one_keeps_its_last_answer(self):
        path = self.chat(1, need='Ok?')
        self.chat(2, need='Go?')
        app = claude_app.ClaudeApp(root=self.root, answers=True)
        with mock.patch.object(claude_app, 'summary', wraps=claude_app.summary) as parsed:
            for expected in (2, 2):
                self.assertEqual(len(app.complete([], {}, NOW)), 2)
                self.assertEqual(parsed.call_count, expected)
            path.write_text('{"sessionId": "loc')
            os.utime(str(path), (NOW - 1, NOW - 1))
            self.assertEqual([i['ask'] for i in app.complete([], {}, NOW)], ['Ok?', 'Go?'])
            self.chat(1, need='And now?')
            self.assertEqual([i['ask'] for i in app.complete([], {}, NOW)], ['And now?', 'Go?'])
            path.unlink()
            self.assertEqual([i['ask'] for i in app.complete([], {}, NOW)], ['Go?'])

    def test_the_result_is_the_agents_own_summary_and_never_a_question(self):
        self.chat(1, answerBox={'afterUuid': 'last', 'recap': 'Shorter'})
        self.chat(2, turnWrapUp=None, answerBox={'afterUuid': 'last', 'recap': 'Sent to the printer'})
        self.chat(3, turnWrapUp=None, answerBox={'afterUuid': 'earlier', 'recap': 'Old news'})
        self.chat(4, turnWrapUp=None, postTurnSummary={'status_category': 'blocked', 'status_detail': 'Print it in colour?', 'summarizes_uuid': 'last'})
        self.chat(5, turnWrapUp=None, lastAssistantUuid='newer')
        self.chat(6, turnWrapUp=None, postTurnSummary={'status_detail': 'iPhone build sent', 'summarizes_uuid': 'last'})
        self.read()
        self.assertEqual([about['said'] for about in self.app.about], ['Wrapped up 1', 'Sent to the printer', 'Detail', None, None, 'iPhone build sent'])
        self.assertEqual(self.app.about[3]['ask'], 'Print it in colour?')
        self.read(answers=False)
        self.assertEqual({about['said'] for about in self.app.about}, {None})

    def test_a_finished_row_says_what_was_achieved_not_how_the_message_began(self):
        self.chat(1)
        self.chat(2, turnWrapUp=None, postTurnSummary=None)
        self.chat(3, ago=5000)  # the app has not caught up with this turn yet
        self.assertEqual([i['said'] for i in self.read(self.hooked(1), self.hooked(2), self.hooked(3))], ['Wrapped up 1', 'All set.', 'All set.'])

    def test_every_conversation_it_knows_can_be_named_and_opened(self):
        self.chat(1, turnOpenAt=NOW * 1000, ago=0)  # at work: known since it started
        self.chat(2, isArchived=True, ago=90000)
        self.chat(3, scheduledTaskId='daily')
        self.read()
        self.assertEqual([(about['id'], about['session_title'], about['ended_at'], about['quiet']) for about in self.app.about],
                         [('dropin:claude:cli-1', 'Chat 1', NOW, False), ('dropin:claude:cli-2', 'Chat 2', NOW - 90000, False), ('dropin:claude:cli-3', 'Chat 3', NOW - 600, True)])
        self.assertEqual(set(self.app.links), {about['id'] for about in self.app.about})

    def test_odd_files_and_a_missing_folder_show_nothing(self):
        for n, odd in enumerate(([], 'x', {'sessionId': 'local_x; rm -rf /'}, {'sessionId': 7})):
            path = self.root / 'account' / 'org' / ('local_odd%d.json' % n)
            path.write_text(json.dumps(odd))
            os.utime(str(path), (NOW, NOW))
        self.chat(1, need='x', title=None, originCwd=7, cliSessionId=None, lastTurnEdgeAt='soon', postTurnSummary=['x'], answerBox='x', turnWrapUp=3)
        self.assertEqual(self.read(), [])
        self.assertEqual(claude_app.ClaudeApp(root=self.root / 'nowhere').complete([], {}, NOW), [])

    def test_the_board_opens_what_the_app_remembers_and_survives_its_trouble(self):
        self.chat(1, need='Ok?')
        with tempfile.TemporaryDirectory() as folder, mock.patch('time.time', return_value=NOW):
            app = claude_app.ClaudeApp(root=self.root, answers=True)
            board = Collector(DropinSource(folder), min_interval=0, app=app)
            self.assertEqual([i['id'] for i in board.snapshot()], ['dropin:claude:cli-1'])
            self.assertEqual(board.link('dropin:claude:cli-1')[0][:27], 'claude://claude.ai/epitaxy/')
            (Path(folder) / 'a.json').write_text(json.dumps({'agent': 'claude', 'session': 's', 'state': 'running', 'updated_at': NOW}))
            with mock.patch.object(app, 'complete', side_effect=TypeError('a shape nobody has seen')):
                self.assertEqual([i['id'] for i in board.snapshot()], ['dropin:claude:s'])
        config = self.root / 'config.json'
        for text, on in (('{"claude_app": true}', True), ('{"claude_app": 1}', False), ('{', False)):
            config.write_text(text)
            self.assertIs(claude_app.enabled(config), on)


class ChatGPTTest(unittest.TestCase):
    A, B, C, D = ['6b29a6b8-fa10-8332-98a3-00000000000%d' % n for n in range(4)]

    def make(self, folder, rows, active=()):
        import chatgpt, sqlite3
        home = Path(folder)
        (home / 'sqlite').mkdir()
        self.database = str(home / 'sqlite' / 'codex.db')
        link = sqlite3.connect(self.database)
        link.execute('create table local_thread_catalog (host_id, thread_id, display_title, source_updated_at, missing_candidate, chatgpt_async_status)')
        link.execute('create table local_thread_catalog_hosts (host_id, host_kind)')
        link.execute('create table active_chat_turns (thread_id, observed_at_ms)')
        link.executemany('insert into local_thread_catalog_hosts values (?,?)', [('c', 'chatgpt'), ('local', 'local')])
        link.executemany('insert into local_thread_catalog values (?,?,?,?,?,?)', rows)
        link.executemany('insert into active_chat_turns values (?,?)', active)
        link.commit(); link.close()
        self.log = home / 'logs' / '2026' / '12' / '21' / 'a.log'
        self.log.parent.mkdir(parents=True)
        self.log.write_text('')
        return chatgpt.ChatGPTSource(home=home, logs=home / 'logs')

    def say(self, offset, event, thread, extra=''):
        import time
        stamp = time.strftime('%Y-%m-%dT%H:%M:%S.000Z', time.gmtime(NOW + offset))
        with self.log.open('a') as handle:
            handle.write('%s info [electron-message-handler] chatgpt_conversation_%s asyncStatus=3 conversationId=%s reason=x %s\n' % (stamp, event, thread, extra))
        os.utime(str(self.log), (NOW, NOW))

    def read(self, source, now):
        return {i['id'].split(':')[-1]: i for i in source.read(now)}

    def test_log_marks_a_turn_running_then_finished(self):
        with tempfile.TemporaryDirectory() as folder:
            source = self.make(folder, [('c', self.A, 'Itinerary', NOW - 400, 0, None), ('local', self.B, 'Codex', NOW - 400, 0, None), ('c', self.C, 'Gone', NOW - 400, 1, None)])
            self.say(-200, 'refetch_completed', self.A, 'statusAfter=active-async-turn')
            item = self.read(source, NOW)[self.A]
            self.assertEqual((item['state'], item['agent_label'], item['session_title'], item['started_at'], item['touch']), ('running', 'ChatGPT', 'Itinerary', NOW - 200, True))
            self.assertEqual(source.links[item['id']][-1], 'https://chatgpt.com/c/' + self.A)
            with self.log.open('a') as handle:
                handle.write('2026-11-27T')  # a line still being written is left for the next read
            self.assertEqual(self.read(source, NOW + 3)[self.A]['state'], 'running')
            self.log.write_text(self.log.read_text()[:-11])
            self.say(60, 'refetch_completed', self.A, 'statusAfter=idle')
            items = self.read(source, NOW + 65)
            self.assertEqual(sorted(items), [self.A])
            done = items[self.A]
            self.assertEqual((done['state'], done['awaiting'], done['quiet'], done['duration_s'], done['ended_at']), ('done', True, False, 260, NOW + 60))

    def test_the_apps_own_list_of_active_turns(self):
        import sqlite3
        with tempfile.TemporaryDirectory() as folder:
            source = self.make(folder, [('c', self.A, 'One', NOW - 30, 0, None)], [(self.A, (NOW - 20) * 1000), ('junk', NOW * 1000)])
            self.assertEqual((self.read(source, NOW)[self.A]['state'], self.read(source, NOW + 3)[self.A]['started_at']), ('running', NOW - 20))
            link = sqlite3.connect(self.database); link.execute('delete from active_chat_turns'); link.commit(); link.close()
            done = self.read(source, NOW + 40)[self.A]
            self.assertEqual((done['state'], done['ended_at'], done['duration_s']), ('done', NOW + 40, 60))

    def test_unseen_changes_are_listed_quietly_and_old_signals_expire(self):
        import chatgpt
        with tempfile.TemporaryDirectory() as folder:
            source = self.make(folder, [('c', self.A, 'Now', NOW - 20, 0, None), ('c', self.B, 'Before', NOW - 900, 0, None),
                                        ('c', self.C, 'Research', NOW - 900, 0, 3), ('c', self.D, 'Yesterday', NOW - 8 * 3600, 0, 3)])
            self.say(-10, 'update_ignored', self.D, 'updateType=messages')
            items = self.read(source, NOW)
            self.assertEqual(sorted(items), [self.B, self.C, self.D])  # A changed seconds ago: too soon to call it finished
            self.assertEqual((items[self.B]['awaiting'], items[self.B]['quiet'], items[self.B]['duration_s']), (True, True, None))
            self.assertEqual((items[self.C]['state'], items[self.D]['state']), ('running', 'running'))
            later = self.read(source, NOW + chatgpt.STREAM_S)
            self.assertEqual((later[self.D]['state'], later[self.D]['ended_at']), ('done', NOW - 10))
            self.assertNotEqual((self.read(source, NOW + chatgpt.HOLD_S).get(self.C) or {}).get('state'), 'running')

    def work(self, offset, verb, thread):
        import time
        stamp = time.strftime('%Y-%m-%dT%H:%M:%S.000Z', time.gmtime(NOW + offset))
        with self.log.open('a') as handle:
            handle.write('%s info [browser-session-registry] IAB_LIFECYCLE %s\n' % (stamp, verb + (' local Work session route conversationId=%s ownerWebContentsId=1' % thread if thread else '')))
        os.utime(str(self.log), (NOW, NOW))

    def bind(self, folder, table):
        import sqlite3
        link = sqlite3.connect(str(Path(folder) / '.codex-global-state.sqlite'))
        link.execute('create table if not exists settings (scope, key, value)')
        link.execute('insert into settings values (?,?,?)', ('x', 'client-thread-bindings-v1', json.dumps(table)))
        link.commit(); link.close()

    def test_a_work_turn_runs_from_prepared_to_canceled(self):
        local = 'local-chatgpt:00000000-1111-4222-8333-444444444444'
        with tempfile.TemporaryDirectory() as folder:
            source = self.make(folder, [])
            self.work(-90, 'prepared', local)
            self.assertEqual(source.read(NOW), [])  # nobody knows yet which conversation this is
            self.bind(folder, {local: self.A, 'client-new-thread:x': 'y'})
            item = self.read(source, NOW + 3)[self.A]  # not in the catalogue yet, and already on the board
            self.assertEqual((item['state'], item['started_at'], item['session_title']), ('running', NOW - 90, None))
            self.say(5, 'update_ignored', self.A, 'updateType=refetch')
            self.assertEqual(self.read(source, NOW + 6)[self.A]['state'], 'running')  # refreshed halfway: not the end
            self.work(30, 'canceled', local)
            import sqlite3
            link = sqlite3.connect(self.database)
            link.execute('insert into local_thread_catalog values (?,?,?,?,?,?)', ('c', self.A, 'Test page', NOW + 31, 0, None)); link.commit(); link.close()
            self.say(31, 'update_ignored', self.A, 'updateType=refetch')
            done = self.read(source, NOW + 35)[self.A]
            self.assertEqual((done['state'], done['duration_s'], done['quiet'], done['session_title']), ('done', 120, False, 'Test page'))
            self.work(40, 'prepared', local)
            self.assertEqual(self.read(source, NOW + 41)[self.A]['state'], 'running')
            self.say(41, 'refetch_completed', self.A, 'statusAfter=active-tpp-turn')
            self.assertEqual(self.read(source, NOW + 42)[self.A]['state'], 'running')
            self.say(46, 'refetch_completed', self.A, 'statusAfter=idle')  # sometimes "canceled" never comes
            self.assertEqual(self.read(source, NOW + 47)[self.A]['duration_s'], 6)
            self.work(48, 'prepared', local)
            self.assertEqual(self.read(source, NOW + 49)[self.A]['state'], 'running')
            self.work(50, 'registered browser sidebar window', None)  # the app was reopened
            self.assertEqual(self.read(source, NOW + 51)[self.A]['state'], 'done')

    def test_an_answer_finished_elsewhere_is_news_at_once(self):
        with tempfile.TemporaryDirectory() as folder:
            source = self.make(folder, [('c', self.A, 'Phone', NOW - 10, 0, None), ('c', self.B, 'Routine', NOW - 10, 0, 4)])
            for thread in (self.A, self.A, self.B):
                self.say(-9, 'update_ignored', thread, 'updateType=refetch')
            items = self.read(source, NOW)
            self.assertEqual([(items[t]['state'], items[t]['quiet'], items[t]['duration_s']) for t in (self.A, self.B)], [('done', False, None), ('done', True, None)])

    def test_one_busy_agent_does_not_push_another_off_your_turn(self):
        make = lambda agent, sid, ago, ask=None: from_dropin({'agent': agent, 'session': sid, 'state': 'done', 'awaiting': True, 'ask': ask, 'updated_at': NOW - ago, 'ended_at': NOW - ago}, NOW)
        items = [make('claude', 'a', 600, 'May I?'), make('claude', 'b', 700, 'Go on?'), make('claude', 'c', 800, 'Ready?'), make('chatgpt', 'd', 900), make('chatgpt', 'e', 950)]
        self.assertEqual([i['id'][-1] for i in build_view(items, NOW)['awaiting']], ['a', 'd', 'b', 'c', 'e'])

    def test_quiet_items_never_take_the_screen(self):
        item = from_dropin({'agent': 'chatgpt', 'session': 'x', 'state': 'done', 'ended_at': NOW - 5, 'updated_at': NOW - 5, 'awaiting': True, 'quiet': True}, NOW)
        view = build_view([item], NOW)
        self.assertEqual((view['mode'], len(view['awaiting'])), ('idle', 1))

    def test_nothing_installed_shows_nothing(self):
        import chatgpt
        with tempfile.TemporaryDirectory() as empty:
            self.assertEqual(chatgpt.ChatGPTSource(home=empty, logs=Path(empty) / 'no').read(NOW), [])
            self.assertFalse(chatgpt.enabled(Path(empty) / 'config.json'))


class AgendaTest(unittest.TestCase):
    def test_next_timed_events_only_and_nothing_when_stale(self):
        import agenda
        from datetime import datetime, timezone
        iso = lambda offset: datetime.fromtimestamp(NOW + offset, timezone.utc).isoformat()
        events = [{'title': 'Depois', 'start': iso(7200), 'end': iso(9000)}, {'title': '  Em   andamento ', 'start': iso(-600), 'end': iso(600)},
                  {'title': 'Já acabou', 'start': iso(-7200), 'end': iso(-3600)}, {'title': 'Aniversário', 'start': '2026-11-27', 'end': '2026-11-28'},
                  {'title': 'Sem fuso', 'start': '2026-11-27T10:00:00'}, {'title': 'Longe', 'start': iso(9 * 86400)}, {'title': 5, 'start': iso(60)}, 'x']
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'agenda.json'
            self.assertIsNone(agenda.view(path, NOW))
            path.write_text(json.dumps({'updated_at': NOW - 60, 'events': events}))
            self.assertEqual(agenda.view(path, NOW), {'events': [{'title': 'Em andamento', 'start': NOW - 600}, {'title': 'Depois', 'start': NOW + 7200}]})
            self.assertIsNone(agenda.view(path, NOW + agenda.STALE_S + 120))
            daily = [{'title': 'Stretch', 'start': iso(day * 86400 + 600)} for day in range(5)]
            path.write_text(json.dumps({'updated_at': NOW - 60, 'events': daily + [{'title': 'Pay the card', 'start': iso(2 * 86400)}, {'title': 'Dentist', 'start': iso(4 * 86400)}]}))
            self.assertEqual([e['title'] for e in agenda.view(path, NOW)['events']], ['Stretch', 'Pay the card', 'Dentist'])  # a daily reminder is one row, not all three
            for junk in ('[]', '{"events": 3}', 'nope', '{"updated_at": true, "events": []}'):
                path.write_text(junk)
                self.assertIsNone(agenda.view(path, NOW))


class AntigravityTest(unittest.TestCase):
    def test_status_mapping_and_a_failed_read_keeps_the_last_answer(self):
        import antigravity, sqlite3
        stamp = lambda offset: time_text(NOW + offset)
        import time as clock
        time_text = lambda at: clock.strftime('%Y-%m-%d %H:%M:%S', clock.gmtime(at)) + '.50286+00:00'
        self.assertEqual(antigravity.epoch(time_text(NOW)), float(int(NOW)))
        self.assertIsNone(antigravity.epoch('0001-01-01 00:00:00+00:00'))
        self.assertIsNone(antigravity.epoch('soon'))
        rows = [('run', 'Rodando', 'CASCADE_RUN_STATUS_RUNNING', stamp(-5), stamp(-90), '["file:///home/x/My%20App"]', '', '', '', 0),
                ('wait', 'Esperando', 'CASCADE_RUN_STATUS_WAITING_FOR_USER', stamp(-40), stamp(-90), '[]', '', '', '', 0),
                ('mine', 'Terminou', 'CASCADE_RUN_STATUS_IDLE', stamp(-300), stamp(-900), 'x', '', '', '', 0),
                ('cli', '', 'CASCADE_RUN_STATUS_IDLE', stamp(-300), stamp(-900), '[]', 'CORTEX_TRAJECTORY_SOURCE_CLI', '', '', 0),
                ('never', '', 'CASCADE_RUN_STATUS_IDLE', stamp(-300), '0001-01-01 00:00:00+00:00', '[]', '', '', '', 0),
                ('new', 'Valor novo', 'CASCADE_RUN_STATUS_SOMETHING_ELSE', stamp(-5), stamp(-9), '[]', '', '', '', 0),
                ('old', 'Velho', 'CASCADE_RUN_STATUS_IDLE', stamp(-9 * 3600), stamp(-9 * 3600), '[]', '', '', '', 0),
                ('kid', 'Filho', 'CASCADE_RUN_STATUS_RUNNING', stamp(-5), stamp(-9), '[]', '', 'run', '', 0),
                ('sub', 'Navegador', 'CASCADE_RUN_STATUS_RUNNING', stamp(-5), stamp(-9), '[]', '', '', 'browser', 0),
                ('stuck', 'Travado', 'CASCADE_RUN_STATUS_RUNNING', stamp(-4 * 3600), stamp(-4 * 3600), '[]', '', '', '', 0),
                ('dead', 'Morto', 'CASCADE_RUN_STATUS_RUNNING', stamp(-5), stamp(-9), '[]', '', '', '', 1)]
        with tempfile.TemporaryDirectory() as folder:
            link = sqlite3.connect(str(Path(folder) / 'conversation_summaries.db'))
            link.execute('create table conversation_summaries (conversation_id, title, status, last_modified_time, last_user_input_time, workspace_uris, source, parent_conversation_id, agent_name, killed)')
            link.executemany('insert into conversation_summaries values (?,?,?,?,?,?,?,?,?,?)', rows)
            link.commit(); link.close()
            source = antigravity.AntigravitySource(home=folder)
            items = {i['id'].split(':')[-1]: i for i in source.read(NOW)}
            self.assertEqual(sorted(items), ['mine', 'run', 'wait'])
            self.assertEqual((items['run']['state'], items['run']['agent'], items['run']['project'], items['run']['session_title']), ('running', 'gemini', 'My App', 'Rodando'))
            self.assertEqual((items['wait']['state'], items['wait']['reason_kind']), ('blocked', 'input'))
            self.assertEqual((items['mine']['state'], items['mine']['awaiting'], items['mine']['ended_at']), ('done', True, float(int(NOW - 300))))

            self.assertEqual((items['mine']['duration_s'], items['mine']['quiet']), (None, False))  # not seen running: no hours to its name
            link = sqlite3.connect(str(Path(folder) / 'conversation_summaries.db'))
            link.execute("update conversation_summaries set status = 'CASCADE_RUN_STATUS_IDLE', last_modified_time = ? where conversation_id = 'run'", (stamp(20),))
            link.execute("update conversation_summaries set last_modified_time = ?, last_user_input_time = ? where conversation_id = 'mine'", (stamp(-10), stamp(-36000)))
            link.commit(); link.close()
            items = {i['id'].split(':')[-1]: i for i in source.read(NOW + 21)}
            self.assertEqual((items['run']['state'], items['run']['duration_s'], items['run']['quiet']), ('done', 110, False))
            self.assertEqual((items['mine']['duration_s'], items['mine']['quiet']), (None, True))  # ten hours old, only opened again

            # The index says RUNNING with an old time; the conversation's own database knows better.
            index = sqlite3.connect(str(Path(folder) / 'conversation_summaries.db'))
            index.execute("update conversation_summaries set status = 'CASCADE_RUN_STATUS_RUNNING', last_modified_time = ? where conversation_id = 'run'", (stamp(-3 * 3600),))
            index.commit(); index.close()
            find = lambda: {i['id'].split(':')[-1]: i for i in source.read(NOW + 21)}.get('run')
            self.assertIsNone(find())
            (Path(folder) / 'conversations').mkdir()
            own = Path(folder) / 'conversations' / 'run.db'

            def steps(*states):
                link = sqlite3.connect(str(own))
                link.execute('drop table if exists steps')
                link.execute('create table steps (idx integer, status integer)')
                link.executemany('insert into steps values (?, ?)', list(enumerate(states)))
                link.commit(); link.close()
            steps(3, 8)
            os.utime(str(own), (NOW, NOW))
            self.assertEqual(find()['state'], 'running')
            steps(3, 9, 3)
            os.utime(str(own), (NOW + 2, NOW + 2))
            self.assertEqual((find()['state'], find()['blocked_since']), ('blocked', NOW + 2))
            os.utime(str(own), (NOW + 9, NOW + 9))
            self.assertEqual(find()['blocked_since'], NOW + 2)  # the wait does not start again
            steps(3, 3, 2)
            os.utime(str(own), (NOW + 12, NOW + 12))
            self.assertEqual(find()['state'], 'running')
            own.write_text('not a database')
            os.utime(str(own), (NOW + 12, NOW + 12))
            self.assertEqual(find()['state'], 'running')

            # Closed cleanly in write-ahead mode there are no side files, and mode=ro alone cannot open it.
            with refuse_plain_reads() as tried:
                self.assertEqual((len(source.read(NOW)), tried[:2]), (3, ['mode=ro', 'mode=ro&immutable=1']))
                (Path(folder) / 'conversation_summaries.db-wal').write_text('')
                with self.assertRaises(sqlite3.OperationalError):
                    source.read(NOW)

            class Flaky:
                calls = 0
                def read(self):
                    Flaky.calls += 1
                    if Flaky.calls == 2:
                        raise sqlite3.OperationalError('database is locked')
                    return [{'id': 'kept'}] if Flaky.calls == 1 else []
            collector = Collector(DropinSource(folder), min_interval=0, extra=[Flaky()])
            self.assertEqual([[i['id'] for i in collector.snapshot()] for _ in range(3)], [['kept'], ['kept'], []])
        with tempfile.TemporaryDirectory() as empty:
            self.assertEqual(antigravity.AntigravitySource(home=empty).read(NOW), [])


@contextlib.contextmanager
def refuse_plain_reads():
    """What an older SQLite does with a write-ahead index that has no side files."""
    real, tried = sources._ask, []

    def ask(database, how, question):
        tried.append(how)
        if how == 'mode=ro':
            raise sqlite3.OperationalError('unable to open database file')
        return real(database, how, question)
    with mock.patch.object(sources, '_ask', ask):
        yield tried


class SourceTroubleTest(unittest.TestCase):
    """Other apps' files break, close and move: the board must neither freeze nor invent."""

    def test_a_source_that_stays_broken_is_let_go(self):
        clock, broken = [1000.0], []

        class Index:
            def read(self):
                if broken:
                    raise sqlite3.OperationalError('unable to open database file')
                return [{'id': 'kept'}]
        with mock.patch.object(sources, 'time', types.SimpleNamespace(monotonic=lambda: clock[0], time=lambda: NOW)):
            collector = Collector(DropinSource('/nonexistent'), min_interval=0, extra=[Index()])
            self.assertEqual(len(collector.snapshot()), 1)
            broken.append(True)
            clock[0] += 5
            self.assertEqual(len(collector.snapshot()), 1)  # busy for a moment
            clock[0] += sources.KEEP_S
            self.assertEqual(collector.snapshot(), [])      # gone: do not show it as running for ever
            broken.clear()
            self.assertEqual(len(collector.snapshot()), 1)

    def test_an_index_whose_app_closed_cleanly_is_still_read(self):
        import chatgpt, codex
        with tempfile.TemporaryDirectory() as folder:
            home = Path(folder)
            (home / 'sqlite').mkdir()
            tables = {'state_5.sqlite': 'create table threads (id, rollout_path, updated_at, source, cwd, title, name, git_branch, archived, attached_thread_parent_id);',
                      'sqlite/codex.db': 'create table local_thread_catalog (thread_id, display_title, source_updated_at, chatgpt_async_status, host_id, missing_candidate);'
                                         'create table local_thread_catalog_hosts (host_id, host_kind); create table active_chat_turns (thread_id, observed_at_ms);'
                                         'create table automations (target_thread_id);'}
            for name, script in tables.items():
                link = sqlite3.connect(str(home / name))
                link.execute('pragma journal_mode = wal')
                link.executescript(script)
                link.execute('pragma wal_checkpoint(truncate)')
                link.close()
                for side in ('-wal', '-shm'):
                    if (home / (name + side)).exists():
                        (home / (name + side)).unlink()
            both = codex.CodexSource(home=home), chatgpt.ChatGPTSource(home=home, logs=home / 'none')
            for source in both:
                with refuse_plain_reads() as tried:
                    self.assertEqual(source.read(NOW), [])
                self.assertIn('mode=ro&immutable=1', tried)
            for source in both:  # and with whatever this Python really does
                self.assertEqual(source.read(NOW), [])
            with self.assertRaises(sqlite3.OperationalError):
                sources.read_index(home / 'missing.db', lambda link: None)
            self.assertFalse((home / 'missing.db').exists())    # looking never creates another app's file

    def test_only_the_newest_status_files_are_read(self):
        with tempfile.TemporaryDirectory() as folder:
            for number in range(40):
                path = Path(folder) / ('claude--%02d.json' % number)
                path.write_text(json.dumps({'agent': 'claude', 'session': '%02d' % number, 'state': 'running', 'updated_at': NOW}))
                os.utime(str(path), (NOW + number, NOW + number))
            shown = [item['id'][-2:] for item in DropinSource(folder).read(NOW)]
            self.assertEqual(shown, ['%02d' % number for number in range(8, 40)])

    def test_reopening_a_gemini_conversation_adds_no_hours_and_no_news(self):
        import antigravity
        import time as clock
        stamp = lambda offset: clock.strftime('%Y-%m-%d %H:%M:%S', clock.gmtime(NOW + offset)) + '.5+00:00'
        source = antigravity.AntigravitySource(home='/nonexistent')

        def read(status, modified, at):
            source.rows = lambda: [('a', 'Title', 'CASCADE_RUN_STATUS_' + status, stamp(modified), stamp(0), '[]', '')]
            return source.read(NOW + at)[0]
        read('RUNNING', 10, 11)
        first = read('IDLE', 120, 121)
        self.assertEqual((first['duration_s'], first['ended_at']), (120, NOW + 120))
        again = read('IDLE', 14000, 14001)  # opened hours later, nothing asked
        self.assertEqual((again['duration_s'], again['ended_at'], again['quiet']), (120, NOW + 120, False))
        self.assertEqual(read('RUNNING', 15000, 15001)['started_at'], NOW + 15001)  # it went on by itself: a new stretch
        self.assertEqual(read('IDLE', 15061, 15062)['duration_s'], 60)

    def test_a_running_chat_is_never_the_one_cut_from_the_list(self):
        import chatgpt
        ident = lambda number: '%08x-0000-0000-0000-000000000000' % number
        source = chatgpt.ChatGPTSource(home='/nonexistent', logs='/nonexistent')
        source.rows = lambda now: ([(ident(n), 'Chat %d' % n, NOW - 400 - n, None) for n in range(20)], {})
        source.note(ident(15), NOW - 20, 'busy')
        items = source.read(NOW)
        self.assertEqual(len(items), chatgpt.MAX_ROWS)
        self.assertEqual([i['session_title'] for i in items if i['state'] == 'running'], ['Chat 15'])

    def test_a_restart_also_forgets_work_that_had_no_name_yet(self):
        import chatgpt
        real, local = '00000001-0000-0000-0000-000000000000', 'local-chatgpt:00000001-0000-0000-0000-000000000000'
        source = chatgpt.ChatGPTSource(home='/nonexistent', logs='/nonexistent')
        source.rows = lambda now: ([], {})
        source.unbound = [(local, NOW - 60, 'work'), ('', NOW - 30, 'restart')]
        source.read(NOW)
        source.bound = {local: real}
        self.assertEqual(source.read(NOW + 5), [])


class SoundTest(unittest.TestCase):
    def make(self, views, config=None):
        import sound
        played = []

        class FakeConsole:
            def state(self): return views.pop(0)

        return sound.Sound(config or {'quiet': (23, 7)}, FakeConsole(), popen=lambda cmd, **_: played.append(cmd)), played

    def item(self, ident, state):
        return {'id': ident, 'state': state}

    def test_an_old_row_moving_up_is_no_news_and_a_second_question_is(self):
        import sound
        done = lambda ident, ended: {'id': ident, 'state': 'done', 'ended_at': ended}
        asks = lambda since: {'id': 'z', 'state': 'blocked', 'blocked_since': since}
        view = lambda now, *items: sound.needs({'now': now, 'awaiting': list(items)})
        before = view(NOW, done('a', NOW - 3600), done('b', NOW - 3700))
        self.assertIsNone(sound.cue(before, view(NOW + 3, done('b', NOW - 3700), done('c', NOW - 7200))))
        self.assertEqual(sound.cue(before, view(NOW + 3, done('d', NOW + 1), done('a', NOW - 3600))), 'turn')
        self.assertEqual(sound.cue(before, view(NOW + 3, done('a', NOW + 1), done('b', NOW - 3700))), 'turn')  # same session, next turn
        self.assertEqual(sound.cue(view(NOW, done('a', 1)), view(NOW + 600, done('a', 1), done('e', NOW + 200))), 'turn')  # ended while out of reach
        self.assertEqual(sound.cue(view(NOW, asks(NOW - 9)), view(NOW + 3, asks(NOW + 1))), 'blocked')
        self.assertIsNone(sound.cue(view(NOW, asks(NOW - 9)), view(NOW + 3, asks(NOW - 9))))

    def test_first_snapshot_is_silent_then_new_needs_ring_once(self):
        done = {'focus': self.item('a', 'done')}
        chime, played = self.make([done, done, {'focus': self.item('b', 'blocked'), 'awaiting': [self.item('a', 'done')]},
                                   {'focus': self.item('b', 'running'), 'recent': [self.item('c', 'done')]}])
        self.assertEqual([chime.step(hour=12) for _ in range(4)], [None, None, 'blocked', 'turn'])
        self.assertEqual([cmd[0] for cmd in played], ['/usr/bin/afplay'] * 2)
        self.assertTrue(played[0][1].endswith('Funk.aiff') and played[1][1].endswith('Glass.aiff'))

    def test_quiet_hours_and_config(self):
        import sound
        chime, played = self.make([{}, {'focus': self.item('a', 'done')}])
        self.assertEqual([chime.step(hour=2), chime.step(hour=2)], [None, None])
        self.assertEqual(played, [])
        self.assertTrue(sound.is_quiet(23, (23, 7)) and sound.is_quiet(6, (23, 7)) and not sound.is_quiet(7, (23, 7)))
        with tempfile.TemporaryDirectory() as folder:
            cfg = Path(folder) / 'config.json'
            cfg.write_text(json.dumps({'sound': False}))
            self.assertIsNone(sound.load(cfg))
            cfg.write_text(json.dumps({'sound': {'quiet_hours': [22, 8]}}))
            self.assertEqual(sound.load(cfg), {'quiet': (22, 8), 'where': 'tablet'})
            cfg.write_text(json.dumps({'sound': {'where': 'mac'}}))
            self.assertEqual(sound.load(cfg), {'quiet': (23, 7), 'where': 'mac'})


if __name__ == '__main__':
    unittest.main()
