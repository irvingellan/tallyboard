"""Sample screens for trying the board without any agent: open /?demo=<name>.

Demo data never mixes with real sessions and is always labelled on screen.
"""
import day as day_line
from state import _item, agent_label, humanize_error

SCENARIOS = ('team', 'idle', 'waiting', 'overdue', 'finished', 'running', 'plan', 'asks', 'blocked', 'question', 'ambient', 'done', 'failed', 'multi')
CYCLE_SECONDS = 12


def _job(agent, state, now, **fields):
    return _item(id='demo:%s:%s' % (agent, state), source='demo', agent=agent,
                 agent_label=agent_label(agent), state=state, **fields)


PLAN = [{'t': t, 's': s} for t, s in (
    ('Read how the cart computes its total', 'done'), ('Move the total to the server', 'done'), ('Update the page as items change', 'now'),
    ('Run the checkout tests', 'next'), ('Write the release note', 'next'))]


def scenario(name, now):
    """-> (resolved_name, items)"""
    if name == 'cycle':
        name = SCENARIOS[int(now // CYCLE_SECONDS) % len(SCENARIOS)]
    if name not in SCENARIOS:
        name = 'idle'
    now -= now % 60  # samples are pinned to the minute, so the timers on screen really tick
    running = _job('claude', 'running', now, project='bakery-site', session_title='Checkout redesign',
                   title='make the cart total update without a page reload',
                   detail='Running the tests', started_at=now - 754, branch='feature/live-cart-total')
    blocked = _job('codex', 'blocked', now, project='orders-api', session_title='Orders schema migration',
                   title='move delivery windows to the new schema',
                   started_at=now - 1460, blocked_since=now - 95, reason_kind='approval',
                   reason='@permission:Bash')
    done = _job('codex', 'done', now, project='bakery-site', session_title='Footer cleanup',
                title='remove the dead links from the footer',
                started_at=now - 1125, ended_at=now - 40, duration_s=1085, branch='chore/footer-links')
    failed = _job('codex', 'failed', now, project='price-watcher', title='update the price scraper',
                  started_at=now - 1300, ended_at=now - 410, duration_s=890)
    failed['reason'], failed['reason_raw'] = humanize_error(
        "The 'example-model-1' model is not supported with this account.")
    waiting = [
        dict(_job('claude', 'done', now, project='bakery-site', title='reword the order button',
                  started_at=now - 1300, ended_at=now - 720, duration_s=580), id='demo:w1', ask='Should the button say “Order” or “Place order”?', awaiting=True, session_title='Order button copy'),
        dict(_job('codex', 'done', now, project='price-watcher', title='review the scraper design',
                  started_at=now - 4000, ended_at=now - 3000, duration_s=1000), id='demo:w2', said='Review done: three things to fix in the scraper.', awaiting=True, session_title='Scraper design review'),
        dict(_job('gemini', 'done', now, project='recipe-notes', title='finish the recent recipes screen',
                  started_at=now - 9000, ended_at=now - 8200, duration_s=800), id='demo:w3', awaiting=True, session_title='Recent recipes screen'),
    ]
    days = [
        dict(_job('claude', 'done', now, project='bakery-site', title='plan the summer menu page', started_at=now - 2 * 86400 - 900, ended_at=now - 2 * 86400, duration_s=900),
             id='demo:o1', ask='The summer menu page is ready to go. Do you want the prices on it, or only on the order page?', awaiting=True, session_title='Summer menu page'),
        dict(_job('codex', 'done', now, project='price-watcher', title='pick a host for the scraper', started_at=now - 5 * 86400 - 600, ended_at=now - 5 * 86400, duration_s=600),
             id='demo:o2', ask='Which of the two hosts should run the scraper?', awaiting=True, session_title='Where the scraper runs'),
    ]
    items = {
        'idle': [], 'running': [running], 'blocked': [blocked],
        'overdue': waiting + days, 'finished': waiting + days[:1],
        'question': [dict(blocked, agent='claude', agent_label=agent_label('claude'), id='demo:q', reason_kind='input',
                          reason='@question', session_title='Checkout redesign')],
        'waiting': waiting,
        'ambient': [dict(blocked, started_at=now - 3100, blocked_since=now - 1560)],
        'done': [done], 'failed': [failed],
        'plan': [dict(running, plan=PLAN)],
        'asks': [dict(done, agent='claude', agent_label=agent_label('claude'), session_title='Pricing page', title='review the pricing page', touch=True,
                      awaiting=True, ask='Can I publish the new pricing page now?')],
        'team': [
            dict(running, plan=PLAN),
            _job('chatgpt', 'running', now, session_title='Weekend trip itinerary', started_at=now - 312),
            _job('gemini', 'running', now, project='recipe-notes', session_title='Weekly menu planner', started_at=now - 1095),
            dict(waiting[0]),
            dict(_job('chatgpt', 'done', now, session_title='Compare internet plans', started_at=now - 3000, ended_at=now - 2400, duration_s=600), id='demo:t2', awaiting=True),
        ],
        'multi': [
            blocked, running,
            _job('gemini', 'running', now, project='recipe-notes', session_title='Weekly menu planner',
                 title='draft the weekly menu view', detail='@reading_files', started_at=now - 95),
            dict(done, ended_at=now - 1900), dict(failed, ended_at=now - 5200),
        ] + waiting[:1],
    }[name]
    return name, items


def finished(name, now):
    """Sample list of what got done today, for the one screen that shows it."""
    if name != 'finished':
        return None
    now -= now % 60
    return [{'id': 'demo:' + ident, 'agent': agent, 'agent_label': agent_label(agent), 'title': title, 'text': text, 'at': now - ago} for ident, agent, ago, title, text in (
        ('w2', 'codex', 3000, 'Scraper design review', 'Three things to fix in the scraper, each one written down as an issue.'),
        ('f1', 'claude', 5400, 'Checkout redesign: live total', 'The cart total updates without a page reload, and all 42 checkout tests pass.'),
        ('w3', 'gemini', 8200, 'Recent recipes screen', None),
        ('f2', 'claude', 15000, 'Footer cleanup', 'Four dead links are gone from the footer.'),
        ('f3', 'claude', 21000, 'Delivery windows', 'Every order has a delivery window now; the old column stays for a week as a backup.'))]


def day(now):
    start = day_line.midnight(now)

    def lane(name, label, hours):
        spans = [[start + a * 3600, min(start + b * 3600, now)] for a, b in hours if start + a * 3600 < now]
        return {'id': name, 'label': label, 'worked_s': int(sum(b - a for a, b in spans)), 'spans': spans}

    lanes = [lane('claude', 'Claude', ((7.4, 8.1), (8.6, 10.2), (10.5, 10.8), (12.9, 14.6), (15.2, 15.5))),
             lane('chatgpt', 'ChatGPT', ((9.1, 9.9), (11.4, 11.9), (14.2, 14.8))), lane('gemini', 'Gemini', ((10.0, 10.2), (13.5, 13.7)))]
    lanes = [row for row in lanes if row['spans']]
    spans = day_line.merge([span for row in lanes for span in row['spans']])
    return {'start': start, 'turns': 23, 'worked_s': int(sum(b - a for a, b in spans)), 'spans': spans, 'lanes': lanes} if lanes else None


def extras(name, now):
    """Sample agenda and plan-usage so screenshots never need anyone's real data."""
    if name not in SCENARIOS and name != 'cycle':
        return None, None
    now -= now % 60
    agenda = {'events': [{'title': 'Stand-up', 'start': now + 2400}, {'title': 'Dentist', 'start': now + 86400 + 5400},
                         {'title': 'Demo day rehearsal', 'start': now + 3 * 86400}]}
    usage = {'at': now, 'windows': [{'label': '@u_5h', 'used': 42, 'resets_at': now + 7800},
                                    {'label': '@u_week', 'used': 23, 'resets_at': now + 4 * 86400},
                                    {'label': 'Fable', 'used': 81, 'resets_at': now + 4 * 86400}],
             'others': [{'agent': 'ChatGPT', 'label': '@u_week', 'used': 19, 'resets_at': None}, {'agent': 'Gemini', 'label': '@u_week', 'used': 7, 'resets_at': None}]}
    return agenda, usage
